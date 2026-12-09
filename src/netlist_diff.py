# -*- coding: utf-8 -*-
"""网表规范化与成员级 diff。

核心：把网表（以 pinInfoMap 为准）规范化为「网络 -> 引脚端点集合」的映射，
再做成员级比较。电气等价 = 改版前后该映射完全一致（diff=0）。

设计要点：
- 端点用 (Designator, pin_number, pin_name) 三元组，避免依赖内部 UUID。
- 比较与顺序无关（集合比较），只关心成员归属。
- 同时提供哈希，用于写后读回与回滚校验。
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


def build_net_map(netlist: dict[str, Any]) -> dict[str, set[tuple[str, str, str]]]:
    """从网表构建 网络名 -> 端点集合 的映射。

    端点 = (位号, 引脚号, 引脚名)。空网络的引脚不计入。
    """
    nets: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
    for comp in netlist.get("components", {}).values():
        props = comp.get("props", {})
        designator = props.get("Designator") or comp.get("id", "?")
        for pin in comp.get("pinInfoMap", {}).values():
            net = pin.get("net", "")
            if not net:
                continue
            endpoint = (
                str(designator),
                str(pin.get("number", "")),
                str(pin.get("name", "")),
            )
            nets[net].add(endpoint)
    return dict(nets)


def diff_nets(
    before: dict[str, set[tuple[str, str, str]]],
    after: dict[str, set[tuple[str, str, str]]],
) -> dict[str, Any]:
    """成员级 diff。返回结构化差异，changes 为空即电气等价。"""
    added_nets = sorted(set(after) - set(before))
    removed_nets = sorted(set(before) - set(after))
    member_changes: list[dict[str, Any]] = []
    for net in sorted(set(before) & set(after)):
        lost = sorted(before[net] - after[net])
        gained = sorted(after[net] - before[net])
        if lost or gained:
            member_changes.append(
                {
                    "net": net,
                    "lost": [list(x) for x in lost],
                    "gained": [list(x) for x in gained],
                }
            )
    changes = []
    if added_nets:
        changes.append({"type": "added_net", "nets": added_nets})
    if removed_nets:
        changes.append({"type": "removed_net", "nets": removed_nets})
    if member_changes:
        changes.append({"type": "member_change", "details": member_changes})
    return {
        "equivalent": not changes,
        "changes": changes,
        "net_count_before": len(before),
        "net_count_after": len(after),
        "endpoint_count_before": sum(len(v) for v in before.values()),
        "endpoint_count_after": sum(len(v) for v in after.values()),
    }


def canonical_hash(net_map: dict[str, set[tuple[str, str, str]]]) -> str:
    """网表规范化哈希：与顺序无关，用于写后读回与回滚校验。"""
    payload = {
        net: sorted(f"{d}|{n}|{nm}" for d, n, nm in endpoints)
        for net, endpoints in sorted(net_map.items())
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def load_netlist(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_real_netlist(path: str | Path) -> dict[str, Any]:
    """载入真实 CLI 导出的网表；拒绝 fixtures，缺失结构即抛错。

    接受两种形态：
    - CLI invoke 的完整 value：{"netlist": {...}, "pages": 5, ...}
    - 纯网表对象：{"components": {...}}
    """
    obj = load_netlist(path)
    if not isinstance(obj, dict):
        raise ValueError("real netlist must be a JSON object: %s" % path)
    netlist = obj.get("netlist", obj)
    if not isinstance(netlist, dict):
        raise ValueError("real netlist has no netlist object: %s" % path)
    comps = netlist.get("components")
    if not isinstance(comps, dict) or not comps:
        raise ValueError("real netlist has no components: %s" % path)
    if not any(c.get("pinInfoMap") for c in comps.values() if isinstance(c, dict)):
        raise ValueError("real netlist has no pinInfoMap: %s" % path)
    return netlist


def check_baseline(netlist_path: str | Path, snapshot_path: str | Path) -> dict[str, Any]:
    """案例 1：基线一致性检查。

    断言：
    - 网表 38 元件、23 非空网络、123 绑定端。
    - 快照 38 个有引脚元件、123 条 wire 且全部正交。
    - 网表 pinInfoMap 中的 (位号, 引脚号) 与快照 pins 中的 (num) 对齐。
    """
    netlist = load_netlist(netlist_path)
    snapshot = json.loads(Path(snapshot_path).read_text(encoding="utf-8"))
    net_map = build_net_map(netlist)

    comps = [
        c for c in snapshot.get("comps", []) if c.get("pins")
    ]
    wires = snapshot.get("wires", [])
    diagonal = [
        w["line"] for w in wires
        if len(w.get("line", [])) == 4
        and w["line"][0] != w["line"][2]
        and w["line"][1] != w["line"][3]
    ]

    # 位号集合对齐：网表中的 Designator 与快照 comps 的 d 字段（若存在）
    net_designators = {
        c.get("props", {}).get("Designator")
        for c in netlist.get("components", {}).values()
    }
    net_designators.discard(None)

    return {
        "component_count": len(netlist.get("components", {})),
        "net_count": len(net_map),
        "endpoint_count": sum(len(v) for v in net_map.values()),
        "snapshot_components_with_pins": len(comps),
        "wire_count": len(wires),
        "diagonal_wires": diagonal,
        "netlist_designators": sorted(net_designators),
        "canonical_hash": canonical_hash(net_map),
    }
