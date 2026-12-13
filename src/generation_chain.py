# -*- coding: utf-8 -*-
"""生成式真实闭环编排（G18）。

把 gen_compiler / 搜库 / gen_apply / 三层护栏 / 读回 / DRC 串起来。
与 `run_real_revision`（电气等价改版）完全独立，互不污染。

铁律
----
1. `ok:true` 不算成功——唯一权威是 **readback 网表**。
2. 非循环论证：before 当 after 喂给护栏必须失败。
3. 模型不许自报 LCSC / 坐标；器件经 resolver，坐标由 gen_apply 代码分配。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
GEN_APPLY = ROOT / "scripts" / "gen_apply.js"
RESOLVE_SCRIPT = ROOT / "scripts" / "resolve_devices.js"

PlanBuilder = Callable[[dict, list[dict], dict], dict]


def _write_json(path: Path, obj: Any) -> None:
    from redact import redact

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(redact(obj), ensure_ascii=False, indent=2,
                               sort_keys=True) + "\n", encoding="utf-8")


def _export(bridge, session, out: Path, tag: str, *, timeout_ms: int = 420000) -> Path:
    """导出实测网表。

    超时给到 420s 并重试一次：EDA 冷启动（刚打开工程、页还没渲染完）时
    渲染侧可能 180s 内不返回，实测在 deepseek/kimi 两轮都踩到过。
    这只是「等得更久」，不放宽任何判定。
    """
    last: Exception | None = None
    for attempt in (1, 2):
        try:
            bridge.invoke(session, "export_netlist.js",
                          args={"requirePageCount": 5},
                          timeout_ms=timeout_ms,
                          log_name="cli_export_%s.json" % tag, out=out)
            return out
        except Exception as exc:  # noqa: BLE001
            last = exc
            if "REQUEST_TIMEOUT" not in str(exc) or attempt == 2:
                raise
    raise last  # pragma: no cover


def _nets(path: Path) -> dict:
    from netlist_diff import build_net_map, load_real_netlist

    nl = load_real_netlist(path)
    return build_net_map(nl)


def _inventory(path: Path) -> dict:
    from gen_guards import build_pin_inventory
    from netlist_diff import load_real_netlist

    return build_pin_inventory(load_real_netlist(path))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def default_temp_humidity_plan(net_map: dict, resolved: list[dict], pool: dict) -> dict:
    """按真实 SHTC3 引脚名生成 attach 计划（代码决策，不是模型编造）。"""
    dev = next((d for d in resolved if not d.get("error")
                and "SHT" in str(d.get("name", "")).upper()), None)
    if dev is None:
        dev = next((d for d in resolved if not d.get("error")), None)
    if dev is None:
        raise RuntimeError("no resolved device for temp/humidity plan")

    pins = dev.get("pins") or []
    by_name = {str(p.get("pinName", "")).upper(): str(p.get("pinNumber", ""))
               for p in pins}
    attach_map = {
        "VDD": "IMU_3V3",
        "SCL": "IMU_SCL",
        "SDA": "IMU_SDA",
        "VSS": "GND",
        "GND": "GND",
    }
    used = {d for eps in net_map.values() for (d, _, _) in eps}
    n = 90
    while "U%d" % n in used:
        n += 1
    ref = "U%d" % n

    attach, landed = [], set()
    for name, net in attach_map.items():
        pin = by_name.get(name)
        if pin and pin not in landed and net in net_map:
            attach.append({"ref": ref, "pin": pin, "net": net})
            landed.add(pin)
    if not attach:
        raise RuntimeError("resolved device has no mappable I2C/power pins")

    all_pins = [str(p.get("pinNumber", "")) for p in pins]
    nc = [p for p in all_pins if p not in landed]
    return {
        "schema": "gen/1", "intent": "加一路 I2C 温湿度",
        "source": "rule", "selectionMode": "free",
        "devices": [{"key": str(dev.get("supplierId")), "want": "SHTC3 I2C temperature humidity sensor",
                     # 带上料号，让 select_devices 的第二次搜库走精确路径；
                     # 缺失时请求会退化为纯名字模糊搜索（旧实现因此配到 DHT11）。
                     "lcsc": str(dev.get("supplierId")),
                     "designator": ref, "role": "sensor"}],
        "newRefs": [ref], "attach": attach, "newNets": [],
        "ncPlan": [{"designator": ref, "pins": nc}] if nc else [],
        "rationale": "SHTC3 的 VDD/SCL/SDA/VSS 接 IMU 电源与 I2C 总线，其余脚 NC",
        "verification": {"verified": True, "source": "resolver", "checkedAt": "t"},
        "verdict": "COMMIT",
    }


def _resolve_artifacts(selected: dict) -> tuple[list[dict], dict[str, dict]]:
    """合并首轮与池复验结果，产出唯一的 resolve 列表与 crossCheck 索引。

    为什么要合并：首轮搜库可能命中错名器件（如要 SHTC3 却返回 DHT11），池复验
    才能得到正确料号。若 resolve.json 与 crossCheck 各算各的，就会出现
    "放置用 A、校验比 B"的错位——这正是旧实现 COMMIT 却器件不一致的根因。
    复验结果后置覆盖，保证放置实际消费的就是校验通过的那颗料。
    """
    ordered = (list(selected.get("resolved", {}).values())
               + list(selected.get("fallbackResolved", {}).values()))
    by_key: dict[str, dict] = {}
    for d in ordered:
        if isinstance(d, dict) and d.get("key"):
            by_key[str(d["key"])] = d
    resolve_list = list(by_key.values())

    first_map: dict[str, dict] = {}
    for d in resolve_list:
        if isinstance(d, dict) and not d.get("error"):
            for k in (d.get("key"), d.get("supplierId")):
                if k:
                    first_map[str(k)] = d
    return resolve_list, first_map


def _pin_name_map(resolve_list: list[dict]) -> dict[str, dict[str, str]]:
    """key -> {引脚名(大写): 引脚号}。用于把契约里按名字写的连接落到真实编号。

    为什么需要：模型看不到库里的引脚编号，按封装直觉猜号会接错（实测 SHTC3
    pin3=SDA、pin4=VSS，模型却按 DFN-4 顺序把 pin3 当 GND）。让模型按**引脚名**
    声明连接、由系统用真实库引脚名映射到编号，既尊重「拓扑由人定」，又不靠猜编号。
    """
    out: dict[str, dict[str, str]] = {}
    for d in resolve_list:
        if not isinstance(d, dict) or d.get("error"):
            continue
        m: dict[str, str] = {}
        for p in d.get("pins") or []:
            name = str(p.get("pinName") or "").strip().upper()
            num = str(p.get("pinNumber") or "").strip()
            if name and num:
                m[name] = num
        if m:
            out[str(d.get("key"))] = m
    return out


def _normalize_pins(contract: dict, resolve_list: list[dict]) -> list[str]:
    """把 attach / ncPlan 里按引脚名写的 pin 换成真实引脚号；返回无法解析的项。

    只做「名字 → 编号」的等价替换，不新增也不删除任何连接，因此不构成拓扑决策。
    """
    name_maps = _pin_name_map(resolve_list)
    by_designator = {str(d.get("designator")): str(d.get("key"))
                     for d in contract.get("devices", [])}
    problems: list[str] = []

    def resolve_pin(ref: str, pin: str) -> str | None:
        pin_s = str(pin).strip()
        if not pin_s:
            return None
        key = by_designator.get(str(ref))
        m = name_maps.get(key or "", {})
        # 已是数字且在该器件引脚集合里 → 原样
        if pin_s.isdigit() and (not m or pin_s in set(m.values())):
            return pin_s
        hit = m.get(pin_s.upper())
        if hit:
            return hit
        if pin_s.isdigit():
            return pin_s  # 无引脚信息时保守原样，交给护栏判定
        return None

    for a in contract.get("attach", []):
        new_pin = resolve_pin(a.get("ref"), a.get("pin"))
        if new_pin is None:
            problems.append("attach: unknown pin %r on %r" % (a.get("pin"), a.get("ref")))
        else:
            a["pin"] = new_pin

    # ncPlan 与 attach 语义不同：attach 是「必须成立的连接」，引脚名解析不了
    # 就是硬错误；ncPlan 是「声明此脚不接」，若声明的引脚根本不存在（如模型
    # 把 SHTC3 当成 DFN-6 而多写一个 "NC"），该声明无任何作用——它既不能让某
    # 个真实引脚悬空，真实引脚是否落网仍由 B 门 floating 检查兜底。
    # 因此这里丢弃并归入 warnings 返回给调用方，不阻断整条闭环。
    # 注意：不能写进 contract —— gen-schema.json 是 additionalProperties:false，
    # 多一个键会让契约校验失败（真实踩到过）。
    dropped_nc: list[str] = []
    for nc in contract.get("ncPlan", []):
        fixed = []
        for pin in nc.get("pins", []) or []:
            new_pin = resolve_pin(nc.get("designator"), pin)
            if new_pin is None:
                dropped_nc.append("ncPlan: dropped unknown pin %r on %r"
                                  % (pin, nc.get("designator")))
            else:
                fixed.append(new_pin)
        nc["pins"] = fixed
    return problems, dropped_nc


def _ensure_free_refs(contract: dict, existing_refs: set[str]) -> list[dict]:
    """契约里的新位号若与母本冲突，改为空闲位号，并同步所有引用。

    为什么由系统做：模型看不到母本已用哪些位号，只能按直觉写 U9，而母本里
    U9x 段已被占用。位号分配是记账而非拓扑决策，交给代码做才可靠。
    返回重映射记录，便于证据追溯。
    """
    used = {str(r) for r in existing_refs}
    remap: list[dict] = []
    for d in contract.get("devices", []):
        old = str(d.get("designator") or "").strip()
        if not old or old not in used:
            if old:
                used.add(old)
            continue
        prefix = "".join(ch for ch in old if ch.isalpha()) or "U"
        n = 90
        new = "%s%d" % (prefix, n)
        while new in used:
            n += 1
            new = "%s%d" % (prefix, n)
        used.add(new)
        d["designator"] = new
        remap.append({"from": old, "to": new})

    if not remap:
        return remap

    def fix_ref(r: str) -> str:
        for m in remap:
            if str(r) == m["from"]:
                return m["to"]
        return str(r)

    if isinstance(contract.get("newRefs"), list):
        contract["newRefs"] = [fix_ref(x) for x in contract["newRefs"]]
    for a in contract.get("attach", []) or []:
        a["ref"] = fix_ref(a.get("ref"))
    for nc in contract.get("ncPlan", []) or []:
        nc["designator"] = fix_ref(nc.get("designator"))
    for nn in contract.get("newNets", []) or []:
        for mem in nn.get("members", []) or []:
            mem["ref"] = fix_ref(mem.get("ref"))
    return remap


def run_generation(
    bridge,
    project: Path,
    *,
    intent_text: str,
    resolver: Callable,
    pool: dict,
    evidence_dir: Path,
    plan_builder: PlanBuilder | None = None,
    require_page_count: int = 5,
    pristine: Path | None = None,
    require_llm: bool = True,
) -> dict:
    """真实生成闭环：编译 → 解析 → 非循环论证 → 放置 → 读回 → 护栏 → 落盘。

    require_llm=True（默认）时，LLM 不可用即 REJECT_NO_LLM，绝不降级成 rule 的 COMMIT。
    只有调用方显式传 False 才允许走规则兜底；该路径仍过全部护栏，但 report 会
    记 intentSource=rule + fallback_reason，材料不得称其为 LLM 驱动。

    verdict ∈ COMMIT / REJECT_NO_LLM / REJECT_CONTRACT / REJECT_GUARD
              / REJECT_PERSIST / REJECT_READBACK
    """
    from gen_guards import evaluate_gen_guards
    from gen_compiler import (
        LLMGenerationError,
        compile_gen_intent,
        validate_gen_contract,
    )
    from netlist_diff import canonical_hash, load_real_netlist

    evidence_dir = Path(evidence_dir)
    logs = evidence_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "schema": "gen-run/1",
        "intent": intent_text,
        "startedAt": datetime.now(timezone.utc).isoformat(),
        "steps": [],
        "verdict": "REJECT_GUARD",
    }

    def step(name, ok, **kw):
        report["steps"].append(dict(step=name, ok=bool(ok), **kw))
        return bool(ok)

    # 1) before 导出 + DRC/结构基线
    sid = bridge.open_project(str(project))
    try:
        before_path = evidence_dir / "netlist_before.json"
        _export(bridge, sid, before_path, "before")
        drc_baseline = bridge.invoke(sid, "drc_probe.js", log_name="cli_drc_baseline.json")
        structure_baseline = bridge.validate_structure(
            project.parent, evidence_dir / "logs" / "cli_validate_structure_baseline.json")
    finally:
        bridge.close_session(sid)
    before_map = _nets(before_path)
    report["beforeHash"] = canonical_hash(before_map)
    if not step("export_before", len(before_map) > 0, nets=len(before_map)):
        return report

    # 2) LLM 意图编译 + 契约（器件一律经真实搜库/池复验）
    sel_out: dict[str, Any] = {}
    try:
        contract = compile_gen_intent(
            intent_text, before_map,
            resolver=resolver, pool=pool,
            allow_fallback=not require_llm,
            selection_out=sel_out,
            evidence_path=evidence_dir / "llm_call.json",
        )
    except LLMGenerationError as exc:
        # 严格模式下 LLM 不可用：不降级、不落 _fallback.json，直接 REJECT。
        step("llm", False, reason=str(exc)[:200])
        report["intentSource"] = "llm"
        report["llmRequired"] = bool(require_llm)
        report["verdict"] = "REJECT_NO_LLM"
        return report

    # 硬校验：require_llm=True 时 source 必须是 llm，rule 一律不认。
    if require_llm and contract.get("source") != "llm":
        step("llm", False, reason="source=%s" % contract.get("source"))
        report["intentSource"] = contract.get("source")
        report["llmRequired"] = True
        report["verdict"] = "REJECT_NO_LLM"
        return report

    # 降级可行但必须留痕：没有记录的降级，事后无法判断是偶发故障还是架构问题。
    report["intentSource"] = contract.get("source")
    report["llmRequired"] = bool(require_llm)
    if contract.get("source") != "llm":
        report["fallback_reason"] = contract.get("fallback_reason") or "llm not used"
    step("llm", True, source=contract.get("source"), required=bool(require_llm))

    selected = sel_out
    resolve_list, first_map = _resolve_artifacts(selected)
    _write_json(evidence_dir / "resolve.json", resolve_list)
    if not step("resolve", any(not d.get("error") for d in resolve_list)):
        return report

    # 搜库请求与候选落盘：契约里的器件必须能在这里逐条核对。
    _write_json(evidence_dir / "resolve_compiler.json", {
        "schema": "device-resolve/1",
        "requests": selected["requests"] + selected["fallbackRequests"],
        "candidates": resolve_list,
    })

    # 位号由系统分配：契约写的位号若与母本冲突，改空闲位号并同步引用。
    existing_refs = {d for eps in before_map.values() for (d, _, _) in eps}
    ref_remap = _ensure_free_refs(contract, existing_refs)
    if ref_remap:
        step("ref_alloc", True, remap=ref_remap[:5])

    # 契约里若按引脚名声明连接（VDD/SCL/…），按真实库引脚名映射成编号。
    # 只做等价替换，不增删任何连接——拓扑仍是用户/模型声明的那一套。
    pin_problems, pin_warnings = _normalize_pins(contract, resolve_list)
    if pin_problems:
        step("pin_map", False, problems=pin_problems[:5])
        report["verdict"] = "REJECT_CONTRACT"
        _write_json(evidence_dir / "gen_contract.json", contract)
        return report
    # 无法映射的 NC 声明属无害冗余，只留痕（进报告，不进契约）
    if pin_warnings:
        report["pinMapWarnings"] = pin_warnings[:5]
    step("pin_map", True, droppedNC=len(pin_warnings))

    # 交叉校验：契约 verification 必须等于放置实际消费的器件。
    # first_map 与 resolve.json 出自同一份 resolve_list，保证校验与放置同源。
    mismatches = []
    for d in contract["devices"]:
        v = d.get("verification") or {}
        key = str(d.get("key"))
        actual = first_map.get(key) or first_map.get(str(v.get("supplierId")))
        if not actual:
            # 找不到对应条目不再静默跳过：记为 mismatch，由 cross_check 门 REJECT。
            # 注意：不要写 contract=None，schema 要求 string（实测会报类型错，
            # 把真正的业务原因淹掉）。来源未知时省略该字段即可。
            item = {"key": key, "reason": "resolve_entry_missing"}
            if v.get("supplierId"):
                item["contract"] = str(v["supplierId"])
            mismatches.append(item)
            continue
        if not v.get("supplierId"):
            mismatches.append({"key": key, "reason": "verification_missing",
                               "placement": actual.get("supplierId")})
            continue
        if str(actual.get("supplierId")) != str(v["supplierId"]):
            mismatches.append({"key": key, "reason": "supplier_id_mismatch",
                               "placement": actual.get("supplierId"),
                               "contract": v["supplierId"]})
    contract["crossCheck"] = mismatches

    # 未验证器件不写 verification 键：schema 里 verification 的 verified 是
    # const true，表达不了"未验证"，写 None 只会多报一条类型错，
    # 把真正的业务原因（not verified by resolver/pool）淹掉。
    for d in contract.get("devices", []):
        if d.get("verification") is None:
            d.pop("verification", None)

    errs = validate_gen_contract(
        contract,
        verified={d["key"]: bool(d.get("verification"))
                  for d in selected.get("devices", [])},
        pool=pool, existing_nets=set(before_map),
        existing_refs={d for eps in before_map.values() for (d, _, _) in eps},
    )
    contract["errors"] = errs
    _write_json(evidence_dir / "gen_contract.json", contract)
    if not step("contract", not errs and bool(selected.get("allVerified")),
                errors=errs[:5]):
        report["verdict"] = "REJECT_CONTRACT"
        return report
    if not step("cross_check", not mismatches, mismatches=mismatches[:5]):
        report["verdict"] = "REJECT_CONTRACT"
        return report

    # 3) 非循环论证：before 当 after 必须失败
    plan_for_guards = {
        "attach": contract["attach"], "newNets": contract["newNets"],
        "newRefs": contract["newRefs"], "ncPlan": contract["ncPlan"],
    }
    self_check = evaluate_gen_guards(before_map, before_map, plan_for_guards,
                                     _inventory(before_path))
    if not step("non_circular", not self_check["can_save"],
                failures=self_check["failures"]):
        return report  # 护栏对同一份网表也说通过 → 护栏无效，绝不信

    # 4) apply（gen_apply.js 自管会话）
    resolved_path = evidence_dir / "resolve.json"
    contract_path = evidence_dir / "gen_contract.json"
    placement_path = evidence_dir / "gen_placement.json"
    cli = bridge.cli
    cmd = ["node", str(GEN_APPLY), "--cli", str(cli), "--project", str(project),
           "--contract", str(contract_path), "--resolved", str(resolved_path),
           "--out", str(placement_path), "--x", "2800", "--y", "2000"]
    apply_proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    _write_json(evidence_dir / "apply_stdout.json", {"stdout": apply_proc.stdout[-4000:],
                                                     "stderr": apply_proc.stderr[-4000:],
                                                     "returncode": apply_proc.returncode})
    if not step("apply", placement_path.is_file()
                and json.loads(placement_path.read_text(encoding="utf-8")).get("ok"),
                returncode=apply_proc.returncode):
        return report

    # 5) after 导出 + 护栏
    sid = bridge.open_project(str(project))
    try:
        after_path = evidence_dir / "netlist_after.json"
        _export(bridge, sid, after_path, "after")
    finally:
        bridge.close_session(sid)
    after_map = _nets(after_path)
    after_inv = _inventory(after_path)
    guards = evaluate_gen_guards(before_map, after_map, plan_for_guards, after_inv)
    _write_json(evidence_dir / "gen_guards_report.json", guards["report"])
    report["guards"] = {k: guards[k]["passed"] for k in ("A1", "A2", "B", "C")}
    if not step("guards", guards["can_save"], failures=guards["failures"]):
        report["verdict"] = "REJECT_GUARD"
        return report

    # 6) readback：哈希必须等于 after，并以 readback 再跑一次护栏
    sid = bridge.open_project(str(project))
    try:
        readback_path = evidence_dir / "netlist_readback.json"
        _export(bridge, sid, readback_path, "readback")
        drc = bridge.invoke(sid, "drc_probe.js", log_name="cli_drc.json")
        structure = bridge.validate_structure(
            project.parent, evidence_dir / "logs" / "cli_validate_structure.json")
    finally:
        bridge.close_session(sid)

    # DRC/结构：只拦"新增错误"，基线问题如实记录但不误判
    def _error_rule(item: Any) -> str:
        return str(item.get("rule", "")) if isinstance(item, dict) else str(item)

    base_rules = {_error_rule(e) for e in (drc_baseline.get("errors") or [])}
    new_drc = [e for e in (drc.get("errors") or [])
               if _error_rule(e) not in base_rules]
    base_struct = set(structure_baseline.get("errors") or [])
    new_struct = [e for e in (structure.get("errors") or []) if e not in base_struct]
    report["drcStructure"] = {
        "drcBaselineCount": len(drc_baseline.get("errors") or []),
        "drcNewCount": len(new_drc),
        "structureBaselineCount": len(base_struct),
        "structureNewCount": len(new_struct),
        "countingRule": "只拦相对基线新增的错误（rule 去重）",
    }
    _write_json(evidence_dir / "drc_structure.json", report["drcStructure"])
    if not step("drc_structure", not new_drc and not new_struct,
                newDrc=len(new_drc), newStructure=len(new_struct)):
        report["verdict"] = "REJECT_GUARD"
        return report

    readback_map = _nets(readback_path)
    same_hash = canonical_hash(readback_map) == canonical_hash(after_map)
    rb_guards = evaluate_gen_guards(before_map, readback_map, plan_for_guards,
                                    _inventory(readback_path))
    report["afterHash"] = canonical_hash(after_map)
    report["readbackHash"] = canonical_hash(readback_map)
    if not step("readback", same_hash and rb_guards["can_save"],
                sameHash=same_hash, failures=rb_guards["failures"]):
        report["verdict"] = "REJECT_READBACK"
        return report

    # 7) 落盘证据：与 agent.py 统一口径——postSave 工作副本 vs 只读母本的 sha256 差异。
    #    save() 布尔与 preSave→postSave 窗口都不可靠（目录式 .eprj3 双向同步会提前写盘）。
    if pristine is not None:
        from workspace import diff_manifests, manifest as disk_manifest

        def _root(p: Path) -> Path:
            """manifest() 需要目录；project_index() 给的是 .eprj3 文件路径，
            直接传会让 manifest 返回空字典，进而把母本全部算成 removed
            导致 persisted 误判为 True（实测踩过）。"""
            p = Path(p)
            return p.parent if p.is_file() else p

        pristine_m = disk_manifest(_root(pristine))
        project_m = disk_manifest(_root(project))
        vs_pristine = diff_manifests(pristine_m, project_m)
        # 防护：任一侧 manifest 为空说明路径给错（或工程不存在），此时
        # diff 会把另一侧全部算成 added/removed，导致 persisted 误判为 True。
        manifests_ok = bool(pristine_m) and bool(project_m)
        persisted = bool(manifests_ok and (
            vs_pristine["changed"] or vs_pristine["added"] or vs_pristine["removed"]))
        report["persistedRule"] = "postSave vs pristine sha256 diff (authoritative)"
        report["diskEvidence"] = {
            "method": "sha256 fingerprints: pristine -> postSave",
            "pristinePath": str(_root(pristine)),
            "projectPath": str(_root(project)),
            "pristineEntries": len(pristine_m),
            "projectEntries": len(project_m),
            "manifestsOk": manifests_ok,
            "differsFromPristine": vs_pristine,
            "persisted": persisted,
        }
    else:
        # 兼容未传母本的调用：网表成员口径仅作旁证，不冒充权威落盘判据。
        new_refs_in_readback = any(
            ref in {d for eps in readback_map.values() for (d, _, _) in eps}
            for ref in contract["newRefs"]
        )
        persisted = new_refs_in_readback
        report["persistedRule"] = "readback newRefs fallback (pristine not provided)"
        report["diskEvidence"] = {
            "method": "readback netlist member check (fallback, not disk fingerprint)",
            "persisted": persisted,
        }
    report["persisted"] = persisted
    if not step("persisted", persisted):
        report["verdict"] = "REJECT_PERSIST"
        return report

    report["verdict"] = "COMMIT"
    report["finishedAt"] = datetime.now(timezone.utc).isoformat()
    report["evidenceDir"] = str(evidence_dir)
    return report
