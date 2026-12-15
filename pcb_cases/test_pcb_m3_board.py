# -*- coding: utf-8 -*-
"""M3 案例板（INA199 演示板）离线单测。

覆盖：
- 脚本生成 before / after 两块板（`scripts/build_ina199_demo.js`）→ 结构校验通过；
- 两块板均可被审查器 / DFM 解析；规则命中随改动变化（R3/R4 fail→pass，R1/R2 因无走线/铺铜 skip）；
- 生成确定性（两次构建语义结果一致）；
- 证据文件齐备（evidence/pcb/M3/*）。
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "rules" / "pcb-rules.ina199.json"
STD = ROOT / "rules" / "jlc-dfm-standards.json"
EVID = ROOT / "evidence" / "pcb" / "M3"


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node not on PATH")
    return exe


def _run(args, timeout=240):
    proc = subprocess.run(
        [_node()] + [str(a) for a in args], cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )
    return proc


def _build(variant: str, out: Path):
    proc = _run([ROOT / "scripts" / "build_ina199_demo.js", "--variant", variant,
                 "--out", out, "--force"], timeout=300)
    assert proc.returncode == 0, proc.stderr[-1200:] + proc.stdout[-800:]
    return out / "pcb" / "PCB1.epcb2"


def _review(pcb: Path, out: Path):
    tmp = out.with_suffix(".review.json")
    proc = _run([ROOT / "scripts" / "pcb_review.js", "--pcb", pcb, "--rules", RULES, "--out", tmp])
    assert proc.returncode == 0, proc.stderr[-800:]
    return json.loads(tmp.read_text(encoding="utf-8"))


def _dfm(pcb: Path, out: Path):
    tmp = out.with_suffix(".dfm.json")
    proc = _run([ROOT / "scripts" / "dfm_check.js", "--pcb", pcb, "--standards", STD,
                 "--material", "FR4", "--thickness", "1.6", "--smt-standard", "economy", "--out", tmp])
    assert proc.returncode == 0, proc.stderr[-800:]
    return json.loads(tmp.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    base = tmp_path_factory.mktemp("m3")
    pcb_before = _build("before", base / "ina199_before")
    pcb_after = _build("after", base / "ina199_after")
    return {"base": base, "pcb_before": pcb_before, "pcb_after": pcb_after}


def test_generated_projects_parse(built):
    for variant, key in (("before", "ina199_before"), ("after", "ina199_after")):
        proc = _run([ROOT / "scripts" / "validate.js", "--dir", built["base"] / key, "--json"])
        assert proc.returncode == 0, proc.stderr[-500:]
        val = json.loads(proc.stdout)
        assert val["errors"] == [] and val["warnings"] == []
        assert (built["base"] / key / "ina199_demo.eprj3").is_file()


def test_board_counts_and_nets(built):
    for variant, comps, pads in (("before", 18, 49), ("after", 21, 55)):
        pcb = built["pcb_before"] if variant == "before" else built["pcb_after"]
        proc = _run([ROOT / "scripts" / "pcb_board_summary.js", "--pcb", pcb,
                     "--rules", RULES, "--board-id", "ina199_demo"])
        assert proc.returncode == 0, proc.stderr[-500:]
        bs = json.loads(proc.stdout)
        assert bs["counts"]["components"] == comps
        assert bs["counts"]["pads"] == pads
        assert bs["counts"]["tracks"] == 0 and bs["counts"]["vias"] == 0  # placement-only
        assert bs["counts"]["refs"] == comps
        assert "INA_OUT" in bs["nets"] and "3V3" in bs["nets"]
        if variant == "before":
            assert "SENSE_IN_P" not in bs["nets"] and "SENSE_IN_N" not in bs["nets"]
        else:
            assert "SENSE_IN_P" in bs["nets"] and "SENSE_IN_N" in bs["nets"]


def test_review_hits_change_before_to_after(built):
    rb = _review(built["pcb_before"], built["base"] / "rev_before.json")
    ra = _review(built["pcb_after"], built["base"] / "rev_after.json")

    # before：R3 去耦距离 fail（3 对都远）、R4 开尔文 fail（IN+ 直接并到电流网）
    assert rb["rules"]["R3"]["status"] == "fail"
    assert rb["rules"]["R3"]["violations_count"] == 3
    assert rb["rules"]["R4"]["status"] == "fail"
    assert rb["rules"]["R4"]["violations_count"] == 1
    assert rb["rules"]["R4"]["violations"][0]["sense_pin"] == "4"

    # after：R3 / R4 均 pass
    assert ra["rules"]["R3"]["status"] == "pass" and ra["rules"]["R3"]["violations_count"] == 0
    assert ra["rules"]["R4"]["status"] == "pass" and ra["rules"]["R4"]["violations_count"] == 0

    # 无走线 / 无铺铜：R1/R2 必须 skip（不伪造通过）；R5 无线段 → pass 0 违规
    for r in (rb, ra):
        assert r["rules"]["R1"]["status"] == "skip" and "无地铜" in r["rules"]["R1"]["reason"]
        assert r["rules"]["R2"]["status"] == "skip" and "无地铜" in r["rules"]["R2"]["reason"]
        assert r["rules"]["R5"]["status"] == "pass"

    assert rb["summary"] == {"pass": 1, "fail": 2, "skip": 2}
    assert ra["summary"] == {"pass": 3, "fail": 0, "skip": 2}


def test_dfm_clean_on_both_variants(built):
    for pcb, tag in ((built["pcb_before"], "before"), (built["pcb_after"], "after")):
        d = _dfm(pcb, built["base"] / ("dfm_%s.json" % tag))
        assert d["summary"] == {"total": 25, "success": 25, "warning": 0, "error": 0, "skip": 0}, d["summary"]
        assert d["config"] == {"material": "FR4", "thickness_mm": 1.6, "smtStandard": "economy"}


def test_generation_is_deterministic(built):
    """两次构建 PCB 字节 md5 不要求一致（文档/时间戳），但审查语义结果必须一致。"""
    pcb2 = _build("after", built["base"] / "ina199_after_b")
    r1 = _review(built["pcb_after"], built["base"] / "rev_det_1.json")
    r2 = _review(pcb2, built["base"] / "rev_det_2.json")
    for r in (r1, r2):
        r.pop("pcbSha256", None)
        r.pop("generatedAt", None)
    assert r1 == r2


def test_ina199_rules_declarations():
    d = json.loads(RULES.read_text(encoding="utf-8"))
    assert d["rules"]["R3"]["pairs"] == [
        {"cap": "C1", "target": "U2", "net": "3V3"},
        {"cap": "C2", "target": "U3", "net": "3V3"},
        {"cap": "C5", "target": "U1", "net": "3V3"},
    ]
    g = d["rules"]["R4"]["groups"][0]
    assert g == {"shunt": "R1", "sense": "U2", "sense_pin": "4", "current_net": "VBUS_5V"}
    assert d["rules"]["R5"]["min_track_mil"] == 3.94  # FR4 2 层 1oz 0.10mm


def test_evidence_present():
    for name in ("review_before.json", "review_after.json", "dfm_before.json", "dfm_after.json",
                 "board_summary_before.json", "board_summary_after.json",
                 "parse_check_before.json", "parse_check_after.json", "open_check.json"):
        assert (EVID / name).is_file(), name
    rb = json.loads((EVID / "review_before.json").read_text(encoding="utf-8"))
    ra = json.loads((EVID / "review_after.json").read_text(encoding="utf-8"))
    assert rb["rules"]["R3"]["status"] == "fail" and rb["rules"]["R4"]["status"] == "fail"
    assert ra["rules"]["R3"]["status"] == "pass" and ra["rules"]["R4"]["status"] == "pass"
    oc = json.loads((EVID / "open_check.json").read_text(encoding="utf-8"))
    assert oc["openOk"] is True and oc["invokeOk"] is True
    assert oc["open"]["pcbCount"] == 1 and oc["open"]["ready"] is True and oc["open"]["activated"] is True
    assert oc["online"]["pads"] == 55 and oc["online"]["nets"] == 14
    assert oc["online"]["lines"] == 0 and oc["online"]["copperLayers"] == 2
    val = json.loads((EVID / "parse_check_after.json").read_text(encoding="utf-8"))
    assert val == {"errors": [], "warnings": []}
