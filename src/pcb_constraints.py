# -*- coding: utf-8 -*-
"""PCB 布线约束链（M2 / P3）：LLM 只出约束，不出现坐标与路径。

三层校验（全部离线可测，不依赖 EDA）：
1. JSON Schema：`rules/pcb-constraint-schema.json`（`additionalProperties:false`）；
2. 几何护栏 `validate_no_geometry`：递归扫描键名与字符串值，出现坐标/路径/多边形即拒绝；
3. 板况护栏 `validate_against_board`：网名/层 id/位号必须来自真实板况，线宽不得低于工艺最小值，
   同网不得同时进 class 与 skip_nets。

负对照（`negative_controls`）是硬门：每条单向篡改都必须被拦下（100% 拦截），
拦不住说明护栏恒真，不得据此宣称 P3。

LLM 生成（`generate_constraints`）：
- 复用 `src/llm_client.py`（provider 由环境变量决定，默认原样）；
- `LLM_ENABLED=0` 时拒绝调用（离线确定性）；
- 失败会把错误清单反馈给模型重试一次；仍失败如实记录，**绝不伪造 source=llm**。
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from schema_check import validate_record  # noqa: E402

SCHEMA_PATH = ROOT / "rules" / "pcb-constraint-schema.json"
RULES_PATH = ROOT / "rules" / "pcb-rules.json"
EVIDENCE_DIR = ROOT / "evidence" / "pcb" / "M2"
SUMMARY_SCRIPT = ROOT / "scripts" / "pcb_board_summary.js"

# ---------------------------------------------------------------------------
# 几何护栏：禁止出现的键 / 坐标字符串模式
# ---------------------------------------------------------------------------

FORBIDDEN_KEYS = {
    "x", "y", "x1", "y1", "x2", "y2",
    "startx", "starty", "endx", "endy", "centerx", "centery",
    "points", "pts", "path", "route", "routes", "track", "tracks",
    "polygon", "polygons", "polyline", "vertices",
    "coordinates", "coordinate", "coord", "coords",
    "pos", "position", "bbox", "region", "outline", "xy",
}

COORD_STRING_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("coord_pair_strict", re.compile(
        r"^\s*\(?\s*-?\d+(?:\.\d+)?\s*[,，]\s*-?\d+(?:\.\d+)?\s*\)?\s*(?:mil|mm|um)?\s*$", re.I)),
    ("coord_decimal_pair", re.compile(r"-?\d+\.\d+\s*[,，]\s*-?\d+\.\d+")),
    ("path_command", re.compile(r"(?:^|\s)[ML]\s*-?\d+(?:\.\d+)?[\s,]+\s*-?\d+(?:\.\d+)?")),
    ("xy_assign", re.compile(r"\b[xy]\s*[:=]\s*-?\d", re.I)),
    ("numeric_unit_pair", re.compile(r"\d+(?:\.\d+)?\s*(?:mil|mm)\s*[,，]\s*\d")),
    ("arrow_coord", re.compile(r"-?\d+(?:\.\d+)?\s*[,，]\s*-?\d+(?:\.\d+)?\s*(?:->|→)")),
]


def validate_no_geometry(obj: Any) -> list[dict[str, Any]]:
    """递归扫描：键命中黑名单或字符串含坐标模式 → 返回错误清单（空表示通过）。"""
    errors: list[dict[str, Any]] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, val in node.items():
                kp = "%s.%s" % (path, key) if path else str(key)
                low = str(key).lower()
                if low in FORBIDDEN_KEYS:
                    errors.append({
                        "code": "GEOMETRY_FIELD",
                        "path": kp,
                        "detail": "禁止的几何/路径字段: %s" % key,
                    })
                walk(val, kp)
        elif isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, "%s[%d]" % (path, i))
        elif isinstance(node, str):
            for name, pat in COORD_STRING_PATTERNS:
                if pat.search(node):
                    errors.append({
                        "code": "GEOMETRY_STRING",
                        "path": path,
                        "detail": "字符串含疑似坐标/路径 (%s): %s" % (name, node[:80]),
                    })
                    break

    walk(obj, "$")
    return errors


# ---------------------------------------------------------------------------
# 板况护栏
# ---------------------------------------------------------------------------

def _copper_layer_ids(board: dict[str, Any]) -> set[int]:
    ids: set[int] = set()
    for layer in board.get("layers") or []:
        try:
            ids.add(int(layer.get("id")))
        except (TypeError, ValueError):
            continue
    return ids


def validate_against_board(obj: Any, board: dict[str, Any]) -> list[dict[str, Any]]:
    """板况感知校验：网名/层/位号必须真实存在，线宽不低于工艺最小值。"""
    if not isinstance(obj, dict):
        return [{"code": "NOT_OBJECT", "path": "$", "detail": "约束必须是 JSON 对象"}]

    errors: list[dict[str, Any]] = []
    nets = set(str(n) for n in (board.get("nets") or []))
    refs = set(str(r) for r in (board.get("refs") or []))
    layer_ids = _copper_layer_ids(board)
    min_trace = float(board.get("min_trace_width_mil") or 0)

    bid = obj.get("board_id")
    if bid is not None and bid != board.get("board_id"):
        errors.append({
            "code": "BOARD_ID_MISMATCH",
            "path": "$.board_id",
            "detail": "约束 board_id=%r 与板况 board_id=%r 不一致" % (bid, board.get("board_id")),
        })

    class_nets: set[str] = set()
    seen_names: set[str] = set()
    for i, cls in enumerate(obj.get("net_classes") or []):
        if not isinstance(cls, dict):
            continue
        name = cls.get("name")
        if isinstance(name, str):
            if name in seen_names:
                errors.append({"code": "DUPLICATE_CLASS_NAME", "path": "$.net_classes[%d].name" % i,
                               "detail": "网络类名重复: %s" % name})
            seen_names.add(name)
        for j, net in enumerate(cls.get("nets") or []):
            if not isinstance(net, str):
                continue
            if net in nets:
                class_nets.add(net)
            else:
                errors.append({"code": "UNKNOWN_NET", "path": "$.net_classes[%d].nets[%d]" % (i, j),
                               "detail": "板况中不存在网名: %s" % net})
        width = cls.get("width_mil")
        if isinstance(width, (int, float)) and min_trace > 0 and width < min_trace:
            errors.append({
                "code": "WIDTH_BELOW_PROCESS_MIN",
                "path": "$.net_classes[%d].width_mil" % i,
                "detail": "width_mil=%s 低于工艺最小值 %.2f mil" % (width, min_trace),
            })

    skip_nets = [n for n in (obj.get("skip_nets") or []) if isinstance(n, str)]
    for j, net in enumerate(obj.get("skip_nets") or []):
        if not isinstance(net, str):
            continue
        if net not in nets:
            errors.append({"code": "UNKNOWN_NET", "path": "$.skip_nets[%d]" % j,
                           "detail": "板况中不存在网名: %s" % net})
    conflict = sorted(set(skip_nets) & class_nets)
    for net in conflict:
        errors.append({"code": "NET_CONFLICT", "path": "$.skip_nets",
                       "detail": "网 %s 同时出现在 net_classes 与 skip_nets" % net})

    for i, ld in enumerate(obj.get("layer_dirs") or []):
        if not isinstance(ld, dict):
            continue
        lid = ld.get("layer_id")
        if isinstance(lid, int) and lid not in layer_ids:
            errors.append({"code": "UNKNOWN_LAYER", "path": "$.layer_dirs[%d].layer_id" % i,
                           "detail": "铜层 %s 不存在（可用: %s）" % (lid, sorted(layer_ids))})

    for i, dp in enumerate(obj.get("diff_pairs") or []):
        if not isinstance(dp, dict):
            continue
        for j, lid in enumerate(dp.get("layers") or []):
            if isinstance(lid, int) and lid not in layer_ids:
                errors.append({"code": "UNKNOWN_LAYER",
                               "path": "$.diff_pairs[%d].layers[%d]" % (i, j),
                               "detail": "铜层 %s 不存在（可用: %s）" % (lid, sorted(layer_ids))})
        pos = dp.get("positive_net")
        neg = dp.get("negative_net")
        for field, net in (("positive_net", pos), ("negative_net", neg)):
            if isinstance(net, str) and net:
                if net not in nets:
                    errors.append({"code": "UNKNOWN_NET",
                                   "path": "$.diff_pairs[%d].%s" % (i, field),
                                   "detail": "板况中不存在网名: %s" % net})
        if isinstance(pos, str) and isinstance(neg, str) and pos and pos == neg:
            errors.append({"code": "DIFF_PAIR_SAME_NET",
                           "path": "$.diff_pairs[%d].negative_net" % i,
                           "detail": "差分对正负网络不能相同: %s" % pos})

    for i, ko in enumerate(obj.get("keepouts") or []):
        if not isinstance(ko, dict):
            continue
        ref = ko.get("anchor_ref")
        if isinstance(ref, str) and ref not in refs:
            errors.append({"code": "UNKNOWN_REF", "path": "$.keepouts[%d].anchor_ref" % i,
                           "detail": "位号不存在: %s" % ref})

    return errors


def check_constraints(obj: Any, board: dict[str, Any],
                      schema_path: str | Path | None = None) -> dict[str, Any]:
    """合并三层校验，返回完整报告（passed 为唯一权威）。"""
    schema_errors = validate_record(obj, schema_path or SCHEMA_PATH)
    geometry_errors = validate_no_geometry(obj)
    board_errors = validate_against_board(obj, board)
    codes: list[str] = []
    if schema_errors:
        codes.append("SCHEMA")
    for err in geometry_errors + board_errors:
        code = str(err.get("code") or "UNKNOWN")
        if code not in codes:
            codes.append(code)
    return {
        "passed": not schema_errors and not geometry_errors and not board_errors,
        "schema_errors": schema_errors,
        "geometry_errors": geometry_errors,
        "board_errors": board_errors,
        "codes": codes,
    }


# ---------------------------------------------------------------------------
# 板况摘要（离线 node）
# ---------------------------------------------------------------------------

def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        raise RuntimeError("node 不在 PATH 上：板况摘要需要 node")
    return exe


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_board_summary(pcb_path: str | Path, *, board_id: str | None = None,
                       rules_path: str | Path | None = None,
                       timeout: int = 120) -> dict[str, Any]:
    """调 `scripts/pcb_board_summary.js` 得到板况摘要（离线、只读）。"""
    cmd = [_node(), str(SUMMARY_SCRIPT), "--pcb", str(pcb_path),
           "--rules", str(rules_path or RULES_PATH)]
    if board_id:
        cmd += ["--board-id", board_id]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError("pcb_board_summary.js failed (rc=%s): %s"
                           % (proc.returncode, (proc.stderr or "")[-500:]))
    return json.loads(proc.stdout)


# ---------------------------------------------------------------------------
# 正样本 / 负对照
# ---------------------------------------------------------------------------

def valid_constraints(board: dict[str, Any]) -> dict[str, Any]:
    """按给定板况构造一份合规约束（正样本）。"""
    nets = [str(n) for n in (board.get("nets") or [])]
    refs = [str(r) for r in (board.get("refs") or [])]
    layer_ids = sorted(_copper_layer_ids(board))
    min_trace = float(board.get("min_trace_width_mil") or 3.54)
    width = max(10.0, min_trace)

    power = [n for n in ("VBUS", "ESP_3V3", "VDD_SPI", "VDD_LDO_1V8", "3V3") if n in nets][:2]
    if not power:
        power = nets[:2]
    usb = [n for n in ("USB0_DP", "USB0_DN") if n in nets]
    if not usb:
        usb = [n for n in nets if n not in power][:2]
    skip = ["GND"] if "GND" in nets else [n for n in nets if n not in power and n not in usb][:1]
    skip = [n for n in skip if n not in power and n not in usb]
    anchor = "U2" if "U2" in refs else (refs[0] if refs else "U1")

    out: dict[str, Any] = {
        "schema": "pcb-constraint/1",
        "board_id": board.get("board_id", "board"),
        "intent": "USB 差分优先走线，电源线加宽，GND 不参与本轮自动布线",
    }
    classes: list[dict[str, Any]] = []
    if power:
        classes.append({"name": "PWR", "nets": power[:2], "width_mil": width, "priority": 80})
    if usb:
        classes.append({"name": "USB_HS", "nets": usb[:2], "width_mil": width, "priority": 60})
    if classes:
        out["net_classes"] = classes
    if skip:
        out["skip_nets"] = skip
    if len(layer_ids) >= 2:
        out["layer_dirs"] = [
            {"layer_id": layer_ids[0], "dir": "V"},
            {"layer_id": layer_ids[1], "dir": "H"},
        ]
    if usb:
        dp: dict[str, Any] = {"name": "USB0_DP_DN", "layers": layer_ids[:2] if layer_ids else []}
        if len(usb) >= 2 and usb[0] != usb[1]:
            dp["positive_net"] = usb[0]
            dp["negative_net"] = usb[1]
        out["diff_pairs"] = [dp]
    out["keepouts"] = [{"anchor_ref": anchor, "radius_mil": 120, "rule_type": "no_route"}]
    out["existing_copper"] = "remove"
    out["optimization"] = "ultra_fast"
    return out


def _negative_case(case_id: str, description: str, mutate, expected_codes: list[str] | None = None,
                   expected_error_codes: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": case_id,
        "description": description,
        "mutate": mutate,
        "expectedCodes": expected_codes or [],
        "expectedErrorCodes": expected_error_codes or [],
    }


def negative_controls(board: dict[str, Any]) -> dict[str, Any]:
    """单向篡改负对照：正样本必须通过，每个负例必须被拦截且命中预期错误码。"""
    positive = valid_constraints(board)
    pos_check = check_constraints(positive, board)

    def _mut(fn):
        def apply(obj: dict[str, Any]) -> None:
            fn(obj)
        return apply

    def _set_root_key(k: str, v: Any):
        def fn(o: dict[str, Any]) -> None:
            o[k] = v
        return fn

    def _add_to_first_class(k: str, v: Any):
        def fn(o: dict[str, Any]) -> None:
            o["net_classes"][0][k] = v
        return fn

    def _add_to_first_keepout(k: str, v: Any):
        def fn(o: dict[str, Any]) -> None:
            o["keepouts"][0][k] = v
        return fn

    def _set_width(v: Any):
        def fn(o: dict[str, Any]) -> None:
            o["net_classes"][0]["width_mil"] = v
        return fn

    def _set_layer_id(v: Any):
        def fn(o: dict[str, Any]) -> None:
            o["layer_dirs"][0]["layer_id"] = v
        return fn

    def _set_skip(v: Any):
        def fn(o: dict[str, Any]) -> None:
            o["skip_nets"] = [v]
        return fn

    def _set_intent(v: Any):
        def fn(o: dict[str, Any]) -> None:
            o["intent"] = v
        return fn

    def _conflict(o: dict[str, Any]) -> None:
        net = o["net_classes"][0]["nets"][0]
        o["skip_nets"] = [net]

    def _unknown_ref(o: dict[str, Any]) -> None:
        o["keepouts"][0]["anchor_ref"] = "U999"

    def _missing_board_id(o: dict[str, Any]) -> None:
        o.pop("board_id", None)

    def _unknown_net(o: dict[str, Any]) -> None:
        o["skip_nets"] = ["NOT_A_NET"]

    def _dp_unknown_net(o: dict[str, Any]) -> None:
        o["diff_pairs"][0]["positive_net"] = "NOT_A_NET"

    def _dp_same_net(o: dict[str, Any]) -> None:
        o["diff_pairs"][0]["negative_net"] = o["diff_pairs"][0]["positive_net"]

    cases_spec = [
        _negative_case("NC01", "根级塞入 x/y 坐标字段", _mut(lambda o: o.update({"x": 10, "y": 20})),
                       expected_error_codes=["GEOMETRY_FIELD"]),
        _negative_case("NC02", "net_classes[0] 塞入 points", _add_to_first_class("points", [[0, 0], [10, 10]]),
                       expected_error_codes=["GEOMETRY_FIELD"]),
        _negative_case("NC03", "keepouts[0] 塞入 path", _add_to_first_keepout("path", [[0, 0], [5, 5]]),
                       expected_error_codes=["GEOMETRY_FIELD"]),
        _negative_case("NC04", "intent 字符串含坐标 (30.5, 42.0)", _set_intent("把 USB 差分线布到 (30.5, 42.0)"),
                       expected_error_codes=["GEOMETRY_STRING"]),
        _negative_case("NC05", "skip_nets[0] 为坐标串 \"100,200\"", _set_skip("100,200"),
                       expected_error_codes=["GEOMETRY_STRING"]),
        _negative_case("NC06", "根级塞入 route / track", _mut(lambda o: o.update({"route": [], "track": []})),
                       expected_error_codes=["GEOMETRY_FIELD"]),
        _negative_case("NC07", "skip_nets 含发明网名 NOT_A_NET", _unknown_net,
                       expected_error_codes=["UNKNOWN_NET"]),
        _negative_case("NC08", "layer_dirs[0].layer_id=99 不存在", _set_layer_id(99),
                       expected_error_codes=["UNKNOWN_LAYER"]),
        _negative_case("NC09", "net_classes[0].width_mil=2 低于 schema 下限", _set_width(2),
                       expected_codes=["SCHEMA"]),
        _negative_case("NC10", "net_classes[0].width_mil=3.2 低于工艺最小值 3.54",
                       _set_width(3.2), expected_error_codes=["WIDTH_BELOW_PROCESS_MIN"]),
        _negative_case("NC11", "同一网既进 net_classes 又进 skip_nets", _conflict,
                       expected_error_codes=["NET_CONFLICT"]),
        _negative_case("NC12", "keepouts[0].anchor_ref=U999 不存在", _unknown_ref,
                       expected_error_codes=["UNKNOWN_REF"]),
        _negative_case("NC13", "缺少 board_id", _missing_board_id, expected_codes=["SCHEMA"]),
        _negative_case("NC14", "board_id 与板况不一致",
                       _mut(lambda o: o.update({"board_id": "not_this_board"})),
                       expected_error_codes=["BOARD_ID_MISMATCH"]),
        _negative_case("NC15", "diff_pairs[0].positive_net 为发明网名 NOT_A_NET", _dp_unknown_net,
                       expected_error_codes=["UNKNOWN_NET"]),
        _negative_case("NC16", "diff_pairs[0] 正负网络同名", _dp_same_net,
                       expected_error_codes=["DIFF_PAIR_SAME_NET"]),
    ]

    cases: list[dict[str, Any]] = []
    blocked = 0
    for spec in cases_spec:
        tampered = copy.deepcopy(positive)
        spec["mutate"](tampered)
        res = check_constraints(tampered, board)
        codes = list(res["codes"])
        rejected = not res["passed"]
        expect = list(spec["expectedCodes"]) + list(spec["expectedErrorCodes"])
        matched = all(c in codes for c in expect) if expect else rejected
        ok = rejected and matched
        if ok:
            blocked += 1
        cases.append({
            "id": spec["id"],
            "description": spec["description"],
            "expectedCodes": expect,
            "rejected": rejected,
            "matchedExpected": matched,
            "blocked": ok,
            "codes": codes,
            "errors": (res["schema_errors"][:3] + res["geometry_errors"][:3] + res["board_errors"][:3]),
        })

    return {
        "schema": "pcb-bad-constraints/1",
        "boardId": board.get("board_id"),
        "total": len(cases),
        "blocked": blocked,
        "allBlocked": blocked == len(cases),
        "positiveControl": {
            "passed": pos_check["passed"],
            "codes": pos_check["codes"],
            "errors": pos_check["schema_errors"][:3] + pos_check["geometry_errors"][:3]
            + pos_check["board_errors"][:3],
        },
        "cases": cases,
    }


# ---------------------------------------------------------------------------
# LLM 生成
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """你是 PCB 布线约束编译器。你只输出「约束」，绝不输出坐标、路径、多边形或任何几何数值。
规则：
1. 只输出一个 JSON 对象，符合 schema `pcb-constraint/1`；不要 markdown 代码块，不要解释文字。
2. 只允许这些顶层字段：schema, board_id, intent, net_classes, skip_nets, layer_dirs, diff_pairs, keepouts, existing_copper, optimization。
3. 严禁出现任何坐标/路径字段（x, y, points, path, route, track, polygon, region, outline 等），也不要在字符串里写坐标。
4. net_classes[].nets 与 skip_nets 的网名必须逐字来自给定板况的 nets；不要发明网名。
5. layer_dirs[].layer_id 与 diff_pairs[].layers 必须来自给定板况的铜层 id。
6. keepouts 只给 anchor_ref（位号）+ radius_mil + rule_type，不要给坐标。
7. width_mil 单位 mil，必须 >= min_trace_width_mil；priority 0..100；diff_pairs 的 name 是差分对名（不是网名列表）。
8. diff_pairs 建议同时给出 positive_net 与 negative_net（两个不同的真实网络名，来自板况 nets）：翻译层会用它们写 engineConfig.extraPairs 定义差分对；若板内已有同名差分对（见板况 diff_pairs）可省略。
9. board_id 必须逐字等于给定板况的 board_id；intent 用一句话概括（不超过 200 字符，不得含坐标）。
"""


def _board_context(board: dict[str, Any]) -> dict[str, Any]:
    """喂给 LLM 的板况上下文（不含 sha/路径等无关信息）。"""
    return {
        "board_id": board.get("board_id"),
        "layers": board.get("layers"),
        "nets": board.get("nets"),
        "refs": board.get("refs"),
        "net_classes": board.get("net_classes"),
        "diff_pairs": board.get("diff_pairs"),
        "min_trace_width_mil": board.get("min_trace_width_mil"),
        "counts": board.get("counts"),
    }


def _schema_text() -> str:
    return json.dumps(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")), ensure_ascii=False)


def _parse_json_response(text: str | None) -> tuple[Any, str | None]:
    """解析模型输出：容忍代码围栏与前后说明文字，但只接受合法 JSON 对象。"""
    if text is None:
        return None, "EMPTY_RESPONSE"
    raw = str(text).strip()
    if not raw:
        return None, "EMPTY_RESPONSE"
    candidates = [raw]
    if "```" in raw:
        parts = raw.split("```")
        for part in parts:
            p = part.strip()
            if p.startswith("json"):
                p = p[4:].strip()
            if p.startswith("{") and p.endswith("}"):
                candidates.append(p)
    i, j = raw.find("{"), raw.rfind("}")
    if i >= 0 and j > i:
        candidates.append(raw[i:j + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj, None
        except Exception:
            continue
    return None, "INVALID_JSON"


def _error_texts(res: dict[str, Any]) -> list[str]:
    out: list[str] = []
    out += list(res.get("schema_errors") or [])
    for err in (res.get("geometry_errors") or []) + (res.get("board_errors") or []):
        out.append("%s @ %s: %s" % (err.get("code"), err.get("path"), err.get("detail")))
    return out


def generate_constraints(intent: str, board: dict[str, Any], *, max_attempts: int = 2,
                         timeout: float | None = None) -> dict[str, Any]:
    """真实调用 LLM 生成约束 → 三层校验；失败反馈重试（最多 max_attempts 次）。"""
    if os.environ.get("LLM_ENABLED") == "0":
        return {"accepted": False, "reason": "LLM_ENABLED=0", "constraints": None,
                "errors": ["LLM_ENABLED=0"], "attempts": [], "llm_meta": None}

    import llm_client

    user_prompt = (
        "用户意图：\n" + intent.strip() + "\n\n"
        "板况摘要（JSON，只能使用其中列出的网名/铜层/位号）：\n"
        + json.dumps(_board_context(board), ensure_ascii=False) + "\n\n"
        "约束 JSON Schema：\n" + _schema_text() + "\n\n"
        "请只输出一个符合上述 schema 的 JSON 对象。"
    )
    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    attempts: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    for attempt in range(1, max(1, max_attempts) + 1):
        started = time.perf_counter()
        try:
            result = llm_client.chat(messages, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - 网络/鉴权/截断等
            latency = int((time.perf_counter() - started) * 1000)
            attempts.append({
                "attempt": attempt, "ok": False, "error": str(exc)[:500],
                "latency_ms": latency, "raw": None, "parsed": None, "codes": ["LLM_ERROR"],
                "messages": messages,
            })
            return {"accepted": False, "reason": "LLM_ERROR", "constraints": None,
                    "errors": [str(exc)[:500]], "attempts": attempts, "llm_meta": meta or None}

        latency = int((time.perf_counter() - started) * 1000)
        raw = result.get("content")
        meta = {
            "provider": result.get("provider") or llm_client.provider_name(),
            "model": result.get("model"),
            "endpoint_used": result.get("endpoint_used"),
            "api_version": "openai-compatible-chat-completions",
            "usage": result.get("usage"),
            "finish_reason": result.get("finish_reason"),
            "reasoning_chars": result.get("reasoning_chars"),
            "adaptations": result.get("adaptations") or [],
        }
        parsed, parse_err = _parse_json_response(raw)
        if parsed is None:
            res = {"passed": False, "schema_errors": [parse_err], "geometry_errors": [],
                   "board_errors": [], "codes": [str(parse_err)]}
            errors = [str(parse_err)]
        else:
            res = check_constraints(parsed, board)
            errors = _error_texts(res)

        attempts.append({
            "attempt": attempt, "ok": bool(res["passed"]), "latency_ms": latency,
            "raw": raw, "parsed": parsed, "codes": res["codes"], "errors": errors[:10],
            "messages": messages,
            "meta": dict(meta),
        })
        if res["passed"]:
            return {"accepted": True, "constraints": parsed, "errors": [],
                    "attempts": attempts, "llm_meta": meta}

        # 反馈错误重试：仅当还有下一次机会
        if attempt < max_attempts:
            messages = messages + [
                {"role": "assistant", "content": str(raw or "")[:4000]},
                {"role": "user", "content": (
                    "你的输出未通过校验，请只修正以下问题并重新输出一个完整 JSON 对象（仍只输出 JSON）：\n- "
                    + "\n- ".join(errors[:10]))},
            ]

    last = attempts[-1] if attempts else {"raw": None, "codes": []}
    return {
        "accepted": False,
        "reason": "VALIDATION_FAILED",
        "constraints": None,
        "errors": last.get("errors") or ["VALIDATION_FAILED"],
        "attempts": attempts,
        "llm_meta": meta or None,
    }


# ---------------------------------------------------------------------------
# 证据写出
# ---------------------------------------------------------------------------

def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _llm_call_evidence(gen: dict[str, Any], intent: str, board: dict[str, Any],
                       board_sha: str) -> dict[str, Any]:
    """LLM 证据（白名单字段，绝不含 API key）。"""
    attempts_out = []
    for att in gen.get("attempts") or []:
        meta = att.get("meta") or {}
        attempts_out.append({
            "attempt": att.get("attempt"),
            "ok": att.get("ok"),
            "latency_ms": att.get("latency_ms"),
            "provider": meta.get("provider"),
            "model": meta.get("model"),
            "endpoint_used": meta.get("endpoint_used"),
            "finish_reason": meta.get("finish_reason"),
            "reasoning_chars": meta.get("reasoning_chars"),
            "usage": meta.get("usage"),
            "adaptations": meta.get("adaptations") or [],
            "raw": att.get("raw"),
            "codes": att.get("codes"),
            "errors": att.get("errors"),
        })
    meta = gen.get("llm_meta") or {}
    first = (gen.get("attempts") or [{}])[0]
    return {
        "schema": "pcb-llm-call/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "pcb": board.get("pcb"),
        "pcbSha256": board_sha,
        "boardId": board.get("board_id"),
        "intent": intent,
        "provider": meta.get("provider"),
        "model": meta.get("model"),
        "api_version": meta.get("api_version"),
        "endpoint": meta.get("endpoint_used"),
        "prompt": first.get("messages"),
        "success": bool(gen.get("accepted")),
        "accepted": bool(gen.get("accepted")),
        "reason": gen.get("reason"),
        "errors": gen.get("errors"),
        "attempts": attempts_out,
        "note": "字段白名单输出；API key 只在环境变量中，未写入任何证据",
    }


def write_evidence(pcb_path: str | Path, intent: str, *,
                   evidence_dir: str | Path | None = None,
                   use_llm: bool = True, max_attempts: int = 2,
                   board: dict[str, Any] | None = None) -> dict[str, Any]:
    """跑完整 P3 证据链：board_summary + LLM 约束 + 负对照。"""
    out_dir = Path(evidence_dir) if evidence_dir else EVIDENCE_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    pcb_path = Path(pcb_path)
    board = board or load_board_summary(pcb_path)
    board_sha = board.get("pcbSha256") or sha256_file(pcb_path)

    board_doc = {
        "schema": "pcb-board-summary/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "board_id": board.get("board_id"),
        "pcb": board.get("pcb") or pcb_path.name,
        "pcbSha256": board_sha,
        "layers": board.get("layers"),
        "nets": board.get("nets"),
        "refs": board.get("refs"),
        "net_classes": board.get("net_classes"),
        "diff_pairs": board.get("diff_pairs"),
        "counts": board.get("counts"),
        "min_trace_width_mil": board.get("min_trace_width_mil"),
    }
    _write_json(out_dir / "board_summary.json", board_doc)

    neg = negative_controls(board)
    neg["generatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    neg["pcb"] = board_doc["pcb"]
    neg["pcbSha256"] = board_sha

    gen: dict[str, Any] | None = None
    if use_llm:
        gen = generate_constraints(intent, board, max_attempts=max_attempts)
        _write_json(out_dir / "llm_call.json", _llm_call_evidence(gen, intent, board, board_sha))
        if gen.get("accepted"):
            constraints = gen["constraints"]
            checks = check_constraints(constraints, board)
            constraints_doc = {
                "schema": "pcb-constraints-evidence/1",
                "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "pcb": board_doc["pcb"],
                "pcbSha256": board_sha,
                "boardId": board.get("board_id"),
                "intent": intent,
                "source": "llm",
                "provider": (gen.get("llm_meta") or {}).get("provider"),
                "model": (gen.get("llm_meta") or {}).get("model"),
                "constraints": constraints,
                "validation": {
                    "schema_errors": checks["schema_errors"],
                    "geometry_errors": checks["geometry_errors"],
                    "board_errors": checks["board_errors"],
                    "passed": checks["passed"],
                },
                "attempts": len(gen.get("attempts") or []),
            }
            _write_json(out_dir / "constraints.json", constraints_doc)
        else:
            # 如实记录 LLM 被拒的尝试（不伪造 constraints.json）
            # 清理上一次成功留下的旧 constraints.json，避免失败重跑后新旧证据并存
            stale = out_dir / "constraints.json"
            if stale.exists():
                stale.unlink()
            neg["llm_rejected_attempts"] = [
                {
                    "attempt": a.get("attempt"),
                    "codes": a.get("codes"),
                    "errors": a.get("errors"),
                    "raw": a.get("raw"),
                }
                for a in (gen.get("attempts") or [])
            ]
            neg["llm_outcome"] = {"accepted": False, "reason": gen.get("reason")}

    _write_json(out_dir / "bad_constraints.json", neg)
    return {
        "board": board_doc,
        "generation": gen,
        "negative": neg,
        "evidence_dir": str(out_dir),
        "constraints_file": str(out_dir / "constraints.json")
        if (use_llm and gen and gen.get("accepted")) else None,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PCB 约束链（M2 / P3）")
    ap.add_argument("--pcb", required=True, help=".epcb2 路径（只读）")
    ap.add_argument("--intent", default="USB 差分优先走线，电源线加宽，GND 不参与本轮自动布线")
    ap.add_argument("--out-dir", default=str(EVIDENCE_DIR))
    ap.add_argument("--offline", action="store_true", help="不调用 LLM：只写板况摘要与负对照")
    ap.add_argument("--max-attempts", type=int, default=2)
    args = ap.parse_args(argv)

    res = write_evidence(args.pcb, args.intent, evidence_dir=args.out_dir,
                         use_llm=not args.offline, max_attempts=args.max_attempts)
    neg = res["negative"]
    gen = res.get("generation") or {}
    print(json.dumps({
        "board_id": res["board"]["board_id"],
        "nets": len(res["board"]["nets"] or []),
        "refs": len(res["board"]["refs"] or []),
        "negative_control": {"total": neg["total"], "blocked": neg["blocked"],
                             "allBlocked": neg["allBlocked"]},
        "llm": {"accepted": bool(gen.get("accepted")), "reason": gen.get("reason"),
                "attempts": len(gen.get("attempts") or [])},
        "constraints_file": res.get("constraints_file"),
    }, ensure_ascii=False, indent=2))
    return 0 if neg["allBlocked"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
