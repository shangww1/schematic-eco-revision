# -*- coding: utf-8 -*-
"""M1 补丁 7 项 DFM 的合成数据明/暗两态单测（不依赖母本是否含 BGA / 小封装）。

通过 node 直接调用 scripts/lib/dfm_check.js 导出的 7 个检查函数，喂最小合成 data。
每个检查函数都必须：暗态（违规）→ error 且 violations_count>=1；明态（合规）→ success。
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node not on PATH")
    return exe


def _run(js: str):
    """在 node 中 require dfm lib 与阈值表，执行 js 表达式（应 console.log JSON）。"""
    script = (
        "const dfm = require('./scripts/lib/dfm_check');\n"
        "const stdDoc = require('./rules/jlc-dfm-standards.json');\n"
        "const fr4 = stdDoc.materials.FR4;\n"
        "const smt = stdDoc.smtStandards.economy;\n"
        + js
    )
    proc = subprocess.run(
        [_node(), "-e", script], cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr[-800:]
    return json.loads(proc.stdout)


def test_patch_pcb13_min_trace_spacing_states():
    out = _run(r"""
const mkBase = () => ({ layerCount: 4, layerPhys: new Map([[1,{thicknessMil:1.378}],[2,{thicknessMil:1.378}]]), tracks: [] });
const dark = mkBase();
dark.tracks = [
  { net: 'A', layer: 1, x1: 0, y1: 0, x2: 100, y2: 0, width: 6 },
  { net: 'B', layer: 1, x1: 0, y1: 8, x2: 100, y2: 8, width: 6 },
];
const bright = mkBase();
bright.tracks = [
  { net: 'A', layer: 1, x1: 0, y1: 0, x2: 100, y2: 0, width: 6 },
  { net: 'B', layer: 1, x1: 0, y1: 20, x2: 100, y2: 20, width: 6 },
];
const sameNet = mkBase();
sameNet.tracks = [
  { net: 'A', layer: 1, x1: 0, y1: 0, x2: 100, y2: 0, width: 6 },
  { net: 'A', layer: 1, x1: 0, y1: 8, x2: 100, y2: 8, width: 6 },
];
console.log(JSON.stringify({
  dark: dfm.checkMinTraceSpacing(dark, fr4),
  bright: dfm.checkMinTraceSpacing(bright, fr4),
  sameNet: dfm.checkMinTraceSpacing(sameNet, fr4),
}));""")
    assert out["dark"]["result"] == "error" and out["dark"]["violations_count"] == 1
    assert out["bright"]["result"] == "success"
    assert out["sameNet"]["result"] == "success"
    assert out["dark"]["standardValue"].startswith("最小0.09mm")


def test_patch_pcb14_pad_to_line_states():
    out = _run(r"""
const base = { tracks: [], vias: [], pads: [], copperPolys: [] };
const mkPad = (net) => ({ ref:'U1', num:'1', net, x:0, y:0, w:20, h:20, padType:'OVAL', rotRad:0, layer:1 });
const dark = JSON.parse(JSON.stringify(base));
dark.pads = [mkPad('A')];
dark.tracks = [{ net:'B', layer:1, x1:-50, y1:15, x2:50, y2:15, width:6 }];
const bright = JSON.parse(JSON.stringify(base));
bright.pads = [mkPad('A')];
bright.tracks = [{ net:'B', layer:1, x1:-50, y1:30, x2:50, y2:30, width:6 }];
const sameNet = JSON.parse(JSON.stringify(base));
sameNet.pads = [mkPad('A')];
sameNet.tracks = [{ net:'A', layer:1, x1:-50, y1:15, x2:50, y2:15, width:6 }];
const viaDark = JSON.parse(JSON.stringify(base));
viaDark.vias = [{ net:'A', x:0, y:0, diameter:20 }];
viaDark.tracks = [{ net:'B', layer:1, x1:-50, y1:15, x2:50, y2:15, width:6 }];
console.log(JSON.stringify({
  dark: dfm.checkPadToLineSpacing(dark, fr4),
  bright: dfm.checkPadToLineSpacing(bright, fr4),
  sameNet: dfm.checkPadToLineSpacing(sameNet, fr4),
  viaDark: dfm.checkPadToLineSpacing(viaDark, fr4),
}));""")
    assert out["dark"]["result"] == "error" and out["dark"]["violations_count"] >= 1
    assert out["bright"]["result"] == "success"
    assert out["sameNet"]["result"] == "success"
    assert out["viaDark"]["result"] == "error"
    assert out["viaDark"]["violations"][0]["type"] == "via-line"


def test_patch_pcb17_bga_pad_states():
    out = _run(r"""
const mk = (w, h) => ({
  layerCount: 4,
  components: [{ ref:'U9', footprint:'BGA-96_8x8', x:0, y:0, pads:[{ x:100, y:100, w, h, layer:1 }] }],
  tracks: [],
});
const dark = dfm.checkBgaPad(mk(6, 6));      // 0.1524mm < 0.2mm
const bright = dfm.checkBgaPad(mk(12, 12));  // 0.3048mm >= 0.2mm
const none = dfm.checkBgaPad({ layerCount: 4, components: [], tracks: [] });
console.log(JSON.stringify({ dark, bright, none }));""")
    assert out["dark"]["result"] == "error"
    assert "BGA焊盘直径" in out["dark"]["violations"][0]["reason"]
    assert out["bright"]["result"] == "success"
    assert out["none"]["actualValue"] == "无BGA焊盘"


def test_patch_pcb18_silkscreen_states():
    out = _run(r"""
const dark = dfm.checkString({ strings:[{ text:'R1', x:0, y:0, fontSize:20, strokeWidth:4 }], designatorTexts:[] }, stdDoc);
const bright = dfm.checkString({ strings:[], designatorTexts:[{ ref:'R1', text:'R1', x:0, y:0, fontSize:40, strokeWidth:8 }] }, stdDoc);
const none = dfm.checkString({ strings:[], designatorTexts:[] }, stdDoc);
console.log(JSON.stringify({ dark, bright, none }));""")
    assert out["dark"]["result"] == "error" and out["dark"]["violations_count"] == 1
    assert out["bright"]["result"] == "success"
    assert out["none"]["actualValue"] == "无丝印字符"
    assert out["bright"]["standardValue"] == "高度≥0.8mm, 粗细≥0.15mm"


def test_patch_smt5_min_package_states():
    out = _run(r"""
const dark = dfm.checkSmtMinPackage({ components:[{ref:'C1', footprint:'C0201', x:0, y:0}] }, smt, stdDoc);
const bright = dfm.checkSmtMinPackage({ components:[{ref:'C2', footprint:'C0402', x:0, y:0}] }, smt, stdDoc);
const mixed = dfm.checkSmtMinPackage({ components:[
  {ref:'C2', footprint:'C0402', x:0, y:0}, {ref:'R1', footprint:'R0603', x:0, y:30}
] }, smt, stdDoc);
console.log(JSON.stringify({ dark, bright, mixed }));""")
    assert out["dark"]["result"] == "error" and out["dark"]["actualValue"] == "0201"
    assert out["bright"]["result"] == "success" and out["bright"]["actualValue"] == "0402"
    assert out["mixed"]["result"] == "success"


def test_patch_smt6_ic_pin_pitch_states():
    out = _run(r"""
const mk = (pitch) => ({ components:[{ ref:'U1', footprint:'QFN-16', x:0, y:0, pads:[
  {x:0,y:0,layer:1},{x:pitch,y:0,layer:1},{x:0,y:pitch,layer:1},{x:pitch,y:pitch,layer:1}
]}]});
const dark = dfm.checkSmtIcPinPitch(mk(12), smt);    // 12mil = 0.3048mm < 0.4
const bright = dfm.checkSmtIcPinPitch(mk(25), smt);  // 25mil = 0.635mm >= 0.4
const bga = dfm.checkSmtIcPinPitch({ components:[{ ref:'U2', footprint:'BGA-96', x:0, y:0, pads:[
  {x:0,y:0,layer:1},{x:12,y:0,layer:1},{x:0,y:12,layer:1},{x:12,y:12,layer:1}
]}]}, smt);
console.log(JSON.stringify({ dark, bright, bga }));""")
    assert out["dark"]["result"] == "error"
    assert out["bright"]["result"] == "success"
    assert out["bga"]["actualValue"] == "无IC器件"  # BGA 不计入 IC 引脚间距


def test_patch_smt7_bga_pitch_states():
    out = _run(r"""
const mk = (pitch) => ({ components:[{ ref:'U9', footprint:'BGA-96_8x8', x:0, y:0, pads:[
  {x:0,y:0,layer:1},{x:pitch,y:0,layer:1}
]}]});
const dark = dfm.checkSmtBgaPitch(mk(15), smt);     // 0.381mm < 0.5
const bright = dfm.checkSmtBgaPitch(mk(25), smt);   // 0.635mm >= 0.5
const none = dfm.checkSmtBgaPitch({ components:[] }, smt);
console.log(JSON.stringify({ dark, bright, none }));""")
    assert out["dark"]["result"] == "error"
    assert out["bright"]["result"] == "success"
    assert out["none"]["actualValue"] == "无BGA器件"


def test_patch_standards_shared_present():
    d = json.loads((ROOT / "rules" / "jlc-dfm-standards.json").read_text(encoding="utf-8"))
    shared = d["sharedDfmStandards"]
    assert shared["minStringHeight"] == 0.8
    assert shared["minStringWidth"] == 0.15
    assert shared["minBgaPadDiameter"] == 0.25
    assert "types.ts" in d["source"]["sourceFile"]
