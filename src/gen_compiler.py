# -*- coding: utf-8 -*-
"""生成式意图编译器：防编造器件 + 混合搜库策略。

核心铁律
--------
模型**不许自报 LCSC 直接落地**。它只能给出 `want`（器件意图文本）与可选提示料号；
`verification` / `selectionMode` / `uuid` / `libraryUuid` 等落地字段全部由代码回填。

混合策略：
    自由选 → 系统库真实搜库校验 → 失败回退已验证候选池 → 按池 LCSC 再复验 → 仍失败则 REJECT。

职责边界
--------
本模块只做**契约级**校验（计划自洽 + 防编造）。
A1/A2/B/C 三层护栏（`src/gen_guards.py`）只能在电路放置后执行——编译时尚无 after 网表。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
GEN_SCHEMA_PATH = ROOT / "rules" / "gen-schema.json"
POOL_PATH = ROOT / "rules" / "device-pool.json"
RESOLVE_SCRIPT = ROOT / "scripts" / "resolve_devices.js"

GEN_EVIDENCE_DIR = ROOT / "evidence" / "generation" / "compiler"
GEN_EVIDENCE_PATH = GEN_EVIDENCE_DIR / "llm_call.json"
GEN_FALLBACK_EVIDENCE_PATH = GEN_EVIDENCE_DIR / "llm_call_fallback.json"
CANONICAL_EVIDENCE = ROOT / "evidence" / "llm_call.json"

Resolver = Callable[[list[dict[str, str]]], list[dict[str, Any]]]

GEN_SYSTEM_PROMPT = """你是硬件原理图「生成式设计」意图编译器。只输出一个 JSON 对象，不要 Markdown 代码块。

与改版任务不同：你**可以**提出新的位号和网络名，但必须全部在 newRefs / newNets 中声明。

硬性规则：
1. devices[] 只能写 key / want（器件意图，如 "0603 10k resistor"）/ designator / role。
2. 你可以写 lcsc 作为"提示"，但它**不会被直接采信**——器件必须经真实搜库校验，
   且搜到的器件名要与 want 的型号一致。verification / selectionMode / uuid /
   libraryUuid / source / verdict 等落地字段一律由代码回填，禁止自行填写。
3. attach[] 的 net 必须是已有网络名，或本契约 newNets 中声明的名字。
4. newNets[] 的 name 不得与已有网络重名；每个新网的 members 至少要能展开成 2 个物理端点。
5. 新增元件的每个物理引脚必须落网，或在 ncPlan 中显式声明为 NC。
6. intent 必须原样回显用户输入；rationale 不超过 200 字。

输出结构：
{
  "schema": "gen/1",
  "intent": "<原样回显>",
  "devices": [{"key":"...", "want":"...", "designator":"U9", "role":"sensor"}],
  "newRefs": ["U9", "R30"],
  "attach": [{"ref":"U9", "pin":"1", "net":"IMU_SCL"}],
  "newNets": [{"name":"TH_ALERT", "members":[{"ref":"U9","pin":"5"},{"ref":"R30","pin":"1"}]}],
  "ncPlan": [{"designator":"U9", "pins":["3","6"]}],
  "rationale": "<200字内>"
}
"""


# ---------------------------------------------------------------------------
# 型号 token 与器件名一致性
# ---------------------------------------------------------------------------
_MODEL_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_-]*\b")

# 含数字但不是型号的通用词。不排除的话，want="SHTC3 I2C ..." 里的 i2c
# 会命中 "SHT30 I2C ..." / "AHT20 I2C ..." / "ADS1115 I2C ADC"，
# 等于把「防编造」变成「防君子」——已实测复现，故必须排除。
_GENERIC_TOKENS = {"i2c", "i2s", "rs232", "rs485", "rs422",
                   "sot23", "sot223", "to252", "to263"}

# 池兜底匹配时要跳过的泛类词：category/tags 里的通用描述，
# 否则任何含 "sensor" 的 want 都会先撞上池里排在前面的器件。
_GENERIC_TAGS = {"sensor", "temperature", "humidity", "i2c", "adc", "imu",
                 "motion", "pressure", "resistor", "capacitor"}


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def model_tokens(text: str) -> set[str]:
    """提取型号 token：≥2 字母 + ≥1 数字，并排除通用总线/封装词。"""
    out: set[str] = set()
    for raw in _MODEL_RE.findall(str(text or "")):
        n = _norm(raw)
        if (len(n) >= 3 and sum(c.isalpha() for c in n) >= 2
                and any(c.isdigit() for c in n) and n not in _GENERIC_TOKENS):
            out.add(n)
    return out


def name_matches(want: str, resolved_name: str) -> bool:
    """want 提不出型号 token 时放行（交给 hint / 池校验）；否则至少命中一个 token。

    这是 hint 缺失时的唯一防线：LLM 路径按设计不输出 lcsc，
    若这里不校验，模糊搜索的任意首个结果都会被当成「已验证器件」。
    """
    want_tokens = model_tokens(want)
    if not want_tokens:
        return True
    name_tokens = model_tokens(resolved_name)
    name_norm = _norm(resolved_name)
    return any(t in name_tokens or (len(t) >= 4 and t in name_norm)
               for t in want_tokens)


# ---------------------------------------------------------------------------
# 候选池
# ---------------------------------------------------------------------------
def load_pool(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else POOL_PATH
    if not target.is_file():
        raise FileNotFoundError(target)
    pool = json.loads(target.read_text(encoding="utf-8"))
    if pool.get("schema") != "device-pool/1":
        raise ValueError("bad device-pool schema")
    return pool


def _pool_lookup(pool: dict[str, Any], want: str, hint: str | None) -> dict[str, Any] | None:
    """四级优先级：料号 → query/resolvedName 整串 → 型号 token → 泛类兜底。

    旧实现是「池 token ⊂ want」，want 里只要出现 "sensor" 就会先撞上
    池里靠前的 MPU-6500，实测 want="SHTC3 I2C temperature humidity sensor"
    无 hint 时返回 C50278 而非 C9900176667。
    """
    devices = pool.get("devices", [])
    # ① 料号精确
    if hint:
        hit = next((d for d in devices if str(d.get("lcsc")) == str(hint)), None)
        if hit:
            return hit
    want_norm, want_tokens = _norm(want), model_tokens(want)
    # ② query / resolvedName 整串归一化包含（不用短 value，避免 "10K" 误命中）
    for d in devices:
        for field in ("query", "resolvedName"):
            v = _norm(d.get(field))
            if v and v in want_norm:
                return d
    # ③ 型号 token 命中
    for d in devices:
        text = " ".join([str(d.get("value", "")), str(d.get("resolvedName", "")),
                         str(d.get("query", "")), " ".join(d.get("tags", []))])
        if want_tokens & model_tokens(text):
            return d
    # ④ 泛类兜底（category 与 tags 都必须排除泛类词）
    # 旧缺陷：只过滤了 tags，没过滤 category。C50278 的 category="sensor" 因此
    # 命中 want 里的 "sensor"，把 25 脚 MPU-6500 当成 4 脚温湿度传感器返回，
    # 且 verified=True——防编造防线被自己的兜底绕过（真实闭环实测踩到）。
    for d in devices:
        raw = [str(d.get("category", ""))] + [str(t) for t in d.get("tags", [])]
        tokens = [t for t in raw
                  if len(t) >= 4 and t.lower() not in _GENERIC_TAGS]
        if any(_norm(t) in want_norm for t in tokens if t):
            return d
    return None



# ---------------------------------------------------------------------------
# 真实搜库 resolver（Node 探针封装）
# ---------------------------------------------------------------------------
def node_resolver(*, cli: str | Path | None = None, timeout: int = 300) -> Resolver:
    """返回注入式 resolver；内部用 Node 探针一次批量搜库。"""
    from project_paths import cli_exe

    bin_path = str(cli) if cli is not None else str(cli_exe())

    def _resolve(requests: list[dict[str, str]]) -> list[dict[str, Any]]:
        with tempfile.TemporaryDirectory(prefix="gen-resolve-") as tmp:
            req_file = Path(tmp) / "requests.json"
            out_file = Path(tmp) / "out.json"
            req_file.write_text(json.dumps(requests, ensure_ascii=False) + "\n", encoding="utf-8")
            cmd = ["node", str(RESOLVE_SCRIPT), "--cli", bin_path,
                   "--requests", str(req_file), "--out", str(out_file),
                   "--timeout", str(timeout * 1000)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            if not out_file.is_file():
                raise RuntimeError("resolve_devices.js 未产出结果: %s / %s"
                                   % (proc.stdout[:400], proc.stderr[:400]))
            data = json.loads(out_file.read_text(encoding="utf-8"))
            return data.get("candidates", [])

    return _resolve


# ---------------------------------------------------------------------------
# 防编造核心：注入式器件选择
# ---------------------------------------------------------------------------
def select_devices(
    plan: dict[str, Any],
    resolver: Resolver,
    pool: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """自由选 → 真实搜库 → 失败回退池并复验；返回带 verification 的器件列表。

    resolver 是注入的，离线测试可用 fake；在线由 node_resolver() 提供。
    """
    devices = plan.get("devices", [])
    if not devices:
        raise ValueError("plan.devices 不能为空")

    requests = []
    for d in devices:
        req = {"key": str(d["key"]), "name": str(d.get("want", ""))}
        if d.get("lcsc"):
            req["lcsc"] = str(d["lcsc"])
        requests.append(req)

    first = {str(r.get("key")): r for r in resolver(requests)}

    def _ok(result: dict[str, Any] | None, hint: str | None, want: str) -> bool:
        if not result or result.get("error"):
            return False
        if not (result.get("uuid") and result.get("libraryUuid") and result.get("supplierId")):
            return False
        if hint and str(result.get("supplierId")) != str(hint):
            return False
        # hint 缺失时（LLM 路径的常态）名字一致性是唯一防线，不能省。
        return name_matches(want, str(result.get("name", "")))

    verified_devices: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []
    fallback_requests: list[dict[str, str]] = []
    fallback_meta: dict[str, dict[str, Any]] = {}

    for d in devices:
        key = str(d["key"])
        hint = str(d["lcsc"]) if d.get("lcsc") else None
        result = first.get(key)
        if _ok(result, hint, str(d.get("want", ""))):
            v = {
                "verified": True,
                "source": "resolver",
                "supplierId": str(result["supplierId"]),
                "name": str(result.get("name", "")),
                "symbolName": str(result.get("symbolName", "")),
                "footprintName": str(result.get("footprintName", "")),
                "pinCount": int(result.get("pinCount", 0)),
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            verified_devices.append({**d, "verification": v})
            details.append({"key": key, "source": "resolver", "verified": True})
            continue

        candidate = _pool_lookup(pool or {}, str(d.get("want", "")), hint)
        if candidate is None:
            verified_devices.append({**d, "verification": None})
            details.append({"key": key, "source": "pool", "verified": False,
                            "reason": "no pool candidate"})
            continue
        lcsc = str(candidate["lcsc"])
        fallback_requests.append({"key": key, "lcsc": lcsc, "name": str(candidate.get("query", ""))})
        fallback_meta[key] = candidate

    second: dict[str, Any] = {}
    if fallback_requests:
        second = {str(r.get("key")): r for r in resolver(fallback_requests)}
        done = {d["key"] for d in verified_devices}
        for d in devices:
            key = str(d["key"])
            if key in done:
                continue
            candidate = fallback_meta.get(key)
            if candidate is None:
                continue
            result = second.get(key)
            # 复验要确认「再解析出的就是该候选型号」，故比对候选身份而非原始 want。
            candidate_identity = str(
                candidate.get("resolvedName") or candidate.get("query") or d.get("want", ""))
            if not _ok(result, str(candidate["lcsc"]), candidate_identity):
                verified_devices.append({**d, "verification": None})
                details.append({"key": key, "source": "pool", "verified": False,
                                "reason": "pool re-resolve failed"})
                continue
            v = {
                "verified": True,
                "source": "pool",
                "supplierId": str(result["supplierId"]),
                "name": str(result.get("name", "")),
                "symbolName": str(result.get("symbolName", "")),
                "footprintName": str(result.get("footprintName", "")),
                "pinCount": int(result.get("pinCount", 0)),
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }
            verified_devices.append({**d, "verification": v})
            details.append({"key": key, "source": "pool", "verified": True})

    all_verified = all(d.get("verification") for d in verified_devices)
    return {
        "devices": verified_devices,
        "details": details,
        "allVerified": all_verified,
        "selectionMode": "free" if all(x["source"] == "resolver" for x in details) else "fallback",
        # 落盘用：两次搜库的请求与结果，供调用方做交叉校验与留证。
        "requests": requests,
        "resolved": first,
        "fallbackRequests": fallback_requests,
        "fallbackResolved": second,
    }


# ---------------------------------------------------------------------------
# 契约校验（编译阶段：计划自洽 + 防编造）
# ---------------------------------------------------------------------------
def validate_gen_contract(
    record: dict[str, Any],
    *,
    verified: dict[str, bool] | None = None,
    pool: dict[str, Any] | None = None,
    existing_nets: set[str] | None = None,
    existing_refs: set[str] | None = None,
) -> list[str]:
    from schema_check import GEN_SCHEMA_PATH, validate_record

    errors = validate_record(record, GEN_SCHEMA_PATH)
    known_nets = {str(n) for n in (existing_nets or set())}
    known_refs = {str(r) for r in (existing_refs or set())}

    devices = record.get("devices", [])
    new_refs = {str(x) for x in record.get("newRefs", [])}
    new_net_names = {str(n["name"]) for n in record.get("newNets", [])}

    if len(new_refs) != len(record.get("newRefs", [])):
        errors.append("newRefs: duplicate designators")
    clash = sorted(new_refs & known_refs)
    if clash:
        errors.append("newRefs: collides with existing refs: %s" % clash[:5])

    for d in devices:
        key = str(d.get("key", "?"))
        v = d.get("verification")
        if not isinstance(v, dict) or v.get("verified") is not True:
            errors.append("devices[%s]: not verified by resolver/pool" % key)
            continue
        hint = d.get("lcsc")
        if hint and str(hint) != str(v.get("supplierId")):
            errors.append("devices[%s]: lcsc hint != verified supplierId" % key)
        if verified is not None and not verified.get(key, False):
            errors.append("devices[%s]: not in verified set" % key)
        if str(d.get("designator")) not in new_refs:
            errors.append("devices[%s]: designator not declared in newRefs" % key)

    for name in sorted(new_net_names):
        if name in known_nets:
            errors.append("newNets: name collides with existing net: %s" % name)
    if len(new_net_names) != len(record.get("newNets", [])):
        errors.append("newNets: duplicate names")

    declared_nets = known_nets | new_net_names
    for a in record.get("attach", []):
        if str(a.get("net")) not in declared_nets:
            errors.append("attach: unknown net %s" % a.get("net"))
        if str(a.get("ref")) not in new_refs:
            errors.append("attach: ref %s not in newRefs" % a.get("ref"))

    for n in record.get("newNets", []):
        members = n.get("members", [])
        if len(members) < 2:
            errors.append("newNets[%s]: fewer than 2 seed members" % n.get("name"))
        for m in members:
            if str(m.get("ref")) not in new_refs:
                errors.append("newNets[%s]: member ref not declared" % n.get("name"))

    for nc in record.get("ncPlan", []):
        if str(nc.get("designator")) not in new_refs:
            errors.append("ncPlan: designator not in newRefs")
    return errors


# ---------------------------------------------------------------------------
# LLM 编译 / 确定性兜底
# ---------------------------------------------------------------------------
def _pool_brief(pool: dict[str, Any] | None) -> list[dict[str, Any]]:
    """给模型看的候选池清单（只列已由真实搜库验证过的字段）。

    为什么要给：模型不知道库里有什么，只能凭训练记忆写型号（如 SHT40），
    而实测库里没有 SHT40（搜 SHT40 返回的是 1 脚 DHT11）。把已验证候选
    摆到模型面前，它才能在选择空间内自主选型，而不是猜一个搜不到的型号。
    """
    out: list[dict[str, Any]] = []
    for d in (pool or {}).get("devices", []):
        if not d.get("verified"):
            continue
        out.append({
            "lcsc": d.get("lcsc"),
            "model": d.get("resolvedName") or d.get("value"),
            "category": d.get("category"),
            "pins": d.get("pinCount"),
            "footprint": d.get("footprintHint"),
            "match": d.get("query"),
        })
    return out


def compile_gen_llm(text: str, net_map: dict[str, Any],
                    pool: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    import time as _time
    from llm_client import chat

    refs = sorted({d for eps in net_map.values() for (d, _, _) in eps})
    context = {"nets": sorted(net_map.keys()), "refs": refs[:120],
               "truncatedRefs": max(0, len(refs) - 120)}
    user_msg = "用户构想：\n" + text
    candidates = _pool_brief(pool)
    if candidates:
        user_msg += ("\n\n可用候选器件（均已由系统库真实搜库验证；优先从中选型，"
                     "写 lcsc 可走精确命中）：\n"
                     + json.dumps(candidates, ensure_ascii=False))
    user_msg += "\n\n现有网络与位号（JSON）：\n" + json.dumps(context, ensure_ascii=False)
    messages = [
        {"role": "system", "content": GEN_SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]
    started = _time.perf_counter()
    result = chat(messages)
    latency = int((_time.perf_counter() - started) * 1000)
    raw = result.get("content", "")
    plan = json.loads(raw)
    evidence = {
        "provider": result.get("provider"),
        "model": result.get("model"),
        "api_version": "openai-compatible-chat-completions",
        "endpoint": result.get("endpoint"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "success": True,
        "mode": "llm",
        "latency_ms": latency,
        "usage": result.get("usage"),
        "prompt": messages,
        "response_raw": raw,
        "finish_reason": result.get("finish_reason"),
        "adaptations": result.get("adaptations"),
    }
    return plan, evidence


def _free_designator(prefix: str, used: set[str]) -> str:
    n = 90
    while "%s%d" % (prefix, n) in used:
        n += 1
    return "%s%d" % (prefix, n)


def compile_gen_rule(text: str, net_map: dict[str, Any],
                     pool: dict[str, Any] | None = None) -> dict[str, Any]:
    """确定性兜底：从池里选一个器件，造一个新网，其余引脚全 NC。"""
    pool = pool if pool is not None else load_pool()
    devices = pool.get("devices", [])
    if not devices:
        raise RuntimeError("device pool empty")

    text_l = (text or "").lower()
    want = None
    for d in devices:
        tokens = [str(d.get("query", "")), str(d.get("value", "")),
                  str(d.get("category", "")), " ".join(d.get("tags", []))]
        if any(t and t.lower() in text_l for t in tokens if t):
            want = d
            break
    if want is None:
        want = next((d for d in devices if d["lcsc"] == "C25804"), devices[0])

    used = {d for eps in net_map.values() for (d, _, _) in eps}
    ref = _free_designator(str(want.get("expectedDesignator", "U")), used)
    net = "GEN_NET_1"
    n = 2
    while net in net_map:
        n += 1
        net = "GEN_NET_%d" % n

    pins = [str(i) for i in range(1, max(2, int(want.get("pinCount", 2))) + 1)]
    return {
        "schema": "gen/1",
        "intent": text,
        "devices": [{"key": want["lcsc"], "want": str(want.get("query", "")),
                     "designator": ref, "role": str(want.get("category", "")),
                     "lcsc": want["lcsc"]}],
        "newRefs": [ref],
        "attach": [],
        "newNets": [{"name": net, "members": [{"ref": ref, "pin": pins[0]},
                                              {"ref": ref, "pin": pins[1]}]}],
        "ncPlan": [{"designator": ref, "pins": pins[2:]}],
        "rationale": "确定性兜底：使用已验证池器件，新网两端同器件，其余引脚 NC",
    }


# ---------------------------------------------------------------------------
# 编排入口
# ---------------------------------------------------------------------------
class LLMGenerationError(RuntimeError):
    """严格模式下 LLM 不可用/失败：禁止降级，由编排层 REJECT。

    为什么要有这个异常：行业实践中「高风险写入的降级必须能被审计」，
    而静默降级会让"到底有没有真用上模型"无从判断。严格模式下宁可 REJECT，
    也不产出 source=rule 的 COMMIT。
    """


def compile_gen_intent(
    text: str,
    net_map: dict[str, Any],
    *,
    resolver: Resolver | None = None,
    pool: dict[str, Any] | None = None,
    evidence_path: str | Path | None = None,
    allow_fallback: bool = True,
    selection_out: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """LLM-first 生成契约编译；失败走规则兜底；器件一律经真实搜库/池复验。

    allow_fallback=False 时不降级，LLM 不可用即抛 LLMGenerationError。
    selection_out 非空时回填 select_devices 的结果（含 requests/resolved），
    供调用方复用同一次搜库结果，避免重复搜库与"校验/放置不同源"。
    """
    from redact import redact

    pool = pool if pool is not None else load_pool()
    target = Path(evidence_path) if evidence_path is not None else GEN_EVIDENCE_PATH
    if target.resolve() == CANONICAL_EVIDENCE.resolve():
        raise ValueError("生成式证据不得写入 canonical evidence/llm_call.json")
    target.parent.mkdir(parents=True, exist_ok=True)

    enabled = os.environ.get("LLM_ENABLED", "1") != "0"
    plan: dict[str, Any]
    evidence: dict[str, Any]
    reason = None
    try:
        from llm_client import api_key

        if not enabled:
            raise RuntimeError("LLM_ENABLED=0")
        if not api_key():
            raise RuntimeError("no LLM api key")
        plan, evidence = compile_gen_llm(text, net_map, pool)
        evidence["compiled"] = redact(plan)
    except Exception as exc:  # noqa: BLE001
        reason = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        if not allow_fallback:
            # 严格模式：不降级、不写 _fallback.json，只留"为什么没跑成"的证据后抛错。
            strict_evidence = {
                "provider": None, "model": None,
                "api_version": "openai-compatible-chat-completions",
                "endpoint": None,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "success": False, "mode": "llm", "fallback_reason": reason,
                "latency_ms": 0, "usage": None, "prompt": None,
                "response_raw": None, "compiled": None,
                "intentSource": "llm",
            }
            from llm_client import write_evidence as _write_strict

            _write_strict(target, strict_evidence)
            raise LLMGenerationError(reason) from exc

        plan = compile_gen_rule(text, net_map, pool)
        evidence = {
            "provider": None, "model": None,
            "api_version": "openai-compatible-chat-completions",
            "endpoint": None,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "success": False, "mode": "fallback", "fallback_reason": reason,
            "latency_ms": 0, "usage": None, "prompt": None, "response_raw": None,
            "compiled": redact(plan),
        }
        fallback = target.with_name(target.stem + "_fallback.json")
        from llm_client import write_evidence

        write_evidence(fallback, evidence)

    # 剥离模型越权字段（防冒充 verification）
    for forbidden in ("verification", "selectionMode", "source", "verdict", "uuid", "libraryUuid"):
        plan.pop(forbidden, None)
        for d in plan.get("devices", []):
            if forbidden in ("uuid", "libraryUuid"):
                d.pop(forbidden, None)

    if resolver is None:
        raise ValueError("resolver 必须显式注入（离线用 fake，在线用 node_resolver()）")
    selected = select_devices(plan, resolver, pool)
    if selection_out is not None:
        # 同一次搜库结果对外暴露：调用方据此写 resolve.json 与 crossCheck 索引，
        # 保证"放置实际消费的器件"与"校验比对的器件"是同一份数据。
        selection_out.clear()
        selection_out.update(selected)

    record: dict[str, Any] = {
        "schema": "gen/1",
        "intent": text,
        "source": "rule" if reason else "llm",
        "devices": selected["devices"],
        "newRefs": plan.get("newRefs", []),
        "attach": plan.get("attach", []),
        "newNets": plan.get("newNets", []),
        "ncPlan": plan.get("ncPlan", []),
        "rationale": str(plan.get("rationale", ""))[:200],
        "selectionMode": selected["selectionMode"],
        "verification": {
            "verified": selected["allVerified"],
            "source": "resolver" if selected["selectionMode"] == "free" else "pool",
            "checkedAt": datetime.now(timezone.utc).isoformat(),
        },
        "verdict": "COMMIT",
    }
    if plan.get("targetPage"):
        record["targetPage"] = plan["targetPage"]
    if plan.get("placement"):
        record["placement"] = plan["placement"]

    errs = validate_gen_contract(
        record,
        verified={d["key"]: bool(d.get("verification")) for d in selected["devices"]},
        pool=pool,
        existing_nets=set(net_map.keys()),
        existing_refs={d for eps in net_map.values() for (d, _, _) in eps},
    )
    record["errors"] = errs
    record["verdict"] = "COMMIT" if not errs else "REJECT"
    record["evidencePath"] = str(target)
    if reason:
        record["fallback_reason"] = reason

    evidence["compiled"] = redact(record)
    evidence["success"] = bool(evidence.get("success")) and record["verdict"] == "COMMIT"
    # 意图来源必须落盘：否则"到底是不是模型驱动"无法从证据核验。
    evidence["intentSource"] = record["source"]
    from llm_client import write_evidence

    write_evidence(target, evidence)
    return record
