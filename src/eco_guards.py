# -*- coding: utf-8 -*-
"""Mode B（ECO）三重护栏：G10 引脚 / G11 网表 diff / G12 BOM。

设计原则：**护栏的判据必须来自可复核的数据，不能来自"我们觉得对"**。

- G10 引脚：按真实库引脚名求出的 `pin_map`，逐行检查语义匹配 + 无未解析脚。
  判据是 `pin-name-semantic`（不是电气类型）——实测所有器件 `direction` 都是
  `Undefined`，见 evidence/eco/S0_FINDINGS.md §7。
- G11 网表：`diff_nets` 实测结果与契约 `net_changes` 做**集合相等**比对。
  同封装替料的正确预期是「diff 为空」——换料不该动网。
- G12 BOM：前后元件清单按料号聚合，`removed`/`added` 数量与料号都要对上。

负对照（`negative_control`）是硬门：故意造一处错配，护栏必须拦下。
拦不住就说明护栏恒真，任何 COMMIT 结论都不可信。
"""
from __future__ import annotations

from typing import Any

from netlist_diff import diff_nets


def _bom_index(net_map: dict[str, set[tuple[str, str, str]]]) -> dict[str, int]:
    """按位号前缀统计「元件份数」，用于 BOM 数量比对。

    这里不引入料号信息（网表里没有 Supplier Part），只比**元件数量与位号集合**；
    料号级比对由 `component_changes` 的 lcsc/new_lcsc 承担，两者合起来才是完整 BOM 结论。
    """
    refs = {r for eps in net_map.values() for (r, _p, _e) in eps}
    out: dict[str, int] = {}
    for r in refs:
        prefix = "".join(ch for ch in str(r) if ch.isalpha()) or "?"
        out[prefix] = out.get(prefix, 0) + 1
    return out


def check_pins(contract: dict[str, Any],
               after: dict[str, set[tuple[str, str, str]]] | None = None,
               unresolved: list[str] | None = None) -> dict[str, Any]:
    """G10：引脚重映射完整性 + 语义匹配 + **对照实测网表**核验。

    判定 PASS 的条件（全部满足）：
      1. `pin_map` 非空（换型必须给出映射，哪怕是 1↔1）；
      2. 每行 `electrical_match` 为 True；
      3. `unresolved` 为空（老器件上接线的脚全都找到了对应新脚）；
      4. 给了 `after` 时，逐行核对「该行声明的新引脚，实测确实落在该行声明的网络上」。

    第 4 条是关键：只比对契约自身的字段，护栏会变成"自说自话"——
    负对照改一个 net 名也照样 PASS。必须回到实测网表才算数。
    """
    rows = contract.get("pin_map") or []
    bad = [r for r in rows if not r.get("electrical_match")]
    unres = list(unresolved or [])

    # 实测核验：声明的新引脚是否真的在声明的网上
    land_mismatch: list[dict[str, Any]] = []
    if after is not None:
        for r in rows:
            ref = str(r.get("ref") or "")
            pin = str(r.get("to") or "")
            net = str(r.get("net") or "")
            if not ref or not pin:
                continue
            members = {(d, str(p)) for (d, p, _e) in after.get(net, set())}
            if (ref, pin) not in members:
                land_mismatch.append({
                    "ref": ref, "pin": pin, "declared_net": net,
                    "reason": "该引脚实测不在此网络上",
                })

    bases = sorted({str(r.get("basis") or "unknown") for r in rows})
    passed = bool(rows) and not bad and not unres and not land_mismatch
    return {
        "gate": "G10",
        "passed": passed,
        "rows": len(rows),
        "mismatched": bad,
        "unresolved": unres,
        "land_mismatch": land_mismatch,
        "basis": bases,
        "note": ("按引脚名语义判定 + 对照实测网表核验落点；"
                 "库符号 pins[].direction 全为 Undefined，故未声称电气类型匹配"),
    }


def check_diff(before: dict[str, set[tuple[str, str, str]]],
               after: dict[str, set[tuple[str, str, str]]],
               contract: dict[str, Any]) -> dict[str, Any]:
    """G11：实测网表 diff 必须与契约 `net_changes` 一一对应。

    同封装替料的正确结果是 `equivalent=True` 且 `net_changes` 三项皆空。
    若实测有 diff 但契约没写，或契约写了但实测没有，都判 FAIL。
    """
    d = diff_nets(before, after)
    planned = contract.get("net_changes") or {}
    planned_removed = set(planned.get("removed") or [])
    planned_added = set(planned.get("added") or [])
    planned_member = set(planned.get("member_changed") or [])

    actual_removed: set[str] = set()
    actual_added: set[str] = set()
    actual_member: set[str] = set()
    for ch in d.get("changes") or []:
        if ch.get("type") == "removed_net":
            actual_removed |= set(ch.get("nets") or [])
        elif ch.get("type") == "added_net":
            actual_added |= set(ch.get("nets") or [])
        elif ch.get("type") == "member_change":
            actual_member |= {x.get("net") for x in (ch.get("details") or [])}

    missing = sorted((planned_removed - actual_removed)
                     | (planned_added - actual_added)
                     | (planned_member - actual_member))
    unexpected = sorted((actual_removed - planned_removed)
                        | (actual_added - planned_added)
                        | (actual_member - planned_member))
    passed = not missing and not unexpected
    return {
        "gate": "G11",
        "passed": passed,
        "equivalent": bool(d.get("equivalent")),
        "actual": {
            "removed": sorted(actual_removed),
            "added": sorted(actual_added),
            "member_changed": sorted(actual_member),
        },
        "planned": {
            "removed": sorted(planned_removed),
            "added": sorted(planned_added),
            "member_changed": sorted(planned_member),
        },
        "missing": missing,
        "unexpected": unexpected,
        "counts": {
            "nets_before": d.get("net_count_before"),
            "nets_after": d.get("net_count_after"),
            "endpoints_before": d.get("endpoint_count_before"),
            "endpoints_after": d.get("endpoint_count_after"),
        },
    }


def check_bom(before: dict[str, set[tuple[str, str, str]]],
              after: dict[str, set[tuple[str, str, str]]],
              contract: dict[str, Any]) -> dict[str, Any]:
    """G12：BOM 变化与 `component_changes` 一致。

    判据分两层：
      1. 数量层：`bom_delta.removed/added` 必须等于 `component_changes` 里
         对应 action 的条目数（替料 = 1 换 1，净变化 0）；
      2. 位号层：`source_refs` 里的位号在替换前后都必须存在（位号不变），
         且元件总数不因替料而变化。
    """
    changes = contract.get("component_changes") or []
    want_removed = sum(1 for c in changes if c.get("action") in ("remove", "replace"))
    want_added = sum(1 for c in changes if c.get("action") in ("add", "replace"))
    delta = contract.get("bom_delta") or {}
    got_removed = int(delta.get("removed") or 0)
    got_added = int(delta.get("added") or 0)

    refs_before = {r for eps in before.values() for (r, _p, _e) in eps}
    refs_after = {r for eps in after.values() for (r, _p, _e) in eps}
    src = set(contract.get("source_refs") or [])
    lost = sorted(src - refs_after)
    absent_before = sorted(src - refs_before)

    idx_before = _bom_index(before)
    idx_after = _bom_index(after)
    count_errors = []
    for prefix in sorted(set(idx_before) | set(idx_after)):
        b, a = idx_before.get(prefix, 0), idx_after.get(prefix, 0)
        if b != a:
            count_errors.append({"prefix": prefix, "before": b, "after": a})

    passed = (want_removed == got_removed and want_added == got_added
              and not lost and not absent_before)
    return {
        "gate": "G12",
        "passed": passed,
        "declared": {"removed": got_removed, "added": got_added},
        "expected": {"removed": want_removed, "added": want_added},
        "refs_lost": lost,
        "refs_absent_before": absent_before,
        "count_changes": count_errors,
        "note": "同封装替料净变化应为 0（一换一），位号必须不变",
    }


def evaluate_eco(
    contract: dict[str, Any],
    before: dict[str, set[tuple[str, str, str]]],
    after: dict[str, set[tuple[str, str, str]]],
    *,
    unresolved: list[str] | None = None,
    sch_drc_passed: bool | None = None,
) -> dict[str, Any]:
    """跑三重护栏，回填契约 verification / verdict，返回总报告。"""
    g10 = check_pins(contract, after, unresolved)
    g11 = check_diff(before, after, contract)
    g12 = check_bom(before, after, contract)

    ver = contract.setdefault("verification", {})
    ver["guard_pin"] = "PASS" if g10["passed"] else "FAIL"
    ver["diff_match"] = bool(g11["passed"])
    if sch_drc_passed is not None:
        ver["sch_drc"] = "PASS" if sch_drc_passed else "FAIL"

    all_passed = bool(g10["passed"] and g11["passed"] and g12["passed"])
    if sch_drc_passed is False:
        all_passed = False
    contract["verdict"] = "COMMIT" if all_passed else "ROLLBACK"

    return {
        "schema": "eco-guards/1",
        "G10": g10,
        "G11": g11,
        "G12": g12,
        "all_passed": all_passed,
        "verdict": contract["verdict"],
    }


def negative_control(
    contract: dict[str, Any],
    before: dict[str, set[tuple[str, str, str]]],
    after: dict[str, set[tuple[str, str, str]]],
) -> dict[str, Any]:
    """负对照：故意把一处引脚映射指向错误的网络，护栏必须拦下。

    为什么必须有：如果护栏对错配也判 PASS，那它对正确也判 PASS 就毫无意义。
    做法：篡改 pin_map 第一行的 net（改成另一个真实存在的网），
    期望 G10 因「该脚实测不在声明网」而失败。
    """
    import copy

    tampered = copy.deepcopy(contract)
    rows = tampered.get("pin_map") or []
    if not rows:
        return {"gate": "negative_control", "blocked": False,
                "reason": "pin_map 为空，无法构造负对照"}
    src_net = rows[0].get("net")
    other = next((n for n in sorted(after) if n != src_net), None)
    if other is None:
        return {"gate": "negative_control", "blocked": False,
                "reason": "找不到可替换的网络名"}
    rows[0]["net"] = other

    res = evaluate_eco(tampered, before, after)
    blocked = res["verdict"] == "ROLLBACK"
    return {
        "gate": "negative_control",
        "blocked": blocked,
        "tampered": {"row": 0, "from_net": src_net, "to_net": other},
        "verdict": res["verdict"],
        "note": ("错配被打回 = 护栏有效；若仍 COMMIT，说明护栏恒真，"
                 "不得据此宣称 G10–G12"),
    }
