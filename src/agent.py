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


def run_revision(
    netlist: dict[str, Any],
    snapshot: dict[str, Any],
    intent_text: str,
) -> dict[str, Any]:
    """完整改版流水线，返回证据包。"""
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


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
