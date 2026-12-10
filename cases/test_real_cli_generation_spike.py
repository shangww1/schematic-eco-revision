# -*- coding: utf-8 -*-
"""G17 生成能力探针（spike）：能否在既有工程上增量新增电路而不扰动既有网络。

这是「许愿式硬件开发」前半段的**可行性门**。它只回答一个问题：
在 244 元件 / 176 网络的真实工程上，新增 1 个元件 + 1 根导线 + 1 个网络标签，
既有网络是否一个都不受影响？

为什么必须单独成测：如果这条不成立，"从构想生成子系统"整条路线作废，
不应在契约/护栏上继续投入。因此本用例的结论直接决定后续是否开发。

运行：RUN_REAL_CLI=1 pytest cases/test_real_cli_generation_spike.py -q
前置：嘉立创 EDA 客户端需运行中（doctor 的 connected=true），否则 skip。

实测结论（2026-12-10，EDA 4.1.100）：
- 搜库 C25804 → 0603WAF1002T5E，2 引脚，热点坐标可精确计算
- 元件 244→245，新位号进入网表，器件元数据（Value/C25804/R0603）完整
- 网络 176→177，新增 PROBE_NET，端点精确为 (RPROBE1, 2)
- 既有 176 网络：removed=0、changed=0（一个都没被碰）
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

import project_paths  # noqa: E402
import workspace  # noqa: E402
from cli_bridge import CLIBridge  # noqa: E402
from netlist_diff import build_net_map, load_real_netlist  # noqa: E402

REAL = os.environ.get("RUN_REAL_CLI") == "1"
PROBE = ROOT / "scripts" / "probe_generation.js"
EV = ROOT / "evidence" / "generation" / "spike"

# 探针的固定参数：器件选 0603 10kΩ（系统库命中率高、2 脚、封装简单）
PROBE_ARGS = {
    "lcsc": "C25804",
    "name": "0603 10k",
    "designator": "RPROBE1",
    "net": "PROBE_NET",
    "page": "DEVICE",
    "x": 2000,
    "y": 2000,
}


def _require_cli():
    try:
        cli = project_paths.cli_exe()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    if not cli.is_file():
        pytest.skip("CLI 不存在: %s" % cli)
    return cli


def _export(bridge, session, out: Path, tag: str) -> Path:
    bridge.invoke(session, "export_netlist.js", args={"requirePageCount": 5},
                  log_name="cli_export_%s.json" % tag, out=out)
    return out


def _nets(path: Path):
    return build_net_map(load_real_netlist(path))


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI not set")
def test_real_cli_generation_spike():
    """G17：新增电路不扰动既有网络。"""
    cli = _require_cli()
    pristine = project_paths.pristine_dir()
    if not pristine.is_dir():
        pytest.skip("pristine .eprj3 source missing")

    EV.mkdir(parents=True, exist_ok=True)
    stamp = "gen-spike-%d" % (int(time.time() * 1000) % 10_000_000)
    work = project_paths.run_workspace(stamp=stamp)
    workspace.reset_workspace(pristine, work)
    project = project_paths.project_index(work)

    bridge = CLIBridge(cli, ROOT, EV / "logs")
    try:
        bridge.doctor()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("CLI bridge unavailable: %s" % exc)

    # before
    sid = bridge.open_project(str(project))
    try:
        _export(bridge, sid, EV / "netlist_before.json", "before")
    finally:
        bridge.close_session(sid)
    before = _nets(EV / "netlist_before.json")

    # probe：元件 + 网络标签 + 导线必须同批放置，否则导线悬空不进网表
    # （这是本轮真实踩到的坑，分两批会让 flag/wire 返回 ok:true 但网表毫无变化）
    probe_out = EV / "probe_wire.json"
    cmd = ["node", str(PROBE), "--cli", str(cli), "--project", str(project),
           "--stage", "wire",
           "--lcsc", PROBE_ARGS["lcsc"], "--name", PROBE_ARGS["name"],
           "--designator", PROBE_ARGS["designator"], "--net", PROBE_ARGS["net"],
           "--page", PROBE_ARGS["page"],
           "--x", str(PROBE_ARGS["x"]), "--y", str(PROBE_ARGS["y"]),
           "--out", str(probe_out)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    assert probe_out.is_file(), "探针未产出报告: %s / %s" % (proc.stdout[:800], proc.stderr[:800])
    report = json.loads(probe_out.read_text(encoding="utf-8"))

    # G1/G2：搜库与原语
    assert report["steps"][0]["ok"], report["steps"][0]
    assert report["resolved"]["name"], "搜库未返回器件名"
    assert report["resolved"]["pinCount"] >= 2, "器件引脚数异常"
    wire_step = [s for s in report["steps"] if s["step"] == "wire"][0]
    assert wire_step["ok"], wire_step
    assert (report["wire"]["symbols"] or [])[0]["ok"], report["wire"]["symbols"]
    assert (report["wire"]["flags"] or [])[0]["ok"], report["wire"]["flags"]
    assert (report["wire"]["wires"] or [])[0]["ok"], report["wire"]["wires"]
    # 确认没有触发 PCB 段（未传 pcbPlan）
    assert report["wire"].get("imported") in (False, None)

    # after
    sid = bridge.open_project(str(project))
    try:
        _export(bridge, sid, EV / "netlist_after.json", "after")
    finally:
        bridge.close_session(sid)
    after = _nets(EV / "netlist_after.json")
    after_netlist = load_real_netlist(EV / "netlist_after.json")

    # G3：新元件进入网表且元数据完整
    comps = {c.get("props", {}).get("Designator"): c for c in after_netlist["components"].values()}
    assert PROBE_ARGS["designator"] in comps, "新位号未出现在网表"
    props = comps[PROBE_ARGS["designator"]]["props"]
    assert props.get("Value"), "新元件缺 Value"
    assert props.get("FootprintName"), "新元件缺封装"

    # G4：只新增，不删除
    removed = sorted(set(before) - set(after))
    added = sorted(set(after) - set(before))
    assert removed == [], "既有网络被删除: %s" % removed[:5]
    assert added == [PROBE_ARGS["net"]], "新增网络不符合预期: %s" % added

    # G5：既有网络逐个成员集合全等（这是本测试的核心断言）
    changed = [n for n in (set(before) & set(after)) if before[n] != after[n]]
    assert changed == [], "既有网络被改动: %s" % changed[:5]

    # G6：新网端点自洽（>=2 才叫"连接"；本探针只有 1 个引脚在线，故这里断言 >=1 且落在新元件上）
    endpoints = after[PROBE_ARGS["net"]]
    assert endpoints, "新网络没有端点"
    assert all(d == PROBE_ARGS["designator"] for (d, _, _) in endpoints), (
        "新网络端点不在新增元件上: %s" % sorted(endpoints))

    summary = {
        "verdict": "GO",
        "before": {"nets": len(before), "endpoints": sum(len(v) for v in before.values())},
        "after": {"nets": len(after), "endpoints": sum(len(v) for v in after.values())},
        "removed": removed,
        "added": added,
        "changedCount": len(changed),
        "newNetEndpoints": sorted(after[PROBE_ARGS["net"]]),
        "device": {
            "lcsc": PROBE_ARGS["lcsc"],
            "name": report["resolved"]["name"],
            "footprint": report["resolved"]["footprintName"],
        },
        "components": {"before": len(before_netlist_ids(EV / "netlist_before.json")),
                       "after": len(after_netlist["components"])},
    }
    (EV / "spike_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 证据清理：探针副本是临时的，失败副本一律丢弃（原理图元素无法删除）
    shutil.rmtree(work.parent, ignore_errors=True)


def before_netlist_ids(path: Path) -> list:
    """before 网表的元件 id 列表（只用于统计数量）。"""
    return list(load_real_netlist(path)["components"].keys())
