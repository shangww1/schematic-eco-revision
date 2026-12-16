# -*- coding: utf-8 -*-
"""M4 在线门（S1 回滚语义探针；S4 全流程测试后续追加在此文件）。

gate：`RUN_REAL_CLI_PCB=1` 且 EDA 在线（`LCEDA_PRO_EXE` 指向已安装客户端）。
对象：脚本生成的 INA199 after 板（`scripts/build_ina199_demo.js --variant after`，placement-only），
      每个变体一份独立工作副本（`.work/runs/pcb-m4-s1-<ts>/<variant>/ina199_after`）。
首跑 props（M4 计划 §4）：4 个关键网（ADC_IN / INA_OUT / SENSE_IN_N / SENSE_IN_P），
      skipNets 其余 10 网；不传 layers / pairClasses / extraPairs / gap。

S1 要回答的 3 个问题（M4 计划 §1）：
  ① 命令组能否包住 `startAutoRouting`；（beginCommandGroup → start → completed → rollbackCommandGroup）
  ② 不 commit 直接 rollback → 在线走线是否归零；
  ③ commit 后 `undoLastCommandGroup` 是否可撤销（归零）。

变体：
  - wrap_control      单 invoke：无命令组 → start → poll → 回读（基线：布线确实产生走线）
  - wrap_rollback     单 invoke：begin → start → poll → 回读 → rollback → 回读
  - wrap_commitUndo   单 invoke：begin → start → poll → 回读 → commit → 回读 → undo → 回读
  - cross_rollback    跨 invoke（编排器式）：begin / start / status 轮询 / 回读 / rollback / 回读
  - cross_commitUndo  跨 invoke：begin / start / status 轮询 / 回读 / commit / 回读 / undo / 回读
  - followup.residue_check  对 rollback 后的残线做复查：rollback → 回读 → 等 2s 再回读（排除异步竞态）
                            → 再调 undoLastCommandGroup（看残线是否在 undo 历史里）→ 回读

证据：`evidence/pcb/M4/rollback_probe.json`；CLI 日志 `evidence/pcb/M4/logs/rb*.json`。
原则（与 pairClasses 探针一致）：**只断言探针跑了 + 证据落盘**（且布线后在线走线数 > 0，
说明探针有可观测对象）；Yes/No 结论写证据文件 + 最终 `M4_FINDINGS.md`，不在断言里预设。
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

REAL = os.environ.get("RUN_REAL_CLI_PCB") == "1"
EVID = ROOT / "evidence" / "pcb" / "M4"
LOG_DIR = EVID / "logs"
INVOKE_JS = "pcb_autoroute_invoke.js"
BUILD_JS = ROOT / "scripts" / "build_ina199_demo.js"

# 首跑参数（M4 计划 §4；INA199 after 板 14 网）
KEY_NETS = ["ADC_IN", "INA_OUT", "SENSE_IN_N", "SENSE_IN_P"]
SKIP_NETS = ["3V3", "GND", "I2C_SCL", "I2C_SDA", "LED_A", "LED_DRV", "LOAD_5V", "NC", "RESET", "VBUS_5V"]
PROPS = {
    "optimization": 2,
    "existingPrimitiveMode": "remove",
    "engineConfig": {
        "classes": [{"name": "M4_KEY", "nets": KEY_NETS, "width": 8, "priority": 50}],
        "skipNets": SKIP_NETS,
    },
}

TERMINAL = ("completed", "failed", "cancelled", "canceled", "error")


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node not on PATH")
    return exe


def _build_after(out_dir: Path) -> Path:
    """用 M3 生成器造 INA199 after 板（确定性；placement-only）。返回工程目录。"""
    proc = subprocess.run(
        [_node(), str(BUILD_JS), "--variant", "after", "--out", str(out_dir), "--force"],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-1200:] + proc.stdout[-800:]
    assert (out_dir / "ina199_demo.eprj3").is_file(), "build 未产出工程文件"
    return out_dir


def _fresh_project(base: Path, runs_root: Path, tag: str) -> Path:
    """每个变体一份独立工作副本：先删再拷，返回 .eprj3 工程文件路径。"""
    dst = runs_root / tag / "ina199_after"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(base, dst)
    return dst / "ina199_demo.eprj3"


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_s1_rollback_semantics_probe():
    from cli_bridge import CLIBridge
    from project_paths import cli_exe

    cli = Path(cli_exe())
    assert cli.is_file()
    EVID.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    stamp = "pcb-m4-s1-%d" % (int(time.time() * 1000) % 10_000_000)
    runs_root = ROOT / ".work" / "runs" / stamp
    base = _build_after(runs_root / "base" / "ina199_after")

    bridge = CLIBridge(cli, ROOT, LOG_DIR)
    bridge.doctor()
    seq = {"n": 0}

    def inv(session, **args):
        seq["n"] += 1
        a = dict(args)
        return bridge.invoke(
            session, INVOKE_JS, args=a, timeout_ms=180000,
            log_name="rb%02d_%s.json" % (seq["n"], a.get("action", "x")),
        )

    def wrap(tag, mode):
        proj = _fresh_project(base, runs_root, tag)
        s = bridge.open_project(proj)
        try:
            r = inv(s, action="wrap", mode=mode, props=PROPS, name="M4_S1_" + tag,
                    maxWaitMs=90000, intervalMs=1500, withLog=True)
            r["workCopy"] = "%s/%s/ina199_after" % (stamp, tag)
            return r
        finally:
            bridge.close_session(s)

    def poll(session, job_id, max_wait=150.0, interval=2.0):
        t0 = time.time()
        polls = []
        last = None
        while time.time() - t0 < max_wait:
            r = inv(session, action="status", jobId=job_id)
            st = r.get("status") if isinstance(r.get("status"), dict) else None
            polls.append({
                "t": round(time.time() - t0, 1),
                "state": st.get("state") if st else None,
                "progress": st.get("progress") if st else None,
                "partial": st.get("partial") if st else None,
                "found": r.get("found"),
            })
            last = r
            if st and st.get("state") in TERMINAL:
                break
            time.sleep(interval)
        return last, polls

    def cross_flow(tag, end_action):
        """跨 invoke 流程：begin → start → status 轮询 → 回读 → commit/rollback（+ undo）→ 回读。"""
        proj = _fresh_project(base, runs_root, tag)
        s = bridge.open_project(proj)
        try:
            run = {"mode": "crossInvoke:" + end_action, "workCopy": "%s/%s/ina199_after" % (stamp, tag)}
            b = inv(s, action="begin", name="M4_S1_" + tag)
            run["begin"] = {k: b.get(k) for k in ("open", "group", "groupError")}
            gid = (b.get("group") or {}).get("groupId") if isinstance(b.get("group"), dict) else None
            run["groupId"] = gid

            rb0 = inv(s, action="readback")
            run["linesBefore"] = rb0.get("counts")

            stt = inv(s, action="start", props=PROPS)
            run["start"] = stt.get("start")
            job_hint = stt.get("start") if isinstance(stt.get("start"), dict) else {}
            job = job_hint.get("job") if isinstance(job_hint, dict) else None
            jid = job.get("jobId") if isinstance(job, dict) else None

            if jid:
                last, polls = poll(s, jid)
                run["polls"] = polls
                run["lastStatus"] = last.get("status") if last else None

            rb1 = inv(s, action="readback")
            run["linesAfterRoute"] = rb1.get("counts")
            run["byNetAfterRoute"] = rb1.get("byNet")

            if end_action == "rollback":
                r1 = inv(s, action="rollback", groupId=gid)
                run["rollback"] = {"result": r1.get("rollback"), "error": r1.get("rollbackError")}
                rb2 = inv(s, action="readback")
                run["linesAfterRollback"] = rb2.get("counts")
                run["byNetAfterRollback"] = rb2.get("byNet")
            else:  # commitUndo
                c1 = inv(s, action="commit", groupId=gid)
                run["commit"] = {"result": c1.get("commit"), "error": c1.get("commitError")}
                rb2 = inv(s, action="readback")
                run["linesAfterCommit"] = rb2.get("counts")
                u1 = inv(s, action="undo")
                run["undo"] = {"result": u1.get("undo"), "error": u1.get("undoError")}
                rb3 = inv(s, action="readback")
                run["linesAfterUndo"] = rb3.get("counts")
                run["byNetAfterUndo"] = rb3.get("byNet")
            return run
        finally:
            bridge.close_session(s)

    result = {
        "schema": "pcb-rollback-probe/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "board": "ina199_demo after（脚本生成，placement-only；工作副本，母本只读）",
        "props": PROPS,
        "runs": {},
    }

    # 单 invoke 变体（避免跨 invoke 重开文档干扰）
    result["runs"]["wrap_control"] = wrap("wrap_control", "control")
    result["runs"]["wrap_rollback"] = wrap("wrap_rollback", "rollback")
    result["runs"]["wrap_commitUndo"] = wrap("wrap_commitUndo", "commitUndo")
    # 跨 invoke 变体（编排器式）
    result["runs"]["cross_rollback"] = cross_flow("cross_rollback", "rollback")
    result["runs"]["cross_commitUndo"] = cross_flow("cross_commitUndo", "commitUndo")

    # 复查：rollback 后残线是否为竞态 / 能否被再次 undo 清掉
    proj = _fresh_project(base, runs_root, "residue_check")
    s = bridge.open_project(proj)
    try:
        run = {"workCopy": "%s/residue_check/ina199_after" % stamp}
        b = inv(s, action="begin", name="M4_S1_RESIDUE")
        gid = (b.get("group") or {}).get("groupId") if isinstance(b.get("group"), dict) else None
        run["groupId"] = gid
        run["linesBefore"] = inv(s, action="readback").get("counts")
        stt = inv(s, action="start", props=PROPS)
        run["start"] = stt.get("start")
        job_hint = stt.get("start") if isinstance(stt.get("start"), dict) else {}
        job = job_hint.get("job") if isinstance(job_hint, dict) else None
        jid = job.get("jobId") if isinstance(job, dict) else None
        if jid:
            last, polls = poll(s, jid)
            run["polls"] = polls
            run["lastStatus"] = last.get("status") if last else None
        run["linesAfterRoute"] = inv(s, action="readback").get("counts")
        r1 = inv(s, action="rollback", groupId=gid)
        run["rollback"] = {"result": r1.get("rollback"), "error": r1.get("rollbackError")}
        run["linesAfterRollback"] = inv(s, action="readback").get("counts")
        time.sleep(2.0)
        run["linesAfterRollbackSettle2s"] = inv(s, action="readback").get("counts")
        u1 = inv(s, action="undo")
        run["undoAfterRollback"] = {"result": u1.get("undo"), "error": u1.get("undoError")}
        run["linesAfterUndoAfterRollback"] = inv(s, action="readback").get("counts")
    finally:
        bridge.close_session(s)
    result["followup"] = {"residue_check": run}

    out_path = EVID / "rollback_probe.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 只断言：探针跑了 + 证据落盘 + 布线确实产生了可观测的在线走线（否则 rollback/undo 的「归零」无意义）
    assert out_path.is_file()
    assert set(result["runs"]) == {
        "wrap_control", "wrap_rollback", "wrap_commitUndo", "cross_rollback", "cross_commitUndo"
    }
    for tag, run in result["runs"].items():
        after = run.get("linesAfterRoute") or {}
        assert isinstance(after.get("lines"), int) and after["lines"] > 0, (
            "%s: 布线后在线走线数应为正（探针无可观测对象）: %r" % (tag, after)
        )
    rc = result["followup"]["residue_check"]
    assert (rc.get("linesAfterRoute") or {}).get("lines", 0) > 0


# ===========================================================================
# S4：INA199 首跑（官方自动布线 → P5/P6/P7/P10），证据 evidence/pcb/M4/run-<ts>/
# ===========================================================================

S4_CONSTRAINTS = EVID / "constraints" / "constraints.json"
S4_TRANSLATION = EVID / "constraints" / "translation.json"
M3_AFTER = ROOT / ".work" / "m3" / "ina199_after"


def _sha256_file(p: Path) -> str:
    import hashlib

    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _s4_summary(rep: dict) -> dict:
    """从 pcb_run_report 里抽关键数字（供 s4_report.json，不另算）。"""
    p5 = rep.get("P5") or {}
    p6 = rep.get("P6") or {}
    p7 = rep.get("P7") or {}
    p10 = rep.get("P10") or {}
    p5d = p5.get("detail") or {}
    p6d = p6.get("detail") or {}
    p7d = p7.get("detail") or {}
    p10d = p10.get("detail") or {}
    return {
        "verdict": rep.get("verdict"),
        "P5": {"passed": p5.get("passed"), "rate": p5d.get("rate"),
               "required": p5d.get("required"), "routed": p5d.get("routed")},
        "P6": {"passed": p6.get("passed"), "netlistEqual": p6d.get("netlistEqual"),
               "drcTotalBefore": p6d.get("drcTotalBefore"), "drcTotalAfter": p6d.get("drcTotalAfter"),
               "drcDelta": p6d.get("drcDelta")},
        "P7": {"passed": p7.get("passed"), "status": p7d.get("status"),
               "performed": p7d.get("performed"), "rollbackOk": p7d.get("rollbackOk"),
               "method": p7d.get("method")},
        "P10": {"passed": p10.get("passed"),
                "violationsBefore": (p10d.get("before") or {}).get("violations"),
                "violationsAfter": (p10d.get("after") or {}).get("violations")},
        "diskPersisted": (rep.get("diskPersistence") or {}).get("persisted"),
        "diskStable": (rep.get("diskPersistence") or {}).get("stable"),
        "reason": rep.get("reason"),
    }


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_s4_ina199_route_commit_and_rollback():
    """S4：用 S4a 的 LLM 约束在 INA199 after 板上做真实自动布线首跑。

    - 板**复制** `.work/m3/ina199_after`（重建板 sha 与 constraints.json 不一致：现建 af21db… vs 约束 30936e…）；
    - commit 运行：verdict=COMMIT，P5/P6/P10 passed，P7 not_exercised，disk persisted；
    - rollback 运行（新副本 + force_rollback=True）：verdict=ROLLBACK，P5/P6/P10 仍 passed，
      P7 passed（字节级恢复后 sha 回到 before）；
    - 证据落 `evidence/pcb/M4/run-<ts>/{commit,rollback}/` + 根 `s4_report.json`。
    """
    from cli_bridge import CLIBridge
    from project_paths import cli_exe
    import pcb_orchestrator as po

    assert S4_CONSTRAINTS.is_file(), "缺 S4a 约束证据：%s" % S4_CONSTRAINTS
    assert S4_TRANSLATION.is_file()
    cdoc = json.loads(S4_CONSTRAINTS.read_text(encoding="utf-8"))
    assert cdoc["source"] == "llm" and cdoc["validation"]["passed"] is True
    assert cdoc["boardId"] == "ina199_demo"
    board_sha = cdoc["pcbSha256"]
    constraints = cdoc["constraints"]
    want_props = json.loads(S4_TRANSLATION.read_text(encoding="utf-8"))["translation"]["props"]

    src_pcb = M3_AFTER / "pcb" / "PCB1.epcb2"
    assert src_pcb.is_file(), "缺 M3 生成板 %s" % M3_AFTER
    assert _sha256_file(src_pcb) == board_sha, (
        "源板 sha 与 constraints.json 不一致（板须为复制，不得重建）")

    cli = Path(cli_exe())
    assert cli.is_file()
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    stamp = "run-%s" % time.strftime("%Y%m%d-%H%M%S")
    run_root = EVID / stamp
    runs_root = ROOT / ".work" / "runs" / ("pcb-m4-s4-" + stamp)

    work_c = runs_root / "commit" / "ina199_after"
    work_r = runs_root / "rollback" / "ina199_after"
    for dst in (work_c, work_r):
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(M3_AFTER, dst)
        assert _sha256_file(dst / "pcb" / "PCB1.epcb2") == board_sha

    bridge = CLIBridge(cli, ROOT, LOG_DIR)
    bridge.doctor()

    ev_c = run_root / "commit"
    ev_r = run_root / "rollback"

    # ---------- 运行 1：正常（预期 COMMIT） ----------
    rep_c = po.run_pcb_route(bridge, work_c, constraints, evidence_dir=ev_c,
                             board_id="ina199_demo", timeout_ms=180000, poll_interval_ms=2000)
    assert rep_c["verdict"] == "COMMIT", "commit 运行未 COMMIT：%r / %r" % (rep_c.get("reason"), rep_c.get("P6"))
    assert rep_c["P5"]["passed"] is True, rep_c["P5"]["detail"].get("reasons")
    assert rep_c["P6"]["passed"] is True, rep_c["P6"]["detail"].get("reasons")
    assert rep_c["P10"]["passed"] is True, rep_c["P10"]["detail"].get("reasons")
    assert rep_c["P7"]["passed"] is None and rep_c["P7"]["detail"].get("status") == "not_exercised"

    props_c = json.loads((ev_c / "props.json").read_text(encoding="utf-8"))
    assert props_c == want_props, "编排器 props 与 S4a translation.props 不一致"
    tr_c = json.loads((ev_c / "translation.json").read_text(encoding="utf-8"))
    assert tr_c["boardId"] == "ina199_demo" and tr_c["source"] == "constraints"

    pcb_c = work_c / "pcb" / "PCB1.epcb2"
    assert po.pad_netlist(pcb_c)["counts"]["tracks"] > 0
    assert po.route_rate(pcb_c, KEY_NETS)["totals"]["rate"] > 0
    disk_c = json.loads((ev_c / "disk_persistence.json").read_text(encoding="utf-8"))
    assert disk_c["persisted"] is True and disk_c["stable"] is True
    rb_c = json.loads((ev_c / "rollback.json").read_text(encoding="utf-8"))
    assert rb_c["performed"] is False
    rr_c = json.loads((ev_c / "route_result.json").read_text(encoding="utf-8"))
    assert rr_c["state"] == "completed" and rr_c["committed"] is True

    for name in ("before.epcb2.gz", "after.epcb2.gz", "props.json", "translation.json",
                 "review_before.json", "review_after.json",
                 "drc_before.json", "drc_after.json", "drc_before_full.json", "drc_after_full.json",
                 "dfm_before.json", "dfm_after.json", "netlist_before.json", "netlist_after.json",
                 "route_rate_before.json", "route_rate_after.json",
                 "job_log.json", "route_result.json", "disk_persistence.json",
                 "rollback.json", "pcb_run_report.json", "MANIFEST.sha256.json"):
        assert (ev_c / name).is_file(), "commit 运行缺证据文件 %s" % name
    man_c = json.loads((ev_c / "MANIFEST.sha256.json").read_text(encoding="utf-8"))
    assert "before.epcb2.gz" in man_c["files"] and "after.epcb2.gz" in man_c["files"]

    # ---------- 运行 2：强制回滚（取 P7 证据；字节级恢复） ----------
    rep_r = po.run_pcb_route(bridge, work_r, constraints, evidence_dir=ev_r,
                             board_id="ina199_demo", timeout_ms=180000, poll_interval_ms=2000,
                             force_rollback=True)
    assert rep_r["verdict"] == "ROLLBACK", rep_r.get("reason")
    assert rep_r["forcedRollback"] is True
    assert rep_r["P5"]["passed"] is True and rep_r["P6"]["passed"] is True and rep_r["P10"]["passed"] is True
    assert rep_r["P7"]["passed"] is True, rep_r["P7"]["detail"].get("reasons")
    rb_r = json.loads((ev_r / "rollback.json").read_text(encoding="utf-8"))
    assert rb_r["performed"] is True and rb_r["forced"] is True
    assert rb_r["method"] == "byte-level restore" and rb_r["trigger"] == "forced"
    assert rb_r["rollback_ok"] is True and rb_r["sha_equal"] is True and rb_r["semantic_equal"] is True
    pcb_r = work_r / "pcb" / "PCB1.epcb2"
    assert _sha256_file(pcb_r) == board_sha, "回滚后工作副本 sha 未回到 before"
    assert po.semantic_fingerprint(pcb_r)["counts"]["tracks"] == 0
    for name in ("route_result.json", "job_log.json", "disk_persistence.json", "rollback.json",
                 "pcb_run_report.json", "MANIFEST.sha256.json", "review_after.json", "dfm_after.json"):
        assert (ev_r / name).is_file(), "rollback 运行缺证据文件 %s" % name

    # ---------- 会话 / 源板未变 ----------
    sl = bridge.session_list()
    alive = [s for s in (sl.get("value") or [])
             if isinstance(s, dict) and s.get("status") == "alive"
             and ("pcb-m4-s4-" + stamp) in str(s.get("path") or "")]
    assert alive == [], "泄漏会话：%r" % alive
    assert _sha256_file(src_pcb) == board_sha, "源板被改动"

    # ---------- 汇总报告 ----------
    s4 = {
        "schema": "pcb-m4-s4-report/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "runId": stamp,
        "board": {"pcb": "PCB1.epcb2", "sha256": board_sha, "boardId": "ina199_demo"},
        "constraints": {"path": "evidence/pcb/M4/constraints/constraints.json",
                        "sha256": _sha256_file(S4_CONSTRAINTS), "source": "llm"},
        "props": want_props,
        "commit": dict(_s4_summary(rep_c), dir="%s/commit" % stamp),
        "rollback": dict(_s4_summary(rep_r), dir="%s/rollback" % stamp),
        "sessions": {"aliveAfter": 0},
    }
    (run_root / "s4_report.json").write_text(
        json.dumps(s4, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert (run_root / "s4_report.json").is_file()


# ===========================================================================
# S4 第二轮：扩网到 7 网（+3V3 / I2C_SDA / I2C_SCL；GND 等 7 网仍 skip）
# 证据：evidence/pcb/M4/round2/{constraints 已由 LLM gate 生成, run-<ts>/{commit,rollback}/, round2_report.json}
# ===========================================================================

R2_EVID = EVID / "round2"
R2_CONSTRAINTS = R2_EVID / "constraints" / "constraints.json"
R2_TRANSLATION = R2_EVID / "constraints" / "translation.json"


def _r2_key_nets():
    """第二轮关键网（7 个）与 test_pcb_m4_constraints 保持同一来源，避免两处漂移。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_pcb_m4_constraints as tcc
    return list(tcc.KEY_NETS_R2)


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_s4_round2_expand_route():
    """第二轮：用第二轮 LLM 约束（7 网）在 INA199 after 板上跑自动布线（commit + 强制回滚）。

    - 约束/翻译：`evidence/pcb/M4/round2/constraints/`（由 test_real_llm_ina199_round2_expand_chain 生成）；
    - 板：复制 `.work/m3/ina199_after`（与 constraints.json 的 pcbSha256 一致）；
    - 不预设 outcome：断言流水线行为正确（state=completed、证据齐备、判据/passed 自洽），
      实际 rate / DRC / DFM 数字写入 round2_report.json 供结论。
    """
    from cli_bridge import CLIBridge
    from project_paths import cli_exe
    import pcb_orchestrator as po

    assert R2_CONSTRAINTS.is_file(), "缺第二轮约束证据：%s（先跑 RUN_REAL_LLM_PCB=1 的 round2 chain gate）" % R2_CONSTRAINTS
    assert R2_TRANSLATION.is_file()
    cdoc = json.loads(R2_CONSTRAINTS.read_text(encoding="utf-8"))
    assert cdoc["source"] == "llm" and cdoc["validation"]["passed"] is True
    assert cdoc["boardId"] == "ina199_demo"
    board_sha = cdoc["pcbSha256"]
    constraints = cdoc["constraints"]
    want_props = json.loads(R2_TRANSLATION.read_text(encoding="utf-8"))["translation"]["props"]
    key_nets = _r2_key_nets()
    assert len(key_nets) == 7

    src_pcb = M3_AFTER / "pcb" / "PCB1.epcb2"
    assert src_pcb.is_file()
    assert _sha256_file(src_pcb) == board_sha, "源板 sha 与第二轮 constraints.json 不一致"

    cli = Path(cli_exe())
    assert cli.is_file()
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    stamp = "run-%s" % time.strftime("%Y%m%d-%H%M%S")
    run_root = R2_EVID / stamp
    runs_root = ROOT / ".work" / "runs" / ("pcb-m4-s4-r2-" + stamp)

    work_c = runs_root / "commit" / "ina199_after"
    work_r = runs_root / "rollback" / "ina199_after"
    for dst in (work_c, work_r):
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(M3_AFTER, dst)
        assert _sha256_file(dst / "pcb" / "PCB1.epcb2") == board_sha

    bridge = CLIBridge(cli, ROOT, LOG_DIR)
    bridge.doctor()

    ev_c = run_root / "commit"
    ev_r = run_root / "rollback"

    # ---------- 运行 1：正常（预期 COMMIT；若判据失败则如实 ROLLBACK） ----------
    rep_c = po.run_pcb_route(bridge, work_c, constraints, evidence_dir=ev_c,
                             board_id="ina199_demo", key_nets=key_nets,
                             timeout_ms=180000, poll_interval_ms=2000)
    assert rep_c["verdict"] in ("COMMIT", "ROLLBACK"), rep_c.get("verdict")
    for p in ("P5", "P6", "P10"):
        assert rep_c[p] is not None and isinstance(rep_c[p].get("passed"), bool), p
    if rep_c["verdict"] == "COMMIT":
        assert rep_c["P5"]["passed"] and rep_c["P6"]["passed"] and rep_c["P10"]["passed"]
        assert rep_c["P7"]["passed"] is None and rep_c["P7"]["detail"].get("status") == "not_exercised"
    else:
        assert rep_c.get("reason") == "guard_failed", "非判据原因的 ROLLBACK: %r" % rep_c.get("reason")
        assert rep_c["P7"]["passed"] is True

    props_c = json.loads((ev_c / "props.json").read_text(encoding="utf-8"))
    assert props_c == want_props, "编排器 props 与第二轮 translation.props 不一致"
    for name in ("before.epcb2.gz", "after.epcb2.gz", "props.json", "translation.json",
                 "review_before.json", "review_after.json",
                 "drc_before.json", "drc_after.json", "dfm_before.json", "dfm_after.json",
                 "netlist_before.json", "netlist_after.json",
                 "route_rate_before.json", "route_rate_after.json",
                 "job_log.json", "route_result.json", "disk_persistence.json",
                 "rollback.json", "pcb_run_report.json", "MANIFEST.sha256.json"):
        assert (ev_c / name).is_file(), "round2 commit 运行缺证据文件 %s" % name
    rr_c = json.loads((ev_c / "route_result.json").read_text(encoding="utf-8"))
    assert rr_c["state"] == "completed" and rr_c["partial"] is False

    # ---------- 运行 2：强制回滚（取 P7 证据；字节级恢复） ----------
    rep_r = po.run_pcb_route(bridge, work_r, constraints, evidence_dir=ev_r,
                             board_id="ina199_demo", key_nets=key_nets,
                             timeout_ms=180000, poll_interval_ms=2000,
                             force_rollback=True)
    assert rep_r["verdict"] == "ROLLBACK" and rep_r["forcedRollback"] is True
    assert rep_r["P7"]["passed"] is True, rep_r["P7"]["detail"].get("reasons")
    rb_r = json.loads((ev_r / "rollback.json").read_text(encoding="utf-8"))
    assert rb_r["performed"] is True and rb_r["forced"] is True
    assert rb_r["method"] == "byte-level restore" and rb_r["rollback_ok"] is True
    assert _sha256_file(work_r / "pcb" / "PCB1.epcb2") == board_sha, "回滚后 sha 未回到 before"

    # ---------- 会话 / 源板未变 ----------
    sl = bridge.session_list()
    alive = [s for s in (sl.get("value") or [])
             if isinstance(s, dict) and s.get("status") == "alive"
             and ("pcb-m4-s4-r2-" + stamp) in str(s.get("path") or "")]
    assert alive == [], "泄漏会话：%r" % alive
    assert _sha256_file(src_pcb) == board_sha, "源板被改动"

    # ---------- 汇总报告 + 与第一轮（4 网）对比 ----------
    r1 = None
    r1_reports = sorted(EVID.glob("run-*/s4_report.json"))
    if r1_reports:
        try:
            r1 = json.loads(r1_reports[-1].read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            r1 = None
    r2 = {
        "schema": "pcb-m4-round2-report/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "runId": stamp,
        "board": {"pcb": "PCB1.epcb2", "sha256": board_sha, "boardId": "ina199_demo"},
        "keyNets": key_nets,
        "skipNets": json.loads(R2_CONSTRAINTS.read_text(encoding="utf-8"))["constraints"].get("skip_nets"),
        "constraints": {"path": "evidence/pcb/M4/round2/constraints/constraints.json",
                        "sha256": _sha256_file(R2_CONSTRAINTS), "source": "llm"},
        "props": want_props,
        "commit": dict(_s4_summary(rep_c), dir="round2/%s/commit" % stamp),
        "rollback": dict(_s4_summary(rep_r), dir="round2/%s/rollback" % stamp),
        "sessions": {"aliveAfter": 0},
        "round1": ({"runId": r1.get("runId"), "keyNets": len(KEY_NETS),
                    "P5": (r1.get("commit") or {}).get("P5"),
                    "P6": (r1.get("commit") or {}).get("P6"),
                    "P10": (r1.get("commit") or {}).get("P10")} if r1 else None),
    }
    (run_root / "round2_report.json").write_text(
        json.dumps(r2, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert (run_root / "round2_report.json").is_file()
