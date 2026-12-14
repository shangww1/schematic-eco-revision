# -*- coding: utf-8 -*-
"""PCB S0 探针 · 在线部分（需要 EDA 客户端，仅 `RUN_REAL_CLI_PCB=1` 时运行）。

8 个探针中，探针 4 是离线（见 test_pcb_s0_offline.py）；这里覆盖 1/2/3/5/6/7/8。
原则：**只断言「探针跑了 + 结果落盘」**，不对 Yes/No 下判断 —— 结论由 S0_FINDINGS.md 写。
每个探针都用独立工作副本，母本只读；CLI 日志落 `evidence/pcb/S0/logs/`。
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
sys.path.insert(0, str(ROOT / "pcb_cases"))

REAL = os.environ.get("RUN_REAL_CLI_PCB") == "1"
EVID = ROOT / "evidence" / "pcb" / "S0"
LOG_DIR = EVID / "logs"


def _need():
    from project_paths import cli_exe, pristine_dir

    cli = Path(cli_exe())
    pristine = Path(pristine_dir())
    assert cli.is_file(), "LCEDA_PRO_EXE 指向的文件不存在"
    assert pristine.is_dir(), "EPRJ3_PRISTINE_DIR 指向的目录不存在"
    return cli, pristine


def _write(name: str, data) -> Path:
    p = EVID / (name if name.endswith(".json") else name + ".json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def _fresh(name: str) -> Path:
    from project_paths import pristine_dir, run_workspace
    import workspace as WS

    stamp = "pcb-s0-%s-%d" % (name, int(time.time() * 1000) % 10_000_000)
    work = run_workspace(stamp=stamp)
    WS.reset_workspace(Path(pristine_dir()), work)
    return work


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _ctx():
    """返回 (bridge, session) 的简单上下文管理器。"""
    from cli_bridge import CLIBridge

    cli, _ = _need()
    bridge = CLIBridge(cli, ROOT, LOG_DIR)

    class _Ctx:
        def __init__(self):
            self.bridge = bridge
            self.session = None

        def __enter__(self):
            self.bridge.doctor()
            return self

        def open(self, work: Path):
            from project_paths import project_index

            self.session = self.bridge.open_project(project_index(work))
            return self

        def invoke(self, js: str, **args):
            return self.bridge.invoke(self.session, js, args=args or None,
                                      log_name="s0_%s.json" % js.replace(".js", ""))

        def __exit__(self, *exc):
            if self.session:
                try:
                    self.bridge.close_session(self.session)
                except Exception:
                    pass
                self.session = None
            return False

    return _Ctx()


def _poll_status(ctx, job_id: str, *, max_wait_s: float = 60.0, interval_s: float = 2.0):
    """反复 invoke status，直到 state 终态或超时；返回 (last_status, polls)。"""
    polls = []
    t0 = time.time()
    last = None
    while time.time() - t0 < max_wait_s:
        try:
            r = ctx.invoke("pcb_s0_job.js", action="status", jobId=job_id, withLog=(len(polls) == 0))
        except Exception as exc:  # noqa: BLE001 - 记录而不是让探针崩
            polls.append({"error": str(exc)[:200]})
            break
        last = r
        st = (r.get("status") or {}).get("state") if isinstance(r.get("status"), dict) else None
        polls.append({"t": round(time.time() - t0, 1), "state": st,
                      "progress": (r.get("status") or {}).get("progress") if isinstance(r.get("status"), dict) else None,
                      "found": r.get("found")})
        if st in ("completed", "failed", "cancelled", "canceled", "error"):
            break
        time.sleep(interval_s)
    return last, polls


# ---------------------------------------------------------------- 探针 1 + 3

MEASURED = {}


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_probe1_start_auto_routing_and_dfm():
    """探针 1（激活后能否 startAutoRouting）+ 探针 3（getDfmAvailability 取证）。"""
    work = _fresh("p1")
    pcb_before = _sha(work / "pcb" / "PCB2.epcb2")
    with _ctx() as ctx:
        ctx.open(work)
        # 补充观察：还没 openDocument 就调 startAutoRouting
        unact = ctx.invoke("pcb_s0_job.js", action="probe1_unactivated")
        # 打开 + 激活 + 层/网络/DFM
        envout = ctx.invoke("pcb_s0_env.js")
        # 激活后调 startAutoRouting → 立刻 cancel
        probe = ctx.invoke("pcb_s0_job.js", action="probe1")

    pcb_after = _sha(work / "pcb" / "PCB2.epcb2")
    res = {
        "probe": "S0-1+3",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "unactivatedCall": unact,
        "env": envout,
        "probe1": probe,
        "pcbShaBefore": pcb_before,
        "pcbShaAfter": pcb_after,
        "pcbUnchanged": pcb_before == pcb_after,
    }
    _write("probe1_open_document.json", res)
    _write("probe3_dfm_availability.json", {"probe": "S0-3", "dfm": envout.get("dfm")})
    MEASURED["probe1"] = res

    assert len(envout.get("pcbs") or []) > 0, "没有 PCB 文档"
    assert envout.get("opened") is True, "PCB 文档没有打开/激活"
    assert probe.get("start") is not None, "startAutoRouting 没有返回"


# ---------------------------------------------------------------- 探针 2

@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_probe2_job_survives_across_invokes():
    """探针 2：jobId 能否跨 invoke 存活（同一 session 内两次调用）→ 决定作业模型/阻塞式。"""
    work = _fresh("p2")
    with _ctx() as ctx:
        ctx.open(work)
        # 需要先激活文档，再启动作业（engineConfig 给空对象）
        job = ctx.invoke("pcb_s0_job.js", action="start",
                         props={"optimization": 2, "engineConfig": {}})
        job_id = (job.get("start") or {}).get("job") or {}
        job_id = job_id.get("jobId") if isinstance(job_id, dict) else None
        if not job_id:
            # 起不来也如实记录（不是测试失败：探针的结论就是「起不来」）
            _write("probe2_job_cross_invoke.json", {"probe": "S0-2", "start": job, "jobId": None,
                                                    "found": False,
                                                    "note": "startAutoRouting 未返回 jobId，见 start 字段"})
            return
        last, polls = _poll_status(ctx, job_id, max_wait_s=60.0, interval_s=2.0)
        # 收尾：取消（如果还在跑）
        try:
            cancel = ctx.invoke("pcb_s0_job.js", action="cancel", jobId=job_id)
        except Exception as exc:  # noqa: BLE001
            cancel = {"error": str(exc)[:200]}
    _write("probe2_job_cross_invoke.json", {
        "probe": "S0-2",
        "jobId": job_id,
        "start": job,
        "polls": polls,
        "last": last,
        "found": (last or {}).get("found"),
        "cancel": cancel,
    })
    assert polls, "没有轮询记录"
    assert (last or {}).get("found") is True, "jobId 在第二次 invoke 未找到 → 跨 invoke 不存活"


# ---------------------------------------------------------------- 探针 5

@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_probe5_save_semantics():
    """探针 5：save() 的落盘语义（磁盘 sha 才是判据）。"""
    work = _fresh("p5")
    pcb = work / "pcb" / "PCB2.epcb2"
    sha_initial = _sha(pcb)

    def sha_now():
        return _sha(pcb)

    def wait_change(base_sha, timeout_s=30.0):
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            if sha_now() != base_sha:
                return round(time.time() - t0, 2)
            time.sleep(0.5)
        return None

    with _ctx() as ctx:
        ctx.open(work)
        r_open = sha_now()
        # a) 无改动直接 save
        s1 = ctx.invoke("pcb_s0_save.js", action="save")
        changed_after_save = wait_change(r_open, 15.0)
        r_save = sha_now()
        # b) mutate → save
        mut = ctx.invoke("pcb_s0_save.js", action="mutate")
        changed_after_mutate = wait_change(r_save, 20.0)
        s2 = ctx.invoke("pcb_s0_save.js", action="save")
        r_mut = sha_now()
        changed_after_mutate_save = wait_change(r_mut, 20.0)
        r_final = sha_now()
        # c) rollback 命令组（若拿到 groupId）
        gid = (mut.get("group") or {}).get("groupId") if isinstance(mut.get("group"), dict) else None
        rb = ctx.invoke("pcb_s0_save.js", action="rollback", groupId=gid) if gid else None
        s3 = ctx.invoke("pcb_s0_save.js", action="save")
        changed_after_rollback = wait_change(r_final, 20.0)

    out = {
        "probe": "S0-5",
        "initialSha": sha_initial,
        "afterOpenSha": r_open,
        "unchangedSave": s1,
        "changedAfterSaveNoMutate": changed_after_save,
        "shaAfterSaveNoMutate": r_save,
        "mutate": mut,
        "changedAfterMutateBeforeSave": changed_after_mutate,
        "saveAfterMutate": s2,
        "shaAfterMutateSave": r_mut,
        "changedAfterMutateSave": changed_after_mutate_save,
        "rollback": rb,
        "saveAfterRollback": s3,
        "changedAfterRollback": changed_after_rollback,
        "finalSha": sha_now(),
        "rollbackRestoredSha": sha_now() == sha_initial,
        "note": "save() 返回值只作参考；落盘判定以磁盘 sha 为准",
    }
    _write("probe5_save_semantics.json", out)

    assert "saveResult" in s1 or "saveError" in s1, "save 既无结果也无错误"
    assert "mutateError" in mut or mut.get("lineId"), "mutate 既无结果也无错误"


# ---------------------------------------------------------------- 探针 6

@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_probe6_engine_config_effect():
    """探针 6：engineConfig 的 classes / skipNets 是否生效。"""
    work = _fresh("p6")
    with _ctx() as ctx:
        ctx.open(work)
        envout = ctx.invoke("pcb_s0_env.js")
        lines = ctx.invoke("pcb_s0_job.js", action="lines")
        by_net = lines.get("byNet") or {}
        signal_layers = envout.get("signalLayers") or []
        # 选 1 条最小的非空网络做目标
        cand = [(n, v.get("count", 0)) for n, v in by_net.items() if n and v.get("count", 0) > 0]
        cand.sort(key=lambda x: x[1])
        target = cand[0][0] if cand else "GND"
        others = [n for n, _ in by_net.items() if n and n != target]

        props = {
            "optimization": 2,
            "existingPrimitiveMode": "remove",
            "engineConfig": {
                "layers": [{"id": l["id"], "dir": "V" if i % 2 == 0 else "H"} for i, l in enumerate(signal_layers)][:4],
                "classes": [{"name": "S0_CLASS", "nets": [target], "width": 20, "priority": 100}],
                "skipNets": others,
            },
        }
        job = ctx.invoke("pcb_s0_job.js", action="start", props=props)
        job_id = ((job.get("start") or {}).get("job") or {}).get("jobId") if isinstance(job.get("start"), dict) else None
        polls = []
        last = None
        if job_id:
            last, polls = _poll_status(ctx, job_id, max_wait_s=90.0, interval_s=3.0)
        lines_after = ctx.invoke("pcb_s0_job.js", action="lines")
        after_target = (lines_after.get("byNet") or {}).get(target)
        if job_id:
            try:
                ctx.invoke("pcb_s0_job.js", action="cancel", jobId=job_id)
            except Exception:
                pass

    out = {
        "probe": "S0-6",
        "targetNet": target,
        "props": props,
        "start": job,
        "jobId": job_id,
        "polls": polls,
        "last": last,
        "widthBefore": (by_net.get(target) or {}).get("widths"),
        "widthAfter": (after_target or {}).get("widths"),
        "lineTotalBefore": lines.get("lineTotal"),
        "lineTotalAfter": lines_after.get("lineTotal"),
        "configAccepted": bool(job_id) and not (job.get("start") or {}).get("threw"),
    }
    _write("probe6_engine_config.json", out)

    assert "start" in job, "engineConfig 探针没有返回 start 字段"


# ---------------------------------------------------------------- 探针 7

@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_probe7_script_build_board():
    """探针 7：脚本造板最小可行性（裸编辑器里新建工程 → 建板 → 放 1 颗器件 → save）。"""
    # 裸编辑器：open 不带 --path
    from cli_bridge import CLIBridge

    cli, _ = _need()
    bridge = CLIBridge(cli, ROOT, LOG_DIR)
    bridge.doctor()
    # 用 CLI 直接开裸编辑器（无 path）
    import subprocess
    import tempfile

    proc = subprocess.run([str(cli), "open", "--headless", "true"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=180, cwd=tempfile.gettempdir())
    out_text = proc.stdout or ""
    idx = out_text.find("{")
    assert idx >= 0, "bare editor open 没有返回 JSON 信封: " + out_text[:200]
    env = json.loads(out_text[idx:])
    sid = (env.get("value") or {}).get("sessionId")
    assert sid, "bare editor 没有 sessionId"

    try:
        r = bridge.invoke(sid, "pcb_s0_build.js", args={"lcscId": "C1525"},
                          timeout_ms=180000, log_name="s0_build.json")
    finally:
        try:
            bridge.close_session(sid)
        except Exception:
            pass

    _write("probe7_script_build.json", {"probe": "S0-7", **r})
    assert isinstance(r.get("steps"), list) and r["steps"], "build 探针没有 steps"


# ---------------------------------------------------------------- 探针 8

@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_probe8_gerber_export():
    """探针 8：Gerber / Excellon 能否导出并被读取（L2/L3 前置）。"""
    work = _fresh("p8")
    with _ctx() as ctx:
        ctx.open(work)
        r = ctx.invoke("pcb_s0_gerber.js")
    # base64 可能很大，落盘前把 base64 剥离成单独文件（或压缩），这里只存摘要 + 头
    summary = dict(r)
    b64 = summary.pop("base64", None)
    if b64:
        import base64 as _b64
        import io
        import zipfile

        raw = _b64.b64decode(b64)
        (EVID / "probe8_gerber_head.bin").write_bytes(raw[:4096])
        summary["base64Len"] = len(b64)
        summary["firstBytesHex"] = raw[:16].hex(" ")
        summary["rawBytes"] = len(raw)
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
            names = zf.namelist()
            entries = []
            gerber_layers = []
            drill_layers = []
            for n in names:
                data = zf.read(n)
                info = zf.getinfo(n)
                text = data[:800].decode("utf-8", "replace")
                kind = "other"
                if "%FS" in text or "%MO" in text or "%TF" in text or text.lstrip().startswith("G04"):
                    kind = "gerber"
                    gerber_layers.append(n)
                elif "M48" in text or "T1C" in text or n.lower().endswith(".drl"):
                    kind = "drill"
                    drill_layers.append(n)
                entries.append({"name": n, "bytes": info.file_size, "kind": kind})
            # Excellon 关键特征：M48 表头、T 刀号、X/Y 坐标行
            drill_sample = {}
            if drill_layers:
                dt = zf.read(drill_layers[0])[:2000].decode("utf-8", "replace")
                drill_sample = {
                    "name": drill_layers[0],
                    "hasM48": "M48" in dt,
                    "hasTool": "T1C" in dt or "T01C" in dt or bool(__import__("re").search(r"\bT\d+C", dt)),
                    "hasCoord": bool(__import__("re").search(r"X-?\d+\.?\d*Y-?\d+", dt)),
                    "head": dt[:300],
                }
            summary["zip"] = {
                "entries": len(entries),
                "gerberLayers": gerber_layers,
                "drillLayers": drill_layers,
                "entriesDetail": entries,
                "drillSample": drill_sample,
            }
        except Exception as exc:  # noqa: BLE001
            summary["zipError"] = str(exc)[:300]
    _write("probe8_gerber_parse.json", summary)

    assert "gotFile" in r, "gerber 探针没有返回 gotFile 字段"
