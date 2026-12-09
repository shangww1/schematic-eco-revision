# -*- coding: utf-8 -*-
"""LLM 意图编译器（DeepSeek，OpenAI 兼容 REST）。

安全约束：
- API key 只从环境变量 DEEPSEEK_API_KEY 读取，绝不写入项目文件或证据。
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
MODEL_DEFAULT = "deepseek-chat"
EVIDENCE_FIELDS = (
    "provider", "model", "api_version", "endpoint", "timestamp", "success",
    "mode", "fallback_reason", "latency_ms", "usage", "prompt", "response_raw",
    "compiled",
)


class LLMError(RuntimeError):
    pass


def api_key() -> str | None:
    return os.environ.get("DEEPSEEK_API_KEY") or None


def api_url() -> str:
    return os.environ.get("DEEPSEEK_API_URL") or API_URL_DEFAULT


def model_name() -> str:
    return os.environ.get("DEEPSEEK_MODEL") or MODEL_DEFAULT


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def chat(messages: list[dict[str, str]], *, max_tokens: int = 1200,
         temperature: float = 0.0, timeout: float = 30.0,
         retries: int = 1) -> dict[str, Any]:
    key = api_key()
    if not key:
        raise LLMError("DEEPSEEK_API_KEY not set")
    try:
        import httpx
    except ImportError as exc:  # pragma: no cover
        raise LLMError("httpx not installed") from exc

    payload = {
        "model": model_name(),
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = httpx.post(
                api_url(),
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                json=payload,
                timeout=timeout,
            )
            if resp.status_code != 200:
                raise LLMError("HTTP %s: %s" % (resp.status_code, resp.text[:300]))
            body = resp.json()
            content = body["choices"][0]["message"]["content"]
            return {
                "content": content,
                "usage": body.get("usage"),
                "model": body.get("model") or model_name(),
            }
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < retries:
                time.sleep(1.0)
    raise LLMError("LLM call failed: %s" % (str(last)[:300],))


def build_netlist_context(net_map: dict[str, set[tuple[str, str, str]]],
                          *, max_nets: int = 40) -> dict[str, Any]:
    """压缩网表上下文，控制 prompt 体积。"""
    designators = sorted({d for eps in net_map.values() for (d, _, _) in eps})
    nets = []
    for name in sorted(net_map)[:max_nets]:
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
        "truncated": len(net_map) > max_nets,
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
    context = build_netlist_context(net_map)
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
        "provider": "deepseek",
        "model": result["model"],
        "api_version": "openai-compatible-chat-completions",
        "endpoint": api_url(),
        "timestamp": now_iso(),
        "success": True,
        "mode": "llm",
        "fallback_reason": None,
        "latency_ms": latency,
        "usage": result.get("usage"),
        "prompt": messages,
        "response_raw": raw,
        "compiled": compiled,
    }
    return compiled, evidence


def write_evidence(path: str | Path, evidence: dict[str, Any]) -> None:
    """白名单写出，确保 key / Authorization 永不进入证据。"""
    clean = {k: evidence.get(k) for k in EVIDENCE_FIELDS}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
