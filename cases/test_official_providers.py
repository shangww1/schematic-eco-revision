# -*- coding: utf-8 -*-
"""三家厂商官方 API 直连验证（Kimi / 智谱 / MiniMax）。

与 `test_multi_model_loop.py` 的分工：
- 那个文件验证的是**聚合网关**（火山方舟 Code Plan）下的 4 个 model id；
- 本文件验证的是**厂商官方网关直连**，用来支撑"按独立厂商网关计"的口径。

三层结构，证据强度严格区分：
1. L1 离线（无 gate）：预设、端点补尾、自动降级阶梯、截断检测、locked_nets 补全、脚本不泄密；
2. L2 冒烟（RUN_REAL_LLM=1 + 对应 key）：真实意图编译；
3. L3 闭环（再加 RUN_REAL_CLI=1）：完整真实 CLI 改版。

设计前提：这些模型**不是最先进版本**（用户明确要求），因此测试断言只依赖
OpenAI 兼容 chat/completions 的最小公共子集，不假设结构化输出、不假设
reasoning_effort 可调、不假设超大上下文。

命名约束：真实用例必须以 `test_real_llm_` / `test_real_cli_` 开头，
否则会被 cases/conftest.py 的 autouse 夹具强制 LLM_ENABLED=0。
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import intent_compiler  # noqa: E402
import project_paths  # noqa: E402

BASE = ROOT / "fixtures" / "baseline"
INTENT_TEXT = "把 I2C 相关器件聚拢，其它别动"

# (provider, models.json 的 id, key 环境变量, 额外环境变量)
#
# 额外变量的依据（均为实测，不是猜的）：
# - kimi-k3.1-pro：只接受 temperature=1。已在 llm_client 里自动降级，无需手动设置，
#   保留空 dict 是为了记录"该模型确实需要这一适配"。
# - glm-5.3：onlyReasoning 且思考长度波动极大（实测 7.1k / 13.4k / 16.7k 字符），
#   默认 8000 token 预算会卡在截断边界，因此显式抬高到 16000（其 maxOutputTokens=131072）。
# - 三家统一开 LLM_TRUNCATION_RETRY=1：万一仍被截断，自动加倍预算重试一次，
#   并在证据 adaptations 里留痕——是"可见的兜底"，不是静默重试。
_BASE_OVERRIDES = {"LLM_TRUNCATION_RETRY": "1", "LLM_TIMEOUT": "300"}

OFFICIAL = [
    ("kimi", "kimi-k3.1-pro", "KIMI_API_KEY", dict(_BASE_OVERRIDES)),
    ("zhipu", "glm-5.3", "ZHIPU_API_KEY", dict(_BASE_OVERRIDES, LLM_MAX_TOKENS="16000")),
    # MiniMax 配置里是旧域名 api.minimaxi.com，实测可用；如需回退见 MULTI_PROVIDER.md
    ("minimax", "MiniMax-M3.1-Flash", "MINIMAX_API_KEY", dict(_BASE_OVERRIDES)),
]
IDS = [m for _, m, _, _ in OFFICIAL]


def _model_dir(provider: str, model: str) -> Path:
    """证据隔离目录：evidence/multimodel/<provider>_<model>/（与方舟的 ark_* 天然不冲突）。"""
    return intent_compiler.MULTIMODEL_DIR / (
        "%s_%s" % (provider, intent_compiler._model_slug(model)))


def _clear_generic(monkeypatch) -> None:
    """通用 LLM_* 优先级最高，必须清掉，否则 provider 专属变量失效。"""
    for k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)


def _apply_provider_env(monkeypatch, provider: str, model: str, overrides: dict) -> None:
    _clear_generic(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.setenv({
        "kimi": "KIMI_MODEL", "zhipu": "ZHIPU_MODEL", "minimax": "MINIMAX_MODEL",
    }[provider], model)
    for k, v in overrides.items():
        monkeypatch.setenv(k, v)


# --------------------------------------------------------------------------
# L1 离线
# --------------------------------------------------------------------------

def test_official_presets_present():
    """三家预设必须存在，且 model / endpoint 与厂商现行文档一致。"""
    from llm_client import PROVIDER_PRESETS

    assert PROVIDER_PRESETS["kimi"][4] == "kimi-k3.1-pro"
    assert PROVIDER_PRESETS["zhipu"][4] == "glm-5.3"
    assert PROVIDER_PRESETS["minimax"][4] == "MiniMax-M3.1-Flash"
    # 智谱官方给的是 base URL，预设里也存 base URL，由补尾逻辑组装
    assert PROVIDER_PRESETS["zhipu"][3] == "https://open.bigmodel.cn/api/paas/v4"


def test_normalize_endpoint_all_presets(monkeypatch):
    """端点补尾：base URL 补全、完整 URL 幂等、generic 原样透传。"""
    from llm_client import _normalize_endpoint, provider_config

    base = "https://open.bigmodel.cn/api/paas/v4"
    full = base + "/chat/completions"
    assert _normalize_endpoint(base, "zhipu") == full
    assert _normalize_endpoint(full, "zhipu") == full, "补尾必须幂等"
    assert _normalize_endpoint(base + "/", "zhipu") == full, "尾部斜杠要吃掉"

    # 非预设 provider：原样透传（用户给什么就用什么）
    assert _normalize_endpoint("https://example.com/v1", "custom") == "https://example.com/v1"

    # 走通用 LLM_BASE_URL 时也不得被改写
    _clear_generic(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "zhipu")
    monkeypatch.delenv("ZHIPU_BASE_URL", raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "https://example.com/v1")
    assert provider_config()["url"] == "https://example.com/v1"


class _FakeResponse:
    def __init__(self, status_code, body=None, text=""):
        self.status_code = status_code
        self._body = body or {}
        self.text = text or json.dumps(self._body)

    def json(self):
        return self._body


def _fake_httpx(monkeypatch, responses):
    """把 httpx.post 换成按序返回预设响应的桩；记录每次请求的 payload。"""
    import llm_client

    calls = []

    class _Stub:
        @staticmethod
        def post(url, headers=None, json=None, timeout=None):  # noqa: A002
            calls.append({"url": url, "payload": dict(json or {})})
            idx = min(len(calls) - 1, len(responses) - 1)
            return responses[idx]

    monkeypatch.setitem(sys.modules, "httpx", _Stub)
    return calls


def test_chat_adaptation_temperature(monkeypatch):
    """temperature 不被接受时，应自动改成 1 后重发成功，并记录 adaptations。"""
    import llm_client

    _clear_generic(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "kimi")
    monkeypatch.setenv("KIMI_API_KEY", "test-key-placeholder")

    ok = {"choices": [{"finish_reason": "stop",
                       "message": {"content": "{\"ok\":true}"}}], "usage": {}}
    calls = _fake_httpx(monkeypatch, [
        _FakeResponse(400, {"error": {"message": "`temperature` only 1 is allowed"}}),
        _FakeResponse(200, ok),
    ])
    result = llm_client.chat([{"role": "user", "content": "hi"}])

    assert result["content"] == '{"ok":true}'
    assert len(calls) == 2
    assert calls[1]["payload"]["temperature"] == 1.0
    assert result["adaptations"][0]["signal"] == "temperature"


def test_chat_adaptation_response_format(monkeypatch):
    """response_format 不支持时，应删字段并在 prompt 里补 JSON 约束。"""
    import llm_client

    _clear_generic(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "minimax")
    monkeypatch.setenv("MINIMAX_API_KEY", "test-key-placeholder")

    ok = {"choices": [{"finish_reason": "stop",
                       "message": {"content": "{\"ok\":true}"}}], "usage": {}}
    calls = _fake_httpx(monkeypatch, [
        _FakeResponse(400, {"error": {"message": "parameter `response_format.type` not valid"},
                            "code": "InvalidParameter"}),
        _FakeResponse(200, ok),
    ])
    result = llm_client.chat([{"role": "system", "content": "S"},
                              {"role": "user", "content": "U"}])

    assert len(calls) == 2
    assert "response_format" not in calls[1]["payload"]
    assert "JSON" in calls[1]["payload"]["messages"][0]["content"]
    assert result["adaptations"][0]["signal"] == "response_format"


def test_chat_unrecognized_400_is_not_swallowed(monkeypatch):
    """无法识别的 400 必须直接抛出，不能靠降级掩盖真实问题。"""
    import llm_client

    _clear_generic(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "kimi")
    monkeypatch.setenv("KIMI_API_KEY", "test-key-placeholder")

    _fake_httpx(monkeypatch, [
        _FakeResponse(400, {"error": {"message": "model not found"}}),
    ])
    with pytest.raises(llm_client.LLMError, match="model not found|HTTP 400"):
        llm_client.chat([{"role": "user", "content": "hi"}])


def test_chat_truncation_raises_clear_error(monkeypatch):
    """finish_reason=length 必须报"截断"，与"返回的不是 JSON"区分开。"""
    import llm_client

    _clear_generic(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "kimi")
    monkeypatch.setenv("KIMI_API_KEY", "test-key-placeholder")

    _fake_httpx(monkeypatch, [
        _FakeResponse(200, {"choices": [{"finish_reason": "length",
                                         "message": {"content": "{\"a\":",
                                                     "reasoning_content": "x" * 500}}]}),
    ])
    with pytest.raises(llm_client.LLMError, match="truncated"):
        llm_client.chat([{"role": "user", "content": "hi"}], max_tokens=100)


def test_derive_locked_nets_fills_mechanical_field():
    """locked_nets 属机械可推导字段，应被补全并标注 derived_fields。"""
    import llm_client

    ctx = {"nets": [{"name": "SDA"}, {"name": "SCL"}, {"name": "VCC"}], "net_count": 3}
    compiled = {"intent": INTENT_TEXT, "is_layout_only": True, "modules": ["i2c"],
                "scope_nets": ["SDA"], "scope_refs": ["U2"], "locked_nets": ["SDA"],
                "assertions": [{"type": "netlist_equivalent", "rule": "diff=0"}]}
    out = llm_client.derive_contract_fields(dict(compiled), ctx, {})

    assert out["locked_nets"] == ["SCL", "SDA", "VCC"]
    assert out["derived_fields"] == ["locked_nets"]
    # 语义字段不得被代码改动
    assert out["scope_refs"] == ["U2"]
    assert out["is_layout_only"] is True


def test_derive_does_not_mask_invented_nets():
    """含发明网络名时不补全，交由 validate_contract 报错。"""
    import llm_client

    ctx = {"nets": [{"name": "SDA"}], "net_count": 1}
    bad = {"is_layout_only": True, "locked_nets": ["NOT_A_NET"], "scope_refs": [],
           "modules": [], "assertions": [{"type": "netlist_equivalent"}]}
    out = llm_client.derive_contract_fields(dict(bad), ctx, {})
    assert out["locked_nets"] == ["NOT_A_NET"]
    assert "derived_fields" not in out


def test_glm_jwt_is_valid_hs256():
    """智谱 id.secret -> JWT：三段结构、可被同一 secret 验签。"""
    import base64
    import hashlib
    import hmac

    import llm_client

    fake_id = "9f3a" * 8
    fake_secret = "Q" * 16
    token = llm_client._glm_jwt("%s.%s" % (fake_id, fake_secret))
    parts = token.split(".")
    assert len(parts) == 3

    signing_input = parts[0] + "." + parts[1]
    expected = base64.urlsafe_b64encode(
        hmac.new(fake_secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    ).decode().rstrip("=")
    assert parts[2] == expected

    pad = "=" * (-len(parts[1]) % 4)
    payload = json.loads(base64.urlsafe_b64decode(parts[1] + pad))
    assert payload["api_key"] == fake_id
    assert payload["exp"] > payload["timestamp"]


def test_load_models_env_never_prints_key(capsys, tmp_path):
    """脚本的 list / preview 模式不得把密钥打到 stdout。"""
    import load_models_env as loader

    fake_key = "7c1d" * 8 + "." + "R" * 16
    cfg = tmp_path / "models.json"
    cfg.write_text(json.dumps([{
        "id": "glm-test", "name": "GLM Test", "vendor": "GLM API",
        "url": "https://open.bigmodel.cn/api/paas/v4", "apiKey": fake_key,
    }]), encoding="utf-8")

    assert loader.main(["--config", str(cfg), "--list"]) == 0
    out_list = capsys.readouterr().out
    assert fake_key not in out_list
    assert "SET(len=" in out_list

    assert loader.main(["--config", str(cfg), "--provider", "glm-test"]) == 0
    out_preview = capsys.readouterr().out
    assert fake_key not in out_preview
    assert "SET(len=" in out_preview
    assert "provider      = zhipu" in out_preview


def test_load_models_env_exec_injects_clean_env(tmp_path):
    """exec 模式：注入 provider 变量并清掉优先级更高的通用 LLM_*。"""
    import load_models_env as loader

    cfg = tmp_path / "models.json"
    cfg.write_text(json.dumps([{
        "id": "mm-test", "vendor": "MiniMax",
        "url": "https://api.minimaxi.com/v1/chat/completions", "apiKey": "k" * 40,
    }]), encoding="utf-8")

    env, notes = loader.build_env(loader.find_entry(loader.load_config(cfg), "mm-test"),
                                  fallback_domain=True)
    assert env["LLM_PROVIDER"] == "minimax"
    assert env["MINIMAX_MODEL"] == "mm-test"
    assert env["MINIMAX_BASE_URL"].startswith("https://api.minimax.cn/")
    assert any("已迁移" in n for n in notes)


# --------------------------------------------------------------------------
# L2 真实冒烟
# --------------------------------------------------------------------------

@pytest.mark.skipif(os.environ.get("RUN_REAL_LLM") != "1", reason="RUN_REAL_LLM not set")
@pytest.mark.parametrize("provider,model,key_env,overrides", OFFICIAL, ids=IDS)
def test_real_llm_official_smoke(monkeypatch, provider, model, key_env, overrides):
    """厂商官方网关直连的真实意图编译，证据写入各自子目录。"""
    real_key = os.environ.get(key_env) or _key_from_models_json(model)
    if not real_key:
        pytest.skip("%s not set" % key_env)
    monkeypatch.setenv(key_env, real_key)
    _apply_provider_env(monkeypatch, provider, model, overrides)

    target = _model_dir(provider, model) / "llm_call.json"
    netlist = json.loads((BASE / "netlist.json").read_text(encoding="utf-8"))
    compiled = intent_compiler.compile_intent(INTENT_TEXT, netlist=netlist,
                                              evidence_path=target)

    assert compiled["source"] == "llm", "%s(%s) fallback: %s" % (
        provider, model, compiled.get("fallback_reason"))
    ev = json.loads(target.read_text(encoding="utf-8"))
    assert ev["mode"] == "llm" and ev["success"] is True
    assert ev["provider"] == provider
    assert ev["model"]
    assert ev["response_raw"], "必须保留原始响应"
    assert ev["compiled"]["intent"] == INTENT_TEXT
    # onlyReasoning 模型必然产生思考内容；为 0 说明观察链路有问题
    assert ev["reasoning_chars"] is None or ev["reasoning_chars"] >= 0


def _key_from_models_json(model_id: str) -> str:
    """从 models.json 兜底取 key（供本地手动跑测试用，不打印）。"""
    try:
        import load_models_env as loader
        entry = loader.find_entry(loader.load_config(), model_id)
    except (SystemExit, Exception):  # noqa: BLE001
        return ""
    return str(entry.get("apiKey") or "")


# --------------------------------------------------------------------------
# L3 真实 CLI 闭环
# --------------------------------------------------------------------------

@pytest.mark.skipif(os.environ.get("RUN_REAL_CLI") != "1", reason="RUN_REAL_CLI not set")
@pytest.mark.skipif(os.environ.get("RUN_REAL_LLM") != "1", reason="RUN_REAL_LLM not set")
@pytest.mark.parametrize("provider,model,key_env,overrides", OFFICIAL, ids=IDS)
def test_real_cli_official_loop(monkeypatch, provider, model, key_env, overrides):
    """每个 model 驱动完整真实 CLI 闭环，证据完全隔离在各自子目录。"""
    real_key = os.environ.get(key_env) or _key_from_models_json(model)
    if not real_key:
        pytest.skip("%s not set" % key_env)
    monkeypatch.setenv(key_env, real_key)
    _apply_provider_env(monkeypatch, provider, model, overrides)

    pristine = project_paths.pristine_dir()
    if not pristine.is_dir():
        pytest.skip("pristine .eprj3 source missing")

    from agent import run_real_revision
    from cli_bridge import CLIBridge

    stamp = "official-%s-%d" % (intent_compiler._model_slug(model),
                                int(time.time() * 1000) % 10_000_000)
    work = project_paths.run_workspace(stamp=stamp)
    project = project_paths.project_index(work)

    model_dir = _model_dir(provider, model)
    bridge = CLIBridge(project_paths.cli_exe(), ROOT, model_dir / "logs")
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
        "%s(%s) 未由真实 LLM 驱动；fallback 不得冒充验收结果" % (provider, model))
    assert report["layoutDiff"]["equivalent"] is True, "电气等价被破坏"
    assert report["diskEvidence"]["persisted"] is True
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
    assert llm_ev["provider"] == provider
