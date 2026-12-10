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
PROVIDER_PRESETS: dict[str, tuple[str, str, str, str, str]] = {
    "deepseek": ("DEEPSEEK_API_KEY", "DEEPSEEK_API_URL", "DEEPSEEK_MODEL",
                 "https://api.deepseek.com/chat/completions", "deepseek-flash"),
    # 火山方舟 Ark（豆包）：endpoint 为用户自建推理接入点，格式固定
    "ark": ("ARK_API_KEY", "ARK_BASE_URL", "ARK_MODEL",
            "https://ark.cn-beijing.volces.com/api/v3/chat/completions", "doubao-seed-1-6"),
    # 以下为常见 OpenAI 兼容端点；model 名由环境变量覆盖，不预设以免写死过时版本。
    "qwen": ("QWEN_API_KEY", "QWEN_BASE_URL", "QWEN_MODEL",
             "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions", "qwen-plus"),
    "kimi": ("KIMI_API_KEY", "KIMI_BASE_URL", "KIMI_MODEL",
             "https://api.moonshot.cn/v1/chat/completions", "moonshot-v1-8k"),
    "zhipu": ("ZHIPU_API_KEY", "ZHIPU_BASE_URL", "ZHIPU_MODEL",
              "https://open.bigmodel.cn/api/paas/v4/chat/completions", "glm-4"),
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
    url = (os.environ.get("LLM_BASE_URL") or os.environ.get(url_env)
           or (os.environ.get("DEEPSEEK_API_URL") if name == "deepseek" else None)
           or default_url)
    model = (os.environ.get("LLM_MODEL") or os.environ.get(model_env)
             or (os.environ.get("DEEPSEEK_MODEL") if name == "deepseek" else None)
             or default_model)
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


def chat(messages: list[dict[str, str]], *, max_tokens: int | None = None,
         temperature: float = 0.0, timeout: float | None = None,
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
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": budget,
        "response_format": {"type": "json_object"},
    }
    # 有些厂商不支持 response_format=json_object；失败时降级为纯 prompt 约束。
    response_format_supported = os.environ.get("LLM_NO_RESPONSE_FORMAT") != "1"
    if not response_format_supported:
        payload.pop("response_format", None)
        payload["messages"] = [dict(m) for m in messages]
        payload["messages"][0]["content"] += (
            "\n\n只输出一个 JSON 对象，不要 Markdown 代码块，不要任何额外文字。"
        )
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = httpx.post(
                cfg["url"],
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                json=payload,
                timeout=deadline,
            )
            if resp.status_code != 200:
                raise LLMError("HTTP %s: %s" % (resp.status_code, resp.text[:300]))
            body = resp.json()
            content = body["choices"][0]["message"]["content"]
            return {
                "content": content,
                "usage": body.get("usage"),
                "model": body.get("model") or cfg["model"],
                "provider": cfg["name"],
            }
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < retries:
                time.sleep(1.0)
    raise LLMError("LLM call failed: %s" % (str(last)[:300],))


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
   locked_nets 必须覆盖上下文中全部网络，assertions 必须含 netlist_equivalent。
3. locked_nets 是改版前后成员集合必须保持不变的网络。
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
    compiled["source"] = "llm"
    compiled["fallback_reason"] = None
    evidence = {
        "provider": result.get("provider") or provider_name(),
        "model": result["model"],
        "api_version": "openai-compatible-chat-completions",
        "endpoint": provider_config()["url"],
        "timestamp": now_iso(),
        "success": True,
        "mode": "llm",
        "fallback_reason": None,
        "latency_ms": latency,
        "usage": result.get("usage"),
        "prompt": messages,
        "response_raw": raw,
        "compiled": compiled,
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
