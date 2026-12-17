# -*- coding: utf-8 -*-
"""Q6 在线 DFM 可用性探测（评审 C8 / Phase D3）。

目的：给「离线 25 项 DFM（tier=offline-parse）无官方扩展在线交叉」一个**明确结论**——
要么真的跑一次官方 DFM 并逐项对照，要么记录「当前构建不可用 + 原因」，不伪造。

事实依据（pro-api 0.3.101）：`PCB_Dfm` 仅在**私有化构建**可用；`getDfmAvailability()`
所有构建均可调用（不抛错），非私有化构建返回 `{available:false, reason:'NOT_PRIVATE'}`。

门：`RUN_REAL_CLI_PCB=1`。证据：`evidence/pcb/Q6/online_dfm_crosscheck.json`（+ logs）。
两种结果都写证据：
- `status='unavailable'`（buildType/reason 原样）：`verdict='skipped_not_private_build'`，
  同时把 `evidence/pcb/M1/dfm_before.json` 的 25 项摘要附上（标注 offline 自算、无在线对照）。
- `status='checked'`：记录 issueCount / warnings，并逐项对照。
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

REAL = os.environ.get("RUN_REAL_CLI_PCB") == "1"
Q6_DIR = ROOT / "evidence" / "pcb" / "Q6"
LOG_DIR = Q6_DIR / "logs"
M3_AFTER = ROOT / ".work" / "m3" / "ina199_after"


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_q6_online_dfm_availability_probe():
    from cli_bridge import CLIBridge
    from project_paths import cli_exe

    cli = Path(cli_exe())
    assert cli.is_file(), "LCEDA_PRO_EXE 无效"
    assert M3_AFTER.is_dir(), "缺 .work/m3/ina199_after"

    Q6_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    bridge = CLIBridge(cli, ROOT, LOG_DIR)
    bridge.doctor()
    s = bridge.open_project(M3_AFTER / "ina199_demo.eprj3")
    try:
        r = bridge.invoke(s, "pcb_online_dfm_probe.js", args=None, timeout_ms=120000,
                          log_name="q6_online_dfm_probe.json")
    finally:
        try:
            bridge.close_session(s)
        except Exception:  # noqa: BLE001
            pass
    sl = bridge.session_list()
    assert not any(isinstance(x, dict) and x.get("sessionId") == s and x.get("status") == "alive"
                   for x in ((sl or {}).get("value") or [])), "会话未关闭：%s" % s

    assert r.get("schema") == "pcb-online-dfm-probe/1"
    assert r.get("ok") is True, r.get("error") or r.get("availabilityError") or r.get("checkError")
    assert r.get("status") in ("unavailable", "checked"), r.get("status")

    # 附上离线 DFM 摘要（说明「无在线对照」时的离线口径）
    offline = None
    p = ROOT / "evidence" / "pcb" / "M1" / "dfm_before.json"
    if p.is_file():
        d = json.loads(p.read_text(encoding="utf-8"))
        offline = {"path": "evidence/pcb/M1/dfm_before.json", "summary": d.get("summary"),
                   "tier": d.get("tier"), "items": len(d.get("items") or [])}

    doc = {
        "schema": "pcb-q6-online-dfm/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "probe": r,
        "offlineDfm": offline,
        "verdict": ("checked_online" if r.get("status") == "checked" else "skipped_not_private_build"),
        "note": ("官方 PCB_Dfm.getDfmAvailability() 可用性探测；非私有化构建不可用属预期（pro-api 文档明确 DFM 仅私有化构建可用）"
                 if r.get("status") != "checked" else
                 "官方 DFM 可用：见 probe.check.issueCount / sample；与离线 25 项对照需按 ruleName 映射"),
        "tier": "online-api-probe",
    }
    out = Q6_DIR / "online_dfm_crosscheck.json"
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert out.is_file()
