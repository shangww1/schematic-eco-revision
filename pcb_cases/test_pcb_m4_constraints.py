# -*- coding: utf-8 -*-
"""M4 第 4 步（S4a）：INA199 板况重生成 + 约束链重跑（真实 LLM）。

背景：
- `evidence/pcb/M3/board_summary_{before,after}.json` 原为旧版 `pcb_board_summary.js` 产物（缺 `net_classes` /
  `diff_pairs` / `counts.declared_nets`）→ 本轮用现版脚本重生成；
- `evidence/pcb/M2/*` 是母本 PCB2 的产物（`USB0_DP` 等网名），不能喂 INA199 → 对 INA199 板况重跑
  `pcb_constraints.write_evidence`（真实 LLM，deepseek-flash 通道，gate `RUN_REAL_LLM_PCB=1`）+
  `pcb_translate.write_translation_evidence`。

首跑固定参数（M4 计划 §4 + S1 探针）：
- 关键网 4 个：`ADC_IN, INA_OUT, SENSE_IN_N, SENSE_IN_P` → 进 `net_classes`（只含这 4 网）；
- `skip_nets` = 其余 10 网（必须列全）；
- `existing_copper=remove`、`optimization=ultra_fast`；
- **不传** `layers` / `pairClasses` / `extraPairs`（未实测项不污染首跑）；不要 keepouts / diff_pairs / layer_dirs。

等价策略（用户拍板）：语义等价为准 + 一次重试（最多 2 轮）；仍不等价 → 如实记录偏差，`chain_report.fallback=true`，
S4 首跑回退 `props_from_key_nets`（不伪造 constraints.json）。

证据：`evidence/pcb/M4/constraints/`（`board_summary.json` / `llm_call.json` / `constraints.json` /
`bad_constraints.json` / `translation.json` / `chain_report.json`）。
离线用例恒运行；在线 LLM 用例 gate `RUN_REAL_LLM_PCB=1` 时运行并写 canonical 证据。
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pcb_constraints as pc  # noqa: E402
import pcb_translate as pt  # noqa: E402

INA_PROJECT = ROOT / ".work" / "m3" / "ina199_after"
INA = INA_PROJECT / "pcb" / "PCB1.epcb2"
INA_BEFORE = ROOT / ".work" / "m3" / "ina199_before" / "pcb" / "PCB1.epcb2"
INA_RULES = ROOT / "rules" / "pcb-rules.ina199.json"
M3_EVID = ROOT / "evidence" / "pcb" / "M3"
EVID = ROOT / "evidence" / "pcb" / "M4" / "constraints"

REAL_LLM = os.environ.get("RUN_REAL_LLM_PCB") == "1"

KEY_NETS = ["ADC_IN", "INA_OUT", "SENSE_IN_N", "SENSE_IN_P"]
SKIP_NETS = ["3V3", "GND", "I2C_SCL", "I2C_SDA", "LED_A", "LED_DRV", "LOAD_5V", "NC", "RESET", "VBUS_5V"]

# intent 文本（schema `intent.maxLength=200`；两轮都已核过长度 ≤200）
INTENT_1 = (
    "本轮只布电流检测与采样关键网络：ADC_IN、INA_OUT、SENSE_IN_P、SENSE_IN_N 四网组成一个网络类"
    "（线宽 8mil、优先级 50）；其余网络（3V3、GND、I2C_SCL、I2C_SDA、LED_A、LED_DRV、LOAD_5V、NC、"
    "RESET、VBUS_5V）本轮不参与自动布线；已有走线全部重布；使用极速模式；不要禁布区、差分对和层方向。"
)
INTENT_2 = (
    "只输出一个网络类，nets 恰为 ADC_IN、INA_OUT、SENSE_IN_P、SENSE_IN_N；skip_nets 恰为其余 10 网"
    "（3V3、GND、I2C_SCL、I2C_SDA、LED_A、LED_DRV、LOAD_5V、NC、RESET、VBUS_5V）；"
    "existing_copper=remove；optimization=ultra_fast；不要差分对、禁布区、层方向。"
)
INTENTS = [INTENT_1, INTENT_2]

# ---- 第二轮扩网（7 网：4 关键网 + 3V3 / I2C_SDA / I2C_SCL；其余 7 网 skip） ----
# M4 计划 §4：「第二轮（第一轮通过后）：扩到 7 网（+I2C_SDA, I2C_SCL, 3V3），再视结果决定是否全板」
KEY_NETS_R2 = ["ADC_IN", "INA_OUT", "SENSE_IN_N", "SENSE_IN_P", "3V3", "I2C_SDA", "I2C_SCL"]
INTENT_R2_1 = (
    "本轮只布 7 个关键网络：ADC_IN、INA_OUT、SENSE_IN_P、SENSE_IN_N、I2C_SDA、I2C_SCL、3V3 组成一个网络类"
    "（线宽 8mil、优先级 50）；其余网络（GND、LED_A、LED_DRV、LOAD_5V、NC、RESET、VBUS_5V）本轮不参与自动布线；"
    "已有走线全部重布；使用极速模式；不要禁布区、差分对和层方向。"
)
INTENT_R2_2 = (
    "只输出一个网络类，nets 恰为 ADC_IN、INA_OUT、SENSE_IN_P、SENSE_IN_N、I2C_SDA、I2C_SCL、3V3；"
    "skip_nets 恰为其余 7 网（GND、LED_A、LED_DRV、LOAD_5V、NC、RESET、VBUS_5V）；"
    "existing_copper=remove；optimization=ultra_fast；不要差分对、禁布区、层方向。"
)
INTENTS_R2 = [INTENT_R2_1, INTENT_R2_2]
EVID_R2 = ROOT / "evidence" / "pcb" / "M4" / "round2" / "constraints"


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _board() -> dict:
    """INA199 after 板况（显式 board_id + INA199 规则 —— 不传会退回 pcb1 / 3.54）。"""
    return pc.load_board_summary(INA, board_id="ina199_demo", rules_path=INA_RULES)


def _first_run_equiv(props: dict, board: dict, key_nets: list[str] | None = None):
    """语义等价校验：props 是否等于「只布 4 关键网 + 其余 10 网 skipNets + 无未实测字段」。

    返回 (equiv: bool, diffs: list[str], summary: dict)。纯函数。
    """
    keys = [str(n) for n in (key_nets or KEY_NETS)]
    diffs: list[str] = []
    ec = props.get("engineConfig") if isinstance(props.get("engineConfig"), dict) else {}

    if props.get("optimization") != 2:
        diffs.append("optimization != 2 (got %r)" % (props.get("optimization"),))
    if props.get("existingPrimitiveMode") != "remove":
        diffs.append("existingPrimitiveMode != 'remove' (got %r)" % (props.get("existingPrimitiveMode"),))
    if set(ec.keys()) != {"classes", "skipNets"}:
        diffs.append("engineConfig keys = %s (want exactly classes/skipNets)" % sorted(ec.keys()))

    classes = ec.get("classes") if isinstance(ec.get("classes"), list) else []
    union: set[str] = set()
    for c in classes:
        if not isinstance(c, dict):
            continue
        for n in (c.get("nets") or []):
            union.add(str(n))
    if union != set(keys):
        diffs.append("net_classes nets = %s (want %s)" % (sorted(union), sorted(keys)))

    skip = {str(n) for n in (ec.get("skipNets") or [])}
    want_skip = {str(n) for n in (board.get("nets") or [])} - set(keys)
    if skip != want_skip:
        diffs.append("skipNets missing=%s extra=%s" % (sorted(want_skip - skip), sorted(skip - want_skip)))

    summary = {
        "classes": [
            {"name": c.get("name"), "nets": c.get("nets"),
             "width": c.get("width"), "priority": c.get("priority")}
            for c in classes if isinstance(c, dict)
        ],
        "skipCount": len(skip),
        "optimization": props.get("optimization"),
        "existingPrimitiveMode": props.get("existingPrimitiveMode"),
    }
    return (not diffs), diffs, summary


def _run_chain(ev_dir: Path, *, use_llm: bool = True,
               key_nets: list[str] | None = None,
               intents: list[str] | None = None) -> dict:
    """跑约束链：write_evidence（LLM）→ translate → 等价校验 → 必要时第 2 轮 → chain_report.json。

    key_nets / intents 缺省为第一轮（4 关键网）；第二轮扩网（7 网）传入 `KEY_NETS_R2` / `INTENTS_R2`。
    """
    ev = Path(ev_dir)
    ev.mkdir(parents=True, exist_ok=True)
    board = _board()
    keys = [str(n) for n in (key_nets or KEY_NETS)]
    seq = list(intents or INTENTS)
    skip = sorted(set(str(n) for n in (board.get("nets") or [])) - set(keys))
    rounds: list[dict] = []
    final: dict | None = None
    fallback = False

    for i, intent in enumerate(seq, 1):
        res = pc.write_evidence(INA, intent, evidence_dir=ev, use_llm=use_llm,
                                max_attempts=2, board=board)
        gen = res.get("generation") or {}
        neg = res.get("negative") or {}
        meta = gen.get("llm_meta") or {}
        atts = gen.get("attempts") or []
        entry: dict = {
            "round": i,
            "intent": intent,
            "intentLength": len(intent),
            "useLlm": use_llm,
            "accepted": bool(gen.get("accepted")),
            "reason": gen.get("reason"),
            "errors": gen.get("errors"),
            "attempts": len(atts),
            "provider": meta.get("provider"),
            "model": meta.get("model"),
            "latency_ms": atts[-1].get("latency_ms") if atts else None,
            "usage": meta.get("usage"),
            "finishReason": meta.get("finish_reason"),
            "negativeTotal": neg.get("total"),
            "negativeBlocked": neg.get("blocked"),
            "negativeAllBlocked": bool(neg.get("allBlocked")),
        }
        if not use_llm:
            entry["equiv"] = None
            entry["diffs"] = ["use_llm=False（离线链：只验板况/负对照）"]
            rounds.append(entry)
            final = {"source": "offline_no_llm", "equiv": None, "diffs": []}
            break

        if not gen.get("accepted"):
            # write_evidence 已删除旧 constraints.json；同时清掉可能的旧 translation.json 防陈旧
            stale_tr = ev / "translation.json"
            if stale_tr.exists():
                stale_tr.unlink()
            entry["equiv"] = False
            entry["diffs"] = ["llm_rejected: %s" % (gen.get("reason") or "unknown")]
            rounds.append(entry)
            continue

        cpath = ev / "constraints.json"
        tr = pt.write_translation_evidence(
            cpath, INA, out_dir=ev, board=board,
            constraint_source=str(cpath.relative_to(ROOT)).replace("\\", "/"))
        tbody = tr.get("translation") or {}
        props = tbody.get("props") or {}
        equiv, diffs, summary = _first_run_equiv(props, board, keys)

        cdoc = json.loads(cpath.read_text(encoding="utf-8"))
        cobj = cdoc.get("constraints") or {}
        entry["constraintsSnapshot"] = cobj
        for k in ("diff_pairs", "keepouts", "layer_dirs"):
            if k in cobj:
                diffs.append("constraints contains %s" % k)
        if tbody.get("prologue_ops"):
            diffs.append("prologue_ops non-empty (%d)" % len(tbody.get("prologue_ops")))
        equiv = not diffs

        entry["equiv"] = equiv
        entry["diffs"] = diffs
        entry["translationCounts"] = tbody.get("counts")
        entry["warnings"] = tbody.get("warnings")
        entry["propsSummary"] = summary
        rounds.append(entry)

        if equiv:
            final = {
                "source": "llm", "equiv": True, "diffs": [], "round": i,
                "constraintsSha256": _sha(cpath),
                "translationSha256": _sha(ev / "translation.json"),
                "propsSummary": summary,
            }
            break

    if final is None:
        fallback = True
        reason = ("LLM 输出在 %d 轮内未与首跑固定参数语义等价（或均被拒）→ S4 首跑回退 props_from_key_nets"
                  % len(rounds))
        final = {"source": "fallback_props_from_key_nets", "equiv": True, "diffs": [],
                 "fallbackReason": reason, "propsSummary": None}

    report = {
        "schema": "pcb-m4-constraints-report/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "board": {
            "pcb": "PCB1.epcb2",
            "sha256": board.get("pcbSha256"),
            "board_id": board.get("board_id"),
        },
        "keyNets": keys,
        "skipNets": skip,
        "rounds": rounds,
        "final": final,
        "fallback": fallback,
        "notes": [
            "board_summary 由现版 pcb_board_summary.js 生成（含 net_classes/diff_pairs/counts.declared_nets）",
            "%d 关键网进 net_classes、其余 %d 网 skipNets、optimization=2、existingPrimitiveMode=remove、不传 layers/pairClasses/extraPairs"
            % (len(keys), len(skip)),
            "等价策略：语义等价为准 + 一次重试（最多 2 轮）；仍不等价则 fallback=true 并如实记录",
        ],
    }
    (ev / "chain_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


# ---------------------------------------------------------------------------
# 离线用例（无 gate，始终运行）
# ---------------------------------------------------------------------------

def test_intent_lengths_within_schema():
    """schema intent.maxLength=200（第一轮与第二轮扩网都查）。"""
    for i, t in enumerate(INTENTS, 1):
        assert 0 < len(t) <= 200, "INTENT_%d length=%d" % (i, len(t))
    for i, t in enumerate(INTENTS_R2, 1):
        assert 0 < len(t) <= 200, "INTENT_R2_%d length=%d" % (i, len(t))


def test_round2_key_nets_shape():
    """第二轮扩网：7 网 = 4 关键网 + 3V3 / I2C_SDA / I2C_SCL；其余 7 网 skip（GND 仍不布）。"""
    board = _board()
    assert len(KEY_NETS_R2) == 7
    assert set(KEY_NETS[:4]) <= set(KEY_NETS_R2)
    skip = set(board["nets"]) - set(KEY_NETS_R2)
    assert skip == {"GND", "LED_A", "LED_DRV", "LOAD_5V", "NC", "RESET", "VBUS_5V"}
    assert "GND" in skip, "GND 第二轮仍不布（无铺铜）"


def test_ina199_board_summary_fields():
    """现版板况脚本在 INA199 上输出新字段；M3 两份 board_summary 已重生成补齐。"""
    board = _board()
    assert board["board_id"] == "ina199_demo"
    assert board["net_classes"] == []
    assert board["diff_pairs"] == []
    assert board["counts"]["declared_nets"] == 14
    assert board["min_trace_width_mil"] == 3.94
    assert board["counts"]["components"] == 21 and board["counts"]["pads"] == 55
    assert len(board["nets"]) == 14

    for variant, comps, pads, nets in (("after", 21, 55, 14), ("before", 18, 49, 12)):
        doc = json.loads((M3_EVID / ("board_summary_%s.json" % variant)).read_text(encoding="utf-8"))
        assert "net_classes" in doc and doc["net_classes"] == [], variant
        assert "diff_pairs" in doc and doc["diff_pairs"] == [], variant
        assert doc["counts"]["declared_nets"] == nets, variant
        assert (doc["counts"]["components"], doc["counts"]["pads"]) == (comps, pads), variant
        assert doc["board_id"] == "ina199_demo" and doc["min_trace_width_mil"] == 3.94, variant
    after = json.loads((M3_EVID / "board_summary_after.json").read_text(encoding="utf-8"))
    assert after["pcbSha256"] == _sha(INA), "M3 after 板况 sha 与当前板不一致"


def test_ina199_negative_controls_all_blocked():
    """INA199 板况下：正样本通过；16 条负对照全部拦截。"""
    board = _board()
    pos = pc.valid_constraints(board)
    res = pc.check_constraints(pos, board)
    assert res["passed"] is True, res
    neg = pc.negative_controls(board)
    assert neg["total"] == 16 and neg["blocked"] == 16
    assert neg["allBlocked"] is True


def test_offline_chain_without_llm(tmp_path):
    """use_llm=False：board_summary 含新字段、负对照全拦、不产 constraints.json / translation.json。"""
    ev = tmp_path / "chain"
    report = _run_chain(ev, use_llm=False)
    assert report["final"]["source"] == "offline_no_llm" and report["fallback"] is False

    bs = json.loads((ev / "board_summary.json").read_text(encoding="utf-8"))
    assert bs["board_id"] == "ina199_demo"
    assert bs["net_classes"] == [] and bs["diff_pairs"] == []
    assert bs["counts"]["declared_nets"] == 14
    assert bs["pcbSha256"] == _sha(INA)

    bad = json.loads((ev / "bad_constraints.json").read_text(encoding="utf-8"))
    assert bad["allBlocked"] is True and bad["blocked"] == 16
    assert not (ev / "constraints.json").exists()
    assert not (ev / "translation.json").exists()


def test_first_run_equiv_pure():
    """等价校验：规范 props → True；多网 / 少 skip / 带 layers → False 且有 diffs。"""
    import pcb_orchestrator as po

    board = _board()
    props = po.props_from_key_nets(board, KEY_NETS)
    equiv, diffs, summary = _first_run_equiv(props, board)
    assert equiv is True and diffs == []
    assert summary["optimization"] == 2 and summary["existingPrimitiveMode"] == "remove"
    assert summary["skipCount"] == 10

    import copy

    extra_net = copy.deepcopy(props)
    extra_net["engineConfig"]["classes"][0]["nets"] = KEY_NETS + ["GND"]
    eq, df, _ = _first_run_equiv(extra_net, board)
    assert eq is False and any("net_classes nets" in d for d in df)

    less_skip = copy.deepcopy(props)
    less_skip["engineConfig"]["skipNets"] = less_skip["engineConfig"]["skipNets"][:-1]
    eq, df, _ = _first_run_equiv(less_skip, board)
    assert eq is False and any("skipNets missing" in d for d in df)

    with_layers = copy.deepcopy(props)
    with_layers["engineConfig"]["layers"] = [{"id": 1, "dir": "V"}]
    eq, df, _ = _first_run_equiv(with_layers, board)
    assert eq is False and any("engineConfig keys" in d for d in df)


def test_m4_constraints_evidence_consistent():
    """canonical 证据一致性（gate 跑完后必须通过；未生成时 skip）。"""
    needed = ("board_summary.json", "llm_call.json", "constraints.json",
              "bad_constraints.json", "translation.json", "chain_report.json")
    missing = [n for n in needed if not (EVID / n).is_file()]
    if missing:
        pytest.skip("canonical evidence not generated yet: %s" % missing)

    board = _board()
    bs = json.loads((EVID / "board_summary.json").read_text(encoding="utf-8"))
    assert bs["board_id"] == "ina199_demo"
    assert bs["pcbSha256"] == _sha(INA) == board["pcbSha256"]
    assert "net_classes" in bs and "diff_pairs" in bs and bs["counts"]["declared_nets"] == 14

    llm = json.loads((EVID / "llm_call.json").read_text(encoding="utf-8"))
    assert llm["success"] is True
    assert llm["provider"] and llm["model"]
    a0 = (llm.get("attempts") or [{}])[0]
    assert isinstance(a0.get("latency_ms"), int) and a0["latency_ms"] >= 0
    assert a0.get("usage")

    cdoc = json.loads((EVID / "constraints.json").read_text(encoding="utf-8"))
    assert cdoc["source"] == "llm"
    assert cdoc["validation"]["passed"] is True
    assert cdoc["boardId"] == "ina199_demo"
    assert cdoc["pcbSha256"] == _sha(INA)
    cobj = cdoc["constraints"]
    for k in ("diff_pairs", "keepouts", "layer_dirs"):
        assert k not in cobj, "首跑约束不应含 %s" % k

    tdoc = json.loads((EVID / "translation.json").read_text(encoding="utf-8"))
    assert tdoc["constraintSource"] == "evidence/pcb/M4/constraints/constraints.json"
    assert tdoc["checks"]["noGeometryInOutput"] is True
    assert tdoc["checks"]["fieldMapComplete"] is True
    tbody = tdoc["translation"]
    assert tbody["prologue_ops"] == []

    rep = json.loads((EVID / "chain_report.json").read_text(encoding="utf-8"))
    assert rep["schema"] == "pcb-m4-constraints-report/1"
    assert rep["rounds"] and all("intentLength" in r for r in rep["rounds"])
    assert rep["final"]["equiv"] is True or rep["fallback"] is True

    if rep["fallback"] is False:
        equiv, diffs, _ = _first_run_equiv(tbody["props"], board)
        assert equiv is True, diffs
        assert rep["final"]["source"] == "llm"
        assert rep["final"]["constraintsSha256"] == _sha(EVID / "constraints.json")
        assert rep["final"]["translationSha256"] == _sha(EVID / "translation.json")
    else:
        assert rep["final"]["source"] == "fallback_props_from_key_nets"
        assert rep["final"].get("fallbackReason")


# ---------------------------------------------------------------------------
# 在线 LLM gate（RUN_REAL_LLM_PCB=1）：写 canonical evidence
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not REAL_LLM, reason="RUN_REAL_LLM_PCB not set")
def test_real_llm_ina199_constraints_chain():
    import llm_client

    if not llm_client.api_key():
        pytest.skip("LLM provider key not configured")

    report = _run_chain(EVID, use_llm=True)

    for name in ("board_summary.json", "llm_call.json", "constraints.json",
                 "bad_constraints.json", "translation.json", "chain_report.json"):
        assert (EVID / name).is_file(), "缺证据文件 %s" % name

    llm = json.loads((EVID / "llm_call.json").read_text(encoding="utf-8"))
    assert llm["success"] is True, llm.get("errors") or llm.get("reason")

    cdoc = json.loads((EVID / "constraints.json").read_text(encoding="utf-8"))
    assert cdoc["source"] == "llm" and cdoc["validation"]["passed"] is True
    assert cdoc["boardId"] == "ina199_demo"

    tdoc = json.loads((EVID / "translation.json").read_text(encoding="utf-8"))
    assert tdoc["checks"]["noGeometryInOutput"] is True
    assert tdoc["checks"]["fieldMapComplete"] is True

    assert isinstance(report["rounds"], list) and len(report["rounds"]) >= 1
    assert all(r["negativeAllBlocked"] is True for r in report["rounds"])
    assert all(r["intentLength"] <= 200 for r in report["rounds"])
    # 不等价不静默：必须走 fallback 分支留痕
    assert report["final"]["equiv"] is True or report["fallback"] is True


# ---------------------------------------------------------------------------
# 第二轮扩网（7 网）：约束链 + 证据一致性
# ---------------------------------------------------------------------------

def _round2_needed() -> tuple[str, ...]:
    return ("board_summary.json", "llm_call.json", "constraints.json",
            "bad_constraints.json", "translation.json", "chain_report.json")


def test_m4_round2_evidence_consistent():
    """第二轮（7 网）约束链 canonical 证据一致性（未生成时 skip）。"""
    missing = [n for n in _round2_needed() if not (EVID_R2 / n).is_file()]
    if missing:
        pytest.skip("round2 evidence not generated yet: %s" % missing)

    board = _board()
    rep = json.loads((EVID_R2 / "chain_report.json").read_text(encoding="utf-8"))
    assert rep["keyNets"] == KEY_NETS_R2
    assert len(rep["skipNets"]) == 7 and "GND" in rep["skipNets"]
    assert rep["final"]["equiv"] is True or rep["fallback"] is True
    assert rep["rounds"] and all(r["intentLength"] <= 200 for r in rep["rounds"])

    cdoc = json.loads((EVID_R2 / "constraints.json").read_text(encoding="utf-8"))
    assert cdoc["source"] == "llm" and cdoc["validation"]["passed"] is True
    assert cdoc["boardId"] == "ina199_demo" and cdoc["pcbSha256"] == _sha(INA)
    cobj = cdoc["constraints"]
    for k in ("diff_pairs", "keepouts", "layer_dirs"):
        assert k not in cobj

    tdoc = json.loads((EVID_R2 / "translation.json").read_text(encoding="utf-8"))
    assert tdoc["constraintSource"] == "evidence/pcb/M4/round2/constraints/constraints.json"
    assert tdoc["checks"]["noGeometryInOutput"] is True and tdoc["checks"]["fieldMapComplete"] is True
    assert tdoc["translation"]["prologue_ops"] == []

    if rep["fallback"] is False:
        equiv, diffs, _ = _first_run_equiv(tdoc["translation"]["props"], board, KEY_NETS_R2)
        assert equiv is True, diffs
        assert rep["final"]["source"] == "llm"
        assert rep["final"]["constraintsSha256"] == _sha(EVID_R2 / "constraints.json")
        assert rep["final"]["translationSha256"] == _sha(EVID_R2 / "translation.json")
    else:
        assert rep["final"]["source"] == "fallback_props_from_key_nets"


@pytest.mark.skipif(not REAL_LLM, reason="RUN_REAL_LLM_PCB not set")
def test_real_llm_ina199_round2_expand_chain():
    import llm_client

    if not llm_client.api_key():
        pytest.skip("LLM provider key not configured")

    report = _run_chain(EVID_R2, use_llm=True, key_nets=KEY_NETS_R2, intents=INTENTS_R2)

    for name in _round2_needed():
        assert (EVID_R2 / name).is_file(), "缺证据文件 %s" % name

    llm = json.loads((EVID_R2 / "llm_call.json").read_text(encoding="utf-8"))
    assert llm["success"] is True, llm.get("errors") or llm.get("reason")

    cdoc = json.loads((EVID_R2 / "constraints.json").read_text(encoding="utf-8"))
    assert cdoc["source"] == "llm" and cdoc["validation"]["passed"] is True
    assert cdoc["boardId"] == "ina199_demo"

    tdoc = json.loads((EVID_R2 / "translation.json").read_text(encoding="utf-8"))
    assert tdoc["checks"]["noGeometryInOutput"] is True
    assert tdoc["checks"]["fieldMapComplete"] is True

    assert report["keyNets"] == KEY_NETS_R2 and len(report["skipNets"]) == 7
    assert report["final"]["equiv"] is True or report["fallback"] is True
    assert all(r["negativeAllBlocked"] is True for r in report["rounds"])
