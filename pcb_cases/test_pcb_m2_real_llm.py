# -*- coding: utf-8 -*-
"""M2 真实 LLM 门（gate：RUN_REAL_LLM_PCB=1 且 provider key 可用，否则 skip）。"""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pcb_constraints as pc  # noqa: E402

REAL = os.environ.get("RUN_REAL_LLM_PCB") == "1"
PCB = ROOT / ".work" / "probe-persist" / "pcb" / "PCB2.epcb2"


@pytest.mark.skipif(not REAL, reason="RUN_REAL_LLM_PCB not set")
def test_real_llm_generates_valid_constraints(tmp_path):
    import llm_client

    if not llm_client.api_key():
        pytest.skip("LLM provider key not configured")

    intent = ("USB 差分对与时钟信号优先布线；电源网络（VBUS/ESP_3V3）加宽到 20mil 并高优先级；"
              "GND 本轮不参与自动布线；U2 周边 120mil 禁布；已有走线全部重布；使用极速模式。")
    res = pc.write_evidence(PCB, intent, evidence_dir=tmp_path, use_llm=True, max_attempts=2)
    gen = res["generation"]
    assert gen is not None
    assert res["negative"]["allBlocked"] is True
    assert gen["accepted"] is True, gen.get("errors")
    out = json.loads((tmp_path / "constraints.json").read_text(encoding="utf-8"))
    assert out["source"] == "llm"
    assert out["validation"]["passed"] is True
    assert (tmp_path / "llm_call.json").is_file()
    assert (tmp_path / "bad_constraints.json").is_file()
    assert (tmp_path / "board_summary.json").is_file()
