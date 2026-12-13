# -*- coding: utf-8 -*-
"""Mode B（ECO）闭环编排：编译 → 落地 → 导出 → 三重护栏 → 回填 verdict。

刻意与 `generation_chain.run_generation` 平级、**不并入**：

- `run_generation` 判定「新增是否自洽」（diff 必须只有声明的新网）；
- `run_eco` 判定「替换是否等价」（同封装替料的 diff 必须为空）。

两者口径相反，混在一个函数里会把 verdict 语义搅乱，也会破坏已验证的 13 步流程。

步骤（与 G18 的 13 步对齐但语义不同）：

    export_before → eco_compile → resolve → pin_map → apply
    → export_after → guards(G10/G11/G12) → negative_control → drc → persist
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from eco_compiler import (auto_pin_map, build_contract, compile_eco_llm,
                          validate_eco_contract)
from eco_guards import evaluate_eco, negative_control
from gen_compiler import load_pool, name_matches, node_resolver
from netlist_diff import diff_nets
from redact import redact


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(redact(obj), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def _resolve_conflicts(changes: list[dict[str, Any]],
                       resolved: list[dict[str, Any]]) -> list[str]:
    """检查「模型给的型号/料号」与「搜库解析结果」是否自相矛盾。

    真实踩到过：模型写 new_part=CL05A105KA5NQNC（1uF）却把 new_lcsc 写成 C19702
    （实际 CL10A106KP8NNNC / 10uF）。搜库按料号精确查，契约里就落了 10uF；
    同封装无源件的 replace 一律放行，于是**静默换错料**。
    这里只做判定，不替调用方二选一——不一致就必须拒。
    """
    out: list[str] = []
    for c in changes:
        ref = str(c.get("ref"))
        cand = _candidate(resolved, "%s_new" % ref)
        if not cand:
            continue
        want_part = str(c.get("new_part") or "")
        want_lcsc = str(c.get("new_lcsc") or "")
        got_name = str(cand.get("name") or "")
        got_lcsc = str(cand.get("supplierId") or "")
        if want_lcsc and got_lcsc and want_lcsc.upper() != got_lcsc.upper():
            out.append("%s: 料号 %s 解析成 %s(%s)"
                       % (ref, want_lcsc, got_name, got_lcsc))
        if want_part and got_name and not name_matches(want_part, got_name):
            out.append("%s: 型号 %s 解析成 %s" % (ref, want_part, got_name))
    return out


def _pin_nets(net_map: dict[str, set[tuple[str, str, str]]],
              ref: str) -> dict[str, str]:
    """反查某位号每个引脚当前所在的网络：{"1": "IMU_3V3", ...}。"""
    out: dict[str, str] = {}
    for net, eps in net_map.items():
        for (r, p, _e) in eps:
            if r == ref:
                out[str(p)] = net
    return out


def _candidate(resolved: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    """取某 key 的搜库候选（用于把真实型号/料号回填进契约）。"""
    for d in resolved:
        if str(d.get("key")) == str(key) and not d.get("error"):
            return d
    return None


def _pins_from_resolve(resolved: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """从 resolve 结果里取某器件的真实引脚几何。"""
    for d in resolved:
        if str(d.get("key")) != str(key):
            continue
        pins = d.get("pins") or []
        if pins:
            return [{"pinNumber": str(p.get("pinNumber")),
                     "pinName": p.get("pinName"),
                     "direction": p.get("direction")} for p in pins]
    return []


def run_eco(
    bridge: Any,
    project: str | Path,
    *,
    intent_text: str,
    resolver: Any,
    pool: dict[str, Any],
    evidence_dir: str | Path,
    require_llm: bool = True,
    llm_compiler: Any = None,
) -> dict[str, Any]:
    """跑一次 ECO 闭环。返回 report（含 verdict / steps / guards）。"""
    from generation_chain import _export, _nets

    ev = Path(evidence_dir)
    ev.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "schema": "eco-run/1",
        "verdict": "REJECT_UNKNOWN",
        "intent": intent_text,
        "steps": [],
        "startedAt": datetime.now(timezone.utc).isoformat(),
    }

    def step(name: str, ok: bool, **extra: Any) -> bool:
        report["steps"].append({"step": name, "ok": bool(ok), **extra})
        return bool(ok)

    # 1) before 网表
    sid = bridge.open_project(str(project))
    try:
        before_path = ev / "netlist_before.json"
        _export(bridge, sid, before_path, "before")
    finally:
        bridge.close_session(sid)
    before = _nets(before_path)
    report["beforeNets"] = len(before)
    report["beforeEndpoints"] = sum(len(v) for v in before.values())
    if not step("export_before", len(before) > 0,
                nets=len(before), endpoints=report["beforeEndpoints"]):
        report["verdict"] = "REJECT_BASELINE"
        _write_json(ev / "eco_run_report.json", report)
        return report

    # 2) 编译契约（LLM 只出骨架）
    compiler = llm_compiler or compile_eco_llm
    try:
        plan, llm_ev = compiler(intent_text, before, pool)
    except Exception as exc:  # noqa: BLE001
        report["llmError"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        _write_json(ev / "eco_llm_call.json", {
            "success": False, "mode": "llm",
            "fallback_reason": report["llmError"],
        })
        step("eco_compile", False, error=report["llmError"])
        report["verdict"] = "REJECT_NO_LLM" if require_llm else "REJECT_COMPILE"
        _write_json(ev / "eco_run_report.json", report)
        return report
    _write_json(ev / "eco_llm_call.json", llm_ev)
    changes = plan.get("component_changes") or []
    if not step("eco_compile", bool(changes), changes=len(changes)):
        report["verdict"] = "REJECT_CONTRACT"
        _write_json(ev / "eco_run_report.json", report)
        return report

    # 3) 真实搜库：拿到**新**器件的真实引脚几何。
    #
    # 关键设计：老器件的引脚几何**不能来自搜库**。
    # 实测踩到过：LLM 把 part 写成 "100nF 0402" 这种描述，搜库把它解析成
    # 另一颗电容（C9900014948），若拿它算映射就是「用错器件的引脚」——
    # 本例都是 2 脚无源件才碰巧一致。正确做法是：老器件从**工程实测**读
    # （`get_components` / 网表位号），新器件才走搜库。
    reqs: list[dict[str, Any]] = []
    for c in changes:
        reqs.append({"key": "%s_new" % c.get("ref"),
                     "name": c.get("new_part") or "",
                     "lcsc": c.get("new_lcsc") or ""})
    resolved = resolver(reqs)
    _write_json(ev / "eco_resolve.json", {
        "schema": "device-resolve/1", "requests": reqs,
        "candidates": resolved,
    })
    good = sum(1 for d in resolved if isinstance(d, dict) and not d.get("error"))
    if not step("resolve", good == len(reqs), resolved=good, total=len(reqs)):
        report["verdict"] = "REJECT_CONTRACT"
        _write_json(ev / "eco_run_report.json", report)
        return report

    # 3.1) 型号/料号冲突检查：模型若同时给出型号和料号，两者必须指向同一颗器件。
    #      自相矛盾不能"二选一碰运气"，判定见 _resolve_conflicts 的注释。
    conflicts = _resolve_conflicts(changes, resolved)
    report["resolveConflicts"] = conflicts
    if not step("resolve_identity", not conflicts, conflicts=conflicts[:5]):
        report["verdict"] = "REJECT_CONTRACT"
        _write_json(ev / "eco_run_report.json", report)
        return report

    # 4) 引脚映射：老器件引脚取自工程实测，新器件引脚取自真实搜库
    pin_rows: list[dict[str, Any]] = []
    all_unresolved: list[str] = []
    old_pin_source: dict[str, Any] = {}
    for c in changes:
        ref = str(c.get("ref"))
        probe = bridge.probe_component(project, ref)
        _write_json(ev / ("eco_old_%s.json" % ref), probe)
        if not probe.get("found"):
            all_unresolved.append("%s: 工程中找不到该位号" % ref)
            old_pin_source[ref] = "missing"
            continue
        old_pins = [{"pinNumber": str(p.get("pinNumber")),
                     "pinName": p.get("pinName"),
                     "direction": p.get("direction")} for p in probe.get("pins") or []]
        old_pin_source[ref] = {
            "source": "project-measured",
            "device": (probe.get("properties") or {}).get("Device"),
            "supplierPart": (probe.get("properties") or {}).get("Supplier Part"),
            "pinCount": len(old_pins),
        }
        new_pins = _pins_from_resolve(resolved, "%s_new" % ref)
        pin_nets = _pin_nets(before, ref)
        rows, unres = auto_pin_map(old_pins, new_pins, pin_nets, ref=ref)
        pin_rows.extend(rows)
        all_unresolved.extend(unres)

        # 契约里的「原器件 / 新器件」身份必须来自**实测**，不能采信 LLM 的描述文字。
        # LLM 写的是「100nF 0402」这类描述，落到契约里既不可核验也无法比对 BOM；
        # 原器件取工程实测属性（Manufacturer Part / Supplier Part），
        # 新器件取真实搜库结果（name / supplierId）。
        props = probe.get("properties") or {}
        c["part"] = str(props.get("Manufacturer Part") or props.get("LCSC Part Name")
                        or c.get("part") or "")
        c["lcsc"] = str(props.get("Supplier Part") or c.get("lcsc") or "")
        cand = _candidate(resolved, "%s_new" % ref)
        if cand:
            c["new_part"] = str(cand.get("name") or c.get("new_part") or "")
            c["new_lcsc"] = str(cand.get("supplierId") or c.get("new_lcsc") or "")
    report["oldPinSource"] = old_pin_source
    if not step("pin_map", bool(pin_rows) and not all_unresolved,
                rows=len(pin_rows), unresolved=all_unresolved[:5]):
        report["verdict"] = "REJECT_CONTRACT"
        report["pinMapWarnings"] = all_unresolved[:10]
        _write_json(ev / "eco_run_report.json", report)
        return report

    contract = build_contract(
        case=str(plan.get("case") or "eco_swap"),
        reason=str(plan.get("reason") or ""),
        changes=changes,
        pin_map=pin_rows,
        cost_note=str((plan.get("bom_delta") or {}).get("cost_delta_note") or ""),
    )
    errs = validate_eco_contract(contract)
    _write_json(ev / "eco_contract.json", contract)
    if not step("contract", not errs, errors=errs[:5]):
        report["verdict"] = "REJECT_CONTRACT"
        _write_json(ev / "eco_run_report.json", report)
        return report

    # 5) 落地：改工程
    apply_res = bridge.apply_eco(project, contract)
    _write_json(ev / "eco_apply.json", apply_res)
    applied = bool(apply_res.get("ok"))
    report["identityPreserved"] = apply_res.get("identityPreserved")
    if not step("apply", applied,
                changes=apply_res.get("changes"), error=apply_res.get("error")):
        report["verdict"] = "REJECT_PERSIST"
        _write_json(ev / "eco_run_report.json", report)
        return report

    # 6) after 网表
    sid = bridge.open_project(str(project))
    try:
        after_path = ev / "netlist_after.json"
        _export(bridge, sid, after_path, "after")
        drc = bridge.invoke(sid, "drc_probe.js", log_name="cli_drc_after.json")
    finally:
        bridge.close_session(sid)
    after = _nets(after_path)
    report["afterNets"] = len(after)
    report["afterEndpoints"] = sum(len(v) for v in after.values())
    if not step("export_after", len(after) > 0, nets=len(after)):
        report["verdict"] = "REJECT_READBACK"
        _write_json(ev / "eco_run_report.json", report)
        return report

    # 7) 三重护栏
    drc_new = None
    try:
        drc_new = int(((drc.get("value") or {}).get("newErrors") or 0))
    except (TypeError, ValueError, AttributeError):
        drc_new = None
    guards = evaluate_eco(contract, before, after,
                          unresolved=all_unresolved,
                          sch_drc_passed=(drc_new == 0) if drc_new is not None else None)
    _write_json(ev / "eco_guards.json", guards)
    report["guards"] = {k: guards[k]["passed"] for k in ("G10", "G11", "G12")}
    report["guardDetails"] = {"G10": guards["G10"], "G11": guards["G11"],
                              "G12": guards["G12"]}
    if not step("guards", guards["all_passed"], verdict=guards["verdict"]):
        report["verdict"] = "REJECT_GUARD"
        _write_json(ev / "eco_contract_final.json", contract)
        _write_json(ev / "eco_run_report.json", report)
        return report

    # 8) 负对照：故意错配必须被打回
    neg = negative_control(contract, before, after)
    _write_json(ev / "eco_negative_control.json", neg)
    if not step("negative_control", neg.get("blocked") is True, detail=neg):
        report["verdict"] = "REJECT_HOLLOW_GUARD"
        _write_json(ev / "eco_run_report.json", report)
        return report

    # 9) 收尾
    _write_json(ev / "eco_contract_final.json", contract)
    report["verdict"] = contract["verdict"]
    report["diff"] = diff_nets(before, after)
    report["finishedAt"] = datetime.now(timezone.utc).isoformat()
    _write_json(ev / "eco_run_report.json", report)
    return report
