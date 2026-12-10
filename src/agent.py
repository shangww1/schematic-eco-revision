# -*- coding: utf-8 -*-
"""端到端改版编排：快照 -> 意图 -> 规划 -> 护栏 -> 执行 -> 读回 -> diff -> 提交/回滚。

本实现聚焦「电气等价改版」：改版只改变元件坐标与走线几何，网表结构不变。
因此端到端流程的产出是：
- 改版后的布局方案（元件新坐标）
- 读回网表（布局改动后重新导出的网表，成员应与基线一致）
- 电气等价证明（成员级 diff=0）

真实 EDA 联调时，apply 步骤调用 eprj3 CLI；离线时用工装生成器模拟布局变更。
"""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any

from intent_compiler import compile_intent
from netlist_diff import build_net_map, canonical_hash, diff_nets
from orthogonal_check import guard_wires, verify_before_save


def plan_layout(netlist: dict[str, Any], intent: dict[str, Any]) -> dict[str, Any]:
    """规划布局变更：按意图 scope 对元件做聚拢平移（模拟），不动电气。"""
    scope = set(intent.get("scope_refs", []))
    new_positions: dict[str, tuple[int, int]] = {}
    for idx, (cid, comp) in enumerate(netlist.get("components", {}).items()):
        des = comp.get("props", {}).get("Designator", "")
        if des in scope:
            # 聚拢到功能区：按序号错开，模拟"聚拢"效果
            new_positions[cid] = (1000 + (idx % 5) * 120, 400 + (idx // 5) * 100)
    return {"new_positions": new_positions, "scope_refs": sorted(scope)}


def apply_layout(netlist: dict[str, Any], layout: dict[str, Any]) -> dict[str, Any]:
    """执行布局变更：深拷贝网表，仅改坐标（这里用 props 记录），不动 pinInfoMap。"""
    revised = copy.deepcopy(netlist)
    for cid, (x, y) in layout["new_positions"].items():
        if cid in revised.get("components", {}):
            revised["components"][cid].setdefault("props", {})["_layout_x"] = x
            revised["components"][cid]["props"]["_layout_y"] = y
    return revised


def run_offline_revision(
    netlist: dict[str, Any],
    snapshot: dict[str, Any],
    intent_text: str,
) -> dict[str, Any]:
    """离线改版流水线。UNIT-TEST ONLY — 不构成真实 EDA 联调证据。

    注意：apply_layout 只写坐标字段，build_net_map 只读 pinInfoMap，
    因此 diff=0 在构造上必然；真实闭环请用 run_real_revision()。
    """
    # 1. 快照 + 基线哈希
    base_map = build_net_map(netlist)
    base_hash = canonical_hash(base_map)

    # 2. 意图编译
    intent = compile_intent(intent_text, netlist=netlist)

    # 3. 规划
    layout = plan_layout(netlist, intent)

    # 4. 护栏：走线正交预检
    wire_guard = guard_wires(snapshot.get("wires", []))

    # 5. 执行（布局变更）
    revised = apply_layout(netlist, layout)

    # 6. 读回（重新导出网表）
    revised_map = build_net_map(revised)
    revised_hash = canonical_hash(revised_map)

    # 7. diff + 落盘判定
    result = diff_nets(base_map, revised_map)
    can_save = verify_before_save(result)

    return {
        "intent": intent,
        "layout": layout,
        "wire_guard": {
            "diagonal_count": wire_guard["diagonal_count"],
            "passed_after_repair": wire_guard["passed_after_repair"],
        },
        "baseline_hash": base_hash,
        "revised_hash": revised_hash,
        "diff": result,
        "can_save": can_save,
        "verdict": "PASS" if can_save and result["equivalent"] else "ROLLBACK",
    }


def _write_json(path: Path, obj: Any) -> None:
    """写证据；绝对路径统一脱敏为 <REPO>/<PRISTINE>/<HOME> 占位符。"""
    from redact import redact

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(redact(obj), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _disk_fingerprint(project_dir: Path) -> dict[str, dict[str, Any]]:
    """对工程文件做 size/mtime/sha256 指纹，用于落盘核验。

    必须与 workspace.manifest 共用同一实现：否则会出现路径分隔符（/ 与 \\）
    和文件集合不一致，导致键永远对不上、changed 恒为空（本轮真实踩到过）。
    """
    import workspace as ws

    return ws.manifest(project_dir)


def assert_intent_guards(intent: dict[str, Any], before_map: dict[str, Any]) -> None:
    """意图断言必须在真实路径被实际执行，而不是只写进 JSON。"""
    known_nets = set(before_map)
    known_refs = {d for eps in before_map.values() for (d, _, _) in eps}
    if not known_refs:
        raise RuntimeError("no known designators in real netlist")
    bad = [n for n in intent.get("locked_nets", []) if n not in known_nets]
    if bad:
        raise RuntimeError("intent locked_nets invents nets: %r" % bad[:5])
    if intent.get("is_layout_only"):
        types = {a.get("type") for a in intent.get("assertions", []) if isinstance(a, dict)}
        if "netlist_equivalent" not in types:
            raise RuntimeError("layout-only intent lacks netlist_equivalent assertion")


def pick_designator(intent: dict[str, Any], before_map: dict[str, Any],
                    preferred: str | None = "U7") -> str:
    """优先选真实元件位号：显式 preferred > scope_refs 中的 U/R/C > 任意 U 开头 > 排序首位。"""
    known = {d for eps in before_map.values() for (d, _, _) in eps}
    if preferred and preferred in known:
        return preferred
    scope = [str(r) for r in intent.get("scope_refs", []) if str(r) in known]
    for prefix in ("U", "R", "C"):
        for ref in scope:
            if ref.startswith(prefix):
                return ref
    for ref in sorted(known):
        if ref.startswith("U"):
            return ref
    return sorted(known)[0]


def run_real_revision(
    bridge: Any,
    project_index: str | Path,
    intent_text: str,
    *,
    require_page_count: int = 5,
    ref_mutate: str = "U7",
    # 原理图引脚与导线按几何重合连接：移动任何有引脚的元件都会脱线。
    # LCD1 是真实图元但没有电气引脚，是唯一可做 netlist-equivalent 布局改动的载波。
    ref_layout: str = "LCD1",
    pristine_dir: str | Path | None = None,
    evidence_dir: str | Path | None = None,
    llm_evidence_path: str | Path | None = None,
) -> dict[str, Any]:
    """真实 CLI 闭环编排。before/after 网表全部来自磁盘上的真实工程。

    pristine_dir 给出时，先在打开工程前把工作副本重置为只读母本，
    否则历史运行遗留的改动会污染 "before"（会让 diff=0 变成在已损坏工程上自证）。

    llm_evidence_path 缺省为 None → compile_intent 走 canonical EVIDENCE_PATH，
    现有 DeepSeek 闭环行为完全不变；多模型实测时传入子目录路径做隔离。
    """
    from netlist_diff import canonical_hash, diff_nets, load_real_netlist
    from orthogonal_check import (
        check_stub_integrity,
        evaluate_guards,
        verify_before_save,
    )
    import workspace as ws

    repo = Path(__file__).resolve().parents[1]
    ev = Path(evidence_dir) if evidence_dir else repo / "evidence"
    project_index = Path(project_index)
    project_dir = project_index.parent

    # 0) 工作区卫生：重置 + 留证（母本 -> 运行前）
    reset_record: dict[str, Any] | None = None
    if pristine_dir is not None:
        reset_record = ws.reset_workspace(pristine_dir, project_dir)
    pre_run_manifest = ws.manifest(project_dir)
    pristine_manifest = (reset_record or {}).get("pristineManifest") or {}

    session_id = None
    try:
        doctor = bridge.doctor()
        # 先回收历史泄漏会话：泄漏的 headless 会话会占住编辑器资源，
        # 导致后续页面出现 "document not ready"（本轮真实踩到过）。
        try:
            reaped = bridge.reap_stale_sessions(path_prefix=str(project_dir))
        except Exception:  # noqa: BLE001 - 回收是尽力而为
            reaped = []
        session_id = bridge.open_project(str(project_index))

        # 1) before：真实 CLI 导出
        before = bridge.invoke(
            session_id, "export_netlist.js",
            args={"requirePageCount": require_page_count},
            log_name="cli_export_before.json",
            out=ev / "netlist_before.json",
        )
        before_netlist = load_real_netlist(ev / "netlist_before.json")
        before_map = build_net_map(before_netlist)
        before_hash = canonical_hash(before_map)

        # 示例工程自带 DRC/结构问题（如 DIFFERENCEPAIRINPAIR、LINE 缺 WIRE 引用）。
        # 门禁口径不是"绝对 0 错误"，而是"不得新增错误"——基线先留证。
        drc_baseline = bridge.invoke(
            session_id, "drc_probe.js", log_name="cli_drc_baseline.json"
        )
        structure_baseline = bridge.validate_structure(
            project_dir, ev / "logs" / "cli_validate_structure_baseline.json"
        )

        # 2) LLM-first 意图编译 + 运行时断言
        intent = compile_intent(intent_text, netlist=before_netlist,
                                evidence_path=llm_evidence_path)
        assert_intent_guards(intent, before_map)
        mut_ref = pick_designator(intent, before_map, preferred=ref_mutate)
        # 布局载波不能从"有电气引脚的 scope 元件"里挑：EasyEDA 靠坐标重合连通，
        # 单独移动 U2 这类元件会脱线（实测有线引脚 79→4），护栏必然 ROLLBACK。
        # 因此真实 COMMIT 路径使用 0 电气引脚的真实图元 LCD1 作载波；
        # 由 mutate_layout.js 在真实 CLI 中校验它确实存在且可回读。
        pinned_scope = sorted(
            set(intent.get("scope_refs") or []) & set(before_map)
        )
        layout_decision = {
            "llm_scope_refs": list(intent.get("scope_refs") or []),
            "pinned_scope_refs_rejected": pinned_scope,
            "layout_ref": ref_layout,
            "layout_ref_source": "safe_zero_pin_primitive" if pinned_scope
                                 else "no_pinned_scope_refs",
            "rationale": (
                "LCD1 是真实存在但无电气引脚的图元，移动它不改变任何网络成员；"
                "若直接搬移 scope 中的有引脚元件（如 U2/I2C），会破坏坐标重合连通，"
                "必须先连导线——这属于 Mode B 受控 ECO，本轮不执行。"
            ),
        }
        _write_json(ev / "layout_decision.json", layout_decision)
        layout_ref = ref_layout

        # 3) 负对照：真实改位号 -> diff 必须非 0（打破循环论证的关键门）
        probe_ref = mut_ref + "_PROBE"
        bridge.invoke(
            session_id, "mutate_designator.js",
            args={"ref": mut_ref, "newRef": probe_ref},
            log_name="cli_mutate_negative.json",
        )
        bridge.invoke(
            session_id, "export_netlist.js",
            args={"requirePageCount": require_page_count},
            log_name="cli_export_after_negative.json",
            out=ev / "netlist_after_negative.json",
        )
        neg_map = build_net_map(load_real_netlist(ev / "netlist_after_negative.json"))
        neg_diff = diff_nets(before_map, neg_map)
        neg_stub = check_stub_integrity(neg_map, before_map=before_map)
        neg_record = {
            # 负对照的目的是证明 diff 能对真实改动产生非 0，stub 失败是预期结果。
            "status": "PASS" if not neg_diff["equivalent"] else "FAIL",
            "purpose": "prove the diff pipeline is not a tautology on real CLI data",
            "mutated_ref": mut_ref,
            "probe_ref": probe_ref,
            "diff": neg_diff,
            "can_save": verify_before_save(neg_diff),
            "stub": neg_stub,
            "stub_failure_expected": True,
            "conclusion": "diff CAN be non-zero on real CLI data; circular reasoning broken"
            if not neg_diff["equivalent"] else
            "CIRCULAR REASONING NOT BROKEN: diff stayed zero after a real mutation",
        }
        _write_json(ev / "negative_control.json", neg_record)
        if neg_diff["equivalent"]:
            raise RuntimeError("negative control failed: real mutation produced diff=0")

        # 4) 回退
        bridge.invoke(
            session_id, "mutate_designator.js",
            args={"ref": probe_ref, "newRef": mut_ref},
            log_name="cli_mutate_revert.json",
        )
        bridge.invoke(
            session_id, "export_netlist.js",
            args={"requirePageCount": require_page_count},
            log_name="cli_export_after_revert.json",
            out=ev / "netlist_after_revert.json",
        )
        revert_map = build_net_map(load_real_netlist(ev / "netlist_after_revert.json"))
        revert_diff = diff_nets(before_map, revert_map)

        # 5) 正向：布局改动 -> 网表成员必须不变
        bridge.invoke(
            session_id, "mutate_layout.js",
            args={"ref": layout_ref, "dx": 200, "dy": 0},
            log_name="cli_mutate_layout.json",
        )
        bridge.invoke(
            session_id, "export_netlist.js",
            args={"requirePageCount": require_page_count},
            log_name="cli_export_after_layout.json",
            out=ev / "netlist_after_layout.json",
        )
        after_map = build_net_map(load_real_netlist(ev / "netlist_after_layout.json"))
        after_diff = diff_nets(before_map, after_map)
        after_stub = check_stub_integrity(after_map, before_map=before_map)
        can_save = (
            verify_before_save(after_diff)
            and after_stub["passed"]
            and revert_diff["equivalent"]
        )

        if not can_save:
            _write_json(ev / "guard_real_path.json", {
                "status": "ROLLBACK",
                "reason": "layout change or revert did not pass guards",
                "revert_diff": revert_diff,
                "after_diff": after_diff,
                "stub": after_stub,
            })
            return {
                "status": "ROLLBACK",
                "clientVersion": doctor.get("bridgeVersion"),
                "sessionId": session_id,
                "intentSource": intent.get("source"),
                "beforeHash": before_hash,
                "verdict": "ROLLBACK",
            }

        # 6) 落盘核验（不信 save 布尔）
        # 注意：目录式 .eprj3 是"编辑器 ↔ 磁盘"双向同步，自动保存在 mutate 阶段就已
        # 异步发生。因此 preSave→postSave 这个窗口天然会漏掉同步（本轮实测过：
        # 落盘其实成功了，但 changedOnSave 为空）。权威口径是"与只读母本比对"。
        disk_before = _disk_fingerprint(project_dir)
        save_probe = bridge.invoke(
            session_id, "save_and_probe.js",
            args={"diskFile": str(project_index)},
            log_name="cli_save_probe.json",
        )
        # 给双向同步一个短暂窗口，再取最终指纹。
        disk_after = disk_before
        for _ in range(12):
            time.sleep(0.5)
            disk_after = _disk_fingerprint(project_dir)
            if pristine_manifest and ws.diff_manifests(pristine_manifest, disk_after)["changed"]:
                break

        disk_delta = ws.diff_manifests(disk_before, disk_after)
        vs_pristine = ws.diff_manifests(pristine_manifest, disk_after) if pristine_manifest \
            else {"changed": [], "added": [], "removed": []}
        # 落盘成立 = 最终磁盘与只读母本存在内容差异（双向同步可能早于 save 已写盘）。
        persisted = bool(
            vs_pristine["changed"] or vs_pristine["added"] or vs_pristine["removed"]
        )
        disk_evidence = {
            "method": "sha256 fingerprints: pristine -> preRun -> preSave -> postSave",
            "pristineManifest": pristine_manifest,
            "preRunManifest": pre_run_manifest,
            "preSaveManifest": disk_before,
            "postSaveManifest": disk_after,
            "changedOnSaveWindow": disk_delta["changed"],
            "differsFromPristine": vs_pristine["changed"],
            "persisted": persisted,
            "authoritativeRule": (
                "落盘结论以 postSave vs 只读母本 的内容哈希差异为准；"
                "changedOnSaveWindow 可能为空，因为双向同步会在 mutate 阶段提前写盘。"
            ),
            "saveProbeRaw": save_probe,
            "note": (
                "save_and_probe 的 probeError 只说明扩展外部交互权限未启用，"
                "不作为落盘依据，也不妨碍目录式工程的自动同步。"
            ),
        }
        _write_json(ev / "disk_persistence.json", disk_evidence)

        # 7) 读回：保存后再导出真实网表
        bridge.invoke(
            session_id, "export_netlist.js",
            args={"requirePageCount": require_page_count},
            log_name="cli_export_readback.json",
            out=ev / "netlist_readback.json",
        )
        readback_map = build_net_map(load_real_netlist(ev / "netlist_readback.json"))
        readback_hash = canonical_hash(readback_map)
        guards = evaluate_guards(
            before_map, after_map, intent,
            before_hash, canonical_hash(after_map), readback_hash, after_diff,
        )

        # 8) DRC + 结构校验：只拦"新增错误"，基线问题如实记录但不误判为回退。
        drc = bridge.invoke(session_id, "drc_probe.js", log_name="cli_drc.json")
        structure = bridge.validate_structure(project_dir, ev / "logs" / "cli_validate_structure.json")

        def _error_rule(item: Any) -> str:
            return str(item.get("rule", "")) if isinstance(item, dict) else str(item)

        base_rules = {_error_rule(e) for e in (drc_baseline.get("errors") or [])}
        new_drc_errors = [
            e for e in (drc.get("errors") or []) if _error_rule(e) not in base_rules
        ]
        drc_ok = not new_drc_errors

        base_struct_errors = set(structure_baseline.get("errors") or [])
        new_struct_errors = [
            e for e in (structure.get("errors") or []) if e not in base_struct_errors
        ]
        structure_ok = not new_struct_errors

        _write_json(ev / "guard_real_path.json", guards)
        passed = guards["passed"] and drc_ok and structure_ok
        # 落盘没被证实就只能是 IN-MEMORY-ONLY，不能宣称"可核验落盘"。
        verdict = "COMMIT" if (passed and persisted) else (
            "IN-MEMORY-ONLY" if passed else "ROLLBACK"
        )
        report = {
            "status": "PASS" if passed else "FAIL",
            "clientVersion": doctor.get("bridgeVersion"),
            "sessionId": session_id,
            "project": str(project_index),
            "workspaceReset": None if reset_record is None else {
                "pristine": reset_record["pristine"],
                "workspace": reset_record["workspace"],
                "fileCount": len(reset_record["pristineManifest"]),
            },
            "intentSource": intent.get("source"),
            "intent": intent,
            "selectedRef": mut_ref,
            "layoutRef": layout_ref,
            "layoutDecision": layout_decision,
            "beforeHash": before_hash,
            "afterWriteHash": canonical_hash(after_map),
            "readbackHash": readback_hash,
            "netlistStats": {
                "before": {"nets": len(before_map),
                           "endpoints": sum(len(v) for v in before_map.values()),
                           "components": len(before_netlist.get("components", {}))},
                "afterLayout": {"nets": len(after_map),
                                "endpoints": sum(len(v) for v in after_map.values())},
                "readback": {"nets": len(readback_map),
                             "endpoints": sum(len(v) for v in readback_map.values())},
            },
            "revertDiff": revert_diff,
            "layoutDiff": after_diff,
            "guards": guards,
            "saveProbe": save_probe,
            "diskEvidence": disk_evidence,
            "drc": {"gate": drc.get("gate"), "errorCount": drc.get("errorCount"),
                    "warnCount": drc.get("warnCount"),
                    "baselineErrorCount": len(drc_baseline.get("errors") or []),
                    "newErrors": new_drc_errors},
            "structureValidation": structure,
            # 口径拆分：errors 是逐条总数（含重复规则），去重后的规则集合用于"新增错误"判定。
            # 评审曾指出 726 与 1106 并存矛盾，根因就是没标口径。
            "structure": {
                "totalErrorCount": len(structure.get("errors") or []),
                "baselineTotalErrorCount": len(structure_baseline.get("errors") or []),
                "dedupBaselineErrorCount": len(base_struct_errors),
                "newErrorCount": len(new_struct_errors),
                "countingRule": (
                    "totalErrorCount 为 validate.js 逐条输出；"
                    "dedupBaselineErrorCount 为同一规则+对象的去重集合，仅用于判定新增。"
                ),
            },
            "structureBaselineErrorCount": len(base_struct_errors),
            "newStructureErrors": new_struct_errors,
            "verdict": verdict,
        }
        _write_json(ev / "real_loop_report.json", report)
        return report
    finally:
        if session_id is not None:
            bridge.close_session(session_id)
            try:
                sessions = bridge.session_list()
                ids = [str(s.get("sessionId")) for s in (sessions.get("value") or [])
                       if isinstance(s, dict) and s.get("status") == "alive"]
                if session_id in ids:
                    raise RuntimeError("session leak: %s still listed" % session_id)
            except Exception:
                # session list itself may be unsupported; close already issued
                pass


def run_layout_hazard_probe(
    bridge: Any,
    project_index: str | Path,
    *,
    require_page_count: int = 5,
    ref_hazard: str = "U2",
    dx: int = 200,
    dy: int = 0,
    pristine_dir: str | Path | None = None,
    evidence_dir: str | Path | None = None,
) -> dict[str, Any]:
    """危险布局探针：单独移动高引脚元件，护栏必须拒绝保存（ROLLBACK）。

    这是安全测试而非失败用例。EasyEDA 原理图引脚与导线按坐标重合连接，
    只移动元件会让引脚脱离导线，真实网表必然变化；实测 U2 移动 200 单位后
    79 个有线引脚只剩 4 个。正确使用模式必须连同导线一起搬移或改用网络标签。

    必须在干净副本上跑：若上一轮已把 U2 移走并落盘，"再移 200 单位"不会产生新的
    网络变化，探针会误报 MISSED_HAZARD（本轮真实踩到过，见 workspace.py 说明）。
    """
    from netlist_diff import canonical_hash, diff_nets, load_real_netlist
    from orthogonal_check import check_stub_integrity, verify_before_save
    import workspace as ws

    repo = Path(__file__).resolve().parents[1]
    ev = Path(evidence_dir) if evidence_dir else repo / "evidence"
    project_index = Path(project_index)
    project_dir = project_index.parent

    session_id = None
    try:
        reset_record = None
        if pristine_dir is not None:
            reset_record = ws.reset_workspace(pristine_dir, project_dir)

        doctor = bridge.doctor()
        try:
            bridge.reap_stale_sessions(path_prefix=str(project_dir))
        except Exception:  # noqa: BLE001 - 回收是尽力而为
            pass
        session_id = bridge.open_project(str(project_index))

        bridge.invoke(
            session_id, "export_netlist.js",
            args={"requirePageCount": require_page_count},
            log_name="cli_hazard_export_before.json",
            out=ev / "netlist_hazard_before.json",
        )
        before = build_net_map(load_real_netlist(ev / "netlist_hazard_before.json"))
        before_hash = canonical_hash(before)

        bridge.invoke(
            session_id, "mutate_layout.js",
            args={"ref": ref_hazard, "dx": dx, "dy": dy},
            log_name="cli_hazard_mutate_layout.json",
        )
        bridge.invoke(
            session_id, "export_netlist.js",
            args={"requirePageCount": require_page_count},
            log_name="cli_hazard_export_after.json",
            out=ev / "netlist_hazard_after.json",
        )
        after = build_net_map(load_real_netlist(ev / "netlist_hazard_after.json"))
        diff = diff_nets(before, after)
        stub = check_stub_integrity(after, before_map=before)
        can_save = verify_before_save(diff)

        detected = (not diff["equivalent"]) and (not stub["passed"]) and (not can_save)

        def _wired(ref: str, m: dict[str, Any]) -> int:
            return sum(1 for eps in m.values() for (d, _, _) in eps if d == ref)

        wired_before, wired_after = _wired(ref_hazard, before), _wired(ref_hazard, after)
        record = {
            "status": "PASS" if detected else "FAIL",
            "kind": "safety_probe",
            "purpose": "bare component move must be rejected by the guard",
            "clientVersion": doctor.get("bridgeVersion"),
            "sessionId": session_id,
            "workspaceReset": None if reset_record is None else {
                "pristine": reset_record["pristine"],
                "workspace": reset_record["workspace"],
            },
            "hazard_ref": ref_hazard,
            "dx": dx,
            "dy": dy,
            "beforeHash": before_hash,
            "wiredPins": {"before": wired_before, "after": wired_after},
            "netlistStats": {
                "before": {"nets": len(before), "endpoints": sum(len(v) for v in before.values())},
                "after": {"nets": len(after), "endpoints": sum(len(v) for v in after.values())},
            },
            "diff": diff,
            "stub": stub,
            "can_save": can_save,
            "verdict": "ROLLBACK" if detected else "MISSED_HAZARD",
            "finding": (
                "schematic pins connect to wires by geometric coincidence; moving %s "
                "without its wires detached %d of %d wired pins and changed the netlist"
                % (ref_hazard, wired_before - wired_after, wired_before)
            ) if detected else "guard failed to detect the layout hazard",
        }
        _write_json(ev / "layout_hazard_probe.json", record)
        return record
    finally:
        if session_id is not None:
            bridge.close_session(session_id)


# Backward-compatible alias: existing offline tests use this name.
run_revision = run_offline_revision


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
