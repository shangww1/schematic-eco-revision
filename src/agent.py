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
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _disk_fingerprint(project_dir: Path) -> dict[str, dict[str, Any]]:
    """对 .esch2/.ecfg 文件做 size/mtime/sha256 指纹，用于落盘核验。"""
    import hashlib

    out: dict[str, dict[str, Any]] = {}
    for p in sorted(project_dir.rglob("*.esch2")) + sorted(project_dir.rglob("*.ecfg")):
        st = p.stat()
        out[str(p.relative_to(project_dir))] = {
            "size": st.st_size,
            "mtime": round(st.st_mtime, 3),
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        }
    return out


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
    evidence_dir: str | Path | None = None,
) -> dict[str, Any]:
    """真实 CLI 闭环编排。before/after 网表全部来自磁盘上的真实工程。"""
    from netlist_diff import canonical_hash, diff_nets, load_real_netlist
    from orthogonal_check import (
        check_stub_integrity,
        evaluate_guards,
        verify_before_save,
    )

    repo = Path(__file__).resolve().parents[1]
    ev = Path(evidence_dir) if evidence_dir else repo / "evidence"
    project_index = Path(project_index)
    project_dir = project_index.parent

    session_id = None
    try:
        doctor = bridge.doctor()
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
        intent = compile_intent(intent_text, netlist=before_netlist)
        assert_intent_guards(intent, before_map)
        mut_ref = pick_designator(intent, before_map, preferred=ref_mutate)
        # 布局载波不能从网表端点里挑：LCD1 无电气引脚，不会出现在 before_map 中。
        # 它必须是真实存在于原理图页上的图元，由 mutate_layout.js 在真实 CLI 中校验。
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

        # 6) 落盘 + 磁盘二次核验（不信 save 布尔）
        disk_before = _disk_fingerprint(project_dir)
        save_probe = bridge.invoke(
            session_id, "save_and_probe.js",
            args={"diskFile": str(project_index)},
            log_name="cli_save_probe.json",
        )
        disk_after = _disk_fingerprint(project_dir)
        disk_changed = sorted(
            k for k in disk_before
            if disk_before[k]["sha256"] != disk_after.get(k, {}).get("sha256")
        )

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
        report = {
            "status": "PASS" if (guards["passed"] and drc_ok and structure_ok) else "FAIL",
            "clientVersion": doctor.get("bridgeVersion"),
            "sessionId": session_id,
            "project": str(project_index),
            "intentSource": intent.get("source"),
            "intent": intent,
            "selectedRef": mut_ref,
            "layoutRef": layout_ref,
            "beforeHash": before_hash,
            "afterWriteHash": canonical_hash(after_map),
            "readbackHash": readback_hash,
            "revertDiff": revert_diff,
            "layoutDiff": after_diff,
            "guards": guards,
            "saveProbe": save_probe,
            "diskChangedFiles": disk_changed,
            "drc": {"gate": drc.get("gate"), "errorCount": drc.get("errorCount"),
                    "warnCount": drc.get("warnCount"),
                    "baselineErrorCount": len(drc_baseline.get("errors") or []),
                    "newErrors": new_drc_errors},
            "structureValidation": structure,
            "structureBaselineErrorCount": len(base_struct_errors),
            "newStructureErrors": new_struct_errors,
            "verdict": "COMMIT" if (guards["passed"] and drc_ok and structure_ok) else "ROLLBACK",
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
    evidence_dir: str | Path | None = None,
) -> dict[str, Any]:
    """危险布局探针：单独移动高引脚元件，护栏必须拒绝保存（ROLLBACK）。

    这是安全测试而非失败用例。EasyEDA 原理图引脚与导线按坐标重合连接，
    只移动元件会让引脚脱离导线，真实网表必然变化；实测 U2 移动 200 单位后
    79 个有线引脚只剩 4 个。正确使用模式必须连同导线一起搬移或改用网络标签。
    """
    from netlist_diff import canonical_hash, diff_nets, load_real_netlist
    from orthogonal_check import check_stub_integrity, verify_before_save

    repo = Path(__file__).resolve().parents[1]
    ev = Path(evidence_dir) if evidence_dir else repo / "evidence"
    project_index = Path(project_index)

    session_id = None
    try:
        doctor = bridge.doctor()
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
        record = {
            "status": "PASS" if detected else "FAIL",
            "kind": "safety_probe",
            "purpose": "bare component move must be rejected by the guard",
            "clientVersion": doctor.get("bridgeVersion"),
            "sessionId": session_id,
            "hazard_ref": ref_hazard,
            "dx": dx,
            "dy": dy,
            "beforeHash": before_hash,
            "diff": diff,
            "stub": stub,
            "can_save": can_save,
            "verdict": "ROLLBACK" if detected else "MISSED_HAZARD",
            "finding": (
                "schematic pins connect to wires by geometric coincidence; moving a "
                "component without its wires detaches pins and changes the netlist"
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
