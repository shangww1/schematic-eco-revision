# -*- coding: utf-8 -*-
"""生成式设计的三层护栏（纯函数，无 IO / 无 EDA / 无 LLM）。

与「改版护栏」的区别
--------------------
改版护栏的目标是「电气等价」：改版前后网表必须逐成员相等。
生成式设计的目标是「增量受控」：

- A1 锁定网：没声明要接的旧网，一个引脚都不能变
- A2 接入网：声明要接的旧网，成员必须恰好等于「原成员 ∪ 计划新增端点」
- B  新增网：新增网集合与计划一致、每网至少 2 端、新元件每脚落网或 NC
- C  反向：不许删网、不许丢旧元件、不许有未声明的接入

为什么必须有负对照
------------------
只有「校验通过」的护栏和没有护栏一样不可证伪。本模块配套
`cases/test_gen_guards.py` 的三个负对照（NC-G1/G2/G3）：
故意做错，护栏**必须**拦住；拦不住就不许进入下一步。

关键实现约束
------------
`build_net_map` 会跳过空网络的引脚，所以「悬空脚」无法从 net_map 反推。
调用方必须额外提供 `after_pin_inventory`（物理引脚全集），通常由
`build_pin_inventory(load_real_netlist(...))` 构造。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from netlist_diff import canonical_hash


Endpoint = tuple[str, str, str]
NetMap = dict[str, set[Endpoint]]


def build_pin_inventory(netlist: dict[str, Any]) -> dict[str, set[str]]:
    """位号 -> 物理引脚号集合，**包含空 net 的引脚**。

    入参为「已解包」的 netlist（即 `load_real_netlist()` 的返回值），
    不是带 `fileName/pages/netlist` 外层的 CLI 信封。
    """
    inv: dict[str, set[str]] = defaultdict(set)
    for comp in netlist.get("components", {}).values():
        props = comp.get("props", {})
        designator = props.get("Designator") or comp.get("id") or "?"
        for pin in comp.get("pinInfoMap", {}).values():
            number = pin.get("number")
            if number is None or str(number) == "":
                continue
            inv[str(designator)].add(str(number))
    return dict(inv)


def _norm_map(net_map: NetMap) -> NetMap:
    """把端点三元组统一成 str，兼容 plan 里给 int 引脚号的写法。"""
    return {
        str(net): {(str(d), str(n), str(nm)) for (d, n, nm) in eps}
        for net, eps in net_map.items()
    }


def _find_endpoint(ref: str, pin: str, net_map: NetMap) -> tuple[str, Endpoint] | None:
    """按 (位号, 引脚号) 在 after 网表里找端点，返回 (所在网络, 端点)。"""
    for net, eps in net_map.items():
        for ep in eps:
            if ep[0] == ref and ep[1] == pin:
                return net, ep
    return None


def evaluate_gen_guards(
    before_map: NetMap,
    after_map: NetMap,
    plan: dict[str, Any],
    after_pin_inventory: dict[str, set[str]],
    before_pin_inventory: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """对「生成后的网表」做三层护栏判定。

    参数
    ----
    before_map / after_map
        `build_net_map()` 的输出。
    plan
        `attach` / `newNets` / `newRefs` / `ncPlan` 四个字段的生成计划。
    after_pin_inventory
        `build_pin_inventory(after_netlist)` 的输出，含空网引脚。
        没有它就无法发现 NC-G3（悬空脚）。
    before_pin_inventory
        可选。提供时用物理引脚集合判断旧元件是否丢失，比只看网表更严格。

    返回
    ----
    含 A1/A2/B/C 各自 passed 与明细、can_save、failures、以及可直接落盘的 report。
    """
    before = _norm_map(before_map)
    after = _norm_map(after_map)
    inv = {str(ref): {str(p) for p in pins}
           for ref, pins in (after_pin_inventory or {}).items()}

    attach = [
        {"ref": str(a["ref"]), "pin": str(a["pin"]), "net": str(a["net"])}
        for a in (plan.get("attach") or [])
    ]
    declared_nets = [str(x["name"]) for x in (plan.get("newNets") or [])]
    new_refs = {str(r) for r in (plan.get("newRefs") or [])}
    nc = {
        (str(item["designator"]), str(pin))
        for item in (plan.get("ncPlan") or [])
        for pin in (item.get("pins") or [])
    }

    failures: list[str] = []

    # ---------------- A1 锁定网：逐网哈希，不能整图哈希 ----------------
    attach_nets = {a["net"] for a in attach}
    locked = sorted(set(before) - attach_nets)
    a1_bad = []
    for net in locked:
        h_before = canonical_hash({net: before.get(net, set())})
        h_after = canonical_hash({net: after.get(net, set())})
        if h_before != h_after:
            a1_bad.append({
                "net": net,
                "lost": sorted(map(list, before.get(net, set()) - after.get(net, set()))),
                "gained": sorted(map(list, after.get(net, set()) - before.get(net, set()))),
            })
    a1 = {"passed": not a1_bad, "locked_nets": locked, "mismatches": a1_bad}
    if a1_bad:
        failures.append("A1")

    # ---------------- A2 接入网：严格集合相等 ----------------
    planned: dict[str, set[Endpoint]] = defaultdict(set)
    bad_attach = []
    for a in attach:
        found = _find_endpoint(a["ref"], a["pin"], after)
        if found is None:
            bad_attach.append({**a, "reason": "endpoint_absent"})
            continue
        net_found, ep = found
        if net_found != a["net"]:
            bad_attach.append({**a, "reason": "attached_to_wrong_net", "actualNet": net_found})
            continue
        planned[a["net"]].add(ep)

    a2_bad = []
    for net in sorted(attach_nets):
        want = before.get(net, set()) | planned.get(net, set())
        got = after.get(net, set())
        if want != got:
            a2_bad.append({
                "net": net,
                "missing": sorted(map(list, want - got)),
                "extra": sorted(map(list, got - want)),
            })
    if bad_attach:
        a2_bad.extend(bad_attach)
    a2 = {"passed": not a2_bad, "mismatches": a2_bad}
    if a2_bad:
        failures.append("A2")

    # ---------------- B 新增网 + 新元件引脚全覆盖 ----------------
    old_nets, after_nets = set(before), set(after)
    declared = set(declared_nets)
    landed = {(d, n) for eps in after.values() for (d, n, _) in eps}
    floating = sorted(
        (ref, pin)
        for ref in new_refs
        for pin in inv.get(ref, set())
        if (ref, pin) not in landed and (ref, pin) not in nc
    )
    b_details = {
        "unexpected": sorted(after_nets - old_nets - declared),
        "missing": sorted(declared - after_nets),
        "collision": sorted(declared & old_nets),
        "undersized": sorted(n for n in declared if len(after.get(n, set())) < 2),
        "absent_refs": sorted(r for r in new_refs if r not in inv),
        "floating": [list(x) for x in floating],
    }
    b = {
        "passed": not any(b_details.values()),
        "details": b_details,
        "added": sorted(after_nets - old_nets),
    }
    if not b["passed"]:
        failures.append("B")

    # ---------------- C 反向：不删网、不丢旧元件、无未声明接入 ----------------
    declared_keys = {(a["ref"], a["pin"], a["net"]) for a in attach}
    undeclared = [
        {"ref": d, "pin": p, "net": net}
        for net in sorted(old_nets & after_nets)
        for (d, p, _) in sorted(after[net] - before[net])
        if (d, p, net) not in declared_keys
    ]
    old_refs = {d for eps in before.values() for (d, _, _) in eps}
    new_refs_seen = {d for eps in after.values() for (d, _, _) in eps}
    if before_pin_inventory is not None:
        old_refs |= {str(r) for r in before_pin_inventory}
    c = {
        "passed": not (old_nets - after_nets)
        and not (old_refs - new_refs_seen)
        and not undeclared,
        "removed_nets": sorted(old_nets - after_nets),
        "missing_refs": sorted(old_refs - new_refs_seen),
        "declaredAttach": sorted(map(list, declared_keys)),
        "undeclaredAttach": undeclared,
    }
    if not c["passed"]:
        failures.append("C")

    can_save = a1["passed"] and a2["passed"] and b["passed"] and c["passed"]
    report = {
        "schema": "gen_guards/1",
        "counts": {
            "beforeNets": len(before),
            "afterNets": len(after),
            "beforeEndpoints": sum(len(v) for v in before.values()),
            "afterEndpoints": sum(len(v) for v in after.values()),
            "lockedNets": len(locked),
            "attachedNets": len(attach_nets),
            "declaredNewNets": len(declared),
            "newRefs": len(new_refs),
        },
        "hashes": {
            "before": canonical_hash(before),
            "after": canonical_hash(after),
        },
        "A1": a1,
        "A2": a2,
        "B": b,
        "C": c,
        "declaredAttach": c["declaredAttach"],
        "undeclaredAttach": c["undeclaredAttach"],
        "canSave": can_save,
        "failures": failures,
    }
    return {
        "A1": a1,
        "A2": a2,
        "B": b,
        "C": c,
        "can_save": can_save,
        "passed": can_save,
        "failures": failures,
        "report": report,
    }
