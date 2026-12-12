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


def _export(bridge, session, out: Path, tag: str) -> Path:
    bridge.invoke(session, "export_netlist.js",
                  args={"requirePageCount": 5},
                  log_name="cli_export_%s.json" % tag, out=out)
    return out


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
) -> dict:
    """真实生成闭环：编译 → 解析 → 非循环论证 → 放置 → 读回 → 护栏 → 落盘。

    verdict ∈ COMMIT / REJECT_CONTRACT / REJECT_GUARD / REJECT_PERSIST / REJECT_READBACK
    """
    from gen_guards import evaluate_gen_guards
    from gen_compiler import select_devices, validate_gen_contract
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

    # 2) 搜库 + 契约
    reqs = [{"key": "SHTC3", "name": "SHTC3", "lcsc": "C9900176667"}]
    resolved = resolver(reqs)
    _write_json(evidence_dir / "resolve.json", resolved)
    if not step("resolve", any(not d.get("error") for d in resolved)):
        return report

    raw_plan = (plan_builder or default_temp_humidity_plan)(before_map, resolved, pool)
    selected = select_devices(raw_plan, resolver, pool)

    # 第二次搜库的请求与结果落盘：此前只留第一次，契约里的器件因此无从核对。
    _write_json(evidence_dir / "resolve_compiler.json", {
        "schema": "device-resolve/1",
        "requests": selected["requests"] + selected["fallbackRequests"],
        "candidates": list(selected["resolved"].values())
                      + list(selected["fallbackResolved"].values()),
    })

    contract = dict(raw_plan)
    contract["devices"] = selected["devices"]
    contract["selectionMode"] = selected["selectionMode"]
    contract["verification"] = {
        "verified": selected["allVerified"],
        "source": "resolver" if selected["selectionMode"] == "free" else "pool",
        "checkedAt": datetime.now(timezone.utc).isoformat(),
    }

    # 交叉校验：契约 verification 必须等于放置实际消费的器件（第一次搜库结果）。
    # 旧实现里两次搜库结果从不比较，契约记 DHT11、放置用 SHTC3 也能 COMMIT。
    first_map: dict[str, dict] = {}
    for d in resolved:
        if isinstance(d, dict) and not d.get("error"):
            for k in (d.get("key"), d.get("supplierId")):
                if k:
                    first_map[str(k)] = d
    mismatches = []
    for d in contract["devices"]:
        v = d.get("verification") or {}
        actual = first_map.get(str(d.get("key"))) or first_map.get(str(v.get("supplierId")))
        if not actual or not v.get("supplierId"):
            continue  # 找不到对应条目不直接 REJECT，避免 key 别名差异误判
        if str(actual.get("supplierId")) != str(v["supplierId"]):
            mismatches.append({"key": str(d.get("key")),
                               "placement": actual.get("supplierId"),
                               "contract": v["supplierId"]})
    contract["crossCheck"] = mismatches

    errs = validate_gen_contract(
        contract,
        verified={d["key"]: bool(d.get("verification")) for d in selected["devices"]},
        pool=pool, existing_nets=set(before_map),
        existing_refs={d for eps in before_map.values() for (d, _, _) in eps},
    )
    contract["errors"] = errs
    _write_json(evidence_dir / "gen_contract.json", contract)
    if not step("contract", not errs and selected["allVerified"], errors=errs[:5]):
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

    # 7) 落盘证据：以新位号进入 readback 网表为权威，而非 save() 返回值
    persisted = any(ref in {d for eps in readback_map.values() for (d, _, _) in eps}
                    for ref in contract["newRefs"])
    report["persisted"] = persisted
    if not step("persisted", persisted):
        report["verdict"] = "REJECT_PERSIST"
        return report

    report["verdict"] = "COMMIT"
    report["finishedAt"] = datetime.now(timezone.utc).isoformat()
    report["evidenceDir"] = str(evidence_dir)
    return report
