# -*- coding: utf-8 -*-
"""意图编译器：自然语言改版意图 -> 锁定约束清单 + 验证断言。

把赛事"许愿式硬件开发"主题桥接到"可验证护栏"：用户说"聚拢 I²C 模块，其它别动"，
编译器产出：
- locked_nets：不可改连接的网络
- locked_refs：不可移动的元件（"其它别动"时锁定非 scope 元件）
- scope_refs：允许改版的元件集合
- assertions：可用于运行时拦截的断言规则

本实现是确定性的规则编译器（非自由 LLM），意图模板由 fixtures/intents 定义。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# 模块关键词 -> 相关网络/元件（来自台阶2 真实工程命名）
MODULE_HINTS: dict[str, dict[str, list[str]]] = {
    "i2c": {
        "nets": ["SDA", "SCL"],
        "refs": ["U2", "U3", "U7"],
    },
    "power": {
        "nets": ["VBUS", "VBAT", "3V3"],
        "refs": ["U4", "U5", "C1", "C18"],
    },
    "fsr": {
        "nets": ["VBAT_ADC", "3V3"],
        "refs": ["U7"],
    },
    "rf": {
        "nets": ["RF"],
        "refs": ["U1"],
    },
}


def compile_intent(text: str, netlist: dict[str, Any] | None = None) -> dict[str, Any]:
    """把自然语言意图编译为锁定约束清单。"""
    lowered = text.lower()

    # 识别操作动词：聚拢/整理/贴着/移动 = 布局类；明确要求"改连接"才是电气类。
    # 注意"不要改连接"含"改连接"三字但属于布局类，否定词优先。
    layout_verbs = ("聚拢", "整理", "贴着", "挪", "移动", "重排", "优化布局")
    forbid_connect_change = "不要改连接" in text or "不改连接" in text or "别改连接" in text
    is_layout_only = (
        any(v in text for v in layout_verbs)
        and ("改连接" not in text or forbid_connect_change)
    ) or forbid_connect_change

    # 识别涉及的模块
    modules = [m for m, hints in MODULE_HINTS.items() if any(
        kw in lowered or kw in text for kw in [m] + [
            n.lower() for n in hints["nets"]
        ]
    )]

    scope_nets: set[str] = set()
    scope_refs: set[str] = set()
    for m in modules:
        scope_nets.update(MODULE_HINTS[m]["nets"])
        scope_refs.update(MODULE_HINTS[m]["refs"])

    if netlist is not None:
        all_nets = {
            pin.get("net", "")
            for c in netlist.get("components", {}).values()
            for pin in c.get("pinInfoMap", {}).values()
            if pin.get("net", "")
        }
    else:
        all_nets = set()

    # 电气等价改版：任何布局类意图下，所有网络的成员都不许变。
    # "其它别动"/"不要改连接" 只是显式强调，不改变"全量锁定"这一事实。
    lock_others = "其它别动" in text or "不要改连接" in text
    if is_layout_only or lock_others:
        # 全量锁定：scope 只约束"哪些元件可移动"，不放松"网络成员不变"。
        locked_nets = sorted(all_nets) if all_nets else sorted(
            n for n in ("3V3", "GND", "VBAT", "VBUS", "RF")
        )
    else:
        locked_nets = sorted(
            n for n in ("3V3", "GND", "VBAT", "RF") if n in all_nets or not all_nets
        )

    assertions = [
        {
            "type": "net_unchanged",
            "nets": locked_nets,
            "rule": "改版前后这些网络的成员集合必须完全一致",
        },
        {
            "type": "scope_only",
            "refs": sorted(scope_refs),
            "rule": "允许移动的元件仅限 scope_refs",
        },
    ]
    if is_layout_only:
        assertions.append(
            {
                "type": "netlist_equivalent",
                "rule": "整张网表成员级 diff 必须为 0（电气等价改版）",
            }
        )

    return {
        "intent": text,
        "is_layout_only": is_layout_only,
        "modules": modules,
        "scope_nets": sorted(scope_nets),
        "scope_refs": sorted(scope_refs),
        "locked_nets": locked_nets,
        "assertions": assertions,
    }


def load_samples(path: str | Path) -> list[dict[str, Any]]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
