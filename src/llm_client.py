# -*- coding: utf-8 -*-
"""LLM 意图编译器（OpenAI 兼容 REST，provider 无关）。

支持两类配置（任选其一）：
1. 预设 provider：LLM_PROVIDER=deepseek|ark|qwen|kimi|...，各家读自己的环境变量；
2. 通用配置：LLM_API_KEY + LLM_BASE_URL + LLM_MODEL，直接指定任意 OpenAI 兼容端点。

默认仍是 DeepSeek，完全向后兼容（DEEPSEEK_* 变量继续有效）。

安全约束：
- API key 只从环境变量读取，绝不写入项目文件或证据。
- 证据仅由显式白名单字段构造（provider/model/prompt/response...）。
- LLM 输出必须符合结构化契约；任何幻觉/越界都抛 LLMError 触发规则兜底。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

API_URL_DEFAULT = "https://api.deepseek.com/chat/completions"
# 与 WorkBuddy models.json 中实际使用的 id 一致（DeepSeek-V4.1-Flash）。
MODEL_DEFAULT = "deepseek-flash"

# 预设 provider：name -> (key 环境变量, base_url 环境变量, model 环境变量, 默认 base_url, 默认 model)
# 新增一家只需在此加一行；所有厂商都走 OpenAI 兼容 chat/completions。
# 默认 model 取"当前可用且门槛低"的版本，刻意不用最先进型号：
# 本项目看重普及性与兼容性，弱模型能跑通才是有效结论。
PROVIDER_PRESETS: dict[str, tuple[str, str, str, str, str]] = {
    "deepseek": ("DEEPSEEK_API_KEY", "DEEPSEEK_API_URL", "DEEPSEEK_MODEL",
                 "https://api.deepseek.com/chat/completions", "deepseek-flash"),
    # 火山方舟 Ark（豆包）：endpoint 为用户自建推理接入点，格式固定
    "ark": ("ARK_API_KEY", "ARK_BASE_URL", "ARK_MODEL",
            "https://ark.cn-beijing.volces.com/api/v3/chat/completions", "doubao-seed-1-6"),
    # 以下为常见 OpenAI 兼容端点；model 名可由环境变量覆盖。
    "qwen": ("QWEN_API_KEY", "QWEN_BASE_URL", "QWEN_MODEL",
             "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions", "qwen-plus"),
    "kimi": ("KIMI_API_KEY", "KIMI_BASE_URL", "KIMI_MODEL",
             "https://api.moonshot.cn/v1/chat/completions", "kimi-k3.1-pro"),
    # 智谱官方给的是 base URL（无 /chat/completions），由 _normalize_endpoint 补齐。
    "zhipu": ("ZHIPU_API_KEY", "ZHIPU_BASE_URL", "ZHIPU_MODEL",
              "https://open.bigmodel.cn/api/paas/v4", "glm-5.3"),
    "minimax": ("MINIMAX_API_KEY", "MINIMAX_BASE_URL", "MINIMAX_MODEL",
                "https://api.minimaxi.com/v1/chat/completions", "MiniMax-M3.1-Flash"),
}

MAX_NETS_DEFAULT = 120
# DeepSeek-V4.1-Flash 是推理模型：reasoning_content 会先吃掉 token 预算，
# 预算太小则 content 为空、finish_reason=length，JSON 契约无法解析。
MAX_TOKENS_DEFAULT = 8000
TIMEOUT_DEFAULT = 120.0
EVIDENCE_FIELDS = (
    "provider", "model", "api_version", "endpoint", "timestamp", "success",
    "mode", "fallback_reason", "latency_ms", "usage", "prompt", "response_raw",
    "compiled", "context_summary",
    # 兼容性与能力诊断：让评审看到"为跑通弱模型做了哪些适配、有没有被截断"
    "finish_reason", "reasoning_chars", "adaptations", "derived_fields",
    # 意图来源：llm=模型驱动，rule=规则兜底。缺失会让"是否真由模型驱动"无法核验。
    "intentSource",
)

# 意图关键词 -> 需要强制进入 LLM 上下文的网络名片段。
# 真实工程有 176 个网络，按字母序截断会让 SDA/SCL 落在窗口之外，
# 因此除"前 N 个"之外，必须把意图直接点名的网络显式前置。
FOCUS_TOKENS: dict[str, tuple[str, ...]] = {
    "i2c": ("i2c", "sda", "scl"),
    "fsr": ("fsr", "vbat_adc"),
    "power": ("vbus", "vbat", "3v3"),
    "rf": ("rf",),
}


def focus_keywords(text: str) -> list[str]:
    """从中文意图里抽取需要前置的网络关键词。"""
    lowered = text.lower()
    out: list[str] = []
    for key, tokens in FOCUS_TOKENS.items():
        if key in lowered:
            out.extend(tokens)
    return out


class LLMError(RuntimeError):
    pass


def provider_name() -> str:
    return (os.environ.get("LLM_PROVIDER") or "deepseek").strip().lower()


def _normalize_endpoint(url: str, provider: str) -> str:
    """把 base URL 补成完整 chat/completions endpoint。

    背景：智谱官方给的是 base URL（`.../api/paas/v4`），火山方舟 Code Plan
    给的也是 base URL（`.../api/plan/v3`），而 chat() 直接 POST 到 cfg["url"]，
    照抄 base URL 会 404。

    规则：
    - 预设 provider：幂等补尾（已带 `/chat/completions` 则原样返回）；
    - 非预设 provider（通用 `LLM_BASE_URL` 场景）：原样透传，
      保持"用户给什么就用什么"的既有语义
      （见 cases/test_llm_client.py::test_provider_presets_and_generic_override）。
    """
    if provider not in PROVIDER_PRESETS:
        return url
    trimmed = url.rstrip("/")
    if trimmed.endswith("/chat/completions"):
        return trimmed
    return trimmed + "/chat/completions"


def provider_config(provider: str | None = None) -> dict[str, str]:
    """解析 provider 的 key/url/model 来源。通用变量 LLM_* 优先级最高。"""
    name = (provider or provider_name()).lower()
    preset = PROVIDER_PRESETS.get(name)
    key_env = preset[0] if preset else "LLM_API_KEY"
    url_env = preset[1] if preset else "LLM_BASE_URL"
    model_env = preset[2] if preset else "LLM_MODEL"
    default_url = preset[3] if preset else API_URL_DEFAULT
    default_model = preset[4] if preset else MODEL_DEFAULT

    # 通用覆盖：允许任意 OpenAI 兼容端点，不依赖预设
    key = (os.environ.get("LLM_API_KEY") or os.environ.get(key_env)
           or (os.environ.get("DEEPSEEK_API_KEY") if name == "deepseek" else None))
    generic_url = os.environ.get("LLM_BASE_URL")
    url = (generic_url or os.environ.get(url_env)
           or (os.environ.get("DEEPSEEK_API_URL") if name == "deepseek" else None)
           or default_url)
    model = (os.environ.get("LLM_MODEL") or os.environ.get(model_env)
             or (os.environ.get("DEEPSEEK_MODEL") if name == "deepseek" else None)
             or default_model)
    # 通用 LLM_BASE_URL 原样透传（用户给什么就用什么）；
    # 只有走 provider 专属变量/预设时才做 base URL 补尾。
    if not generic_url:
        url = _normalize_endpoint(url, name)
    return {"name": name, "key": key or "", "url": url, "model": model,
            "key_env": key_env}


def api_key() -> str | None:
    """向后兼容：返回当前 provider 的 key。"""
    return provider_config()["key"] or None


def api_url() -> str:
    return provider_config()["url"]


def model_name() -> str:
    return provider_config()["model"]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 兼容性适配层
#
# 设计前提（项目硬约束）：本项目**不依赖只有最先进模型才具备的能力**。
# 因此这里不要求模型支持结构化输出、不猜 reasoning_effort、不假设参数名统一，
# 而是遇到 400 时按固定阶梯自动退让，并把"退让了什么"写进证据。
# 任何降级都有上限，绝不无限重试，也绝不掩盖真实能力不足。
# ---------------------------------------------------------------------------
MAX_ADAPTATIONS_DEFAULT = 4
# 限流重试上限：1/2/4 秒退避，不做无界重试
RATE_LIMIT_RETRIES = 3
JSON_ONLY_SUFFIX = "\n\n只输出一个 JSON 对象，不要 Markdown 代码块，不要任何额外文字。"

# 本地缓存的 GLM 鉴权方式（key 用 sha256 前缀作键，避免明文回显）
_GLM_AUTH_CACHE: dict[str, str] = {}


def _glm_jwt(api_key: str) -> str:
    """智谱 `id.secret` -> JWT（HS256）。纯标准库，不引入第三方依赖。

    部分部署只认原始 Bearer，部分只认 JWT，因此这里只负责"生成"，
    由调用方决定是否需要（见 _auth_variants）。
    """
    import base64
    import hashlib
    import hmac

    kid, _, secret = str(api_key).partition(".")
    if not kid or not secret:
        raise LLMError("zhipu key is not in id.secret format")
    now_ms = int(time.time() * 1000)
    header = {"alg": "HS256", "sign_type": "SIGN"}
    body = {"api_key": kid, "timestamp": now_ms, "exp": now_ms + 3_600_000}

    def _b64(obj: Any) -> str:
        raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    signing_input = _b64(header) + "." + _b64(body)
    digest = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"),
                      hashlib.sha256).digest()
    return signing_input + "." + base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _key_fingerprint(key: str) -> str:
    import hashlib

    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _auth_variants(cfg: dict[str, str]) -> list[tuple[str, dict[str, str]]]:
    """返回按优先级排列的鉴权头候选。

    非智谱只有一种（原始 Bearer）。智谱存在 raw / JWT 两种历史实现，
    默认 auto：先试 raw（官方 curl 示例就是 raw），401 再试 JWT。
    """
    key = cfg["key"]

    def _hdr(token: str) -> dict[str, str]:
        return {"Authorization": "Bearer " + token, "Content-Type": "application/json"}

    raw = ("raw", _hdr(key))
    if cfg["name"] != "zhipu":
        return [raw]
    mode = (os.environ.get("LLM_GLM_AUTH") or "auto").strip().lower()
    if mode == "raw":
        return [raw]
    cached = _GLM_AUTH_CACHE.get(_key_fingerprint(key))
    if mode == "jwt":
        return [("jwt", _hdr(_glm_jwt(key)))]
    # auto
    if cached == "jwt":
        return [("jwt", _hdr(_glm_jwt(key))), raw]
    return [raw, ("jwt", _hdr(_glm_jwt(key)))]


def _error_signal(resp: Any) -> str:
    """从错误响应体提取降级判断依据（只用于分类，不参与日志输出）。"""
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - 非 JSON 错误体
        return str(getattr(resp, "text", "") or "")[:400].lower()
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return " ".join(str(err.get(k, "")) for k in ("code", "message", "param", "type")).lower()
    return str(body)[:400].lower()


def _adaptation_steps() -> list[tuple[str, str, Any, Any]]:
    """降级阶梯：(signal 名, 动作描述, 是否适用, 执行动作)。

    顺序即优先级，每步只改一个字段，靠 state 里的标记保证不重复执行。
    """
    def _has_temperature(sig: str, st: dict[str, Any]) -> bool:
        return "temperature" in sig

    return [
        ("temperature", "temperature->1",
         lambda sig, st: _has_temperature(sig, st) and st["temperature"] not in (None, 1.0),
         lambda st: st.__setitem__("temperature", 1.0)),
        ("temperature", "drop temperature",
         lambda sig, st: _has_temperature(sig, st) and st["temperature"] is not None,
         lambda st: st.__setitem__("temperature", None)),
        ("response_format", "drop response_format",
         lambda sig, st: any(t in sig for t in ("response_format", "json_object", "json mode"))
                          and st["response_format"],
         lambda st: st.__setitem__("response_format", False)),
        ("max_tokens", "max_tokens->max_completion_tokens",
         lambda sig, st: ("max_tokens" in sig or "max_completion_tokens" in sig)
                          and st["token_field"] == "max_tokens",
         lambda st: st.__setitem__("token_field", "max_completion_tokens")),
    ]


def _payload_from_state(model: str, messages: list[dict[str, str]],
                        budget: int, st: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {"model": model}
    if st["response_format"]:
        payload["messages"] = messages
    else:
        # 厂商不支持 json_object 时，退化为纯 prompt 约束。
        softened = [dict(m) for m in messages]
        softened[0]["content"] = softened[0]["content"] + JSON_ONLY_SUFFIX
        payload["messages"] = softened
    if st["temperature"] is not None:
        payload["temperature"] = st["temperature"]
    payload[st["token_field"]] = budget
    if st["response_format"]:
        payload["response_format"] = {"type": "json_object"}
    effort = os.environ.get("LLM_REASONING_EFFORT")
    if effort:
        # 默认不发：各家 supportedEfforts 不一致（有的只有 low/high/max，
        # 有的多 medium/xhigh），猜值必 400；且 onlyReasoning 模型发了也关不掉思考。
        payload["reasoning_effort"] = effort
    return payload


def chat(messages: list[dict[str, str]], *, max_tokens: int | None = None,
         temperature: float | None = None, timeout: float | None = None,
         retries: int = 1, provider: str | None = None) -> dict[str, Any]:
    cfg = provider_config(provider)
    key = cfg["key"]
    if not key:
        raise LLMError("%s not set (provider=%s)" % (cfg["key_env"], cfg["name"]))
    try:
        import httpx
    except ImportError as exc:  # pragma: no cover
        raise LLMError("httpx not installed") from exc

    budget = max_tokens if max_tokens is not None else int(
        os.environ.get("LLM_MAX_TOKENS") or MAX_TOKENS_DEFAULT
    )
    deadline = timeout if timeout is not None else float(
        os.environ.get("LLM_TIMEOUT") or TIMEOUT_DEFAULT
    )
    # 部分模型（如 kimi-k3.1-pro）只允许 temperature=1，
    # 默认值走环境变量覆盖；不设置时仍是 0.0，向后兼容。
    temp = temperature if temperature is not None else float(
        os.environ.get("LLM_TEMPERATURE") or 0.0
    )

    adapt_enabled = os.environ.get("LLM_ADAPTATIONS", "1") != "0"
    max_adapt = int(os.environ.get("LLM_MAX_ADAPTATIONS") or MAX_ADAPTATIONS_DEFAULT)
    trunc_retry = os.environ.get("LLM_TRUNCATION_RETRY") == "1"

    state: dict[str, Any] = {
        "temperature": temp,
        # 手动开关优先于自动降级：显式设置时直接按用户意愿起始。
        "response_format": os.environ.get("LLM_NO_RESPONSE_FORMAT") != "1",
        "token_field": "max_tokens",
    }
    adaptations: list[dict[str, Any]] = []
    variants = _auth_variants(cfg)
    auth_idx = 0
    truncated_once = False
    rate_limited = 0
    last_error = "no attempt"

    # 上界 = 降级步数 + 鉴权候选数 + 限流重试数 + 一次截断重试，绝不无限循环
    for _ in range(max_adapt + len(variants) + RATE_LIMIT_RETRIES + 2):
        auth_name, headers = variants[auth_idx]
        payload = _payload_from_state(cfg["model"], messages, budget, state)
        try:
            resp = httpx.post(cfg["url"], headers=headers, json=payload, timeout=deadline)
        except Exception as exc:  # noqa: BLE001 - 网络层异常
            last_error = "%s: %s" % (type(exc).__name__, str(exc)[:200])
            if retries > 0:
                retries -= 1
                time.sleep(1.0)
                continue
            raise LLMError("LLM call failed: " + last_error) from exc

        if resp.status_code == 200:
            body = resp.json()
            choice = (body.get("choices") or [{}])[0] or {}
            message = choice.get("message") or {}
            content = message.get("content")
            finish_reason = choice.get("finish_reason")
            reasoning_chars = len(message.get("reasoning_content") or "")
            if finish_reason == "length":
                # 与"返回的不是 JSON"区分开：这是预算被思考吃满，不是模型不会做。
                detail = ("truncated: finish_reason=length max_tokens=%d "
                          "reasoning_chars=%d content_len=%d"
                          % (budget, reasoning_chars, len(content or "")))
                if trunc_retry and not truncated_once:
                    truncated_once = True
                    budget *= 2
                    adaptations.append({"step": len(adaptations) + 1, "signal": "finish_reason=length",
                                        "action": "max_tokens*2=%d" % budget})
                    continue
                raise LLMError(detail)
            _GLM_AUTH_CACHE[_key_fingerprint(key)] = auth_name
            return {
                "content": content,
                "usage": body.get("usage"),
                "model": body.get("model") or cfg["model"],
                "provider": cfg["name"],
                "finish_reason": finish_reason,
                "reasoning_chars": reasoning_chars,
                "adaptations": adaptations,
                "endpoint_used": cfg["url"],
            }

        # 401/403：智谱可能是 raw vs JWT 的差异，换下一个鉴权候选
        if resp.status_code in (401, 403) and auth_idx + 1 < len(variants):
            auth_idx += 1
            continue

        # 429：指数退避，最多 3 次
        if resp.status_code == 429 and rate_limited < RATE_LIMIT_RETRIES:
            rate_limited += 1
            time.sleep(2 ** (rate_limited - 1))
            continue

        # 400：按阶梯自动退让
        if resp.status_code == 400 and adapt_enabled and len(adaptations) < max_adapt:
            signal = _error_signal(resp)
            applied = False
            for name, action, applies, apply in _adaptation_steps():
                if applies(signal, state):
                    apply(state)
                    adaptations.append({"step": len(adaptations) + 1, "http": 400,
                                        "signal": name, "action": action})
                    applied = True
                    break
            if applied:
                continue

        last_error = "HTTP %s: %s" % (resp.status_code, resp.text[:300])
        raise LLMError("LLM call failed: " + last_error)

    raise LLMError("LLM call failed after adaptations: " + last_error)


def build_netlist_context(net_map: dict[str, set[tuple[str, str, str]]],
                          *, max_nets: int | None = None,
                          focus: tuple[str, ...] | list[str] = ()) -> dict[str, Any]:
    """压缩网表上下文，控制 prompt 体积。

    focus 命中的网络优先进入窗口，避免真实工程里 SDA/SCL 这类字母序靠后的
    网络被截断掉；剩余名额再按名字顺序补齐。
    """
    cap = max_nets if max_nets is not None else int(
        os.environ.get("LLM_MAX_NETS") or MAX_NETS_DEFAULT
    )
    designators = sorted({d for eps in net_map.values() for (d, _, _) in eps})
    names = sorted(net_map)
    tokens = [str(t).lower() for t in focus if str(t)]
    focused = [n for n in names if any(t in n.lower() for t in tokens)] if tokens else []

    ordered: list[str] = []
    seen: set[str] = set()
    for name in focused[:cap]:
        ordered.append(name)
        seen.add(name)
    for name in names:
        if len(ordered) >= cap:
            break
        if name not in seen:
            ordered.append(name)
            seen.add(name)

    nets = []
    for name in ordered:
        eps = net_map[name]
        nets.append({
            "name": name,
            "endpoint_count": len(eps),
            "refs": sorted({d for (d, _, _) in eps}),
        })
    return {
        "designators": designators,
        "net_count": len(net_map),
        "nets": nets,
        "focus_tokens": tokens,
        "focus_nets": focused[:cap],
        "truncated": len(ordered) < len(names),
    }


def validate_contract(obj: Any, net_map: dict[str, set[tuple[str, str, str]]],
                      text: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise LLMError("contract must be a JSON object")
    required = ("intent", "is_layout_only", "modules", "scope_nets",
                "scope_refs", "locked_nets", "assertions")
    missing = [k for k in required if k not in obj]
    if missing:
        raise LLMError("contract missing keys: " + ",".join(missing))
    if str(obj["intent"]) != text:
        raise LLMError("contract intent does not echo input text")
    if not isinstance(obj["is_layout_only"], bool):
        raise LLMError("is_layout_only must be boolean")
    for k in ("modules", "scope_nets", "scope_refs", "locked_nets", "assertions"):
        if not isinstance(obj[k], list):
            raise LLMError(k + " must be a list")
    known_nets = set(net_map)
    known_refs = {d for eps in net_map.values() for (d, _, _) in eps}
    bad_nets = [n for n in obj["locked_nets"] if n not in known_nets]
    if bad_nets:
        raise LLMError("locked_nets invents unknown nets: " + repr(bad_nets[:5]))
    bad_refs = [r for r in obj["scope_refs"] if r not in known_refs]
    if bad_refs:
        raise LLMError("scope_refs invents unknown refs: " + repr(bad_refs[:5]))
    if obj["is_layout_only"]:
        types = {a.get("type") for a in obj["assertions"] if isinstance(a, dict)}
        if "netlist_equivalent" not in types:
            raise LLMError("layout-only intent must assert netlist_equivalent")
    rationale = str(obj.get("rationale", ""))
    if len(rationale) > 200:
        raise LLMError("rationale too long")
    return obj


def derive_contract_fields(compiled: dict[str, Any], context: dict[str, Any],
                           net_map: dict[str, set[tuple[str, str, str]]]) -> dict[str, Any]:
    """补全"机械可推导"的契约字段，把枚举负担从模型身上拿掉。

    动机：布局类改动必须锁定全部网络，这是**从网表直接可算的事实**，
    不该让模型逐个抄写（上一轮实测某模型在 reasoning 里逐条数网络，极易漏）。
    本项目面向通用/非顶尖模型，这类机械劳动必须交给代码。

    严格条件（只补不猜，不放宽语义判断）：
    - 仅 `is_layout_only is True` 时生效；
    - 仅当模型给出的 locked_nets 是上下文网络的子集（说明它没发明网络名）；
    - 语义判断（is_layout_only / scope_refs / modules / assertions）仍必须由模型给出。
    """
    if not compiled.get("is_layout_only"):
        return compiled
    context_nets = {n["name"] for n in context.get("nets", [])}
    if not context_nets:
        return compiled
    given = {str(n) for n in compiled.get("locked_nets") or []}
    if not given.issubset(context_nets):
        return compiled  # 含发明网络名，交由 validate_contract 报错，不掩盖
    if given != context_nets:
        compiled["locked_nets"] = sorted(context_nets)
        derived = list(compiled.get("derived_fields") or [])
        if "locked_nets" not in derived:
            derived.append("locked_nets")
        compiled["derived_fields"] = derived
    return compiled


SYSTEM_PROMPT = """你是硬件原理图改版意图编译器。只输出一个 JSON 对象，不要 Markdown 代码块。
契约字段（全部必填）：
{
  "intent": "原样回显用户意图文本",
  "is_layout_only": true/false,
  "modules": ["模块名"],
  "scope_nets": ["网络名"],
  "scope_refs": ["位号"],
  "locked_nets": ["网络名"],
  "assertions": [{"type":"net_unchanged|scope_only|netlist_equivalent","rule":"说明"}],
  "rationale": "不超过200字的理由"
}
硬规则：
1. 只能使用上下文中出现的位号与网络名，禁止发明。
2. 布局类意图（聚拢/整理/移动/重排/优化布局/不要改连接）时 is_layout_only=true，
   assertions 必须含 netlist_equivalent。
3. locked_nets 是改版前后成员集合必须保持不变的网络。你只需列出确定要锁定的网络，
   不必抄写全部网络名——布局类情形下系统会自动补全为上下文中的全部网络。
4. scope_refs 是允许移动的元件位号；布局类可为 subsets，但不能包含不存在的位号。
"""


def compile_intent_llm(text: str, net_map: dict[str, set[tuple[str, str, str]]]
                       ) -> tuple[dict[str, Any], dict[str, Any]]:
    context = build_netlist_context(net_map, focus=focus_keywords(text))
    user_prompt = (
        "用户意图：\n" + text + "\n\n网表上下文（JSON）：\n"
        + json.dumps(context, ensure_ascii=False)
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    started = time.perf_counter()
    result = chat(messages)
    latency = int((time.perf_counter() - started) * 1000)
    raw = result["content"]
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LLMError("LLM response is not JSON: %s" % exc) from exc
    compiled = validate_contract(parsed, net_map, text)
    # 校验通过后再补机械字段；含发明网络名的情形已在上面被拒。
    compiled = derive_contract_fields(compiled, context, net_map)
    compiled["source"] = "llm"
    compiled["fallback_reason"] = None
    evidence = {
        "provider": result.get("provider") or provider_name(),
        "model": result["model"],
        "api_version": "openai-compatible-chat-completions",
        "endpoint": result.get("endpoint_used") or provider_config()["url"],
        "timestamp": now_iso(),
        "success": True,
        "mode": "llm",
        "fallback_reason": None,
        "latency_ms": latency,
        "usage": result.get("usage"),
        "prompt": messages,
        "response_raw": raw,
        "compiled": compiled,
        # 能力与兼容性诊断：截断与否、思考消耗多少、为跑通做了哪些适配
        "finish_reason": result.get("finish_reason"),
        "reasoning_chars": result.get("reasoning_chars"),
        "adaptations": result.get("adaptations") or [],
        "derived_fields": compiled.get("derived_fields") or [],
        # 证明 SDA/SCL 等意图点名网络确实进入了本次调用上下文。
        "context_summary": {
            "net_count": context["net_count"],
            "included_nets": len(context["nets"]),
            "focus_tokens": context["focus_tokens"],
            "focus_nets": context["focus_nets"],
            "truncated": context["truncated"],
        },
    }
    return compiled, evidence


def write_evidence(path: str | Path, evidence: dict[str, Any]) -> None:
    """白名单写出，确保 key / Authorization 永不进入证据。"""
    clean = {k: evidence.get(k) for k in EVIDENCE_FIELDS}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
