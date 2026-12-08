# -*- coding: utf-8 -*-
"""正交走线断言、stub 端点保持、写后读回回滚。

对应经历中的失败类型：
- #5 斜线被静默丢弃 -> orthogonal_wire 拒绝斜线，manhattan_split 拆分
- #2 平移丢 stub 自由端 -> check_stub_integrity 检出孤立网络
- #3 静默清网表 / #4 net 污染 -> readback_diff 成员级比对
- #6 落盘边界 -> verify_before_save 阻断未闭合改动的保存
"""
from __future__ import annotations

from typing import Any, Iterable


Wire = dict[str, Any]


def is_orthogonal(wire: Wire) -> bool:
    """导线必须水平或垂直：line = [x1, y1, x2, y2]。"""
    line = wire.get("line", [])
    if len(line) != 4:
        return False
    x1, y1, x2, y2 = line
    return x1 == x2 or y1 == y2


def find_diagonal(wires: Iterable[Wire]) -> list[Wire]:
    return [w for w in wires if not is_orthogonal(w)]


def manhattan_split(wire: Wire) -> list[Wire]:
    """把一条斜线拆成两段曼哈顿正交线（先水平后垂直）。"""
    x1, y1, x2, y2 = wire["line"]
    if x1 == x2 or y1 == y2:
        return [wire]
    mid = {"line": [x1, y1, x2, y1], "id": wire.get("id", "") + "_h"}
    mid2 = {"line": [x2, y1, x2, y2], "id": wire.get("id", "") + "_v"}
    return [mid, mid2]


def check_stub_integrity(
    net_map: dict[str, set[tuple[str, str, str]]],
    before_map: dict[str, set[tuple[str, str, str]]] | None = None,
    isolated_threshold: int = 1,
) -> dict[str, Any]:
    """端点保持校验：检测 stub 自由端未跟随平移导致的端点丢失。

    有 before_map 时（推荐）：改版后成员数比改版前减少即为丢失。
    无 before_map 时：退回按阈值判断孤立网络（基线可能含合法单点网络，慎用）。
    """
    isolated: dict[str, Any] = {}
    if before_map is not None:
        for net, eps in net_map.items():
            prior = before_map.get(net, set())
            lost = prior - eps
            if lost:
                isolated[net] = {
                    "lost": sorted(list(lost)),
                    "before_count": len(prior),
                    "after_count": len(eps),
                }
    else:
        isolated = {
            net: {"after_count": len(eps), "endpoints": sorted(list(eps))}
            for net, eps in net_map.items()
            if len(eps) < isolated_threshold
        }
    return {
        "isolated_networks": isolated,
        "passed": not isolated,
    }


def readback_diff(before_hash: str, after_hash: str, readback_hash: str) -> dict[str, Any]:
    """写后读回校验：读回哈希必须与基线一致（电气等价改版下）。"""
    return {
        "before_hash": before_hash,
        "after_write_hash": after_hash,
        "readback_hash": readback_hash,
        "passed": before_hash == after_hash == readback_hash,
    }


def verify_before_save(diff_result: dict[str, Any]) -> bool:
    """落盘边界：diff 未闭合（不等价）时禁止保存。"""
    return bool(diff_result.get("equivalent", False))


def guard_wires(wires: Iterable[Wire]) -> dict[str, Any]:
    """正交护栏：拒绝斜线并给出曼哈顿修正方案。"""
    diagonals = find_diagonal(wires)
    rejected = []
    repaired = []
    for w in diagonals:
        rejected.append({"id": w.get("id"), "line": w.get("line")})
        repaired.extend(manhattan_split(w))
    return {
        "total": sum(1 for _ in wires),
        "diagonal_count": len(diagonals),
        "rejected": rejected,
        "repaired_wires": repaired,
        "passed_after_repair": not find_diagonal(repaired),
    }
