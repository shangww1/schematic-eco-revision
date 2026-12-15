# -*- coding: utf-8 -*-
"""M1 DFM 单测（离线）：25 项结构（18 PCB + 7 SMT）、阈值来源、0 skip、before 证据。"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PCB = ROOT / ".work" / "probe-persist" / "pcb" / "PCB2.epcb2"
STD = ROOT / "rules" / "jlc-dfm-standards.json"
EVID = ROOT / "evidence" / "pcb" / "M1"


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node not on PATH")
    return exe


def _dfm(out: Path):
    proc = subprocess.run(
        [_node(), str(ROOT / "scripts" / "dfm_check.js"), "--pcb", str(PCB),
         "--standards", str(STD), "--material", "FR4", "--thickness", "1.6",
         "--smt-standard", "economy", "--out", str(out)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[:600]
    return json.loads(out.read_text(encoding="utf-8"))


def test_standards_provenance():
    """阈值表出处：官方开源扩展 + Apache-2.0 + commit + 全量材料。"""
    d = json.loads(STD.read_text(encoding="utf-8"))
    src = d["source"]
    assert "eext-jlc-order-dfm-checker" in src["project"]
    assert src["license"] == "Apache-2.0"
    assert src["version"] == "1.0.5"
    assert len(src["commit"]) == 40
    assert set(d["supportedMaterials"]) == {"FR4", "HDI板", "高频板", "铝基板", "铜基板"}
    assert d["materials"]["FR4"]["traceSpecsByCopper"][0]["minWidth"] == 0.10
    assert d["smtStandards"]["economy"]["minPackage"] == "0402"


def test_resolve_helpers_match_standards_ts():
    """resolve* 等价实现：FR4 4 层 1oz → 线宽/线距 0.09mm；外层铜厚 [1,2]。"""
    proc = subprocess.run(
        [_node(), "-e", r"""
const dfm = require('./scripts/lib/dfm_check');
const d = require('./rules/jlc-dfm-standards.json');
const fr4 = d.materials['FR4'];
console.log(JSON.stringify({
  trace: dfm.resolveMinTrace(fr4, 1, 4),
  trace2: dfm.resolveMinTrace(fr4, 1, 2),
  outer: dfm.resolveOuterCopper(fr4, 4),
  via: dfm.resolveViaSpec(fr4, 4),
  slot: dfm.resolveSlotWithCopper(fr4, 4),
  oz: dfm.copperMilToOz(1.379)
}));"""],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr[:300]
    r = json.loads(proc.stdout)
    assert r["trace"] == {"width": 0.09, "spacing": 0.09}
    assert r["trace2"] == {"width": 0.10, "spacing": 0.10}
    assert r["outer"] == [1, 2]
    assert r["via"]["throughHole"] == {"min": 0.15, "max": 6.3}
    assert r["slot"] == {"width": 0.35, "length": 0.70}
    assert r["oz"] == 1


def test_dfm_25_items_shape_and_skips(tmp_path):
    d = _dfm(tmp_path / "dfm.json")
    assert d["schema"] == "pcb-dfm/1"
    items = d["items"]
    assert len(items) == 25
    pcb = [i for i in items if i["group"] == "pcb"]
    smt = [i for i in items if i["group"] == "smt"]
    assert len(pcb) == 18 and len(smt) == 7
    assert [i["number"] for i in pcb] == list(range(1, 19))
    assert [i["number"] for i in smt] == list(range(1, 8))

    # 2026-12-15 M1 补丁：7 项已移植 → 0 skip
    skipped = {(i["group"], i["number"]) for i in items if i["result"] == "skip"}
    assert skipped == set()
    for i in items:
        assert i["result"] in ("success", "warning", "error")
        assert i.get("actualValue") is not None and i.get("standardValue") is not None

    s = d["summary"]
    assert s["total"] == 25 and s["skip"] == 0
    assert s["success"] + s["warning"] + s["error"] == 25
    assert (s["success"], s["warning"], s["error"]) == (21, 0, 4)


def test_dfm_key_values_match_board(tmp_path):
    """关键实测值（FR4 / 1.6mm / economy）。"""
    d = _dfm(tmp_path / "dfm.json")
    by = {(i["group"], i["number"]): i for i in d["items"]}
    assert by[("pcb", 2)]["actualValue"] == "4层"
    assert by[("pcb", 3)]["actualValue"] == "64.00x64.00mm"
    assert by[("pcb", 4)]["actualValue"] == "1.6mm"
    assert by[("pcb", 5)]["actualValue"] == "1oz"
    assert by[("pcb", 6)]["actualValue"] == "0.5oz"
    assert by[("pcb", 7)]["actualValue"].startswith("通孔 436")
    assert by[("pcb", 8)]["actualValue"].startswith("0.305")
    assert by[("pcb", 10)]["actualValue"].startswith("4个")
    assert by[("pcb", 12)]["standardValue"].endswith("(多层板)")
    assert by[("pcb", 15)]["result"] == "success"
    assert by[("smt", 2)]["actualValue"] == "4层"
    # 2026-12-15 补丁：7 项已移植后的关键值（离线实测）
    assert by[("pcb", 13)]["result"] == "success"
    assert by[("pcb", 13)]["actualValue"].startswith("线对线")
    assert by[("pcb", 14)]["result"] == "success"
    assert by[("pcb", 14)]["actualValue"].startswith("最小")
    assert by[("pcb", 17)]["result"] == "success"
    assert by[("pcb", 17)]["actualValue"] == "无BGA焊盘"
    assert by[("pcb", 18)]["result"] == "error"
    assert by[("pcb", 18)]["violations_count"] == 4
    # 焊盘层随元件所在面镜像后，本板为双面贴装 → economy 仅支持单面
    assert by[("smt", 1)]["actualValue"].startswith("TOP + BOT（双面）")
    assert by[("smt", 1)]["result"] == "error"
    assert by[("smt", 5)]["result"] == "error"
    assert by[("smt", 5)]["actualValue"] == "0201"
    assert by[("smt", 6)]["result"] == "error"
    assert by[("smt", 6)]["actualValue"] == "最小0.350mm"
    assert by[("smt", 7)]["result"] == "success"
    assert by[("smt", 7)]["actualValue"] == "无BGA器件"


def test_dfm_before_evidence_present():
    p = EVID / "dfm_before.json"
    assert p.is_file()
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["schema"] == "pcb-dfm/1"
    assert d["config"] == {"material": "FR4", "thickness_mm": 1.6, "smtStandard": "economy"}
    assert d["tier"] == "offline-parse"
    assert len(d["items"]) == 25
    assert d["summary"]["skip"] == 0
    assert d["pcbSha256"].startswith("15e6c230")
