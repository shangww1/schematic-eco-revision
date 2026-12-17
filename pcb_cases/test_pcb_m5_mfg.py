# -*- coding: utf-8 -*-
"""M5 制造证据（P8）：解析器 / L1–L4 校验 / 负对照 / FakeBridge 集成 / 真实 EDA 门。

在线 gate：`RUN_REAL_CLI_PCB=1` 且 EDA 在线（`LCEDA_PRO_EXE`）。
真实门源板：`.work/m3/ina199_after`（工程骨架）+ `evidence/pcb/M4/round2/.../commit/after.epcb2.gz`
（第二轮 7 网布线后快照，sha256 `20e5e2db…`）；只改工作副本（`.work/runs/pcb-m5-real-*`），
证据写 `evidence/pcb/M5/`。
离线用例：纯 Python 合成夹具（不碰 EDA/node），验证解析器与每条 L 规则「非恒真」。
"""
import base64
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pcb_mfg as pm  # noqa: E402
import pcb_mfg_validate as mv  # noqa: E402

REAL = os.environ.get("RUN_REAL_CLI_PCB") == "1"
EVID = ROOT / "evidence" / "pcb" / "M5"
ROUND2_AFTER_GZ = (ROOT / "evidence" / "pcb" / "M4" / "round2" / "run-20261217-000046"
                   / "commit" / "after.epcb2.gz")
M3_AFTER = ROOT / ".work" / "m3" / "ina199_after"
OFFLINE_JS = ROOT / "scripts" / "pcb_mfg_offline.js"
ROUTED_SHA = "20e5e2dbbccb61cf73efba6d11de8f5ddbdeb422ef5730ca3dfc2f098bb36fe1"


# ---------------------------------------------------------------------------
# 合成夹具（与 pcb_mfg_validate._valid_fixture 同构：R1/R2 两块 R0603 + 2 过孔）
# ---------------------------------------------------------------------------

def _gerber_text(layer_name: str, d01: int = 2, d03: int = 1) -> str:
    body = ("G01X0Y0D01*\n" * d01) + ("G01X0Y0D03*\n" * d03)
    return ("G04 Layer: %s*\n%%FSLAX45Y45*%%\n%%MOMM*%%\nG04 Copper Areas: 0*\n" % layer_name
            + body + "M02*\n")


def _excellon_text(holes=2, diameter="0.30000", plated=True) -> str:
    head = ";TYPE=%s\n;Layer: PTH_Through\nM48\nMETRIC,LZ,0000.00000\nT01C%s\n%%\nG05\nG90\nT01\n" % (
        "PLATED" if plated else "NON-PLATED", diameter)
    body = "".join("X%d.0Y%d.0\n" % (i + 1, i + 1) for i in range(holes))
    return head + body + "M30\n"


def _sample_zip_bytes() -> bytes:
    """8 层 Gerber（1,2,3,4(空),5,6,7,11）+ PTH 钻孔(2 孔 0.300mm)。"""
    buf = io.BytesIO()
    specs = [
        ("Gerber_TopLayer.GTL", "TopLayer", 2, 2),
        ("Gerber_BottomLayer.GBL", "BottomLayer", 2, 2),
        ("Gerber_TopSilkscreenLayer.GTO", "TopSilkscreenLayer", 4, 0),
        ("Gerber_BottomSilkscreenLayer.GBO", "BottomSilkscreenLayer", 0, 0),  # 无底层元件 → 允许空
        ("Gerber_TopSolderMaskLayer.GTS", "TopSolderMaskLayer", 0, 2),
        ("Gerber_BottomSolderMaskLayer.GBS", "BottomSolderMaskLayer", 0, 2),
        ("Gerber_TopPasteMaskLayer.GTP", "TopPasteMaskLayer", 0, 2),
        ("Gerber_BoardOutlineLayer.GKO", "BoardOutlineLayer", 4, 0),
    ]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, hdr, d01, d03 in specs:
            zf.writestr(name, _gerber_text(hdr, d01, d03))
        zf.writestr("Drill_PTH_Through.DRL", _excellon_text())
        zf.writestr("PCB下单必读.txt", "howto\n")
    return buf.getvalue()


def _sample_online_netlist_text() -> str:
    doc = {
        "version": "2.0.0",
        "components": {
            "c1": {"props": {"Designator": "R1", "FootprintName": "R0603"},
                   "pinInfoMap": {"1": {"number": "1", "net": "N1"},
                                  "2": {"number": "2", "net": "N2"}}},
            "c2": {"props": {"Designator": "R2", "FootprintName": "R0603"},
                   "pinInfoMap": {"1": {"number": "1", "net": "N1"},
                                  "2": {"number": "2", "net": "GND"}}},
        },
    }
    return json.dumps(doc)


def _sample_bom_text() -> str:
    return ("No.\tQuantity\tComment\tDesignator\tFootprint\tValue\tManufacturer Part\tManufacturer\tSupplier Part\tSupplier\n"
            "1\t2\tR0603\tR1,R2\tR0603\t\t\t\t\t\n")


def _sample_pnp_text() -> str:
    cols = ("Designator\tDevice\tFootprint\tMid X\tMid Y\tRef X\tRef Y\tPad X\tPad Y\tPins\tLayer\tRotation\tSMD\t"
            "Comment\tValue\tType\tSupplier\tDatasheet")
    rows = [
        '"R1"\t"R0603"\t"R0603"\t"1mm"\t"1mm"\t"1mm"\t"1mm"\t"1mm"\t"1mm"\t"2"\t"T"\t"0"\t"Yes"\t"R0603"\t""\t""\t""\t""',
        '"R2"\t"R0603"\t"R0603"\t"2mm"\t"2mm"\t"2mm"\t"2mm"\t"2mm"\t"2mm"\t"2"\t"T"\t"0"\t"Yes"\t"R0603"\t""\t""\t""\t""',
    ]
    return cols + "\r\n" + "\r\n".join(rows) + "\r\n"


def _sample_fixtures():
    online = mv.parse_online_netlist(_sample_online_netlist_text())
    offline = {"counts": {"pads": 4}, "digest": "0" * 64, "items": [
        {"ref": "R1", "num": "1", "net": "N1"}, {"ref": "R1", "num": "2", "net": "N2"},
        {"ref": "R2", "num": "1", "net": "N1"}, {"ref": "R2", "num": "2", "net": "GND"}]}
    bom = mv.parse_bom_csv(_sample_bom_text())
    pnp = mv.parse_pnp_csv(_sample_pnp_text())
    gerber = mv.parse_gerber_zip(_sample_zip_bytes())
    layers = {"layers": [{"id": i, "name": "L%d" % i, "layerStatus": 1}
                         for i in (1, 2, 3, 4, 5, 6, 7, 11)]}
    facts = {"vias": [{"net": "N1", "hole": 11.811}, {"net": "N2", "hole": 11.811}],
             "thtPads": [], "padsByLayer": {"1": 2}, "smdByLayer": {"1": 2, "2": 0}}
    return online, offline, bom, pnp, gerber, layers, facts


# ---------------------------------------------------------------------------
# 解析器
# ---------------------------------------------------------------------------

def test_parse_excellon():
    d = mv.parse_excellon(_excellon_text(holes=3, diameter="1.01600"))
    assert d["plated"] is True and d["layer"] == "PTH_Through"
    assert d["tools"] == {"T01": 1.016}
    assert d["holeCount"] == 3 and d["toolCounts"] == {"T01": 3}
    assert d["byDiameterMm"] == {"1.016": 3}
    assert d["holes"][0] == {"tool": "T01", "x": 1.0, "y": 1.0}
    npth = mv.parse_excellon(_excellon_text(holes=1, plated=False))
    assert npth["plated"] is False and npth["holeCount"] == 1


def test_parse_gerber_zip():
    g = mv.parse_gerber_zip(_sample_zip_bytes())
    assert g["archiveEntries"] == 10
    assert len(g["gerbers"]) == 8
    assert [x["layerId"] for x in g["gerbers"]] == [1, 2, 3, 4, 5, 6, 7, 11]
    gtl = next(x for x in g["gerbers"] if x["layerId"] == 1)
    assert gtl["headerLayer"] == "TopLayer" and gtl["headerLayerId"] == 1
    assert gtl["flashes"] == 2 and gtl["draws"] == 2 and gtl["hasContent"] is True
    gbo = next(x for x in g["gerbers"] if x["layerId"] == 4)
    assert gbo["hasContent"] is False, "GBO 夹具应为空层（允许空）"
    assert len(g["drills"]) == 1 and g["drills"][0]["holeCount"] == 2
    assert g["drills"][0]["plated"] is True
    assert any(o["name"].startswith("PCB") for o in g["others"])


def test_parse_bom_pnp_online_netlist():
    online, offline, bom, pnp, gerber, layers, facts = _sample_fixtures()
    assert online["componentCount"] == 2 and online["pinCount"] == 4
    assert online["netCount"] == 3 and online["unconnectedPins"] == 0
    assert {tuple(p) for p in online["pins"]} == {
        ("R1", "1", "N1"), ("R1", "2", "N2"), ("R2", "1", "N1"), ("R2", "2", "GND")}
    assert online["footprintByRef"] == {"R1": "R0603", "R2": "R0603"}

    assert bom["rowCount"] == 1 and bom["qtySum"] == 2
    assert bom["uniqueRefs"] == ["R1", "R2"] and bom["duplicateRefs"] == []
    assert bom["rowsWithQtyMismatch"] == [] and bom["footprintByRef"]["R1"] == "R0603"

    assert pnp["rowCount"] == 2 and pnp["smdYes"] == 2 and pnp["smdNo"] == 0
    assert pnp["layerCounts"] == {"T": 2} and pnp["allCoordsParse"] is True
    assert pnp["items"][0]["midXmm"] == 1.0 and pnp["items"][0]["pins"] == 2
    assert pnp["footprintByRef"] == {"R1": "R0603", "R2": "R0603"}


def test_validate_positive_and_negative_control():
    online, offline, bom, pnp, gerber, layers, facts = _sample_fixtures()
    res = mv.evaluate_all(gerber=gerber, layers=layers, online_netlist=online,
                          offline_pad_netlist=offline, bom=bom, pnp=pnp, offline_facts=facts)
    assert res["verdict"] == "PASS", res["summary"]
    assert {k: v["passed"] for k, v in res["checks"].items()} == {
        "L1": True, "L2": True, "L3": True, "L4": True}

    nc = mv.negative_control()
    assert nc["allBlocked"] is True and nc["allAsExpected"] is True
    assert nc["baselineVerdict"] == "PASS"
    ids = {c["id"] for c in nc["cases"]}
    for need in ("NC_L1_pin_missing", "NC_L1_pin_net_mismatch", "NC_L2_missing_layer",
                 "NC_L2_empty_required_layer", "NC_L2_header_mismatch", "NC_L3_hole_count_mismatch",
                 "NC_L3_diameter_mismatch", "NC_L4_bom_missing_ref", "NC_L4_qty_mismatch",
                 "NC_L4_footprint_mismatch", "NC_L4_bad_coords"):
        assert need in ids, need
    assert len(nc["cases"]) == 13


def test_l3_online_vias_mismatch_blocks():
    online, offline, bom, pnp, gerber, layers, facts = _sample_fixtures()
    res = mv.evaluate_l3(gerber, facts, pnp, online_vias_count=3)
    assert res["L3"]["passed"] is False
    assert any("在线过孔数" in r for r in res["L3"]["detail"]["reasons"])


def test_offline_facts_routed_board(tmp_path):
    """布线后板离线事实：55 焊盘 / 88 走线 / 9 过孔 / 8 个 THT 孔(40mil)。"""
    if not ROUND2_AFTER_GZ.is_file():
        pytest.skip("缺 round2 after.epcb2.gz")
    p = tmp_path / "PCB1.epcb2"
    p.write_bytes(gzip.decompress(ROUND2_AFTER_GZ.read_bytes()))
    assert hashlib.sha256(p.read_bytes()).hexdigest() == ROUTED_SHA
    proc = subprocess.run(["node", str(OFFLINE_JS), "--pcb", str(p)],
                          cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr[-300:]
    d = json.loads(proc.stdout)
    assert d["schema"] == "pcb-mfg-offline/1"
    assert d["pcbSha256"] == ROUTED_SHA
    assert d["counts"] == {"pads": 55, "tracks": 88, "vias": 9}
    assert len(d["vias"]) == 9 and all(v["hole"] == 11.811 for v in d["vias"])
    assert len(d["thtPads"]) == 8 and all(t["hole"] == 40 for t in d["thtPads"])
    assert {t["ref"] for t in d["thtPads"]} == {"J1", "J2", "J3"}
    assert d["padsByLayer"] == {"1": 47, "12": 8}
    assert d["smdByLayer"] == {"1": 47, "2": 0}


def test_mfg_invoke_script_render_safe():
    p = ROOT / "scripts" / "pcb_mfg_invoke.js"
    text = p.read_text(encoding="utf-8")
    for tok in ("require(", "module.exports", "process."):
        assert tok not in text, "渲染侧脚本不得出现 %s" % tok
    for act in ("gerber", "bom", "pnp", "layers", "vias", "netlist"):
        assert ("'%s'" % act) in text, "缺 action %s" % act


# ---------------------------------------------------------------------------
# FakeBridge 集成（离线，不碰 EDA）
# ---------------------------------------------------------------------------

class FakeMfgBridge:
    """只为 export_manufacture 服务的假 bridge：按 action 返回夹具响应。"""

    def __init__(self):
        self.sessions = []
        self.closed = 0
        self.actions = []
        self.responses = {
            "gerber": {"ok": True, "meta": {"name": "M5_GERBER", "type": "application/zip"},
                       "base64": base64.b64encode(_sample_zip_bytes()).decode()},
            "bom": {"ok": True, "meta": {"name": "M5_BOM.csv"}, "text": _sample_bom_text()},
            "pnp": {"ok": True, "meta": {"name": "M5_PNP"}, "text": _sample_pnp_text()},
            "layers": {"ok": True, "layers": [{"id": i, "name": "L%d" % i, "type": "SIGNAL",
                                               "layerStatus": 1}
                                              for i in (1, 2, 3, 4, 5, 6, 7, 11)]},
            "vias": {"ok": True, "count": 2, "sample": []},
            "netlist": {"ok": True, "text": _sample_online_netlist_text()},
        }

    def open_project(self, path):
        self.sessions.append(str(path))
        return "fake-session"

    def close_session(self, session):
        self.closed += 1

    def invoke(self, session, js, *, args=None, timeout_ms=180000, log_name=None, out=None):
        action = (args or {}).get("action")
        self.actions.append(action)
        assert js == "pcb_mfg_invoke.js"
        return self.responses[action]


def test_export_manufacture_fake_bridge(tmp_path, monkeypatch):
    """export_manufacture 全流程（FakeBridge + 夹具）：写证据 + 递归 MANIFEST + PASS。"""
    board = tmp_path / "board"
    (board / "pcb").mkdir(parents=True)
    (board / "ina199_demo.eprj3").write_bytes(b"{}")
    (board / "pcb" / "PCB1.epcb2").write_bytes(b"fake-pcb-bytes")

    online, offline, bom, pnp, _gerber, _layers, facts = _sample_fixtures()
    monkeypatch.setattr(pm.po, "pad_netlist", lambda p: offline)
    monkeypatch.setattr(pm.po, "_run_node_json", lambda script, args, **kw: facts)

    bridge = FakeMfgBridge()
    out = tmp_path / "M5"
    report = pm.export_manufacture(bridge, board, out, board_id="ina199_demo")

    assert report["verdict"] == "PASS", report["summary"]
    assert report["checks"] == {"L1": True, "L2": True, "L3": True, "L4": True}
    assert report["negativeControl"]["allBlocked"] is True
    assert bridge.actions == ["gerber", "bom", "pnp", "layers", "vias", "netlist"]
    assert bridge.closed == 1

    for rel in ("manufacture/gerber.zip", "manufacture/bom.csv", "manufacture/pnp.csv",
                "manufacture/layers.json", "manufacture/vias_online.json",
                "manufacture/netlist_online.json", "manufacture/offline_pad_netlist.json",
                "manufacture/offline_facts.json", "manufacture_consistency.json",
                "negative_control.json", "pcb_mfg_report.json", "MANIFEST.sha256.json"):
        assert (out / rel).is_file(), "缺证据文件 %s" % rel
    man = json.loads((out / "MANIFEST.sha256.json").read_text(encoding="utf-8"))
    assert "manufacture/gerber.zip" in man["files"], "MANIFEST 应递归覆盖子目录"
    assert "pcb_mfg_report.json" in man["files"]

    doc = json.loads((out / "manufacture_consistency.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "pcb-mfg-consistency/1"
    assert doc["tier"] == "offline-parse+eda-export"
    assert doc["config"]["material"] == "FR4" and doc["config"]["thickness_mm"] == 1.6
    assert doc["checks"]["L3"]["detail"]["drillPlatedHoles"] == 2
    assert doc["checks"]["L3"]["detail"]["expectedHoles"] == 2


def test_manifest_detects_tamper(tmp_path):
    """MANIFEST 自检：改一个文件后 sha 不匹配（防止 manifest 形同虚设）。"""
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.txt").write_text("world", encoding="utf-8")
    m = pm.write_manifest(tmp_path)
    d = json.loads(m.read_text(encoding="utf-8"))
    assert set(d["files"]) == {"a.txt", "sub/b.txt"}
    (tmp_path / "sub" / "b.txt").write_text("changed", encoding="utf-8")
    bad = []
    for rel, meta in d["files"].items():
        h = hashlib.sha256((tmp_path / rel).read_bytes()).hexdigest()
        if h != meta["sha256"]:
            bad.append(rel)
    assert bad == ["sub/b.txt"]


# ---------------------------------------------------------------------------
# canonical 证据一致性（gate 生成后；未生成时 skip）
# ---------------------------------------------------------------------------

def test_m5_evidence_consistent():
    path = EVID / "manufacture_consistency.json"
    if not path.is_file():
        pytest.skip("M5 evidence not generated yet")
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["schema"] == "pcb-mfg-consistency/1"
    assert doc["verdict"] == "PASS", doc["summary"]
    assert {k: v["passed"] for k, v in doc["checks"].items()} == {
        "L1": True, "L2": True, "L3": True, "L4": True}
    assert doc["board"]["sha256"] == ROUTED_SHA
    assert doc["checks"]["L3"]["detail"]["drillPlatedHoles"] == 17  # 9 过孔 + 8 THT

    neg = json.loads((EVID / "negative_control.json").read_text(encoding="utf-8"))
    assert neg["allBlocked"] is True and neg["allAsExpected"] is True

    man = json.loads((EVID / "MANIFEST.sha256.json").read_text(encoding="utf-8"))
    for rel in ("manufacture/gerber.zip", "manufacture/bom.csv", "manufacture/pnp.csv",
                "manufacture/netlist_online.json", "manufacture/offline_facts.json",
                "manufacture_consistency.json", "negative_control.json", "pcb_mfg_report.json"):
        assert rel in man["files"], "MANIFEST 缺 %s" % rel
        h = hashlib.sha256((EVID / rel).read_bytes()).hexdigest()
        assert h == man["files"][rel]["sha256"]


# ---------------------------------------------------------------------------
# 真实 EDA 门：导出制造数据 + L1–L4
# ---------------------------------------------------------------------------

def _prepare_routed_project(tmp_path: Path) -> Path:
    assert ROUND2_AFTER_GZ.is_file(), "缺 round2 after.epcb2.gz"
    assert M3_AFTER.is_dir(), "缺 .work/m3/ina199_after（M3 造板）"
    routed = gzip.decompress(ROUND2_AFTER_GZ.read_bytes())
    assert hashlib.sha256(routed).hexdigest() == ROUTED_SHA
    dst = tmp_path / "ina199_after"
    shutil.copytree(M3_AFTER, dst)
    (dst / "pcb" / "PCB1.epcb2").write_bytes(routed)
    assert hashlib.sha256((dst / "pcb" / "PCB1.epcb2").read_bytes()).hexdigest() == ROUTED_SHA
    return dst


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_PCB not set")
def test_real_m5_manufacture_export():
    from cli_bridge import CLIBridge
    from project_paths import cli_exe

    cli = Path(cli_exe())
    assert cli.is_file()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    work_root = ROOT / ".work" / "runs" / ("pcb-m5-real-" + stamp)
    dst = _prepare_routed_project(work_root)

    logs = EVID / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    bridge = CLIBridge(cli, ROOT, logs)
    bridge.doctor()
    try:
        report = pm.export_manufacture(bridge, dst, EVID, board_id="ina199_demo", timeout_ms=240000)
    finally:
        # 确保会话不泄漏
        sl = bridge.session_list()
        alive = [s for s in (sl.get("value") or [])
                 if isinstance(s, dict) and s.get("status") == "alive"
                 and ("pcb-m5-real-" + stamp) in str(s.get("path") or "")]
        assert alive == [], "泄漏会话：%r" % alive

    assert report["verdict"] == "PASS", report["summary"]
    assert report["checks"] == {"L1": True, "L2": True, "L3": True, "L4": True}
    assert report["negativeControl"]["allBlocked"] is True
    assert report["board"]["sha256"] == ROUTED_SHA
    for rel in ("manufacture/gerber.zip", "manufacture/bom.csv", "manufacture/pnp.csv",
                "manufacture/netlist_online.json", "manufacture/layers.json",
                "manufacture/vias_online.json", "manufacture/offline_pad_netlist.json",
                "manufacture/offline_facts.json", "manufacture_consistency.json",
                "negative_control.json", "pcb_mfg_report.json", "MANIFEST.sha256.json"):
        assert (EVID / rel).is_file(), "缺证据文件 %s" % rel
    doc = json.loads((EVID / "manufacture_consistency.json").read_text(encoding="utf-8"))
    assert doc["checks"]["L3"]["detail"]["drillPlatedHoles"] == 17
    assert doc["checks"]["L3"]["detail"]["edaVias"] == 9
    assert doc["checks"]["L3"]["detail"]["offlineThtPads"] == 8
    # 源板未被改动
    assert hashlib.sha256(gzip.decompress(ROUND2_AFTER_GZ.read_bytes())).hexdigest() == ROUTED_SHA


def test_l3_dedupes_holes_across_drill_files():
    """EDA 布线后会同时导出 PTH_Through（过孔+THT）与 PTH_Through_Via（仅过孔）→
    L3 必须按 (x,y,孔径) 跨文件去重，否则过孔被重复计数（M5 实测 17 vs naive 26）。"""
    online, offline, bom, pnp, gerber, layers, facts = _sample_fixtures()
    # 原始单文件 = 2 过孔；再追加一个「仅过孔」重复文件（与第一个文件同坐标）
    dup = {
        "name": "Drill_PTH_Through_Via.DRL", "plated": True, "holeCount": 2,
        "byDiameterMm": {"0.300": 2},
        "holeList": [{"x": 1.0, "y": 1.0, "dMm": 0.3}, {"x": 2.0, "y": 2.0, "dMm": 0.3}],
    }
    gerber2 = {"gerbers": gerber["gerbers"], "drills": gerber["drills"] + [dup]}
    res = mv.evaluate_l3(gerber2, facts, pnp, online_vias_count=2)
    assert res["L3"]["passed"] is True, res["L3"]["detail"]["reasons"]
    assert res["L3"]["detail"]["drillPlatedHoles"] == 2
    assert res["L3"]["detail"]["rawPlatedHoles"] == 4
    assert res["L3"]["detail"]["duplicatesRemoved"] == 2


def test_l3_dedupes_holes_across_drill_files():
    """EDA 布线后会同时导出 PTH_Through（过孔+THT）与 PTH_Through_Via（仅过孔）→
    L3 必须按 (x,y,孔径) 跨文件去重，否则过孔被重复计数（M5 实测 17 vs naive 26）。"""
    online, offline, bom, pnp, gerber, layers, facts = _sample_fixtures()
    # 原始单文件 = 2 过孔；再追加一个「仅过孔」重复文件（与第一个文件同坐标）
    dup = {
        "name": "Drill_PTH_Through_Via.DRL", "plated": True, "holeCount": 2,
        "byDiameterMm": {"0.300": 2},
        "holeList": [{"x": 1.0, "y": 1.0, "dMm": 0.3}, {"x": 2.0, "y": 2.0, "dMm": 0.3}],
    }
    gerber2 = {"gerbers": gerber["gerbers"], "drills": gerber["drills"] + [dup]}
    res = mv.evaluate_l3(gerber2, facts, pnp, online_vias_count=2)
    assert res["L3"]["passed"] is True, res["L3"]["detail"]["reasons"]
    assert res["L3"]["detail"]["drillPlatedHoles"] == 2
    assert res["L3"]["detail"]["rawPlatedHoles"] == 4
    assert res["L3"]["detail"]["duplicatesRemoved"] == 2
