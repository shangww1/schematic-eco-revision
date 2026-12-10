# -*- coding: utf-8 -*-
"""全局测试夹具：离线用例一律不得污染 canonical LLM 证据。

背景（真实踩坑）：`test_equivalence` / `test_end_to_end` 走 `run_revision()` →
`compile_intent()`，在没有隔离时会把 fixture 规模（23 网络）的调用写进
`evidence/llm_call.json`，把真实闭环（176 网络）的留证覆盖掉。评审看到的
"LLM 证据失真"就是这一类问题。

规则：
- 除真实 CLI 闭环用例（`test_real_cli_*`）外，所有用例强制 `LLM_ENABLED=0`
  且证据路径指向临时目录 → 离线确定性 + 不写 canonical。
- 真实闭环用例保留真实模型与 canonical 证据路径。
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

REAL_LOOP_PREFIX = "test_real_cli"
# 真实模型冒烟测试：自己写临时证据，但必须保留真实 LLM 调用能力。
# 所有 test_real_llm_* 测试（任意厂商）都放行；旧名 test_real_deepseek_* 也保留兼容。
REAL_LLM_PREFIXES = ("test_real_llm_", "test_real_deepseek_")


@pytest.fixture(autouse=True)
def isolate_offline_evidence(request, monkeypatch, tmp_path):
    name = request.node.name
    if name.startswith(REAL_LOOP_PREFIX):
        yield  # 真实闭环：保留真实 LLM 与 canonical 证据
        return
    if name.startswith(REAL_LLM_PREFIXES) and os.environ.get("RUN_REAL_LLM") == "1":
        yield  # 真实模型冒烟：保留真实调用（证据已写临时路径）
        return

    import intent_compiler

    monkeypatch.setenv("LLM_ENABLED", "0")
    target = tmp_path / "llm_call.json"
    monkeypatch.setattr(intent_compiler, "EVIDENCE_PATH", target)
    monkeypatch.setattr(intent_compiler, "FALLBACK_EVIDENCE_PATH", tmp_path / "llm_call_fallback.json")
    yield
