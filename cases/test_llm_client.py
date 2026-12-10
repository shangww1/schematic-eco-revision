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
from llm_client import (  # noqa: E402
    LLMError,
    build_netlist_context,
    focus_keywords,
    validate_contract,
)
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
    monkeypatch.setattr(intent_compiler, "FALLBACK_EVIDENCE_PATH", tmp_path / "fallback.json")
    netlist = json.loads((BASE / "netlist.json").read_text(encoding="utf-8"))
    compiled = intent_compiler.compile_intent("把 I2C 相关器件聚拢，其它别动", netlist=netlist)
    assert compiled["source"] == "fallback"
    assert compiled["fallback_reason"]
    ev = json.loads((tmp_path / "llm_call.json").read_text(encoding="utf-8"))
    assert ev["mode"] == "fallback"
    assert ev["success"] is False
    assert "apiKey" not in ev and "Authorization" not in ev


def test_fallback_does_not_overwrite_successful_canonical(monkeypatch, tmp_path):
    """P0-2 回归：无 key 的兜底调用不得把真实 LLM 证据冲成 fallback。"""
    canonical = tmp_path / "llm_call.json"
    sidecar = tmp_path / "llm_call_fallback.json"
    canonical.write_text(json.dumps({"mode": "llm", "success": True,
                                     "model": "deepseek-flash"}), encoding="utf-8")
    monkeypatch.setattr(intent_compiler, "EVIDENCE_PATH", canonical)
    monkeypatch.setattr(intent_compiler, "FALLBACK_EVIDENCE_PATH", sidecar)
    monkeypatch.setenv("LLM_ENABLED", "0")
    netlist = json.loads((BASE / "netlist.json").read_text(encoding="utf-8"))
    compiled = intent_compiler.compile_intent("把 I2C 相关器件聚拢，其它别动", netlist=netlist)
    assert compiled["source"] == "fallback"
    kept = json.loads(canonical.read_text(encoding="utf-8"))
    assert kept["mode"] == "llm" and kept["success"] is True
    fb = json.loads(sidecar.read_text(encoding="utf-8"))
    assert fb["mode"] == "fallback" and fb["success"] is False


def test_focused_nets_survive_truncation():
    """P0-2 回归：I2C 意图下 SDA/SCL 必须进入 LLM 上下文窗口。"""
    net_map = {"N%03d" % i: {("U1", str(i), "P%d" % i)} for i in range(60)}
    net_map["SDA"] = {("U2", "1", "SDA")}
    net_map["SCL"] = {("U2", "2", "SCL")}
    ctx = build_netlist_context(net_map, max_nets=10,
                                focus=focus_keywords("把 I2C 相关器件聚拢，其它别动"))
    assert ctx["truncated"] is True
    assert {"SDA", "SCL"} <= set(ctx["focus_nets"])
    assert {"SDA", "SCL"} <= {n["name"] for n in ctx["nets"]}


@pytest.mark.skipif(os.environ.get("RUN_REAL_LLM") != "1", reason="RUN_REAL_LLM not set")
@pytest.mark.skipif(not os.environ.get("DEEPSEEK_API_KEY"), reason="DEEPSEEK_API_KEY not set")
def test_real_deepseek_call(monkeypatch, tmp_path):
    """真实模型冒烟测试写临时证据，避免覆盖真实闭环产生的 canonical 证据。"""
    netlist = json.loads((BASE / "netlist.json").read_text(encoding="utf-8"))
    target = tmp_path / "llm_call.json"
    compiled = intent_compiler.compile_intent(
        "把 I2C 相关器件聚拢，其它别动", netlist=netlist, evidence_path=target
    )
    assert compiled["source"] == "llm", compiled.get("fallback_reason")
    ev = json.loads(target.read_text(encoding="utf-8"))
    assert ev["success"] is True
    assert ev["mode"] == "llm"
    assert ev["response_raw"]
    assert build_net_map(netlist), "fixture netlist must be non-empty"

    canonical = json.loads((ROOT / "evidence" / "llm_call.json").read_text(encoding="utf-8"))
    assert canonical["mode"] == "llm" and canonical["success"] is True


@pytest.mark.skipif(os.environ.get("RUN_REAL_LLM") != "1", reason="RUN_REAL_LLM not set")
@pytest.mark.skipif(not os.environ.get("LLM_API_KEY"), reason="LLM_API_KEY not set (second provider)")
def test_real_llm_second_provider(monkeypatch, tmp_path):
    """第二家模型真实冒烟：用通用 LLM_* 配置，证据写临时路径。

    运行示例：
      LLM_PROVIDER=qwen LLM_API_KEY=... LLM_BASE_URL=... LLM_MODEL=qwen-plus \\
      RUN_REAL_LLM=1 pytest cases/test_llm_client.py::test_real_llm_second_provider -q
    """
    netlist = json.loads((BASE / "netlist.json").read_text(encoding="utf-8"))
    target = tmp_path / "llm_call.json"
    compiled = intent_compiler.compile_intent(
        "把 I2C 相关器件聚拢，其它别动", netlist=netlist, evidence_path=target
    )
    assert compiled["source"] == "llm", compiled.get("fallback_reason")
    ev = json.loads(target.read_text(encoding="utf-8"))
    assert ev["mode"] == "llm" and ev["success"] is True
    assert ev["response_raw"], "second provider must return raw response"
    assert ev["provider"] != "deepseek", "this test targets a second provider"


def test_provider_presets_and_generic_override(monkeypatch):
    """provider 解析单测：预设与通用 LLM_* 覆盖都正确，且不泄漏 key。"""
    from llm_client import provider_config
    from intent_compiler import provider_evidence_path

    for k in ("LLM_PROVIDER", "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "ark")
    monkeypatch.setenv("ARK_API_KEY", "test-key-placeholder")
    cfg = provider_config()
    assert cfg["name"] == "ark"
    assert cfg["key"] == "test-key-placeholder"
    assert "volces.com" in cfg["url"]

    monkeypatch.setenv("LLM_BASE_URL", "https://example.com/v1/chat/completions")
    assert provider_config()["url"] == "https://example.com/v1/chat/completions"

    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    assert provider_evidence_path(ROOT / "evidence" / "llm_call.json").name == "llm_call.json"
    monkeypatch.setenv("LLM_PROVIDER", "ark")
    assert provider_evidence_path(ROOT / "evidence" / "llm_call.json").name == "llm_call_ark.json"
