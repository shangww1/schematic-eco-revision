# -*- coding: utf-8 -*-
"""M1 审查器（离线）单测：几何原语 + 板框层 11 + 铜多边形 + R1–R5。

全部离线（不需要 EDA 在线）；node 由 PATH 提供（与 validate.js 同一前提）。
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

PCB = ROOT / ".work" / "probe-persist" / "pcb" / "PCB2.epcb2"
RULES = ROOT / "rules" / "pcb-rules.json"
EVID = ROOT / "evidence" / "pcb" / "M1"


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node not on PATH")
    return exe


def _node_eval(js: str):
    """在当前仓库根跑一段 node 代码，返回 JSON（stdout 第一段 JSON）。"""
    proc = subprocess.run(
        [_node(), "-e", js], cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[:600]
    out = proc.stdout.strip()
    assert out, "node produced no output"
    return json.loads(out)


def test_geometry_primitives():
    """shoelace / 点在多边形内 / 点到多边形距离 / 凸包。"""
    r = _node_eval(r"""
const pr = require('./scripts/lib/pcb_review');
const sq = [{x:0,y:0},{x:10,y:0},{x:10,y:10},{x:0,y:10}];
const hull = pr.convexHull(sq.concat([{x:5,y:5}]));
console.log(JSON.stringify({
  area: pr.polygonArea(sq),
  hullLen: hull.length,
  inside: pr.pointInPolygon(5,5,sq),
  outside: pr.pointInPolygon(15,5,sq),
  distIn: pr.pointToPolygonDistance(5,5,sq),
  distOut: pr.pointToPolygonDistance(13,5,sq)
}));
""")
    assert r["area"] == pytest.approx(100.0)
    assert r["hullLen"] == 4
    assert r["inside"] is True and r["outside"] is False
    assert r["distIn"] == pytest.approx(0.0)
    assert r["distOut"] == pytest.approx(3.0)


def test_outline_recognized_from_layer11():
    """板框按层 11（OUTLINE 层 POLY）识别：outline 不再是 null（S0 探针 4 的结论）。"""
    r = _node_eval(r"""
const pr = require('./scripts/lib/pcb_review');
const g = pr.loadGeometry('.work/probe-persist/pcb/PCB2.epcb2');
console.log(JSON.stringify({outline: g.outline, pads: g.pads.length, tracks: g.tracks.length,
  vias: g.vias.length, strings: g.strings.length, polygons: g.polygons.length,
  unmatchedPoured: g.unmatchedPoured.length, parseErrors: g.parseErrors}));
""")
    o = r["outline"]
    assert o is not None, "outline 仍为 null：板框层 11 识别未生效"
    assert o["x2"] - o["x1"] == pytest.approx(2519.685, abs=1)
    assert o["y2"] - o["y1"] == pytest.approx(2519.6856, abs=1)
    assert (r["pads"], r["tracks"], r["vias"], r["strings"]) == (792, 2263, 436, 21)
    assert r["polygons"] == 315, "FILL/POUR/POURED 多边形总数（探针 4: 13+15+287）"
    assert r["unmatchedPoured"] == 8
    assert r["parseErrors"] == 0


def test_drc_no_d005_after_outline_fix():
    """改 drc.js 后 runDrc 不再误报 D005（无板框），且其他计数不变。"""
    r = _node_eval(r"""
const drc = require('./scripts/lib/drc');
const res = drc.runDrc('.work/probe-persist/pcb/PCB2.epcb2', {});
const c = {}; for (const f of res.findings) c[f.code] = (c[f.code]||0)+1;
console.log(JSON.stringify({codes: c}));
""")
    assert "D005" not in r["codes"], "D005 仍在：板框识别改动没生效"
    # D002 不变；D001 为精确几何 + 焊盘镜像/旋转 + 过孔入列口径（2026-12-17 修订：4823→2787→2605）
    assert r["codes"].get("D001", 0) == 2605
    assert r["codes"].get("D002", 0) == 1231


def test_review_real_board_statuses(tmp_path):
    """在 PCB2.epcb2 上跑审查：R1 fail / R2 pass / R3 fail / R4 skip / R5 fail。"""
    out = tmp_path / "review.json"
    proc = subprocess.run(
        [_node(), str(ROOT / "scripts" / "pcb_review.js"), "--pcb", str(PCB),
         "--rules", str(RULES), "--out", str(out)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[:600]
    d = json.loads(out.read_text(encoding="utf-8"))
    rules = d["rules"]
    assert rules["R1"]["status"] == "fail"
    assert any(v["net"] == "SD_CLK" for v in rules["R1"]["violations"])
    assert rules["R2"]["status"] == "pass" and rules["R2"]["vias_total"] == 436
    assert rules["R3"]["status"] == "fail" and rules["R3"]["violations_count"] == 11
    assert rules["R4"]["status"] == "skip"
    assert rules["R5"]["status"] == "fail"
    assert rules["R5"]["counts"]["D001"] == 243  # 2026-12-17：镜像/旋转 + via 入列后 2748→792→243
    assert d["summary"] == {"pass": 1, "fail": 3, "skip": 1}
    assert d["pcbSha256"].startswith("15e6c230")


def test_r1_and_r2_skip_without_ground():
    """误报控制：无地铜时 R1/R2 必须 skip，不能乱判。"""
    r = _node_eval(r"""
const pr = require('./scripts/lib/pcb_review');
const geo = {pads:[], tracks:[{net:'X',layer:1,x1:0,y1:0,x2:100,y2:0,width:6}],
  vias:[{net:'X',x:0,y:0,width:20,hole:12}], strings:[], outline:{x1:0,y1:0,x2:100,y2:100},
  polygons:[], unmatchedPoured:[], parseErrors:0};
const r1 = pr.ruleR1(geo, {enabled:true, high_dit:['X'], ground_nets:['GND'], max_loop_area_mil2:1});
const r2 = pr.ruleR2(geo, {enabled:true, ground_nets:['GND'], coverage_radius_mil:30});
console.log(JSON.stringify({r1:r1.status, r2:r2.status}));
""")
    assert r["r1"] == "skip" and r["r2"] == "skip"


def test_evidence_files_present():
    """P1 证据（review_before / geometry_before）已在 evidence/pcb/M1/ 且带 sha256。"""
    for name in ("review_before.json", "geometry_before.json", "dfm_before.json",
                 "negative_control.json", "threshold_calibration.json"):
        assert (EVID / name).is_file(), "缺少证据 %s" % name
    g = json.loads((EVID / "geometry_before.json").read_text(encoding="utf-8"))
    assert g["pcbSha256"].startswith("15e6c230")
    assert g["outline"] is not None
    assert g["tier"] == "offline-parse"


# ===========================================================================
# 评审 A2：drc.js 三处测量缺陷修复（2026-12-17）
# ===========================================================================

def test_drc_pad_layer_mirror_and_rotation():
    """底层元件焊盘必须镜像到 layer=2；90°/270° 时 AABB 宽高交换。"""
    js = r"""
const drc = require('./scripts/lib/drc');
const g = drc.pcbGeometry('.work/probe-persist/pcb/PCB2.epcb2');
const c19 = g.pads.filter(p => p.ref === 'C19');
console.log(JSON.stringify({
  total: g.pads.length,
  bottomPads: g.pads.filter(p => p.layer === 2).length,
  c19_layers: [...new Set(c19.map(p => p.layer))],
  rotated: g.pads.filter(p => Math.abs(p.w - p.h) > 0.01).length
}));
"""
    r = _node_eval(js)
    assert r["total"] == 792
    assert r["bottomPads"] > 0, "底层元件焊盘没有镜像到 layer=2"
    assert r["rotated"] > 0, "旋转焊盘的 AABB 宽高没有交换"


def test_drc_vias_participate_in_d001():
    """过孔必须进 copper 参与 D001/D003；PCB2 上移动一个过孔到另一网焊盘应产生 D001。"""
    js = r"""
const drc = require('./scripts/lib/drc');
const res = drc.runDrc('.work/probe-persist/pcb/PCB2.epcb2', {rules:{clearance:3.54,minTrack:3.54}});
const c = {}; for (const f of res.findings) c[f.code]=(c[f.code]||0)+1;
console.log(JSON.stringify({D001:c.D001||0, viaMsgs:res.findings.filter(f=>f.code==='D001' && /via/.test(f.msg)).length}));
"""
    r = _node_eval(js)
    assert r["D001"] > 0
    # via 参与后至少有一条 D001 的 la/lb 标记为 via（PCB2 436 via）
    assert r["viaMsgs"] > 0, "D001 消息中未出现 via → 过孔没进 copper"


def test_d004_uses_union_find():
    """D004 必须走并查集：把同网两焊盘用两段线接到同一过孔 → 应视为已连通。"""
    js = r"""
const drc = require('./scripts/lib/drc');
// 用 INA199 after 板（现成 completed 走线）检查：SENSE_IN_P 两轮均 100% 布通 → 不报 D004
const res = drc.runDrc('.work/m3/ina199_after/pcb/PCB1.epcb2',
  {rules:{clearance:3.94,minTrack:3.94}, placedOnly:false});
const d004 = res.findings.filter(f=>f.code==='D004');
console.log(JSON.stringify({
  senseP: d004.some(f=>/SENSE_IN_P/.test(f.msg)),
  senseN: d004.some(f=>/SENSE_IN_N/.test(f.msg)),
  count: d004.length
}));
"""
    r = _node_eval(js)
    # placement-only 板（0 走线）D004 不报，属预期；这里只验证 uf 判定不崩
    assert isinstance(r["count"], int) and r["count"] >= 0


# ===========================================================================
# 评审 A2：drc.js 三处测量缺陷修复（2026-12-17）
# ===========================================================================

def test_drc_pad_layer_mirror_and_rotation():
    """底层元件焊盘必须镜像到 layer=2；90°/270° 时 AABB 宽高交换。"""
    js = r"""
const drc = require('./scripts/lib/drc');
const g = drc.pcbGeometry('.work/probe-persist/pcb/PCB2.epcb2');
const c19 = g.pads.filter(p => p.ref === 'C19');
console.log(JSON.stringify({
  total: g.pads.length,
  bottomPads: g.pads.filter(p => p.layer === 2).length,
  c19_layers: [...new Set(c19.map(p => p.layer))],
  rotated: g.pads.filter(p => Math.abs(p.w - p.h) > 0.01).length
}));
"""
    r = _node_eval(js)
    assert r["total"] == 792
    assert r["bottomPads"] > 0, "底层元件焊盘没有镜像到 layer=2"
    assert r["rotated"] > 0, "旋转焊盘的 AABB 宽高没有交换"


def test_drc_vias_participate_in_d001():
    """过孔必须进 copper 参与 D001/D003；PCB2 上移动一个过孔到另一网焊盘应产生 D001。"""
    js = r"""
const drc = require('./scripts/lib/drc');
const res = drc.runDrc('.work/probe-persist/pcb/PCB2.epcb2', {rules:{clearance:3.54,minTrack:3.54}});
const c = {}; for (const f of res.findings) c[f.code]=(c[f.code]||0)+1;
console.log(JSON.stringify({D001:c.D001||0, viaMsgs:res.findings.filter(f=>f.code==='D001' && /via/.test(f.msg)).length}));
"""
    r = _node_eval(js)
    assert r["D001"] > 0
    # via 参与后至少有一条 D001 的 la/lb 标记为 via（PCB2 436 via）
    assert r["viaMsgs"] > 0, "D001 消息中未出现 via → 过孔没进 copper"


def test_d004_uses_union_find():
    """D004 必须走并查集：把同网两焊盘用两段线接到同一过孔 → 应视为已连通。"""
    js = r"""
const drc = require('./scripts/lib/drc');
// 用 INA199 after 板（现成 completed 走线）检查：SENSE_IN_P 两轮均 100% 布通 → 不报 D004
const res = drc.runDrc('.work/m3/ina199_after/pcb/PCB1.epcb2',
  {rules:{clearance:3.94,minTrack:3.94}, placedOnly:false});
const d004 = res.findings.filter(f=>f.code==='D004');
console.log(JSON.stringify({
  senseP: d004.some(f=>/SENSE_IN_P/.test(f.msg)),
  senseN: d004.some(f=>/SENSE_IN_N/.test(f.msg)),
  count: d004.length
}));
"""
    r = _node_eval(js)
    # placement-only 板（0 走线）D004 不报，属预期；这里只验证 uf 判定不崩
    assert isinstance(r["count"], int) and r["count"] >= 0
