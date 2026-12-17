# -*- coding: utf-8 -*-
"""M4 离线单测（S2：布通率 + 焊盘级网表 + 语义指纹；S3 继续在此文件追加）。

全部离线，不碰 EDA。
- S2 判据（计划 §1 / §3）：
  1. M3 placement-only（INA199 after）板布通率必须 = 0；
  2. 人为补一条连通两 pad 的线 → 该网 rate > 0（合成几何正对照）；
  3. 焊盘级网表 digest 对「改网名」敏感、对「未改」稳定；
  4. 语义指纹对顺序/浮点尾差不敏感、对增删改几何敏感。
"""
import copy
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
INA = ROOT / ".work" / "m3" / "ina199_after" / "pcb" / "PCB1.epcb2"
PC2 = ROOT / ".work" / "probe-persist" / "pcb" / "PCB2.epcb2"

ROUTE_RATE = "scripts/pcb_route_rate.js"
PAD_NETLIST = "scripts/pcb_pad_netlist.js"

KEY_NETS = ["SENSE_IN_P", "SENSE_IN_N", "INA_OUT", "ADC_IN"]


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node not on PATH")
    return exe


def _node_eval(js: str):
    """在当前仓库根跑一段 node 代码，返回 JSON（stdout）。"""
    proc = subprocess.run(
        [_node(), "-e", js], cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[:800]
    out = proc.stdout.strip()
    assert out, "node produced no output"
    return json.loads(out)


def _run_cli(script: str, *args: str):
    """跑离线 node CLI（scripts/*.js），返回解析后的 JSON（stdout）。"""
    proc = subprocess.run(
        [_node(), script, *args], cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[:800]
    return json.loads(proc.stdout)


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _strip_ts(doc: dict) -> dict:
    """去掉 generatedAt，便于比较两次运行是否逐字一致。"""
    d = dict(doc)
    d.pop("generatedAt", None)
    return d


# ---------------------------------------------------------------- S2 布通率


def test_route_rate_cli_ina199_placement_only_is_zero():
    """负对照：M3 placement-only 板 0 走线 → 关键 4 网布通率必须 = 0。"""
    sha_before = _sha256_file(INA)
    d = _run_cli(ROUTE_RATE, "--pcb", str(INA), "--nets", ",".join(KEY_NETS))
    assert _sha256_file(INA) == sha_before, "CLI 不得改动板文件"

    assert d["schema"] == "pcb-route-rate/1"
    assert d["tier"] == "offline-parse"
    assert d["counts"] == {"pads": 55, "tracks": 0, "vias": 0}
    assert d["targetNets"] == sorted(KEY_NETS)
    assert d["totals"]["required"] == 7   # 3-1 + 3-1 + 2-1 + 3-1
    assert d["totals"]["routed"] == 0
    assert d["totals"]["rate"] == 0
    assert d["totals"]["unroutedNets"] == sorted(KEY_NETS)

    by_net = {n["net"]: n for n in d["nets"]}
    expect_pads = {"SENSE_IN_P": 3, "SENSE_IN_N": 3, "INA_OUT": 2, "ADC_IN": 3}
    for net in KEY_NETS:
        row = by_net[net]
        assert row["pads"] == expect_pads[net]
        assert row["required"] == expect_pads[net] - 1
        assert row["routed"] == 0
        assert row["rate"] == 0
        assert row["fullyRouted"] is False
        assert row["present"] is True


def test_route_rate_anchor_positive_and_partial_synthetic():
    """正对照（合成几何）：补一条连通两 pad 的线 → rate>0；连 2/3 → rate=0.5。"""
    r = _node_eval(r"""
const rr = require('./scripts/lib/pcb_route_rate');
const pad = (x, net) => ({ref:'U1', num:'1', net, x, y:0, w:20, h:20, hole:null, layer:1});
// (a) 2 焊盘 + 1 条连通线 → rate 1
const geoA = {pads:[pad(0,'A'), pad(100,'A')], tracks:[{net:'A', layer:1, x1:0, y1:0, x2:100, y2:0, width:8}], vias:[]};
// (b) 3 焊盘 + 只连前 2 个 → required 2 routed 1 rate 0.5 components 2
const geoB = {pads:[pad(0,'A'), pad(100,'A'), pad(200,'A')], tracks:[{net:'A', layer:1, x1:0, y1:0, x2:100, y2:0, width:8}], vias:[]};
// (c) 悬空线（不碰任何 pad）→ 仍 0
const geoC = {pads:[pad(0,'A'), pad(100,'A')], tracks:[{net:'A', layer:1, x1:0, y1:500, x2:100, y2:500, width:8}], vias:[]};
const f = (g) => rr.computeRouteRate(g, {nets:['A']});
console.log(JSON.stringify({a:f(geoA), b:f(geoB), c:f(geoC)}));
""")
    a = r["a"]["nets"][0]
    assert (a["required"], a["routed"], a["rate"], a["components"]) == (1, 1, 1, 1)
    assert a["fullyRouted"] is True
    assert r["a"]["totals"]["rate"] == 1

    b = r["b"]["nets"][0]
    assert (b["required"], b["routed"], b["rate"], b["components"]) == (2, 1, 0.5, 2)
    assert b["fullyRouted"] is False
    assert r["b"]["totals"]["rate"] == 0.5

    c = r["c"]["nets"][0]
    assert (c["routed"], c["rate"]) == (0, 0)


def test_route_rate_via_connects_layers_synthetic():
    """过孔跨层连通：焊盘在层 1/层 2，经 track(层1)–via–track(层2) 相连 → rate 1；去掉过孔 → 0。"""
    r = _node_eval(r"""
const rr = require('./scripts/lib/pcb_route_rate');
const geo = {
  pads: [{ref:'U1',num:'1',net:'A',x:0,y:0,w:20,h:20,hole:null,layer:1},
         {ref:'U1',num:'2',net:'A',x:100,y:0,w:20,h:20,hole:null,layer:2}],
  tracks: [{net:'A',layer:1,x1:0,y1:0,x2:50,y2:0,width:8},
           {net:'A',layer:2,x1:50,y1:0,x2:100,y2:0,width:8}],
  vias: [{net:'A',x:50,y:0,width:24,hole:12}]
};
const geoNoVia = {pads: geo.pads, tracks: geo.tracks, vias: []};
const f = (g) => rr.computeRouteRate(g, {nets:['A']}).nets[0];
console.log(JSON.stringify({withVia: f(geo), noVia: f(geoNoVia)}));
""")
    assert r["withVia"]["rate"] == 1 and r["withVia"]["fullyRouted"] is True
    assert r["noVia"]["rate"] == 0 and r["noVia"]["fullyRouted"] is False


def test_route_rate_tolerance_and_cross_net_isolation():
    """间距容差参与判据；不同网络互不合并。"""
    r = _node_eval(r"""
const rr = require('./scripts/lib/pcb_route_rate');
const pads = [{ref:'U1',num:'1',net:'A',x:0,y:0,w:20,h:20,hole:null,layer:1},
              {ref:'U1',num:'2',net:'A',x:100,y:0,w:20,h:20,hole:null,layer:1}];
// 线从 x=11 起（pad 右沿 10 + 默认 tol 0.51 = 10.51，够不到）
const tracks = [{net:'A',layer:1,x1:11,y1:0,x2:89,y2:0,width:8}];
const tight = rr.computeRouteRate({pads,tracks,vias:[]}, {nets:['A']}).nets[0];
const loose = rr.computeRouteRate({pads,tracks,vias:[]}, {nets:['A'], tolMil:1.5}).nets[0];
// 跨网：另一网的线连着两个 A 网焊盘 → A 不得被算作连通
const cross = rr.computeRouteRate(
  {pads, tracks:[{net:'B',layer:1,x1:0,y1:0,x2:100,y2:0,width:8}], vias:[]},
  {nets:['A','B']});
console.log(JSON.stringify({tight, loose, crossA: cross.nets.find(n=>n.net==='A'), crossB: cross.nets.find(n=>n.net==='B')}));
""")
    assert r["tight"]["rate"] == 0
    assert r["loose"]["rate"] == 1, "tolMil=1.5 时应够到焊盘（验证容差确实参与判据）"
    assert r["crossA"]["rate"] == 0, "跨网走线不得合并 A 网焊盘"
    assert r["crossB"]["present"] is False and r["crossB"]["rate"] is None


def test_route_rate_cli_pcb2_sanity_and_deterministic():
    """母本 PCB2 可算、确定、值域合法（注意：铺铜不计入连通，rate 是下界）。"""
    d1 = _run_cli(ROUTE_RATE, "--pcb", str(PC2))
    d2 = _run_cli(ROUTE_RATE, "--pcb", str(PC2))
    assert _strip_ts(d1) == _strip_ts(d2), "两次运行结果应逐字一致"

    assert d1["counts"] == {"pads": 792, "tracks": 2263, "vias": 436}
    assert len(d1["targetNets"]) == 176
    t = d1["totals"]
    assert t["required"] > 0
    assert 0 <= t["rate"] <= 1
    # 每网自洽：routed = pads - components、required = pads - 1
    for n in d1["nets"]:
        if n["required"] > 0:
            assert n["required"] == n["pads"] - 1
            assert n["routed"] == n["pads"] - n["components"]
            assert 0 <= n["routed"] <= n["required"]


# ------------------------------------------------------------- S2 焊盘网表


def test_pad_netlist_cli_ina199():
    """INA199 焊盘级网表：55 焊盘 / 14 网 / 排序 / digest 稳定；不改板文件。"""
    sha_before = _sha256_file(INA)
    d = _run_cli(PAD_NETLIST, "--pcb", str(INA))
    assert _sha256_file(INA) == sha_before, "CLI 不得改动板文件"

    assert d["schema"] == "pcb-pad-netlist/1"
    assert d["tier"] == "offline-parse"
    assert d["counts"] == {"pads": 55, "nets": 14, "tracks": 0, "vias": 0}
    assert d["nets"] == {
        "3V3": 10, "ADC_IN": 3, "GND": 13, "I2C_SCL": 3, "I2C_SDA": 3,
        "INA_OUT": 2, "LED_A": 2, "LED_DRV": 2, "LOAD_5V": 3, "NC": 1,
        "RESET": 2, "SENSE_IN_N": 3, "SENSE_IN_P": 3, "VBUS_5V": 5,
    }
    assert len(d["digest"]) == 64 and len(d["items"]) == 55
    keys = [(it["ref"], it["num"], it["net"], str(it["layer"])) for it in d["items"]]
    assert keys == sorted(keys), "items 必须按 (ref,num,net,layer) 排序"

    sem = d["semantic"]
    assert sem["schema"] == "pcb-semantic-fp/1"
    assert len(sem["sha256"]) == 64
    assert sem["counts"] == {"pads": 55, "tracks": 0, "vias": 0, "pours": 0,
                             "strings": 0, "outline": True}

    d2 = _run_cli(PAD_NETLIST, "--pcb", str(INA))
    assert _strip_ts(d2) == _strip_ts(d), "两次运行结果应逐字一致"


def test_pad_netlist_digest_sensitive_to_net_change():
    """网表 digest：未改 → 相同；改任一焊盘网名 → 不同（P6 负对照基础）。"""
    r = _node_eval(r"""
const drc = require('./scripts/lib/drc');
const nl = require('./scripts/lib/pcb_pad_netlist');
const geo = drc.pcbGeometry('.work/m3/ina199_after/pcb/PCB1.epcb2');
const a = nl.computePadNetlist(geo).digest;
const b = nl.computePadNetlist(JSON.parse(JSON.stringify(geo))).digest;
const geo2 = JSON.parse(JSON.stringify(geo));
geo2.pads[0].net = 'NOT_THE_SAME_NET';
const c = nl.computePadNetlist(geo2).digest;
console.log(JSON.stringify({a, b, c}));
""")
    assert r["a"] == r["b"]
    assert r["a"] != r["c"]


# ---------------------------------------------------------- S2 语义指纹


def test_semantic_fingerprint_stability_properties():
    """语义指纹：顺序不敏感 / 浮点尾差不敏感 / 增删改几何敏感。"""
    r = _node_eval(r"""
const drc = require('./scripts/lib/drc');
const lib = require('./scripts/lib/pcb_pad_netlist');
const geo = drc.pcbGeometry('.work/m3/ina199_after/pcb/PCB1.epcb2');
const base = lib.semanticFingerprint(geo).sha256;

// 1) 打乱 pads/tracks/vias 顺序（records 顺序变了但语义没变）
const shuffled = JSON.parse(JSON.stringify(geo));
shuffled.pads.reverse();
const perm = lib.semanticFingerprint(shuffled).sha256;

// 2) 加一条走线 → 必须变
const added = JSON.parse(JSON.stringify(geo));
added.tracks.push({net:'ADC_IN', layer:1, x1:0, y1:0, x2:50, y2:0, width:8});
const withTrack = lib.semanticFingerprint(added).sha256;

// 3) 浮点尾差（1e-5）→ round 4 位后不变；0.01 级 → 必须变
const tiny = JSON.parse(JSON.stringify(geo));
tiny.pads[0].x = geo.pads[0].x + 0.00001;
const tinyFp = lib.semanticFingerprint(tiny).sha256;
const real = JSON.parse(JSON.stringify(geo));
real.pads[0].x = geo.pads[0].x + 0.01;
const movedFp = lib.semanticFingerprint(real).sha256;

// 4) 改板框 → 必须变
const bigger = JSON.parse(JSON.stringify(geo));
bigger.outline = {x1:0, y1:0, x2:geo.outline.x2 + 1, y2:geo.outline.y2};
const outlineFp = lib.semanticFingerprint(bigger).sha256;

console.log(JSON.stringify({base, perm, withTrack, tinyFp, movedFp, outlineFp}));
""")
    assert r["perm"] == r["base"], "顺序不同但语义相同 → 指纹必须一致"
    assert r["withTrack"] != r["base"], "新增走线 → 指纹必须变"
    assert r["tinyFp"] == r["base"], "1e-5 尾差在 round-4 内 → 指纹不变"
    assert r["movedFp"] != r["base"], "0.01 级移动 → 指纹必须变"
    assert r["outlineFp"] != r["base"], "板框变化 → 指纹必须变"


def test_cli_out_flag_writes_same_json(tmp_path):
    """--out 写文件内容与 stdout 一致。"""
    out = tmp_path / "nl.json"
    proc = subprocess.run(
        [_node(), PAD_NETLIST, "--pcb", str(INA), "--out", str(out)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[:600]
    assert json.loads(out.read_text(encoding="utf-8")) == json.loads(proc.stdout)

    out2 = tmp_path / "rr.json"
    proc = subprocess.run(
        [_node(), ROUTE_RATE, "--pcb", str(INA), "--nets", ",".join(KEY_NETS), "--out", str(out2)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[:600]
    assert json.loads(out2.read_text(encoding="utf-8")) == json.loads(proc.stdout)


# ===========================================================================
# S3：编排器 src/pcb_orchestrator.py（判据 / 落盘核验 / 状态机，全部离线）
# ===========================================================================

import pcb_orchestrator as po  # noqa: E402

ORCH_KEY_NETS = ["ADC_IN", "INA_OUT", "SENSE_IN_N", "SENSE_IN_P"]


def _ina_project_copy(tmp_path: Path) -> Path:
    src = ROOT / ".work" / "m3" / "ina199_after"
    if not (src / "ina199_demo.eprj3").is_file():
        pytest.skip("INA199 after 工程不存在（需先跑 M3 build）")
    dst = tmp_path / "ina199_after"
    shutil.copytree(src, dst)
    return dst


class FakeBridge:
    """假 CLI bridge：按 action 返回预设响应，记录调用序列（不碰 EDA）。"""

    def __init__(self, *, pcb_path=None, activated=True, begin=True, start_threw=False,
                 status_sequence=None, commit_ok=True, save_ok=True, readback_lines=30):
        self.pcb_path = Path(pcb_path) if pcb_path else None
        self.activated = activated
        self.begin_group = begin
        self.start_threw = start_threw
        self.status_sequence = status_sequence or [
            {"state": "running", "progress": 2, "partial": None},
            {"state": "completed", "progress": 100, "partial": False},
        ]
        self.commit_ok = commit_ok
        self.save_ok = save_ok
        self.readback_lines = readback_lines
        self.calls = []
        self.sessions_closed = 0
        self._poll_idx = 0

    def open_project(self, path):
        self.calls.append(("open_project", {"path": str(path)}))
        return "fake-session"

    def close_session(self, session):
        self.calls.append(("close_session", {"session": session}))
        self.sessions_closed += 1

    def _last_status(self):
        i = min(max(self._poll_idx - 1, 0), len(self.status_sequence) - 1)
        return self.status_sequence[i]

    def invoke(self, session, js, *, args=None, timeout_ms=180000, log_name=None, out=None):
        a = dict(args or {})
        action = a.get("action")
        self.calls.append((action, a))
        if action == "begin":
            opened = {"pcbCount": 1, "pcbName": "PCB1", "tabId": "t1", "ready": True,
                      "activated": self.activated}
            res = {"open": opened}
            if self.activated and self.begin_group:
                res["group"] = {"groupId": "grp-1"}
            return res
        if action == "start":
            if self.start_threw:
                return {"start": {"threw": True, "error": {"message": "boom"}}}
            return {"start": {"threw": False, "job": {"jobId": "job-1"}}}
        if action == "status":
            if a.get("withLog"):
                return {"found": True, "status": self._last_status(),
                        "logSummary": {"logCount": 1, "tail": []}}
            st = self.status_sequence[min(self._poll_idx, len(self.status_sequence) - 1)]
            self._poll_idx += 1
            return {"found": True, "status": st}
        if action == "cancel":
            return {"cancel": {"ok": True}}
        if action == "commit":
            return {"commit": {"ok": self.commit_ok}}
        if action == "rollback":
            return {"rollback": {"ok": True}}
        if action == "save":
            if self.save_ok and self.pcb_path is not None:
                with open(self.pcb_path, "ab") as fh:
                    fh.write(b"\n#simulated-save\n")
            return {"save": {"ok": self.save_ok}}
        if action == "readback":
            return {"counts": {"lines": self.readback_lines, "vias": 2, "pads": 55, "nets": 14}}
        return {}

    def actions(self):
        return [a for a, _ in self.calls if a not in ("open_project", "close_session")]


def _offline_hooks(monkeypatch, pcb_path: Path, *, rate_after=0.75, drc_before=1, drc_after=1,
                   netlist_before="D1", netlist_after="D1",
                   dfm_viol_before=0, dfm_viol_after=0, tracks_after=30):
    """把 pcb_orchestrator 的离线依赖换成随文件 sha 变化的确定性桩：

    - 文件 sha == 原始 sha（未落盘 / 已恢复）→ before 结果；
    - 文件 sha != 原始 sha（模拟 save 落盘后）→ after 结果。
    """
    orig_sha = _sha256_file(pcb_path)
    before_fp = {"semantic_sha256": "S-before", "counts": {"pads": 55, "tracks": 0}, "parts": {},
                 "pad_digest": netlist_before, "file_sha256": orig_sha,
                 "size": pcb_path.stat().st_size}
    after_fp = {"semantic_sha256": "S-after", "counts": {"pads": 55, "tracks": tracks_after}, "parts": {},
                "pad_digest": netlist_after, "file_sha256": "F-after", "size": 2}

    def changed(p):
        return _sha256_file(p) != orig_sha

    def fp(p):
        return after_fp if changed(p) else before_fp

    def nl(p, **_kw):
        after = changed(p)
        return {"schema": "pcb-pad-netlist/1",
                "digest": netlist_after if after else netlist_before,
                "counts": {}, "nets": {}, "items": [],
                "semantic_sha256": "S-after" if after else "S-before",
                "file_sha256": "F-after" if after else orig_sha, "tier": "offline-parse"}

    def rr(p, nets=None):
        nets = list(nets or ORCH_KEY_NETS)
        if not changed(p):
            return {"totals": {"required": 7, "routed": 0, "rate": 0, "unroutedNets": nets},
                    "nets": [{"net": n, "present": True, "pads": 2, "required": 1, "routed": 0, "rate": 0}
                             for n in nets]}
        return {"totals": {"required": 7, "routed": 5, "rate": rate_after, "unroutedNets": []},
                "nets": [{"net": n, "present": True, "pads": 2, "required": 1, "routed": 1, "rate": 1.0}
                         for n in nets]}

    def review(p, rules=None, out=None):
        total = drc_after if changed(p) else drc_before
        codes = {"D001": total} if total else {}
        doc = {"schema": "pcb-review/1",
               "rules": {"R5": {"status": "pass" if total == 0 else "fail",
                                "counts": {"D001": total, "D002": 0},
                                "drc_all_codes": codes, "thresholds": {}}}}
        if out is not None:
            Path(out).write_text(json.dumps(doc), encoding="utf-8")
        return doc

    def dfm(p, standards_path=None, out=None, **kw):
        viol = dfm_viol_after if changed(p) else dfm_viol_before
        doc = {"schema": "pcb-dfm/1",
               "config": {"material": "FR4", "thickness_mm": 1.6, "smtStandard": "economy"},
               "summary": {"total": 25, "success": 25 - (1 if viol else 0), "warning": 0,
                           "error": 1 if viol else 0, "skip": 0},
               "items": [{"violations_count": viol}]}
        if out is not None:
            Path(out).write_text(json.dumps(doc), encoding="utf-8")
        return doc

    def drc_full(p, rules=None, placed_only=None):
        # before 板（未改动）由编排器以 placed_only=False（routed 规则集）调用；after 板 auto=routed
        mode = "placed-only" if (placed_only is True) else "routed"
        total = drc_after if changed(p) else drc_before
        return {"schema": "pcb-drc-full/1",
                "drc": {"mode": mode,
                        "skipped": ["D004", "D006"] if mode == "placed-only" else [],
                        "findings": [{"code": "D001"}] * total},
                "tier": "offline-parse"}

    monkeypatch.setattr(po, "semantic_fingerprint", fp)
    monkeypatch.setattr(po, "pad_netlist", nl)
    monkeypatch.setattr(po, "route_rate", rr)
    monkeypatch.setattr(po, "run_drc_full", drc_full)
    monkeypatch.setattr(po.pv, "run_review", review)
    monkeypatch.setattr(po.pv, "run_dfm", dfm)
    return {"orig_sha": orig_sha, "before_fp": before_fp, "after_fp": after_fp}


def _setup_happy(tmp_path, monkeypatch, **hooks):
    board_dir = _ina_project_copy(tmp_path)
    pcb_path = board_dir / "pcb" / "PCB1.epcb2"
    info = _offline_hooks(monkeypatch, pcb_path, **hooks)
    ev = tmp_path / "ev"
    return board_dir, pcb_path, ev, info


def test_orch_offline_measures_cli():
    """semantic_fingerprint / pad_netlist / route_rate 走已验收 CLI，字段齐备且互相一致。"""
    fp = po.semantic_fingerprint(INA)
    assert {"semantic_sha256", "counts", "parts", "pad_digest", "file_sha256", "size"} <= set(fp)
    assert fp["counts"]["pads"] == 55 and fp["counts"]["tracks"] == 0
    assert len(fp["semantic_sha256"]) == 64 and len(fp["file_sha256"]) == 64

    nl = po.pad_netlist(INA)
    assert nl["digest"] == fp["pad_digest"] and len(nl["digest"]) == 64
    assert nl["counts"]["pads"] == 55 and nl["counts"]["nets"] == 14

    rr = po.route_rate(INA, ORCH_KEY_NETS)
    assert rr["totals"]["required"] == 7 and rr["totals"]["rate"] == 0
    assert rr["targetNets"] == sorted(ORCH_KEY_NETS)


def test_verify_disk_stable_and_persisted(tmp_path, monkeypatch):
    """verify_disk：stable/persisted 判据；online_lines 只进 crossCheck 不作硬门。"""
    pcb = tmp_path / "PCB1.epcb2"
    shutil.copyfile(INA, pcb)
    before_fp = po.semantic_fingerprint(pcb)

    d0 = po.verify_disk(pcb, before_fp, stable_rounds=2, poll_interval_ms=5, timeout_ms=2000)
    assert d0["schema"] == "pcb-disk-persistence/1"
    assert d0["stable"] is True
    assert d0["persisted"] is False, "tracks 未增加（placement-only）→ persisted 必须为 False"
    assert d0["changed"] is False and d0["crossCheck"] is None

    after_fp = dict(before_fp)
    after_fp["counts"] = {"pads": 55, "tracks": 30}
    after_fp["file_sha256"] = "abc123"
    monkeypatch.setattr(po, "semantic_fingerprint", lambda p: after_fp)
    d1 = po.verify_disk(pcb, before_fp, online_lines=30, stable_rounds=2, poll_interval_ms=5, timeout_ms=2000)
    assert d1["stable"] is True and d1["persisted"] is True and d1["changed"] is True
    assert d1["crossCheck"] == {"onlineLines": 30, "offlineTracks": 30, "equal": True}

    d2 = po.verify_disk(pcb, before_fp, online_lines=33, stable_rounds=2, poll_interval_ms=5, timeout_ms=2000)
    assert d2["persisted"] is True, "online/offline 计数不一致只记录，不是硬门"
    assert d2["crossCheck"]["equal"] is False


def test_restore_from_copy_byte_level(tmp_path):
    pcb = tmp_path / "PCB1.epcb2"
    shutil.copyfile(INA, pcb)
    orig = _sha256_file(pcb)
    before_copy = tmp_path / "before.epcb2"
    shutil.copyfile(pcb, before_copy)
    with open(pcb, "ab") as fh:
        fh.write(b"\n#mutated\n")
    assert _sha256_file(pcb) != orig
    r = po.restore_from_copy(pcb, before_copy)
    assert r["sha_equal"] is True
    assert r["restored_sha256"] == orig == _sha256_file(pcb)


def test_drc_summary_from_review():
    doc = {"rules": {"R5": {"status": "fail", "counts": {"D001": 2, "D002": 1},
                            "drc_all_codes": {"D001": 2, "D002": 1, "D010": 3},
                            "thresholds": {"clearance_mil": 3.94}}}}
    s = po.drc_summary(doc)
    assert s["total"] == 6 and s["counts"] == {"D001": 2, "D002": 1, "D010": 3}
    assert s["tier"] == "offline-parse" and s["r5_status"] == "fail"
    assert po.drc_summary({})["total"] == 0


def test_evaluate_p5_positive_and_negative():
    ok_rate = {"totals": {"required": 7, "routed": 7, "rate": 1.0, "unroutedNets": []},
               "nets": [{"net": "ADC_IN", "present": True, "required": 2, "routed": 2, "rate": 1.0}]}
    assert po.evaluate_p5(ok_rate, {"state": "completed", "partial": False})["P5"]["passed"] is True
    assert po.evaluate_p5(ok_rate, {"state": "completed", "partial": True})["P5"]["passed"] is False
    assert po.evaluate_p5(ok_rate, {"state": "failed", "partial": False})["P5"]["passed"] is False

    zero_rate = {"totals": {"required": 7, "routed": 0, "rate": 0, "unroutedNets": ["ADC_IN"]},
                 "nets": [{"net": "ADC_IN", "present": True, "required": 2, "routed": 0, "rate": 0}]}
    r = po.evaluate_p5(zero_rate, {"state": "completed", "partial": False})
    assert r["P5"]["passed"] is False and r["P5"]["detail"]["rate"] == 0
    assert r["P5"]["detail"]["reasons"]

    empty = po.evaluate_p5({"totals": {}, "nets": []}, {"state": "completed", "partial": False})
    assert empty["P5"]["passed"] is False


def test_evaluate_p6_positive_and_negative():
    d_b = {"total": 1, "counts": {"D001": 1}}
    d_a = {"total": 1, "counts": {"D001": 1}}
    n_b = {"digest": "D" * 64}
    n_a = {"digest": "D" * 64}
    r = po.evaluate_p6(d_b, d_a, n_b, n_a)
    assert r["P6"]["passed"] is True and r["P6"]["detail"]["netlistEqual"] is True

    # 负对照 1：网表 digest 改变
    r2 = po.evaluate_p6(d_b, d_a, n_b, {"digest": "E" * 64})
    assert r2["P6"]["passed"] is False
    # 负对照 2：DRC 增加
    r3 = po.evaluate_p6(d_b, {"total": 3, "counts": {"D001": 3}}, n_b, n_a)
    assert r3["P6"]["passed"] is False and r3["P6"]["detail"]["drcDelta"] == {"D001": 2}
    # 减少 / 相等均可过
    print(r["P6"]["passed"])


def test_evaluate_p7_positive_and_negative():
    fp_b = {"semantic_sha256": "S" * 64, "file_sha256": "F" * 64}
    fp_a = {"semantic_sha256": "T" * 64, "file_sha256": "G" * 64}
    rec_ok = {"performed": True, "rollback_ok": True, "method": "byte-level restore"}
    r = po.evaluate_p7(fp_b, fp_b, rec_ok)
    assert r["P7"]["passed"] is True

    assert po.evaluate_p7(fp_b, fp_a, rec_ok)["P7"]["passed"] is False, "未回滚指纹冒充必须被拦"
    assert po.evaluate_p7(fp_b, fp_b, {"performed": True, "rollback_ok": False,
                                       "method": "byte-level restore"})["P7"]["passed"] is False
    assert po.evaluate_p7(fp_b, fp_b, {"performed": False, "rollback_ok": False})["P7"]["passed"] is False
    # 字节级路径要求 file sha 相等
    fp_same_sem = {"semantic_sha256": "S" * 64, "file_sha256": "Z" * 64}
    assert po.evaluate_p7(fp_b, fp_same_sem, rec_ok)["P7"]["passed"] is False


def test_evaluate_p10_positive_and_negative():
    cfg = {"material": "FR4", "thickness_mm": 1.6, "smtStandard": "economy"}
    base = {"config": cfg, "summary": {"total": 25, "success": 25, "warning": 0, "error": 0, "skip": 0},
            "items": [{"violations_count": 0}]}
    assert po.evaluate_p10(base, copy.deepcopy(base))["P10"]["passed"] is True

    worse = copy.deepcopy(base)
    worse["summary"].update({"success": 24, "error": 1})
    worse["items"] = [{"violations_count": 1}]
    r = po.evaluate_p10(base, worse)
    assert r["P10"]["passed"] is False and r["P10"]["detail"]["reasons"]

    no_cfg = copy.deepcopy(base)
    no_cfg["config"] = {"material": "FR4"}
    assert po.evaluate_p10(base, no_cfg)["P10"]["passed"] is False, "config 缺板厚/工艺必须被拦"


def test_negative_control_all_blocked():
    nc = po.negative_control()
    assert nc["schema"] == "pcb-negative-control/1"
    assert len(nc["cases"]) >= 6
    for c in nc["cases"]:
        assert c["asExpected"] is True, c
    assert nc["allBlocked"] is True and nc["allAsExpected"] is True
    ids = {c["id"] for c in nc["cases"]}
    assert "NC_P6_masked_increase" in ids, "D004 降幅掩盖 error 新增必须被拦"
    warn = next(c for c in nc["cases"] if c["id"] == "NC_P6_warn_not_blocking")
    assert warn["blocked"] is False, "仅 warn 新增默认不拦"
    assert {c["criterion"] for c in nc["cases"]} == {"P5", "P6", "P7", "P10"}


def test_props_from_key_nets_complement():
    board = po.load_board_summary(INA)
    props = po.props_from_key_nets(board, ORCH_KEY_NETS)
    assert props["optimization"] == 2 and props["existingPrimitiveMode"] == "remove"
    ec = props["engineConfig"]
    assert ec["classes"] == [{"name": "M4_KEY", "nets": ORCH_KEY_NETS, "width": 8, "priority": 50}]
    assert set(ec["skipNets"]) == set(board["nets"]) - set(ORCH_KEY_NETS)
    assert len(ec["skipNets"]) == 10
    for forbidden in ("layers", "pairClasses", "extraPairs"):
        assert forbidden not in ec, "未实测项不得进首跑 props"

    with pytest.raises(ValueError):
        po.props_from_key_nets(board, ["NOT_A_NET"])


def test_pcb_autoroute_invoke_static():
    """渲染侧执行体：无 require；含全部 action 字面量。"""
    text = (ROOT / "scripts" / "pcb_autoroute_invoke.js").read_text(encoding="utf-8")
    assert "require(" not in text, "渲染侧脚本不得 require"
    for act in ("begin", "start", "status", "cancel", "commit", "rollback", "undo", "save", "readback", "wrap"):
        assert ("'%s'" % act) in text, "missing action %s" % act


def test_run_pcb_route_dry_run(tmp_path):
    board_dir = _ina_project_copy(tmp_path)
    ev = tmp_path / "ev"
    report = po.run_pcb_route(None, board_dir, None, evidence_dir=ev, dry_run=True)
    assert report["verdict"] == "DRY_RUN" and report["dryRun"] is True
    props = report["props"]
    assert props["engineConfig"]["classes"][0]["nets"] == ORCH_KEY_NETS
    assert len(props["engineConfig"]["skipNets"]) == 10
    assert (ev / "props.json").is_file() and (ev / "pcb_run_report.json").is_file()
    assert report["P5"] is None and report["P6"] is None and report["P7"] is None and report["P10"] is None


def test_run_pcb_route_happy_path(tmp_path, monkeypatch):
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch)
    bridge = FakeBridge(pcb_path=pcb_path)
    report = po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev,
                              timeout_ms=2000, poll_interval_ms=5)

    assert report["verdict"] == "COMMIT"
    assert report["P5"]["passed"] is True
    assert report["P6"]["passed"] is True
    assert report["P10"]["passed"] is True
    assert report["P7"]["passed"] is None
    assert report["P7"]["detail"]["status"] == "not_exercised"

    names = [s["state"] for s in report["states"]]
    order = ["OPEN", "GROUP", "START", "POLL", "COMMIT", "SAVE", "VERIFY_DISK", "REVIEW", "EVIDENCE"]
    idx = [names.index(n) for n in order]
    assert idx == sorted(idx), "状态顺序不对: %r" % names

    for name in ("translation.json", "props.json", "review_before.json", "drc_before.json",
                 "drc_before_full.json", "dfm_before.json", "netlist_before.json",
                 "route_rate_before.json",
                 "job_log.json", "route_result.json", "disk_persistence.json",
                 "review_after.json", "drc_after.json", "drc_after_full.json",
                 "dfm_after.json", "netlist_after.json",
                 "route_rate_after.json", "rollback.json", "pcb_run_report.json",
                 "before.epcb2.gz", "after.epcb2.gz", "MANIFEST.sha256.json"):
        assert (ev / name).is_file(), "缺证据文件 %s" % name

    rb = json.loads((ev / "rollback.json").read_text(encoding="utf-8"))
    assert rb["performed"] is False

    actions = bridge.actions()
    assert actions[0] == "begin" and actions[1] == "start"
    assert "commit" in actions and "rollback" not in actions
    assert bridge.sessions_closed == 1

    disk = json.loads((ev / "disk_persistence.json").read_text(encoding="utf-8"))
    assert disk["persisted"] is True and disk["stable"] is True


def test_run_pcb_route_partial_rolls_back(tmp_path, monkeypatch):
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch)
    bridge = FakeBridge(pcb_path=pcb_path,
                        status_sequence=[{"state": "completed", "progress": 100, "partial": True}])
    report = po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev,
                              timeout_ms=2000, poll_interval_ms=5)

    assert report["verdict"] == "ROLLBACK"
    assert report["P7"]["passed"] is True
    assert "commit" not in bridge.actions(), "partial=true 绝不能 commit"
    rb = json.loads((ev / "rollback.json").read_text(encoding="utf-8"))
    assert rb["performed"] is True and rb["method"] == "byte-level restore"
    assert rb["rollback_ok"] is True and rb["trigger"] == "partial_true"
    assert _sha256_file(pcb_path) == info["orig_sha"]


def test_run_pcb_route_timeout_cancels_and_rolls_back(tmp_path, monkeypatch):
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch)
    bridge = FakeBridge(pcb_path=pcb_path,
                        status_sequence=[{"state": "running", "progress": 2, "partial": None}])
    report = po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev,
                              timeout_ms=30, poll_interval_ms=5)

    assert report["verdict"] == "ROLLBACK"
    actions = bridge.actions()
    assert "cancel" in actions
    assert "commit" not in actions
    assert report["P5"]["passed"] is False
    rr = json.loads((ev / "route_result.json").read_text(encoding="utf-8"))
    assert rr["timedOut"] is True and rr["geometryDiscarded"] is True


def test_run_pcb_route_start_throws(tmp_path, monkeypatch):
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch)
    bridge = FakeBridge(pcb_path=pcb_path, start_threw=True)
    report = po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev,
                              timeout_ms=2000, poll_interval_ms=5)
    assert report["verdict"] == "ROLLBACK"
    assert report["P5"]["passed"] is False
    actions = bridge.actions()
    assert "commit" not in actions and "save" not in actions
    rb = json.loads((ev / "rollback.json").read_text(encoding="utf-8"))
    assert rb["trigger"] == "start_failed" and rb["rollback_ok"] is True


def test_run_pcb_route_p6_fail_rolls_back(tmp_path, monkeypatch):
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch, drc_before=1, drc_after=3)
    bridge = FakeBridge(pcb_path=pcb_path)
    report = po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev,
                              timeout_ms=2000, poll_interval_ms=5)

    assert report["P6"]["passed"] is False, "DRC 增加必须拦住"
    assert report["P5"]["passed"] is True and report["P10"]["passed"] is True
    assert report["verdict"] == "ROLLBACK"
    assert report["P7"]["passed"] is True
    rb = json.loads((ev / "rollback.json").read_text(encoding="utf-8"))
    assert rb["trigger"] == "guard_failed" and rb["forced"] is False
    assert _sha256_file(pcb_path) == info["orig_sha"], "字节级恢复必须回到 before"


def test_run_pcb_route_force_rollback(tmp_path, monkeypatch):
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch)
    bridge = FakeBridge(pcb_path=pcb_path)
    report = po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev,
                              timeout_ms=2000, poll_interval_ms=5, force_rollback=True)

    assert report["verdict"] == "ROLLBACK"
    assert report["forcedRollback"] is True
    assert report["P5"]["passed"] is True and report["P6"]["passed"] is True and report["P10"]["passed"] is True
    assert report["P7"]["passed"] is True
    rb = json.loads((ev / "rollback.json").read_text(encoding="utf-8"))
    assert rb["performed"] is True and rb["forced"] is True
    assert rb["method"] == "byte-level restore" and rb["rollback_ok"] is True
    assert "commit" in bridge.actions()
    assert _sha256_file(pcb_path) == info["orig_sha"]


def test_run_pcb_route_aborted_when_not_activated(tmp_path, monkeypatch):
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch)
    bridge = FakeBridge(pcb_path=pcb_path, activated=False)
    report = po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev,
                              timeout_ms=2000, poll_interval_ms=5)
    assert report["verdict"] == "ABORTED"
    assert report["reason"] == "not_activated"
    assert bridge.actions() == ["begin"], "未激活不得启动/提交"
    assert report["P5"] is None


def test_evidence_schema_fields(tmp_path, monkeypatch):
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch)
    bridge = FakeBridge(pcb_path=pcb_path)
    po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev, timeout_ms=2000, poll_interval_ms=5,
                     board_id="ina199_demo")
    rep = json.loads((ev / "pcb_run_report.json").read_text(encoding="utf-8"))
    assert rep["schema"] == "pcb-run-report/1"
    assert rep["verdict"] in ("COMMIT", "ROLLBACK", "ABORTED")
    assert isinstance(rep["states"], list) and rep["states"]
    for key in ("P5", "P6", "P7", "P10"):
        node = rep[key]
        assert isinstance(node, dict), key
        assert "passed" in node and "detail" in node, key
    for key in ("P5", "P6", "P10"):
        assert isinstance(rep[key]["passed"], bool)

    man = json.loads((ev / "MANIFEST.sha256.json").read_text(encoding="utf-8"))
    assert man["schema"] == "pcb-manifest/1"
    assert "pcb_run_report.json" in man["files"]
    assert len(man["files"]["pcb_run_report.json"]["sha256"]) == 64
    # manifest 覆盖 evidence 目录全部文件（含 before/after 板快照 .gz）
    assert "before.epcb2.gz" in man["files"] and "after.epcb2.gz" in man["files"]
    assert man["files"]["before.epcb2.gz"]["size"] > 0
    assert man["files"]["after.epcb2.gz"]["size"] > 0

    # board_id 透传到 load_board_summary → translation.json 记 boardId（S4 证据一致性）
    tr = json.loads((ev / "translation.json").read_text(encoding="utf-8"))
    assert tr["boardId"] == "ina199_demo"


# ===========================================================================
# 评审 A1/A3：P6 逐码门禁 + 临时目录清理（2026-12-17）
# ===========================================================================

def test_evaluate_p6_per_code_severity():
    """P6 逐码：error 新增即便总数净降也必须拦；仅 warn 新增不拦。"""
    dig = "D" * 64
    base = {"digest": dig}

    # D004 降 4 掩盖 D001 error 新增 1 → 拦
    r = po.evaluate_p6(
        {"total": 14, "counts": {"D004": 13}, "levels": {"D004": "error"}},
        {"total": 10, "counts": {"D004": 9, "D001": 1},
         "levels": {"D004": "error", "D001": "error"}},
        base, base)
    assert r["P6"]["passed"] is False
    assert r["P6"]["detail"]["blockingDelta"] == {"D001": 1}
    assert any("D001" in s for s in r["P6"]["detail"]["reasons"])

    # D012 warn 新增 → 不拦，只进 warnDelta
    r2 = po.evaluate_p6(
        {"total": 1, "counts": {"D006": 1}, "levels": {"D006": "warn"}},
        {"total": 2, "counts": {"D006": 1, "D012": 1},
         "levels": {"D006": "warn", "D012": "warn"}},
        base, base)
    assert r2["P6"]["passed"] is True
    assert r2["P6"]["detail"]["warnDelta"] == {"D012": 1}
    assert r2["P6"]["detail"]["blockingDelta"] == {}

    # 不传 levels 的合成记录按 error 处理（向后兼容）
    r3 = po.evaluate_p6({"total": 0, "counts": {}}, {"total": 1, "counts": {"D001": 1}}, base, base)
    assert r3["P6"]["passed"] is False


def test_mkdtemp_cleanup(tmp_path, monkeypatch):
    """评审 A3：每次运行的 before 副本临时目录必须删除（dry_run 与 force_rollback 两路径）。"""
    src = ROOT / ".work" / "m3" / "ina199_after"
    if not (src / "ina199_demo.eprj3").is_file():
        pytest.skip("INA199 after 工程不存在")
    made: list[Path] = []
    real_mkdtemp = __import__("tempfile").mkdtemp

    def track(*a, **kw):
        p = Path(real_mkdtemp(*a, **kw))
        made.append(p)
        return str(p)

    import tempfile as _tf
    monkeypatch.setattr(_tf, "mkdtemp", track)

    # dry_run 路径
    board = tmp_path / "board1"
    shutil.copytree(src, board)
    po.run_pcb_route(None, board, evidence_dir=tmp_path / "ev1", dry_run=True)
    assert made and not made[-1].exists(), "dry_run 临时目录未删"

    # force_rollback 路径（FakeBridge 已在文件上方定义）
    board2 = tmp_path / "board2"
    shutil.copytree(src, board2)
    bridge = FakeBridge(pcb_path=board2 / "pcb" / "PCB1.epcb2")
    monkeypatch.setattr(po, "semantic_fingerprint",
                        lambda p: {"semantic_sha256": "X" * 64, "file_sha256": "Y" * 64,
                                   "counts": {"tracks": 0, "pads": 55}, "size": 1})
    po.run_pcb_route(bridge, board2, None, evidence_dir=tmp_path / "ev2",
                     board_id="ina199_demo", force_rollback=True,
                     timeout_ms=2000, poll_interval_ms=5)
    assert len(made) >= 2 and not made[-1].exists(), "force_rollback 临时目录未删"


# ===========================================================================
# 评审 A1/A3：P6 逐码门禁 + 临时目录清理（2026-12-17）
# ===========================================================================

def test_evaluate_p6_per_code_severity():
    """P6 逐码：error 新增即便总数净降也必须拦；仅 warn 新增不拦。"""
    dig = "D" * 64
    base = {"digest": dig}

    # D004 降 4 掩盖 D001 error 新增 1 → 拦
    r = po.evaluate_p6(
        {"total": 14, "counts": {"D004": 13}, "levels": {"D004": "error"}},
        {"total": 10, "counts": {"D004": 9, "D001": 1},
         "levels": {"D004": "error", "D001": "error"}},
        base, base)
    assert r["P6"]["passed"] is False
    assert r["P6"]["detail"]["blockingDelta"] == {"D001": 1}
    assert any("D001" in s for s in r["P6"]["detail"]["reasons"])

    # D012 warn 新增 → 不拦，只进 warnDelta
    r2 = po.evaluate_p6(
        {"total": 1, "counts": {"D006": 1}, "levels": {"D006": "warn"}},
        {"total": 2, "counts": {"D006": 1, "D012": 1},
         "levels": {"D006": "warn", "D012": "warn"}},
        base, base)
    assert r2["P6"]["passed"] is True
    assert r2["P6"]["detail"]["warnDelta"] == {"D012": 1}
    assert r2["P6"]["detail"]["blockingDelta"] == {}

    # 不传 levels 的合成记录按 error 处理（向后兼容）
    r3 = po.evaluate_p6({"total": 0, "counts": {}}, {"total": 1, "counts": {"D001": 1}}, base, base)
    assert r3["P6"]["passed"] is False


def test_mkdtemp_cleanup(tmp_path, monkeypatch):
    """评审 A3：每次运行的 before 副本临时目录必须删除（dry_run 与 force_rollback 两路径）。"""
    src = ROOT / ".work" / "m3" / "ina199_after"
    if not (src / "ina199_demo.eprj3").is_file():
        pytest.skip("INA199 after 工程不存在")
    made: list[Path] = []
    real_mkdtemp = __import__("tempfile").mkdtemp

    def track(*a, **kw):
        p = Path(real_mkdtemp(*a, **kw))
        made.append(p)
        return str(p)

    import tempfile as _tf
    monkeypatch.setattr(_tf, "mkdtemp", track)

    # dry_run 路径
    board = tmp_path / "board1"
    shutil.copytree(src, board)
    po.run_pcb_route(None, board, evidence_dir=tmp_path / "ev1", dry_run=True)
    assert made and not made[-1].exists(), "dry_run 临时目录未删"

    # force_rollback 路径（FakeBridge 已在文件上方定义）
    board2 = tmp_path / "board2"
    shutil.copytree(src, board2)
    bridge = FakeBridge(pcb_path=board2 / "pcb" / "PCB1.epcb2")
    monkeypatch.setattr(po, "semantic_fingerprint",
                        lambda p: {"semantic_sha256": "X" * 64, "file_sha256": "Y" * 64,
                                   "counts": {"tracks": 0, "pads": 55}, "size": 1})
    po.run_pcb_route(bridge, board2, None, evidence_dir=tmp_path / "ev2",
                     board_id="ina199_demo", force_rollback=True,
                     timeout_ms=2000, poll_interval_ms=5)
    assert len(made) >= 2 and not made[-1].exists(), "force_rollback 临时目录未删"


# ===========================================================================
# 评审 D1：回滚后 EDA 读回旁证（可选，不影响 P7 硬门）
# ===========================================================================

class _RbBridge:
    def __init__(self, *, lines=0, vias=0, open_raises=False, invoke_raises=False):
        self.lines = lines
        self.vias = vias
        self.open_raises = open_raises
        self.invoke_raises = invoke_raises
        self.closed = 0

    def open_project(self, path):
        if self.open_raises:
            raise RuntimeError("open boom")
        return "s-rb"

    def close_session(self, session):
        self.closed += 1

    def invoke(self, session, js, *, args=None, timeout_ms=180000, log_name=None, out=None):
        if self.invoke_raises:
            raise RuntimeError("invoke boom")
        assert (args or {}).get("action") == "readback"
        return {"counts": {"lines": self.lines, "vias": self.vias, "pads": 55, "nets": 14}}


def test_eda_readback_verify_modes():
    # bridge=None → skipped（不抛）
    r = po.eda_readback_verify(None, "x.eprj3", expect_tracks=0)
    assert r["skipped"] is True and r["ok"] is False and r["attempted"] is False

    # 正常：lines==expect → ok
    b = _RbBridge(lines=0)
    r = po.eda_readback_verify(b, "x.eprj3", expect_tracks=0)
    assert r["ok"] is True and r["skipped"] is False and r["counts"]["lines"] == 0
    assert b.closed == 1

    # 走线未归零 → ok=False 但仍是 attempted（不抛）
    b2 = _RbBridge(lines=3)
    r2 = po.eda_readback_verify(b2, "x.eprj3", expect_tracks=0)
    assert r2["ok"] is False and r2["attempted"] is True and b2.closed == 1

    # open 抛错 / invoke 抛错 → 记 error，不抛，会话尽量关闭
    r3 = po.eda_readback_verify(_RbBridge(open_raises=True), "x.eprj3", expect_tracks=0)
    assert r3["ok"] is False and "open boom" in (r3["error"] or "")
    r4 = po.eda_readback_verify(_RbBridge(invoke_raises=True), "x.eprj3", expect_tracks=0)
    assert r4["ok"] is False and "invoke boom" in (r4["error"] or "")


def test_rollback_writes_eda_readback_without_affecting_p7(tmp_path, monkeypatch):
    """回滚分支写 eda_readback.json（旁证）；即使读回 ok=False，P7 仍按 sha/semantic 判 PASS。"""
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch)
    bridge = FakeBridge(pcb_path=pcb_path)
    # FakeBridge readback lines=30 ≠ before tracks(0) → ok=False，但 P7 必须仍 True
    report = po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev,
                              board_id="ina199_demo", force_rollback=True,
                              timeout_ms=2000, poll_interval_ms=5)
    assert report["verdict"] == "ROLLBACK" and report["P7"]["passed"] is True
    erb = json.loads((ev / "eda_readback.json").read_text(encoding="utf-8"))
    assert erb["schema"] == "pcb-eda-readback/1"
    assert erb["attempted"] is True
    rb = json.loads((ev / "rollback.json").read_text(encoding="utf-8"))
    assert "edaReadback" in rb and rb["edaReadback"]["attempted"] is True


# ===========================================================================
# 评审 D1：回滚后 EDA 读回旁证（可选，不影响 P7 硬门）
# ===========================================================================

class _RbBridge:
    def __init__(self, *, lines=0, vias=0, open_raises=False, invoke_raises=False):
        self.lines = lines
        self.vias = vias
        self.open_raises = open_raises
        self.invoke_raises = invoke_raises
        self.closed = 0

    def open_project(self, path):
        if self.open_raises:
            raise RuntimeError("open boom")
        return "s-rb"

    def close_session(self, session):
        self.closed += 1

    def invoke(self, session, js, *, args=None, timeout_ms=180000, log_name=None, out=None):
        if self.invoke_raises:
            raise RuntimeError("invoke boom")
        assert (args or {}).get("action") == "readback"
        return {"counts": {"lines": self.lines, "vias": self.vias, "pads": 55, "nets": 14}}


def test_eda_readback_verify_modes():
    # bridge=None → skipped（不抛）
    r = po.eda_readback_verify(None, "x.eprj3", expect_tracks=0)
    assert r["skipped"] is True and r["ok"] is False and r["attempted"] is False

    # 正常：lines==expect → ok
    b = _RbBridge(lines=0)
    r = po.eda_readback_verify(b, "x.eprj3", expect_tracks=0)
    assert r["ok"] is True and r["skipped"] is False and r["counts"]["lines"] == 0
    assert b.closed == 1

    # 走线未归零 → ok=False 但仍是 attempted（不抛）
    b2 = _RbBridge(lines=3)
    r2 = po.eda_readback_verify(b2, "x.eprj3", expect_tracks=0)
    assert r2["ok"] is False and r2["attempted"] is True and b2.closed == 1

    # open 抛错 / invoke 抛错 → 记 error，不抛，会话尽量关闭
    r3 = po.eda_readback_verify(_RbBridge(open_raises=True), "x.eprj3", expect_tracks=0)
    assert r3["ok"] is False and "open boom" in (r3["error"] or "")
    r4 = po.eda_readback_verify(_RbBridge(invoke_raises=True), "x.eprj3", expect_tracks=0)
    assert r4["ok"] is False and "invoke boom" in (r4["error"] or "")


def test_rollback_writes_eda_readback_without_affecting_p7(tmp_path, monkeypatch):
    """回滚分支写 eda_readback.json（旁证）；即使读回 ok=False，P7 仍按 sha/semantic 判 PASS。"""
    board_dir, pcb_path, ev, info = _setup_happy(tmp_path, monkeypatch)
    bridge = FakeBridge(pcb_path=pcb_path)
    # FakeBridge readback lines=30 ≠ before tracks(0) → ok=False，但 P7 必须仍 True
    report = po.run_pcb_route(bridge, board_dir, None, evidence_dir=ev,
                              board_id="ina199_demo", force_rollback=True,
                              timeout_ms=2000, poll_interval_ms=5)
    assert report["verdict"] == "ROLLBACK" and report["P7"]["passed"] is True
    erb = json.loads((ev / "eda_readback.json").read_text(encoding="utf-8"))
    assert erb["schema"] == "pcb-eda-readback/1"
    assert erb["attempted"] is True
    rb = json.loads((ev / "rollback.json").read_text(encoding="utf-8"))
    assert "edaReadback" in rb and rb["edaReadback"]["attempted"] is True
