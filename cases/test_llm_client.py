# -*- coding: utf-8 -*-
"""LLM 入核心链路测试：契约校验、无 key 兜底、密钥泄漏扫描、真实调用 gated。"""
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import intent_compiler  # noqa: E402
from llm_client import LLMError, build_netlist_context, validate_contract  # noqa: E402
from netlist_diff import build_net_map  # noqa: E402

BASE = ROOT / "fixtures" / "baseline"
SECRET = re.compile(r"sk-[A-Za-z0-9_-]{16,}")


def test_no_secret_leak():
    """证据与日志中绝不允许出现 API key。"""
    hits = []
    for path in list((ROOT / "evidence").rglob("*.json")) + list((ROOT / "evidence").rglob("*.log")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if SECRET.search(text):
            hits.append(str(path.relative_to(ROOT)))
    assert hits == [], "secret leaked in: " + repr(hits)


def test_validate_contract_rejects_invented_nets():
    net_map = {"SDA": {("U1", "1", "SDA")}, "SCL": {("U1", "2", "SCL")}}
    obj = {
        "intent": "聚拢 I2C",
        "is_layout_only": True,
        "modules": ["i2c"],
        "scope_nets": ["SDA"],
        "scope_refs": ["U1"],
        "locked_nets": ["SDA", "SCL", "NOT_A_REAL_NET"],
        "assertions": [{"type": "netlist_equivalent", "rule": "diff=0"}],
    }
    with pytest.raises(LLMError, match="invents unknown nets"):
        validate_contract(obj, net_map, "聚拢 I2C")


def test_validate_contract_requires_equivalence_assertion():
    net_map = {"SDA": {("U1", "1", "SDA")}}
    obj = {
        "intent": "聚拢 I2C",
        "is_layout_only": True,
        "modules": [],
        "scope_nets": [],
        "scope_refs": ["U1"],
        "locked_nets": ["SDA"],
        "assertions": [{"type": "scope_only", "rule": "only U1"}],
    }
    with pytest.raises(LLMError, match="netlist_equivalent"):
        validate_contract(obj, net_map, "聚拢 I2C")


def test_build_netlist_context_truncates():
    net_map = {"N%02d" % i: {("U1", str(i), "P%d" % i)} for i in range(60)}
    ctx = build_netlist_context(net_map, max_nets=10)
    assert ctx["net_count"] == 60
    assert len(ctx["nets"]) == 10
    assert ctx["truncated"] is True


def test_compile_intent_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_ENABLED", "0")
    monkeypatch.setattr(intent_compiler, "EVIDENCE_PATH", tmp_path / "llm_call.json")
    netlist = json.loads((BASE / "netlist.json").read_text(encoding="utf-8"))
    compiled = intent_compiler.compile_intent("把 I2C 相关器件聚拢，其它别动", netlist=netlist)
    assert compiled["source"] == "fallback"
    assert compiled["fallback_reason"]
    ev = json.loads((tmp_path / "llm_call.json").read_text(encoding="utf-8"))
    assert ev["mode"] == "fallback"
    assert ev["success"] is False
    assert "apiKey" not in ev and "Authorization" not in ev


@pytest.mark.skipif(os.environ.get("RUN_REAL_LLM") != "1", reason="RUN_REAL_LLM not set")
@pytest.mark.skipif(not os.environ.get("DEEPSEEK_API_KEY"), reason="DEEPSEEK_API_KEY not set")
def test_real_deepseek_call():
    netlist = json.loads((BASE / "netlist.json").read_text(encoding="utf-8"))
    compiled = intent_compiler.compile_intent("把 I2C 相关器件聚拢，其它别动", netlist=netlist)
    assert compiled["source"] == "llm", compiled.get("fallback_reason")
    ev = json.loads((ROOT / "evidence" / "llm_call.json").read_text(encoding="utf-8"))
    assert ev["success"] is True
    assert ev["mode"] == "llm"
    assert ev["response_raw"]
    assert build_net_map(netlist), "fixture netlist must be non-empty"
