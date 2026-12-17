# -*- coding: utf-8 -*-
"""评审 Phase E：PCB 约束链多模型补测（同一意图，≥2 家厂商）＋意图枚举度量化。

背景（评审 C10）：PCB 约束链此前只测过 `deepseek-flash` 单模型；且 M4 intent 近乎明文枚举
网名（4 个关键网 + 10 个跳过网全部列在意图里）→ **不得宣称泛化**。本文件：
1. 用 `scripts/load_models_env.py`（`load_config/find_entry/build_env`）取各厂商环境变量，
   在**同一 `INTENT_1`**、同一 INA199 板况下调用 `pcb_constraints.generate_constraints`，
   记录 accepted / attempts / latency / usage / 校验码 / 翻译 props / 等价性 / 负对照；
2. 量化「网名逐字出现在 intent 中」的比例 `netNameMentionRatio`；
   ≥0.8 → 标 `intent_enumeration: "high"`（已知局限：强提示，不代表泛化能力）；
3. 每模型证据 `evidence/pcb/M4/multimodel/<model>.json` + 汇总 `summary.json`。

门：`RUN_REAL_LLM_PCB=1` 且各 provider key 在 `~/.workbuddy/models.json` 里配置。
离线用例（意图枚举度量 / `summary.json` 一致性）不碰网络。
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

import pcb_constraints as pc  # noqa: E402
import pcb_translate as pt  # noqa: E402

REAL_LLM = os.environ.get("RUN_REAL_LLM_PCB") == "1"
INA = ROOT / ".work" / "m3" / "ina199_after" / "pcb" / "PCB1.epcb2"
INA_RULES = ROOT / "rules" / "pcb-rules.ina199.json"
EVID = ROOT / "evidence" / "pcb" / "M4" / "multimodel"
KEY_NETS = ["ADC_IN", "INA_OUT", "SENSE_IN_N", "SENSE_IN_P"]
MODELS = ["deepseek-flash", "kimi-k3.1-pro", "glm-5.3"]
INTENT = (
    "本轮只布电流检测与采样关键网络：ADC_IN、INA_OUT、SENSE_IN_P、SENSE_IN_N 四网组成一个网络类"
    "（线宽 8mil、优先级 50）；其余网络（3V3、GND、I2C_SCL、I2C_SDA、LED_A、LED_DRV、LOAD_5V、NC、"
    "RESET、VBUS_5V）本轮不参与自动布线；已有走线全部重布；使用极速模式；不要禁布区、差分对和层方向。"
)


def _board():
    return pc.load_board_summary(INA, board_id="ina199_demo", rules_path=INA_RULES)


def _net_mention_ratio(board, intent: str):
    nets = [str(n) for n in (board.get("nets") or [])]
    mentioned = [n for n in nets if n and n in intent]
    ratio = (len(mentioned) / len(nets)) if nets else 0.0
    return {"mentioned": len(mentioned), "total": len(nets),
            "ratio": round(ratio, 4),
            "level": ("high" if ratio >= 0.8 else ("medium" if ratio >= 0.4 else "low"))}


def _provider_env(model_id: str):
    """从 models.json 取环境变量（不打印 key）；返回 (env, entry)。"""
    import load_models_env as lme

    entries = lme.load_config()
    entry = lme.find_entry(entries, model_id)
    env, notes = lme.build_env(entry, fallback_domain=True)
    return env, entry, notes


def _run_model(model_id: str, board) -> dict:
    env, entry, notes = _provider_env(model_id)
    snapshot = dict(os.environ)
    t0 = time.time()
    try:
        os.environ.clear()
        os.environ.update(snapshot)
        for k, v in env.items():
            if v:
                os.environ[k] = str(v)
        gen = pc.generate_constraints(INTENT, board, max_attempts=2)
        atts = gen.get("attempts") or []
        meta = gen.get("llm_meta") or {}
        out = {
            "schema": "pcb-multimodel-constraints/1",
            "model": model_id,
            "provider": meta.get("provider") or env.get("LLM_PROVIDER"),
            "accepted": bool(gen.get("accepted")),
            "reason": gen.get("reason"),
            "attempts": len(atts),
            "latency_ms": atts[-1].get("latency_ms") if atts else None,
            "usage": meta.get("usage"),
            "finishReason": meta.get("finish_reason"),
            "validation": {
                "passed": bool(gen.get("accepted")),
                "codes": atts[-1].get("codes") if atts else None,
                "errors": (gen.get("errors") or [])[:5],
            },
            "constraints": gen.get("constraints"),
        }
        if gen.get("accepted") and isinstance(gen.get("constraints"), dict):
            tr = pt.translate(gen["constraints"], board)
            out["translation"] = {
                "props": tr.get("props"),
                "warnings": tr.get("warnings"),
                "skipped": tr.get("skipped"),
                "counts": tr.get("counts"),
            }
            # 等价性（与 M4 同款判据：4 关键网 + skipNets 其余 10 网 + 无未实测字段）
            try:
                sys.path.insert(0, str(ROOT / "pcb_cases"))
                import test_pcb_m4_constraints as tcc
                equiv, diffs, summary = tcc._first_run_equiv(tr.get("props") or {}, board, KEY_NETS)
                out["equiv"] = bool(equiv)
                out["equivDiffs"] = diffs
                out["propsSummary"] = summary
            except Exception as exc:  # noqa: BLE001
                out["equiv"] = None
                out["equivError"] = str(exc)[:200]
        neg = pc.negative_controls(board)
        out["negative"] = {"total": neg.get("total"), "blocked": neg.get("blocked"),
                           "allBlocked": bool(neg.get("allBlocked"))}
        out["notes"] = notes
        return out
    except Exception as exc:  # noqa: BLE001
        return {"schema": "pcb-multimodel-constraints/1", "model": model_id,
                "accepted": False, "reason": "EXCEPTION", "error": str(exc)[:500],
                "attempts": 0, "elapsed_ms": int((time.time() - t0) * 1000)}
    finally:
        os.environ.clear()
        os.environ.update(snapshot)


# ---------------------------------------------------------------------------
# 离线：枚举度量 + summary 一致性
# ---------------------------------------------------------------------------

def test_intent_enumeration_metric():
    """意图里把 14 个网名全列出来了 → 枚举度高（已知局限，不宣称泛化）。"""
    board = _board()
    m = _net_mention_ratio(board, INTENT)
    assert m["total"] == 14 and m["mentioned"] >= 4
    assert m["ratio"] >= 0.8 and m["level"] == "high", m
    # 只提关键网、不提其余网 → 比例低
    short = "本轮只布 ADC_IN、INA_OUT、SENSE_IN_P、SENSE_IN_N 四个网络（线宽 8mil）；其余不布；极速模式。"
    m2 = _net_mention_ratio(board, short)
    assert m2["ratio"] < 0.4 and m2["level"] == "low", m2


def test_multimodel_summary_consistent():
    p = EVID / "summary.json"
    if not p.is_file():
        pytest.skip("multimodel evidence not generated yet")
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["schema"] == "pcb-multimodel-summary/1"
    models = d.get("models") or []
    assert len(models) >= 2, "至少 2 家厂商"
    assert d["intentEnumeration"]["level"] in ("low", "medium", "high")
    for m in models:
        assert m["model"] in MODELS
        assert isinstance(m["accepted"], bool)
        if m["accepted"]:
            assert m.get("validationPassed") is True, m
    # 不宣称泛化：枚举度 high 时 summary 必须带 knownLimitation
    if d["intentEnumeration"]["level"] == "high":
        assert "knownLimitation" in d and ("强提示" in d["knownLimitation"] or "泛化" in d["knownLimitation"])


# ---------------------------------------------------------------------------
# 在线（真实 LLM，多厂商）
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not REAL_LLM, reason="RUN_REAL_LLM_PCB not set")
def test_real_multimodel_constraints():
    board = _board()
    EVID.mkdir(parents=True, exist_ok=True)
    results = []
    for mid in MODELS:
        r = _run_model(mid, board)
        r["generatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        (EVID / (mid + ".json")).write_text(json.dumps(r, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8")
        results.append(r)

    summary = {
        "schema": "pcb-multimodel-summary/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "board": {"boardId": "ina199_demo", "pcb": "PCB1.epcb2"},
        "intent": INTENT,
        "intentEnumeration": _net_mention_ratio(board, INTENT),
        "models": [{
            "model": r["model"], "provider": r.get("provider"),
            "accepted": r.get("accepted"), "reason": r.get("reason"),
            "attempts": r.get("attempts"), "latency_ms": r.get("latency_ms"),
            "usage": r.get("usage"),
            "equiv": r.get("equiv"),
            "validationPassed": (r.get("validation") or {}).get("passed"),
            "negativeAllBlocked": (r.get("negative") or {}).get("allBlocked"),
        } for r in results],
        "knownLimitation": (
            "本补测的 intent 把 14 个网名全部逐字列出（netNameMentionRatio="
            + str(_net_mention_ratio(board, INTENT)["ratio"])
            + "），属「强提示」场景；只能证明约束链可换多家模型跑通，不能宣称弱意图/高层语义泛化。"
        ),
    }
    (EVID / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")

    # 至少 2 家 accepted（否则如实失败，不伪造）
    accepted_models = [r for r in results if r.get("accepted")]
    assert len(accepted_models) >= 2, summary
