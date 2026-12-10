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
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from llm_client import (
    LLMError,
    api_key,
    compile_intent_llm,
    provider_name,
    write_evidence,
)
from netlist_diff import build_net_map

EVIDENCE_DIR = Path(__file__).resolve().parents[1] / "evidence"
EVIDENCE_PATH = EVIDENCE_DIR / "llm_call.json"
# canonical 证据 = "真正驱动已验收改版的那一通 LLM 调用"；
# 离线兜底/测试调用写入 sidecar，避免把成功留证覆盖成 fallback。
FALLBACK_EVIDENCE_PATH = EVIDENCE_DIR / "llm_call_fallback.json"
# 多模型证据根目录：每个 provider+model 一个子目录，绝不与 canonical 混放。
MULTIMODEL_DIR = EVIDENCE_DIR / "multimodel"
# 导入期快照：tests 会 monkeypatch EVIDENCE_PATH 做隔离，
# 但"是否 canonical"必须按真实路径判断，否则离线测试会把证据写进仓库。
_CANONICAL_EVIDENCE_PATH = EVIDENCE_DIR / "llm_call.json"


def _model_slug(model: str) -> str:
    """把 model id 清洗成可安全用作目录名的片段。"""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(model)).strip("_") or "unknown"


def provider_evidence_path(path: str | Path) -> Path:
    """按 provider+model 隔离 LLM 证据，避免多模型实测互相覆盖。

    规则：
    - DeepSeek 仍写 canonical `llm_call.json`（保持历史留证与向后兼容）；
    - 其他 provider 写 `evidence/multimodel/<provider>_<model>/llm_call.json`；
    - **非 canonical 路径一律原样返回**（测试隔离路径不得被改写）。

    判据是"完整路径是否等于真实 canonical"，不是"文件名是否相同"：
    旧实现只比文件名，导致 tmp_path 下的 llm_call.json 也被改写成
    llm_call_ark.json，测试读回原路径必然 FileNotFoundError。
    """
    p = Path(path)
    if provider_name() == "deepseek" or p != _CANONICAL_EVIDENCE_PATH:
        return p
    from llm_client import provider_config

    cfg = provider_config()
    return MULTIMODEL_DIR / ("%s_%s" % (cfg["name"], _model_slug(cfg["model"]))) / "llm_call.json"


def _canonical_has_success() -> bool:
    try:
        data = json.loads(EVIDENCE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return data.get("mode") == "llm" and data.get("success") is True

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


def compile_intent_rule(text: str, netlist: dict[str, Any] | None = None) -> dict[str, Any]:
    """确定性规则编译器（无 LLM，离线兜底）。"""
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


def compile_intent(text: str, netlist: dict[str, Any] | None = None,
                   *, evidence_path: str | Path | None = None) -> dict[str, Any]:
    """LLM-first 意图编译；失败时确定性规则兜底并如实记录 fallback 原因。

    evidence_path 仅供隔离测试使用；生产路径写 EVIDENCE_PATH。
    """
    net_map = build_net_map(netlist) if netlist is not None else {}
    target = Path(evidence_path) if evidence_path is not None else EVIDENCE_PATH
    enabled = os.environ.get("LLM_ENABLED", "1") != "0"

    evidence_target = provider_evidence_path(target)
    if enabled and api_key():
        try:
            compiled, evidence = compile_intent_llm(text, net_map)
            write_evidence(evidence_target, evidence)
            return compiled
        except Exception as exc:  # noqa: BLE001
            reason = "%s: %s" % (type(exc).__name__, str(exc)[:200])
    elif not enabled:
        reason = "LLM_ENABLED=0"
    else:
        from llm_client import provider_config

        reason = "%s not set" % provider_config()["key_env"]

    compiled = compile_intent_rule(text, netlist=netlist)
    compiled.update({"source": "fallback", "fallback_reason": reason})
    from llm_client import provider_config

    cfg = provider_config()
    fallback_evidence = {
        "provider": cfg["name"],
        "model": cfg["model"],
        "api_version": "openai-compatible-chat-completions",
        "endpoint": cfg["url"],
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "success": False,
        "mode": "fallback",
        "fallback_reason": reason,
        "latency_ms": 0,
        "usage": None,
        "prompt": None,
        "response_raw": None,
        "compiled": compiled,
        "context_summary": None,
    }
    if evidence_target == EVIDENCE_PATH:
        # canonical：真实调用留证只在"首次或真实重跑"时产生；
        # 已有成功留证时 fallback 写 sidecar，不能把它冲掉。
        write_evidence(FALLBACK_EVIDENCE_PATH if _canonical_has_success()
                       else EVIDENCE_PATH, fallback_evidence)
    elif evidence_target == target:
        # 显式传入的隔离路径（测试用）：原样写回，调用方按原路径读。
        write_evidence(target, fallback_evidence)
    else:
        # 被重定向到 multimodel 子目录：fallback 写同目录 sidecar。
        # 旧实现在这里落到 else 写 target（= canonical），会让 ark 的
        # fallback 覆盖 DeepSeek 的成功留证——这是必须封死的路径。
        write_evidence(evidence_target.with_name(
            evidence_target.stem + "_fallback.json"
        ), fallback_evidence)
    return compiled


def load_samples(path: str | Path) -> list[dict[str, Any]]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
