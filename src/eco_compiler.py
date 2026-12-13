# -*- coding: utf-8 -*-
"""Mode B（ECO）契约编译：把「换型意图」编译成受约束的 eco/1 变更记录。

与 gen_compiler 的分工（刻意不复用 compile_gen_intent）：

- `gen/1` 是「**新增**器件」：位号必须新分配、引脚全部重新落网；
- `eco/1` 是「**同站替换**」：位号不变、走线不动、只换器件身份。

两者对位号与走线的假设相反，混用会把已验证的 G18 路径拖下水。故独立成文件，
只复用纯函数（`load_pool` / `_pool_lookup` / `name_matches`）。

设计上的硬约束（来自真实教训）：

1. **LLM 只出骨架**：`reason` + `component_changes`（旧→新型号）。
2. **禁止 LLM 输出 pin_map 与任何引脚编号**。SHTC3 那次模型按 DFN 封装直觉把
   pin3 当 GND，接错了线——引脚映射必须由代码按真实库引脚名求。
3. 引脚判据用「引脚名语义」而非「电气类型」：实测所有器件的 `pins[].direction`
   都是 `Undefined`（见 evidence/eco/S0_FINDINGS.md §7），据此判电气匹配是
   无源之水。故 `basis` 字段如实标注为 `pin-name-semantic`。
"""
from __future__ import annotations

import json
from typing import Any

from gen_compiler import _norm, load_pool, name_matches  # noqa: F401

# 引脚名语义别名：把同义引脚名归一到同一个 token。
# 只收「电气角色等价」的映射，且每条都可由人复核（rules/eco-pin-rule.json 可覆盖）。
PIN_ALIAS: dict[str, str] = {
    "SCX": "SCL", "SCLK": "SCL", "SCL": "SCL",
    "SDX": "SDA", "SDI": "SDA", "SDA": "SDA",
    "VDD": "VDD", "VDDIO": "VDD", "3V3": "VDD", "VCC": "VDD", "VIN": "VDD",
    "VSS": "GND", "GND": "GND", "EP": "GND", "AGND": "GND", "DGND": "GND",
    "CS": "CS", "CSB": "CS", "CS-AUX": "CS",
    "INT1": "INT1", "INT2": "INT2",
}

# 无源件常见情况：引脚名就是 "1" / "2"，此时按引脚号直配
_NUMERIC_PIN_NAMES = {"1", "2", "3", "4", "5", "6", "7", "8",
                      "9", "10", "11", "12", "13", "14", "15", "16"}


def _pin_token(pin_name: str | None, pin_number: str | None = None) -> str:
    """把引脚名归一成可比较的语义 token。

    无源件的引脚名往往就是编号（"1"/"2"），此时退化为按编号匹配，
    否则 `1` 与 `1` 会被当成不同 token。
    """
    raw = str(pin_name or "").strip().upper()
    if not raw:
        return "#%s" % (pin_number or "")
    if raw in _NUMERIC_PIN_NAMES:
        return "#%s" % raw          # 编号式引脚名：用 #N 前缀区分于功能名
    return PIN_ALIAS.get(raw, raw)


def _load_pin_rule(path: str | None = None) -> dict[str, str]:
    """人工审定的引脚别名补充表；不存在则用内置 PIN_ALIAS。

    为什么允许覆盖：内置表只覆盖常见命名。遇到特殊器件时，人可以在
    rules/eco-pin-rule.json 里补一条并留下审阅痕迹，而不是让模型去猜。
    """
    from pathlib import Path

    p = Path(path) if path else Path(__file__).resolve().parent.parent / "rules" / "eco-pin-rule.json"
    table = dict(PIN_ALIAS)
    if p.is_file():
        try:
            extra = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(extra, dict):
                table.update({str(k).upper(): str(v).upper()
                              for k, v in extra.items()
                              if not str(k).startswith("_")})
        except (OSError, ValueError):
            pass
    return table


def auto_pin_map(
    old_pins: list[dict[str, Any]],
    new_pins: list[dict[str, Any]],
    old_pin_nets: dict[str, str],
    *,
    ref: str = "",
    alias: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """按真实库引脚名自动求引脚映射。

    参数
    ----
    old_pins / new_pins
        形如 `[{"pinNumber": "1", "pinName": "VDD", "direction": "Undefined"}]`，
        来自 `resolve`（真实搜库的符号几何）。
    old_pin_nets
        `{"1": "IMU_3V3", "2": "IMU_SCL", ...}`，老器件每个引脚当前所在的网络。
    ref
        该组引脚所属位号，写进每行，便于护栏对照实测网表逐条核验。
    alias
        引脚名别名表，缺省用 `PIN_ALIAS`。

    返回
    ----
    (rows, unresolved)
        rows 每条 `{ref, net, from, to, electrical_match, basis}`；
        unresolved 是**旧器件上已接线但找不到对应新引脚**的清单——
        非空即说明这次换型接不全，调用方必须 ROLLBACK，不许猜。
    """
    table = alias or PIN_ALIAS

    def tok(name: str | None, num: str | None) -> str:
        raw = str(name or "").strip().upper()
        if not raw:
            return "#%s" % (num or "")
        if raw in _NUMERIC_PIN_NAMES:
            return "#%s" % raw
        return table.get(raw, raw)

    # 新器件按语义 token 建索引；同 token 多脚时取编号最小的，避免歧义
    new_by_tok: dict[str, dict[str, Any]] = {}
    for p in new_pins:
        t = tok(p.get("pinName"), p.get("pinNumber"))
        cur = new_by_tok.get(t)
        if cur is None:
            new_by_tok[t] = p
        else:
            try:
                if int(str(p.get("pinNumber"))) < int(str(cur.get("pinNumber"))):
                    new_by_tok[t] = p
            except (TypeError, ValueError):
                pass

    rows: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for p in old_pins:
        num = str(p.get("pinNumber") or "")
        net = old_pin_nets.get(num)
        if not net:
            continue                      # 老器件上本就没接线的脚，不参与映射
        t = tok(p.get("pinName"), num)
        hit = new_by_tok.get(t)
        if hit is None:
            unresolved.append("%s:%s" % (num, p.get("pinName")))
            continue
        rows.append({
            "ref": ref,
            "net": net,
            "from": "%s(%s)" % (num, p.get("pinName") or ""),
            "to": str(hit.get("pinNumber") or ""),
            "electrical_match": _semantic_match(p, hit, t),
            "basis": "pin-name-semantic",
        })
    return rows, unresolved


def _semantic_match(old: dict[str, Any], new: dict[str, Any], token: str) -> bool:
    """引脚语义是否等价。

    优先级：
    1. 两侧都有真实电气类型（非 Undefined）→ 按类型判（这才是真电气匹配）
    2. 否则按归一后的引脚名 token 判（当前所有器件都走这条）
    """
    od = str(old.get("direction") or "Undefined")
    nd = str(new.get("direction") or "Undefined")
    if od != "Undefined" and nd != "Undefined":
        if od == nd:
            return True
        if {od, nd} <= {"IN", "OUT", "BI"}:
            return True
        return False
    # 电气类型缺失：只能按名字语义。token 相同即认为承担同一电气角色。
    return bool(token)


def _bom_delta_of(changes: list[dict[str, Any]]) -> tuple[int, int]:
    """按元件变更动作算 BOM 增减。

    replace 是「一件出、一件进」，所以 removed+1 / added+1——
    净件数虽不变，但 BOM 行是有变化的；写成 0/0 会让 G12 判定契约与实测不符。
    """
    removed = added = 0
    for c in changes:
        act = str(c.get("action") or "")
        if act == "replace":
            removed += 1
            added += 1
        elif act == "add":
            added += 1
        elif act == "remove":
            removed += 1
    return removed, added


def build_contract(
    case: str,
    reason: str,
    changes: list[dict[str, Any]],
    pin_map: list[dict[str, Any]],
    *,
    identity_preserved: bool = True,
    cost_note: str = "",
) -> dict[str, Any]:
    """组装 eco/1 契约骨架（net_changes / verification 先留空，由执行后回填）。"""
    bom_removed, bom_added = _bom_delta_of(changes)
    return {
        "schema": "eco/1",
        "case": case,
        "mode": "B",
        "reason": reason,
        "source_refs": sorted({str(c.get("ref")) for c in changes if c.get("ref")}),
        "identityPreserved": identity_preserved,
        "component_changes": changes,
        "pin_map": pin_map,
        "net_changes": {"removed": [], "added": [], "member_changed": []},
        "bom_delta": {"removed": bom_removed, "added": bom_added,
                      "cost_delta_note": cost_note},
        "verification": {
            "guard_pin": "FAIL",
            "diff_match": False,
            "sch_drc": "FAIL",
            "netcheck": "SKIP",
            "format_validate": "SKIP",
        },
        "verdict": "ROLLBACK",
    }


def validate_eco_contract(
    contract: dict[str, Any],
    *,
    schema_path: str | None = None,
) -> list[str]:
    """按 rules/eco-schema.json 校验；返回错误清单（空=通过）。

    额外加两条 schema 表达不了的业务规则：
    - `action=replace` 必须有 new_part 或 new_lcsc，否则等于没换；
    - `pin_map` 只要有一行 electrical_match=False，就不许 COMMIT。
    """
    from pathlib import Path

    errors: list[str] = []
    p = Path(schema_path) if schema_path else (
        Path(__file__).resolve().parent.parent / "rules" / "eco-schema.json")
    try:
        import jsonschema
    except ImportError:  # pragma: no cover
        jsonschema = None

    if jsonschema is not None and p.is_file():
        schema = json.loads(p.read_text(encoding="utf-8"))
        validator = jsonschema.Draft202012Validator(schema)
        for e in sorted(validator.iter_errors(contract), key=lambda x: list(x.path)):
            loc = "/".join(str(x) for x in e.path) or "<root>"
            errors.append("%s: %s" % (loc, e.message))

    for c in contract.get("component_changes", []):
        if c.get("action") == "replace" and not (c.get("new_part") or c.get("new_lcsc")):
            errors.append("component_changes[%s]: replace 必须给出 new_part 或 new_lcsc"
                          % c.get("ref"))
        if c.get("action") == "replace" and not (c.get("part") or c.get("lcsc")):
            errors.append("component_changes[%s]: replace 必须注明原器件 part/lcsc"
                          % c.get("ref"))

    bad_pins = [r for r in contract.get("pin_map", [])
                if r.get("electrical_match") is False]
    if bad_pins:
        errors.append("pin_map: %d 行引脚语义不匹配，不允许 COMMIT" % len(bad_pins))
    if contract.get("pin_map") and contract["verification"].get("guard_pin") == "PASS":
        if any(not r.get("electrical_match") for r in contract["pin_map"]):
            errors.append("verification.guard_pin 与 pin_map 矛盾：存在不匹配却标 PASS")
    return errors


ECO_SYSTEM_PROMPT = """你是工程变更（ECO）契约编译器。

任务：把中文换型意图编译成 eco/1 契约**骨架**。

绝对边界：
0. 你**不决定**换哪个型号、也不决定如何接线。型号由用户给定；
   信息不足或型号在池中不存在时，宁可让校验失败（REJECT），
   也不要"猜一个看起来合理的型号"。
1. 只输出 reason 与 component_changes。component_changes 每条写：
   action（本次固定 replace）、ref（位号）、part/lcsc（原器件）、
   new_part/new_lcsc（新器件）。
   **lcsc 只能抄用户意图里出现过的料号**；用户没给料号时，
   lcsc / new_lcsc 一律留空字符串。料号由代码真实搜库取得。
   凭记忆编料号会导致"型号写 1uF、料号却是 10uF"这种自相矛盾，
   这是硬教训（真实踩到过）。
2. **禁止输出 pin_map，禁止输出任何引脚编号**。引脚映射由代码按真实库
   引脚名计算——你按封装直觉猜引脚号曾把 SDA 接到 GND，这是硬教训。
3. 不得输出 net_changes / bom_delta / verification / verdict，这些由执行后回填。
4. reason 不超过 120 字，说明为什么换（降本/断供/换标称值）。

输出必须是单个 JSON 对象，形如：
{"schema":"eco/1","reason":"...","component_changes":[{"action":"replace",
 "ref":"C47","part":"","lcsc":"",
 "new_part":"CL05A105KA5NQNC","new_lcsc":""}]}
"""


def compile_eco_llm(intent: str, net_map: dict[str, Any],
                    pool: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """LLM 编译 ECO 骨架。返回 (plan, evidence)。

    与 gen 路径一致：evidence 里记 provider/model/耗时/原始响应，
    便于事后区分"模型答错"与"代码判错"。
    """
    import time as _time

    from llm_client import chat
    from redact import redact

    refs = sorted({d for eps in net_map.values() for (d, _, _) in eps})
    context = {
        "nets": sorted(net_map.keys())[:200],
        "refs": refs[:120],
        "pool": [
            {"lcsc": d.get("lcsc"),
             "name": d.get("resolvedName") or d.get("value"),
             "pins": d.get("pinCount")}
            for d in (pool or {}).get("devices", []) if d.get("verified")
        ],
    }
    messages = [
        {"role": "system", "content": ECO_SYSTEM_PROMPT},
        {"role": "user", "content": "换型意图：\n" + intent
         + "\n\n工程上下文（JSON）：\n" + json.dumps(context, ensure_ascii=False)},
    ]
    started = _time.perf_counter()
    result = chat(messages)
    latency = int((_time.perf_counter() - started) * 1000)
    raw = result.get("content") or ""
    try:
        plan = json.loads(raw)
    except ValueError as exc:
        raise ValueError("ECO 契约不是合法 JSON: %s | 前200字: %s"
                         % (exc, raw[:200])) from exc
    evidence = {
        "provider": result.get("provider"),
        "model": result.get("model"),
        "api_version": "openai-compatible-chat-completions",
        "endpoint": result.get("endpoint_used"),
        "latency_ms": latency,
        "success": True,
        "mode": "llm",
        "finish_reason": result.get("finish_reason"),
        "compiled": redact(plan),
    }
    return plan, evidence
