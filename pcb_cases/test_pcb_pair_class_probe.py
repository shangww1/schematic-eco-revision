# -*- coding: utf-8 -*-
"""pairClasses 小探针（M4 首次真跑前；需要 EDA 在线，仅 `RUN_REAL_CLI_PCB=1` 时运行）。

目的（S0 探针 6 中 pairClasses 标「未实测」）：
  A. 板上现有差分对事实：getAllDifferentialPairs / getAllNetClasses / 规则配置是否有 Differential Pair 段；
  B. 控制组：只在 USB0_DP/USB0_DN 上布（classes 给 width=8），不传 pairClasses → 度量宽度与最小线间距；
  C. 处理组（4 个变体，同一 props 基座，仅改 extraPairs / pairClasses）：
       - pairName_width12_gap20        ：extraPairs(USB0=USB0_DP/USB0_DN) + pairClasses(pairs=[对名], width=12, gap=20)
       - positiveNet_width12_gap20     ：同上，但 pairs=[P 网络名 USB0_DP]
       - noExtraPairs_name_width12_gap20：不给 extraPairs，pairs=[对名 USB0]
       - pairName_width12_gap40        ：extraPairs + pairs=[对名], gap=40（看 gap 是否有可观测效果）
  D. 匹配/校验探测：pairClasses[].layers 传对象（文档：命中该差分对时直接抛错，不命中静默忽略）：
       pairs 分别取 [对名] / [P 网络名] / [不存在的名] → 是否抛错、错误码/消息。

原则（与 S0 一致）：**只断言探针跑了 + 结果落盘**；Yes/No 与对 M4 的影响由 `evidence/pcb/M4_PRECHECK.md` 写。
每个 run 用独立工作副本，母本只读；CLI 日志落 `evidence/pcb/M4/logs/`；证据 `evidence/pcb/M4/pairclass_probe.json`。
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
EVID = ROOT / "evidence" / "pcb" / "M4"
LOG_DIR = EVID / "logs"
PROBE_JS = "pcb_pair_class_probe.js"

LAYERS = [{"id": 1, "dir": "V"}, {"id": 2, "dir": "H"}, {"id": 15, "dir": "V"}, {"id": 16, "dir": "H"}]
BASE_CLASSES = [{"name": "USB_HS", "nets": ["USB0_DP", "USB0_DN"], "width": 8, "priority": 60}]


# ------------------------------------------------------------------ 几何（mil）

def _pt_seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return ((px - (ax + t * dx)) ** 2 + (py - (ay + t * dy)) ** 2) ** 0.5


def _orient(ax, ay, bx, by, cx, cy):
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _segs_intersect(a, b):
    ax, ay, bx, by = a
    cx, cy, dx, dy = b
    d1 = _orient(cx, cy, dx, dy, ax, ay)
    d2 = _orient(cx, cy, dx, dy, bx, by)
    d3 = _orient(ax, ay, bx, by, cx, cy)
    d4 = _orient(ax, ay, bx, by, dx, dy)
    return ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0))


def _seg_seg_dist(a, b):
    if _segs_intersect(a, b):
        return 0.0
    return min(
        _pt_seg_dist(a[0], a[1], *b), _pt_seg_dist(a[2], a[3], *b),
        _pt_seg_dist(b[0], b[1], *a), _pt_seg_dist(b[2], b[3], *a),
    )


def _summarize(geo):
    rows = geo.get("rows") or []
    out = {"rowCount": geo.get("rowCount"), "lineTotal": geo.get("lineTotal"), "byNet": {}}
    for n in ("USB0_DP", "USB0_DN"):
        sub = [r for r in rows if r.get("net") == n]
        widths = {}
        layers = set()
        for r in sub:
            widths[str(r.get("width"))] = widths.get(str(r.get("width")), 0) + 1
            if r.get("layer") is not None:
                layers.add(r.get("layer"))
        out["byNet"][n] = {"lines": len(sub), "widths": widths,
                           "layers": sorted(layers, key=lambda x: str(x))}
    dp = [r for r in rows if r.get("net") == "USB0_DP"]
    dn = [r for r in rows if r.get("net") == "USB0_DN"]
    best = None
    for a in dp:
        if None in (a.get("x1"), a.get("y1"), a.get("x2"), a.get("y2")):
            continue
        for b in dn:
            if None in (b.get("x1"), b.get("y1"), b.get("x2"), b.get("y2")):
                continue
            if a.get("layer") != b.get("layer"):
                continue
            d = _seg_seg_dist((a["x1"], a["y1"], a["x2"], a["y2"]),
                              (b["x1"], b["y1"], b["x2"], b["y2"]))
            gap = d - ((a.get("width") or 0) + (b.get("width") or 0)) / 2.0
            if best is None or gap < best:
                best = gap
    out["minEdgeGapMil"] = None if best is None else round(best, 2)
    return out


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_pairclass_probe():
    from cli_bridge import CLIBridge
    from project_paths import cli_exe, pristine_dir, project_index, run_workspace
    import workspace as WS

    cli = Path(cli_exe())
    pristine = Path(pristine_dir())
    assert cli.is_file() and pristine.is_dir()
    EVID.mkdir(parents=True, exist_ok=True)
    bridge = CLIBridge(cli, ROOT, LOG_DIR)
    bridge.doctor()

    seq = {"n": 0}

    def fresh(tag):
        stamp = "pcb-pairp-%s-%d" % (tag, int(time.time() * 1000) % 10_000_000)
        w = run_workspace(stamp=stamp)
        WS.reset_workspace(pristine, w)
        return w

    def inv(session, js, **args):
        seq["n"] += 1
        return bridge.invoke(session, js, args=args or None,
                             log_name="pc%02d_%s.json" % (seq["n"], js.replace(".js", "")))

    def poll(session, job_id, max_wait=150.0, interval=2.0):
        t0 = time.time()
        polls = []
        last = None
        while time.time() - t0 < max_wait:
            r = inv(session, "pcb_s0_job.js", action="status", jobId=job_id)
            st = (r.get("status") or {}).get("state") if isinstance(r.get("status"), dict) else None
            polls.append({
                "t": round(time.time() - t0, 1), "state": st,
                "progress": (r.get("status") or {}).get("progress") if isinstance(r.get("status"), dict) else None,
                "found": r.get("found"),
            })
            last = r
            if st in ("completed", "failed", "cancelled", "canceled", "error"):
                break
            time.sleep(interval)
        return last, polls

    def route_run(tag, ec_extra, others):
        s = bridge.open_project(project_index(fresh(tag)))
        try:
            ec = {"layers": LAYERS, "classes": BASE_CLASSES, "skipNets": others}
            ec.update(ec_extra)
            props = {"optimization": 2, "existingPrimitiveMode": "remove", "engineConfig": ec}
            r = inv(s, PROBE_JS, action="route", props=props)
            start = r.get("start") or {}
            run = {"props": props, "start": start}
            jid = (start.get("job") or {}).get("jobId") if isinstance(start.get("job"), dict) else None
            if jid:
                last, polls = poll(s, jid)
                run["polls"] = polls
                run["lastBareStatus"] = (last or {}).get("status")
                try:
                    inv(s, "pcb_s0_job.js", action="cancel", jobId=jid)
                except Exception:  # noqa: BLE001 - 收尾尽力
                    pass
            geo = inv(s, PROBE_JS, action="linesGeo", nets=["USB0_DP", "USB0_DN"])
            run["geometry"] = _summarize(geo)
            return run
        finally:
            bridge.close_session(s)

    result = {
        "schema": "pcb-pairclass-probe/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "board": "PCB2.epcb2（工作副本，母本只读）",
        "runs": {},
    }

    # ---------------- 板况事实 + 控制组 ----------------
    s0 = bridge.open_project(project_index(fresh("rules")))
    try:
        rules = inv(s0, PROBE_JS, action="rules")
    finally:
        bridge.close_session(s0)
    result["boardFacts"] = {
        k: rules.get(k) for k in (
            "diffPairsCount", "diffPairs", "diffPairsRawType", "diffPairsError",
            "netClasses", "netClassesError", "hasDiffPairPhysics", "diffPairRuleNames",
            "netRuleCount", "netRulesWithDP", "netsCount",
        )
    }
    nets = rules.get("nets") or []
    others = [n for n in nets if n not in ("USB0_DP", "USB0_DN")]

    result["runs"]["control_classOnly"] = route_run("ctrl", {}, others)
    result["runs"]["pairName_width12_gap20"] = route_run(
        "pn20", {"extraPairs": [{"name": "USB0", "p": "USB0_DP", "n": "USB0_DN"}],
                 "pairClasses": [{"name": "USB_DIFF", "pairs": ["USB0"], "width": 12, "gap": 20, "layers": [1, 2]}]},
        others)
    result["runs"]["positiveNet_width12_gap20"] = route_run(
        "posn", {"extraPairs": [{"name": "USB0", "p": "USB0_DP", "n": "USB0_DN"}],
                 "pairClasses": [{"name": "USB_DIFF", "pairs": ["USB0_DP"], "width": 12, "gap": 20, "layers": [1, 2]}]},
        others)
    result["runs"]["noExtraPairs_name_width12_gap20"] = route_run(
        "noext", {"pairClasses": [{"name": "USB_DIFF", "pairs": ["USB0"], "width": 12, "gap": 20, "layers": [1, 2]}]},
        others)
    result["runs"]["pairName_width12_gap40"] = route_run(
        "pn40", {"extraPairs": [{"name": "USB0", "p": "USB0_DP", "n": "USB0_DN"}],
                 "pairClasses": [{"name": "USB_DIFF", "pairs": ["USB0"], "width": 12, "gap": 40, "layers": [1, 2]}]},
        others)

    # ---------------- 匹配/校验探测：对象型 layers ----------------
    s2 = bridge.open_project(project_index(fresh("match")))
    try:
        match = {}
        for tag, pairs in (("hitPairName", ["USB0"]), ("hitPositiveNet", ["USB0_DP"]), ("miss", ["NO_SUCH_PAIR"])):
            props = {
                "optimization": 2,
                "existingPrimitiveMode": "remove",
                "engineConfig": {
                    "layers": LAYERS,
                    "skipNets": others,
                    "extraPairs": [{"name": "USB0", "p": "USB0_DP", "n": "USB0_DN"}],
                    "pairClasses": [{"name": "USB_DIFF", "pairs": pairs, "width": 8, "gap": 8,
                                     "layers": [{"id": 1}]}],
                },
            }
            rr = inv(s2, PROBE_JS, action="route", props=props)
            st = rr.get("start") or {}
            entry = {"pairs": pairs, "start": st}
            jid = (st.get("job") or {}).get("jobId") if isinstance(st.get("job"), dict) else None
            if jid:
                time.sleep(2.0)
                last = inv(s2, "pcb_s0_job.js", action="status", jobId=jid)
                entry["earlyStatus"] = (last or {}).get("status")
                try:
                    inv(s2, "pcb_s0_job.js", action="cancel", jobId=jid)
                except Exception:  # noqa: BLE001
                    pass
            match[tag] = entry
        result["matchDetection"] = match
    finally:
        bridge.close_session(s2)

    out_path = EVID / "pairclass_probe.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 只断言探针跑了 + 结果落盘（结论写 M4_PRECHECK.md）
    assert out_path.is_file()
    assert "control_classOnly" in result["runs"] and "pairName_width12_gap20" in result["runs"]
    assert "matchDetection" in result
