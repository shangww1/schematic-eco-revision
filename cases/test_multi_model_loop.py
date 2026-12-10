# -*- coding: utf-8 -*-
"""多模型实测（G9）：证据隔离回归 + 真实模型冒烟 + 真实 CLI 闭环。

三层内容，证据强度严格区分，不得混用：
1. 离线单测（无 gate）：锁定"证据按 provider+model 隔离"与"fallback 绝不碰 canonical"。
2. 真实 LLM 冒烟（RUN_REAL_LLM=1 + ARK_API_KEY）：4 个 model id 各做一次真实意图编译。
3. 真实 CLI 闭环（再加 RUN_REAL_CLI=1）：每个模型独立工作副本 / 独立 bridge / 独立证据目录，
   跑完整 run_real_revision，产出可逐项核验的证据。

命名约束：真实用例必须以 `test_real_llm_` / `test_real_cli_` 开头，
否则会被 cases/conftest.py 的 autouse 夹具强制 LLM_ENABLED=0 并改写证据路径。
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import intent_compiler  # noqa: E402
import project_paths  # noqa: E402

BASE = ROOT / "fixtures" / "baseline"
INTENT_TEXT = "把 I2C 相关器件聚拢，其它别动"

# 本轮实测的 4 个 model id（火山方舟 Code Plan「方式二：配置 model name」原文）
# 每行的额外环境变量来自连通性探测实测结果；不满足时如实降级，不冒充通过。
MULTI_MODELS = [
    # (厂商, model id, 该模型需要的额外环境变量)
    ("字节", "doubao-seed-2.1-pro", {}),
    ("智谱", "glm-5.4", {}),
    # Kimi K3.1 Pro 实测要求 temperature=1（0 会 HTTP 400 InvalidParameter）。
    ("月之暗面", "kimi-k3.1-pro", {"LLM_TEMPERATURE": "1"}),
    # MiniMax M4 实测不支持 response_format=json_object，降级为 prompt 约束。
    ("MiniMax", "minimax-m4", {"LLM_NO_RESPONSE_FORMAT": "1"}),
]


def _apply_model_env(monkeypatch, model: str, overrides: dict[str, str]) -> None:
    """设置当前模型的完整 provider 环境；清掉优先级更高的通用 LLM_* 变量。"""
    for k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "ark")
    # Code Plan 控制台给 base URL，llm_client 负责补 /chat/completions。
    monkeypatch.setenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/plan/v3")
    monkeypatch.setenv("ARK_MODEL", model)
    for k, v in overrides.items():
        monkeypatch.setenv(k, v)


def _model_dir(model: str) -> Path:
    """证据隔离目录：evidence/multimodel/<provider>_<model>/。"""
    return intent_compiler.MULTIMODEL_DIR / ("ark_%s" % intent_compiler._model_slug(model))


# --------------------------------------------------------------------------
# 1. 离线回归：证据隔离与 fallback 安全
# --------------------------------------------------------------------------

def test_provider_evidence_path_isolates_by_provider_and_model(monkeypatch):
    """非 DeepSeek 的证据必须按 provider+model 落到独立子目录。"""
    from intent_compiler import provider_evidence_path

    for k in ("LLM_PROVIDER", "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
              "ARK_API_KEY", "ARK_BASE_URL", "ARK_MODEL"):
        monkeypatch.delenv(k, raising=False)
    canonical = intent_compiler._CANONICAL_EVIDENCE_PATH

    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    assert provider_evidence_path(canonical) == canonical, "DeepSeek 必须保持 canonical"

    monkeypatch.setenv("LLM_PROVIDER", "ark")
    monkeypatch.setenv("ARK_MODEL", "glm-5.4")
    p1 = provider_evidence_path(canonical)
    monkeypatch.setenv("ARK_MODEL", "kimi-k3.1-pro")
    p2 = provider_evidence_path(canonical)

    assert p1 != canonical and p2 != canonical
    assert p1 != p2, "同一 provider 下不同 model 必须分目录，否则互相覆盖"
    assert p1.parent.name == "ark_glm-5.4"
    assert p2.parent.name == "ark_kimi-k3.1-pro"
    assert p1.name == p2.name == "llm_call.json"

    # 显式隔离路径原样返回（回归：旧实现按文件名改写，测试读回原路径必然失败）。
    isolated = ROOT / "anywhere" / "llm_call.json"
    assert provider_evidence_path(isolated) == isolated


def test_fallback_never_touches_canonical(monkeypatch, tmp_path):
    """非 DeepSeek 的 fallback 绝不能覆盖 canonical 成功留证。

    这是本次改造中最危险的一条路径：旧实现在 fallback 分支会落回
    `write_evidence(target, ...)`，而 target 就是 canonical。
    """
    canonical = tmp_path / "llm_call.json"
    sidecar = tmp_path / "llm_call_fallback.json"
    canonical.write_text(json.dumps({"mode": "llm", "success": True,
                                     "provider": "deepseek", "model": "deepseek-flash"}),
                         encoding="utf-8")
    before = canonical.read_text(encoding="utf-8")

    monkeypatch.setattr(intent_compiler, "EVIDENCE_PATH", canonical)
    monkeypatch.setattr(intent_compiler, "FALLBACK_EVIDENCE_PATH", sidecar)
    monkeypatch.setattr(intent_compiler, "_CANONICAL_EVIDENCE_PATH", canonical)
    monkeypatch.setattr(intent_compiler, "MULTIMODEL_DIR", tmp_path / "multimodel")
    for k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "ark")
    monkeypatch.setenv("ARK_API_KEY", "test-key-placeholder")
    monkeypatch.setenv("ARK_MODEL", "doubao-seed-2.1-pro")
    monkeypatch.setenv("LLM_ENABLED", "0")

    netlist = json.loads((BASE / "netlist.json").read_text(encoding="utf-8"))
    compiled = intent_compiler.compile_intent(INTENT_TEXT, netlist=netlist)

    assert compiled["source"] == "fallback"
    assert canonical.read_text(encoding="utf-8") == before, "canonical 被 fallback 覆盖"

    # fallback 证据必须落在 multimodel 子目录的 sidecar，而不是 canonical。
    written = list((tmp_path / "multimodel").rglob("*.json"))
    assert written, "fallback 证据未写入 multimodel 子目录"
    assert all(p != canonical for p in written)
    fb = json.loads(written[0].read_text(encoding="utf-8"))
    assert fb["mode"] == "fallback" and fb["success"] is False
    assert fb["provider"] == "ark" and fb["model"] == "doubao-seed-2.1-pro"


# --------------------------------------------------------------------------
# 2. 真实 LLM 冒烟
# --------------------------------------------------------------------------

@pytest.mark.skipif(os.environ.get("RUN_REAL_LLM") != "1", reason="RUN_REAL_LLM not set")
@pytest.mark.skipif(not os.environ.get("ARK_API_KEY"), reason="ARK_API_KEY not set")
@pytest.mark.parametrize("vendor,model,overrides", MULTI_MODELS, ids=[m for _, m, _ in MULTI_MODELS])
def test_real_llm_multi_model_smoke(monkeypatch, vendor, model, overrides):
    """每个 model id 做一次真实意图编译，证据写入各自子目录。"""
    _apply_model_env(monkeypatch, model, overrides)

    target = _model_dir(model) / "llm_call.json"
    netlist = json.loads((BASE / "netlist.json").read_text(encoding="utf-8"))
    compiled = intent_compiler.compile_intent(INTENT_TEXT, netlist=netlist,
                                              evidence_path=target)

    assert compiled["source"] == "llm", "%s(%s) fallback: %s" % (
        vendor, model, compiled.get("fallback_reason"))
    assert target.exists(), "证据未写入 %s" % target
    ev = json.loads(target.read_text(encoding="utf-8"))
    assert ev["mode"] == "llm" and ev["success"] is True
    assert ev["provider"] == "ark"
    assert ev["model"], "证据必须记录实际使用的 model id"
    assert ev["response_raw"], "必须保留原始响应"
    assert ev["compiled"]["intent"] == INTENT_TEXT


# --------------------------------------------------------------------------
# 3. 真实 CLI 闭环
# --------------------------------------------------------------------------

def _bridge(log_dir: Path):
    from cli_bridge import CLIBridge

    return CLIBridge(project_paths.cli_exe(), ROOT, log_dir)


@pytest.mark.skipif(os.environ.get("RUN_REAL_CLI") != "1", reason="RUN_REAL_CLI not set")
@pytest.mark.skipif(os.environ.get("RUN_REAL_LLM") != "1", reason="RUN_REAL_LLM not set")
@pytest.mark.skipif(not os.environ.get("ARK_API_KEY"), reason="ARK_API_KEY not set")
@pytest.mark.parametrize("vendor,model,overrides", MULTI_MODELS, ids=[m for _, m, _ in MULTI_MODELS])
def test_real_cli_multi_model_loop(monkeypatch, vendor, model, overrides):
    """每个模型驱动完整真实 CLI 闭环，证据完全隔离在各自子目录。"""
    _apply_model_env(monkeypatch, model, overrides)

    pristine = project_paths.pristine_dir()
    if not pristine.is_dir():
        pytest.skip("pristine .eprj3 source missing")

    from agent import run_real_revision

    stamp = "mm-%s-%d" % (intent_compiler._model_slug(model),
                          int(time.time() * 1000) % 10_000_000)
    work = project_paths.run_workspace(stamp=stamp)
    project = project_paths.project_index(work)

    model_dir = _model_dir(model)
    bridge = _bridge(model_dir / "logs")
    try:
        bridge.doctor()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("CLI bridge unavailable: %s" % exc)

    report = run_real_revision(
        bridge, project, INTENT_TEXT, require_page_count=5,
        pristine_dir=pristine,
        evidence_dir=model_dir,
        llm_evidence_path=model_dir / "llm_call.json",
    )

    assert report["status"] == "PASS", json.dumps(report, ensure_ascii=False)[:2000]
    assert report["verdict"] == "COMMIT"
    assert report["intentSource"] == "llm", (
        "%s(%s) 未由真实 LLM 驱动；fallback 不得冒充验收结果" % (vendor, model))
    assert report["layoutDiff"]["equivalent"] is True
    assert report["diskEvidence"]["persisted"] is True
    assert report["diskEvidence"]["differsFromPristine"]
    assert report["netlistStats"]["before"]["nets"] > 0

    negative = json.loads((model_dir / "negative_control.json").read_text(encoding="utf-8"))
    assert negative["status"] == "PASS"
    assert negative["diff"]["equivalent"] is False, "负对照必须打破 diff=0"
    assert negative["can_save"] is False

    guards = json.loads((model_dir / "guard_real_path.json").read_text(encoding="utf-8"))
    assert guards["stub"]["passed"] is True
    assert guards["readback"]["passed"] is True

    llm_ev = json.loads((model_dir / "llm_call.json").read_text(encoding="utf-8"))
    assert llm_ev["mode"] == "llm" and llm_ev["success"] is True
    assert llm_ev["provider"] == "ark"
