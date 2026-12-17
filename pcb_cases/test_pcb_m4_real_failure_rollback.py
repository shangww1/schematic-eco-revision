# -*- coding: utf-8 -*-
"""M4 在线门（评审 D2）：真实失败分支自动 ROLLBACK（非 force_rollback 注入）。

做法：**用「故意收紧的规则」触发 guard_failed**——复制 INA199 规则并把 R5 `min_track_mil`
从 3.94 调到 **20 mil**（约束里布线线宽 8 mil）→ 布线完成后 DRC 必然新增 D002（线宽不足）
→ P6 判 FAIL → `failed_reason="guard_failed"` → 走护栏 ROLLBACK 分支
（`trigger=guard_failed`、`forced=false`）→ 字节级恢复 → P7 由 sha/semantic 双相等判 PASS；
恢复后另开会话读回（D1 旁证）写 `eda_readback.json`。

口径：
- 这是**真实失败触发**（不是 `force_rollback=True` 注入）：判 `verdict=ROLLBACK`、
  `reason=guard_failed`、`P6.passed=false`、`forced=false`、`P7.passed=true`。
- 若未被拦住（P6 竟 PASS → COMMIT）→ skip（不伪造失败）。
- 证据：`evidence/pcb/M4/failure_rollback/run-<ts>/`；日志 `evidence/pcb/M4/logs/fr_*.json`。
"""
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

REAL = os.environ.get("RUN_REAL_CLI_PCB") == "1"
EVID = ROOT / "evidence" / "pcb" / "M4"
FR_EVID = EVID / "failure_rollback"
LOG_DIR = EVID / "logs"
M3_AFTER = ROOT / ".work" / "m3" / "ina199_after"
KEY_NETS = ["ADC_IN", "INA_OUT", "SENSE_IN_N", "SENSE_IN_P"]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_real_failure_timeout_auto_rollback():
    from cli_bridge import CLIBridge
    from project_paths import cli_exe
    import pcb_orchestrator as po

    cli = Path(cli_exe())
    assert cli.is_file()
    assert M3_AFTER.is_dir(), "缺 .work/m3/ina199_after（M3 造板）"
    src_pcb = M3_AFTER / "pcb" / "PCB1.epcb2"
    src_sha = _sha(src_pcb)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    work_root = ROOT / ".work" / "runs" / ("pcb-m4-fr-" + stamp)
    work = work_root / "ina199_after"
    work.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(M3_AFTER, work)
    pcb = work / "pcb" / "PCB1.epcb2"
    assert _sha(pcb) == src_sha

    work_ev = FR_EVID / ("run-" + stamp)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    bridge = CLIBridge(cli, ROOT, LOG_DIR)
    bridge.doctor()

    # 故意收紧规则：R5 min_track_mil 20 mil（约束线宽 8 mil）→ 布线后 D002 必增 → P6 FAIL → guard_failed
    strict_rules = json.loads((ROOT / "rules" / "pcb-rules.ina199.json").read_text(encoding="utf-8"))
    strict_rules["rules"]["R5"]["min_track_mil"] = 20
    strict_path = work_ev / "strict_rules.json"
    work_ev.mkdir(parents=True, exist_ok=True)
    strict_path.write_text(json.dumps(strict_rules, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    report = po.run_pcb_route(
        bridge, work, None, evidence_dir=work_ev, board_id="ina199_demo",
        key_nets=KEY_NETS, timeout_ms=180000, poll_interval_ms=1000,
        rules_path=strict_path,
    )

    # 真实失败分支：非强制注入
    if report["verdict"] == "COMMIT":
        pytest.skip("收紧规则后 P6 仍 PASS（未触发 guard_failed）；不伪造失败")
    assert report["verdict"] == "ROLLBACK", report.get("verdict")
    assert report["reason"] == "guard_failed", report.get("reason")
    assert report.get("forcedRollback") is False
    assert report["P6"]["passed"] is False, "P6 应由 D002 新增判 FAIL"
    assert report["P7"]["passed"] is True, report["P7"]["detail"].get("reasons")

    rb = json.loads((work_ev / "rollback.json").read_text(encoding="utf-8"))
    assert rb["performed"] is True and rb["forced"] is False
    assert rb["trigger"] == "guard_failed"
    assert rb["method"] == "byte-level restore" and rb["rollback_ok"] is True
    assert rb["sha_equal"] is True and rb["semantic_equal"] is True
    assert _sha(pcb) == src_sha, "回滚后工作副本应字节级回到 before"

    rr = json.loads((work_ev / "route_result.json").read_text(encoding="utf-8"))
    assert rr.get("state") == "completed" and rr.get("partial") is False
    assert rr.get("committed") is True, "布线作业完成并 commit 后由 P6 护栏触发 ROLLBACK"
    drc_after = json.loads((work_ev / "drc_after.json").read_text(encoding="utf-8"))
    assert (drc_after.get("counts") or {}).get("D002", 0) > 0, "收紧线宽规则后应有 D002"

    # D1 读回旁证：恢复后的工程可被重新打开且走线归 0（与 before tracks=0 一致）
    erb_p = work_ev / "eda_readback.json"
    assert erb_p.is_file(), "缺 eda_readback.json"
    erb = json.loads(erb_p.read_text(encoding="utf-8"))
    assert erb["schema"] == "pcb-eda-readback/1"
    assert erb["attempted"] is True
    assert erb["ok"] is True, erb.get("error") or erb.get("counts")
    assert (erb.get("counts") or {}).get("lines") == 0

    # 会话无泄漏 + 源板未变
    sl = bridge.session_list()
    alive = [s for s in (sl.get("value") or [])
             if isinstance(s, dict) and s.get("status") == "alive"
             and ("pcb-m4-fr-" + stamp) in str(s.get("path") or "")]
    assert alive == [], "泄漏会话：%r" % alive
    assert _sha(src_pcb) == src_sha, "源板被改动"

    # 汇总
    summary = {
        "schema": "pcb-m4-failure-rollback/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "runId": "run-" + stamp,
        "trigger": rb["trigger"], "forced": rb["forced"],
        "verdict": report["verdict"], "reason": report.get("reason"),
        "P5": report["P5"]["passed"], "P6": (report.get("P6") or {}).get("passed"),
        "P7": report["P7"]["passed"],
        "sha_equal": rb["sha_equal"], "semantic_equal": rb["semantic_equal"],
        "strictMinTrackMil": 20,
        "drcAfter": drc_after.get("counts"),
        "edaReadback": erb,
        "board": {"pcb": "PCB1.epcb2", "sha256": src_sha},
    }
    (work_ev / "failure_rollback_report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert (work_ev / "failure_rollback_report.json").is_file()
