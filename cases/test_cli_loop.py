# -*- coding: utf-8 -*-
"""真实 CLI 闭环测试（默认 skip；RUN_REAL_CLI=1 且客户端可用时运行）。

本测试执行 run_real_revision()，所有 before/after 网表来自真实 CLI 导出，
负对照必须使 diff≠0。任一门失败即失败，不用离线结果冒充。
"""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

CLI = "C:/eda/lceda-pro-4.1.100/lceda-pro.exe"
PROJECT = ROOT / ".work" / "eprj3" / "esp32-s31" / "esp32-s31.eprj3"
REAL = os.environ.get("RUN_REAL_CLI") == "1"


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI not set")
def test_real_cli_closed_loop():
    if not PROJECT.is_file():
        pytest.skip("example .eprj3 copy missing")
    from agent import run_real_revision
    from cli_bridge import CLIBridge

    bridge = CLIBridge(CLI, ROOT, ROOT / "evidence" / "logs")
    try:
        bridge.doctor()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("CLI bridge unavailable: %s" % exc)

    report = run_real_revision(
        bridge, PROJECT, "把 I2C 相关器件聚拢，其它别动", require_page_count=5
    )
    assert report["status"] == "PASS", json.dumps(report, ensure_ascii=False)[:2000]
    assert report["verdict"] == "COMMIT"
    assert report["intentSource"] in ("llm", "fallback")

    negative = json.loads((ROOT / "evidence" / "negative_control.json").read_text(encoding="utf-8"))
    assert negative["status"] == "PASS"
    assert negative["diff"]["equivalent"] is False, "negative control must break diff=0"
    assert negative["can_save"] is False

    guards = json.loads((ROOT / "evidence" / "guard_real_path.json").read_text(encoding="utf-8"))
    assert guards["stub"]["passed"] is True
    assert guards["readback"]["passed"] is True
    assert guards["can_save"] is True

    session_log = (ROOT / "evidence" / "logs" / "cli_session_list_after.json").read_text(encoding="utf-8")
    # closed 会话仍会留在列表里（status=closed），只有 alive 才算泄漏。
    idx = session_log.find("{")
    assert idx >= 0
    session_data, _ = json.JSONDecoder().raw_decode(session_log[idx:])
    alive = [
        str(s.get("sessionId"))
        for s in (session_data.get("value") or [])
        if isinstance(s, dict) and s.get("status") == "alive"
    ]
    assert report["sessionId"] not in alive, "session leaked"


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI not set")
def test_layout_hazard_probe_is_rejected():
    """安全测试：单独移动高引脚元件必须被护栏拦截，而不是被误当成净等价改动。"""
    if not PROJECT.is_file():
        pytest.skip("example .eprj3 copy missing")
    from agent import run_layout_hazard_probe
    from cli_bridge import CLIBridge

    bridge = CLIBridge(CLI, ROOT, ROOT / "evidence" / "logs")
    try:
        bridge.doctor()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("CLI bridge unavailable: %s" % exc)

    record = run_layout_hazard_probe(bridge, PROJECT)
    assert record["status"] == "PASS", json.dumps(record, ensure_ascii=False)[:2000]
    assert record["diff"]["equivalent"] is False
    assert record["can_save"] is False
    assert record["stub"]["passed"] is False
    assert record["verdict"] == "ROLLBACK"
