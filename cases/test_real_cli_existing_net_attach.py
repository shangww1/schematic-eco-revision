# -*- coding: utf-8 -*-
"""阶段一真实门：验证新元件能否并入**已有网络**。

G17 只证明了「新建网 = flag + wire」。本测试测两件互斥的变体：
- V1 wire-only：仅 wire.net=已有网，不加 flag
- V2 wire-with-flag：额外加同网名 flag

每个变体在独立干净副本上跑（原理图元件不可删除）。
判定以 readback 网表为准——不信 step.ok（cli-lib.js 里 undefined 也算成功）。

运行：
  EPRJ3_PRISTINE_DIR=<pristine> LCEDA_PRO_EXE=<cli> \
  RUN_REAL_CLI=1 pytest cases/test_real_cli_existing_net_attach.py -q
"""
from __future__ import annotations

import gzip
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

from cli_bridge import CLIBridge  # noqa: E402
from gen_guards import evaluate_gen_guards  # noqa: E402
from netlist_diff import build_net_map, load_real_netlist  # noqa: E402
from project_paths import cli_exe, pristine_dir, project_index, run_workspace  # noqa: E402
from workspace import reset_workspace  # noqa: E402

PROBE = ROOT / "scripts" / "probe_attach_existing_net.js"
EXPORT = ROOT / "scripts" / "export_netlist.js"
EV = ROOT / "evidence" / "generation" / "existing_net_attach"
TARGET_NET = "IMU_SCL"
DESIGNATOR = "RPROBE2"
REAL = os.environ.get("RUN_REAL_CLI") == "1"


def _require_env():
    if not REAL:
        pytest.skip("RUN_REAL_CLI not set")
    try:
        cli = cli_exe()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        pristine = pristine_dir()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    if not cli.is_file() or not pristine.is_dir():
        pytest.skip("CLI or pristine missing")
    doctor = subprocess.run([str(cli), "doctor"], capture_output=True, text=True, timeout=60)
    try:
        if not json.loads(doctor.stdout)["value"]["connected"]:
            pytest.skip("EDA not connected")
    except Exception:  # noqa: BLE001
        pytest.skip("doctor failed")
    return cli, pristine


def _export(bridge, session, out, tag):
    """复用 G17 已验证的导出方式：bridge.invoke + out 落盘。"""
    bridge.invoke(session, "export_netlist.js",
                  args={"requirePageCount": 5},
                  log_name="cli_export_%s.json" % tag, out=out)
    return out


def _inventory(netlist):
    from gen_guards import build_pin_inventory

    return build_pin_inventory(netlist)


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI not set")
@pytest.mark.parametrize("mode", ["wire-only", "wire-with-flag"])
def test_real_cli_existing_net_attach(mode):
    """V1/V2：A1 其余网全等 + A2 目标网精确 +1。"""
    cli, pristine = _require_env()
    stamp = "attach-%s-%d" % (mode, int(time.time() * 1000))
    work = run_workspace(stamp=stamp)
    reset_workspace(pristine, work)
    project = project_index(work)
    EV.mkdir(parents=True, exist_ok=True)
    (EV / "logs").mkdir(parents=True, exist_ok=True)
    bridge = CLIBridge(cli, ROOT, EV / "logs")
    try:
        bridge.doctor()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("CLI bridge unavailable: %s" % exc)

    try:
        before_path = EV / ("netlist_before_%s.json" % mode)
        sid = bridge.open_project(str(project))
        try:
            _export(bridge, sid, before_path, "before_%s" % mode)
        finally:
            bridge.close_session(sid)
        before_map = build_net_map(load_real_netlist(before_path))
        assert TARGET_NET in before_map
        before_count = len(before_map[TARGET_NET])

        report_path = EV / ("probe_%s.json" % mode)
        cmd = [
            "node", str(PROBE), "--cli", str(cli),
            "--project", str(project),
            "--page", "DEVICE", "--mode", mode,
            "--lcsc", "C25804", "--name", "0603 10k",
            "--designator", DESIGNATOR, "--net", TARGET_NET,
            "--pin", "1", "--x", "2800", "--y", "2000",
            "--out", str(report_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        assert report_path.is_file(), "探针未产出: %s / %s" % (proc.stdout[:500], proc.stderr[:500])
        report = json.loads(report_path.read_text(encoding="utf-8"))
        assert report["resolved"], report.get("steps")
        assert report["anchor"], report.get("steps")

        after_path = EV / ("netlist_after_%s.json" % mode)
        sid = bridge.open_project(str(project))
        try:
            _export(bridge, sid, after_path, "after_%s" % mode)
        finally:
            bridge.close_session(sid)
        after_netlist = load_real_netlist(after_path)
        after_map = build_net_map(after_netlist)
        after_inv = _inventory(after_netlist)

        plan = {
            "attach": [{"ref": DESIGNATOR, "pin": "1", "net": TARGET_NET}],
            "newRefs": [DESIGNATOR],
            "newNets": [],
            "ncPlan": [{"designator": DESIGNATOR, "pins": ["2"]}],
        }
        guards = evaluate_gen_guards(before_map, after_map, plan, after_inv)

        summary = {
            "mode": mode,
            "targetNet": TARGET_NET,
            "beforeEndpoints": before_count,
            "afterEndpoints": len(after_map.get(TARGET_NET, set())),
            "addedNets": sorted(set(after_map) - set(before_map)),
            "removedNets": sorted(set(before_map) - set(after_map)),
            "guards": {
                "A1": guards["A1"], "A2": guards["A2"],
                "B": guards["B"], "C": guards["C"],
                "canSave": guards["can_save"],
            },
            "probeOk": report.get("ok"),
            "verdict": "PASS" if guards["can_save"] else "FAIL",
        }
        (EV / ("summary_%s.json" % mode)).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
        print("\n[%s] before=%d after=%d added=%s A1=%s A2=%s"
              % (mode, before_count, summary["afterEndpoints"],
                 summary["addedNets"][:5],
                 guards["A1"]["passed"], guards["A2"]["passed"]))

        assert guards["can_save"] is True, (
            "mode=%s 未通过: A1=%s A2=%s B=%s C=%s added=%s"
            % (mode, guards["A1"]["passed"], guards["A2"]["passed"],
               guards["B"]["passed"], guards["C"]["passed"], summary["addedNets"][:10]))
        assert len(after_map.get(TARGET_NET, set())) == before_count + 1
        assert not summary["addedNets"] and not summary["removedNets"]
    finally:
        # 按设计保留工作副本供诊断（.work/runs 已 gitignore）。
        # 不在这里 rmtree：批量删除会触发环境的 safe-delete 确认守卫，
        # 反而把 pytest 的失败摘要截掉，得不偿失。
        print("workspace kept at: %s" % work)
