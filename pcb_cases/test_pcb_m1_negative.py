# -*- coding: utf-8 -*-
"""M1 负对照（P2）：每条规则造一处违规必须被检出（规则不能恒真）。

- 读 evidence/pcb/M1/negative_control.json 的结论
- 现场重跑 scripts/pcb_m1_negative.js 复核（约 4s，离线）
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EVID = ROOT / "evidence" / "pcb" / "M1"


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node not on PATH")
    return exe


def test_negative_control_evidence_all_detected():
    p = EVID / "negative_control.json"
    assert p.is_file()
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["schema"] == "pcb-negative-control/1"
    assert d["all_detected"] is True
    cases = d["cases"]
    rules = {c["rule"] for c in cases}
    assert rules == {"R1", "R2", "R3", "R4", "R5"}
    for c in cases:
        assert c["detected"] is True, c
    # R4 明/暗两态都在（fail 检测 + pass 不误报）
    r4 = [c for c in cases if c["rule"] == "R4"]
    assert {c["status"] for c in r4} == {"fail", "pass"}


def test_negative_control_rerun_detects():
    proc = subprocess.run(
        [_node(), str(ROOT / "scripts" / "pcb_m1_negative.js")],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[:500]
    d = json.loads((EVID / "negative_control.json").read_text(encoding="utf-8"))
    assert d["all_detected"] is True
    by_rule = {}
    for c in d["cases"]:
        by_rule.setdefault(c["rule"], []).append(c["detected"])
    for r in ("R1", "R2", "R3", "R4", "R5"):
        assert r in by_rule and all(by_rule[r]), r
