# -*- coding: utf-8 -*-
"""M2 约束链（P3）离线单测：schema + 禁几何护栏 + 板况校验 + 负对照 + 证据结构。"""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pcb_constraints as pc  # noqa: E402

PCB = ROOT / ".work" / "probe-persist" / "pcb" / "PCB2.epcb2"
EVID = ROOT / "evidence" / "pcb" / "M2"
SCHEMA = ROOT / "rules" / "pcb-constraint-schema.json"


@pytest.fixture(scope="module")
def board():
    return pc.load_board_summary(PCB)


def test_schema_loads_and_positive_fixture_passes(board):
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert schema["$schema"].endswith("2020-12/schema")
    assert schema["additionalProperties"] is False
    assert schema["properties"]["schema"]["const"] == "pcb-constraint/1"
    # 不加 high_dit_nets（用户已定：R1 保持写死在 pcb-rules.json）
    assert "high_dit_nets" not in schema["properties"]
    c = pc.valid_constraints(board)
    res = pc.check_constraints(c, board)
    assert res["passed"], res


@pytest.mark.parametrize("key", ["x", "y", "x1", "y1", "points", "path", "route",
                                 "track", "polygon", "region", "outline", "coords", "bbox"])
def test_forbidden_geometry_key_at_root(board, key):
    c = copy.deepcopy(pc.valid_constraints(board))
    c[key] = 1
    errs = pc.validate_no_geometry(c)
    assert any(e["code"] == "GEOMETRY_FIELD" and e["path"] == "$.%s" % key for e in errs), errs


def test_forbidden_geometry_key_nested(board):
    c = copy.deepcopy(pc.valid_constraints(board))
    c["net_classes"][0]["points"] = [[0, 0], [1, 1]]
    c["keepouts"][0]["path"] = [[0, 0]]
    errs = pc.validate_no_geometry(c)
    paths = {e["path"] for e in errs}
    assert "$.net_classes[0].points" in paths
    assert "$.keepouts[0].path" in paths


@pytest.mark.parametrize("text", [
    "(30.5, 42.0)", "把 USB 差分线布到 (30.5, 42.0)", "100,200", "10.0,20.0",
    "x=12", "M 10 20 L 30 40", "12 mil, 34",
])
def test_coordinate_strings_rejected(text):
    errs = pc.validate_no_geometry({"intent": text, "skip_nets": [text]})
    assert any(e["code"] == "GEOMETRY_STRING" for e in errs), (text, errs)


@pytest.mark.parametrize("text", [
    "USB 差分对与时钟信号优先布线，电源加宽到 20mil", "USB0_DP", "$3N142", "U2",
    "USB_DIFF", "PWR", "no_route", "pcb-constraint/1",
])
def test_legit_strings_no_false_positive(text):
    assert pc.validate_no_geometry({"intent": text, "net_classes": [{"name": text, "nets": [text]}]}) == []


def test_board_aware_checks(board):
    c = copy.deepcopy(pc.valid_constraints(board))
    c["skip_nets"] = ["NOT_A_NET"]
    c["layer_dirs"][0]["layer_id"] = 99
    c["keepouts"][0]["anchor_ref"] = "U999"
    c["net_classes"][0]["nets"] = [c["net_classes"][0]["nets"][0], "NOT_A_NET"]
    c["net_classes"][0]["width_mil"] = 3.2
    res = pc.check_constraints(c, board)
    codes = set(res["codes"])
    assert {"UNKNOWN_NET", "UNKNOWN_LAYER", "UNKNOWN_REF", "WIDTH_BELOW_PROCESS_MIN"} <= codes
    assert not res["passed"]

    conflict = copy.deepcopy(pc.valid_constraints(board))
    net = conflict["net_classes"][0]["nets"][0]
    conflict["skip_nets"] = [net]
    assert "NET_CONFLICT" in pc.check_constraints(conflict, board)["codes"]

    dup = copy.deepcopy(pc.valid_constraints(board))
    dup["net_classes"][1]["name"] = dup["net_classes"][0]["name"]
    assert "DUPLICATE_CLASS_NAME" in pc.check_constraints(dup, board)["codes"]

    bad_id = copy.deepcopy(pc.valid_constraints(board))
    bad_id["board_id"] = "other"
    assert "BOARD_ID_MISMATCH" in pc.check_constraints(bad_id, board)["codes"]

    # diff_pairs 正/负网络校验（M4 探针后新增）
    dp_unknown = copy.deepcopy(pc.valid_constraints(board))
    dp_unknown["diff_pairs"][0]["positive_net"] = "NOT_A_NET"
    assert "UNKNOWN_NET" in pc.check_constraints(dp_unknown, board)["codes"]
    dp_same = copy.deepcopy(pc.valid_constraints(board))
    dp_same["diff_pairs"][0]["negative_net"] = dp_same["diff_pairs"][0]["positive_net"]
    assert "DIFF_PAIR_SAME_NET" in pc.check_constraints(dp_same, board)["codes"]
    # schema：只给 positive_net 不给 negative_net → 依赖失败（dependentRequired）
    dp_half = copy.deepcopy(pc.valid_constraints(board))
    dp_half["diff_pairs"][0].pop("negative_net", None)
    assert "SCHEMA" in pc.check_constraints(dp_half, board)["codes"]


def test_negative_controls_all_blocked(board):
    neg = pc.negative_controls(board)
    assert neg["schema"] == "pcb-bad-constraints/1"
    assert neg["positiveControl"]["passed"] is True
    assert neg["total"] >= 12
    assert neg["allBlocked"] is True
    assert neg["blocked"] == neg["total"]
    for case in neg["cases"]:
        assert case["rejected"] is True, case
        assert case["matchedExpected"] is True, case
        assert case["blocked"] is True, case
        assert case["codes"], case


def test_evidence_constraints_and_bad(board):
    cpath = EVID / "constraints.json"
    bpath = EVID / "bad_constraints.json"
    lpath = EVID / "llm_call.json"
    spath = EVID / "board_summary.json"
    for p in (cpath, bpath, lpath, spath):
        assert p.is_file(), p

    cdoc = json.loads(cpath.read_text(encoding="utf-8"))
    assert cdoc["schema"] == "pcb-constraints-evidence/1"
    assert cdoc["source"] == "llm"
    assert cdoc["provider"] and cdoc["model"]
    assert cdoc["pcbSha256"].startswith("15e6c230")
    assert cdoc["validation"]["passed"] is True
    assert cdoc["validation"]["schema_errors"] == []
    assert cdoc["validation"]["geometry_errors"] == []
    assert cdoc["validation"]["board_errors"] == []
    assert cdoc["constraints"]["schema"] == "pcb-constraint/1"
    assert cdoc["constraints"]["board_id"] == "pcb2"

    bdoc = json.loads(bpath.read_text(encoding="utf-8"))
    assert bdoc["schema"] == "pcb-bad-constraints/1"
    assert bdoc["allBlocked"] is True
    assert bdoc["blocked"] == bdoc["total"]
    assert bdoc["positiveControl"]["passed"] is True

    sdoc = json.loads(spath.read_text(encoding="utf-8"))
    assert sdoc["schema"] == "pcb-board-summary/1"
    assert [l["id"] for l in sdoc["layers"]] == [1, 2, 15, 16]
    assert "USB0_DP" in sdoc["nets"] and "GND" in sdoc["nets"]
    assert "U2" in sdoc["refs"]
    # 位号全集含 0 焊盘元件 LCD1：counts.refs 必须等于 counts.components
    assert "LCD1" in sdoc["refs"]
    assert sdoc["counts"]["refs"] == sdoc["counts"]["components"] == 244
    assert sdoc["counts"]["pads"] == 792
    assert sdoc["min_trace_width_mil"] == 3.54
    assert sdoc["pcbSha256"].startswith("15e6c230")
    # 离线收集的网络类与差分对（与在线 getAllNetClasses/getAllDifferentialPairs 一致）
    assert sdoc["diff_pairs"] == []
    assert any(c["name"] == "90OHM-USB" and set(c["nets"]) == {"USB0_DP", "USB0_DN"}
               for c in sdoc["net_classes"])

    ldoc_text = lpath.read_text(encoding="utf-8")
    ldoc = json.loads(ldoc_text)
    assert ldoc["schema"] == "pcb-llm-call/1"
    assert ldoc["success"] is True and ldoc["accepted"] is True
    assert ldoc["prompt"] and len(ldoc["prompt"]) >= 2
    assert ldoc["attempts"][0]["ok"] is True
    assert ldoc["attempts"][0]["raw"]
    assert "Authorization" not in ldoc_text
    assert "Bearer " not in ldoc_text


def test_failed_llm_run_removes_stale_constraints(tmp_path, board, monkeypatch):
    """LLM 失败重跑不得留下上一次成功的 constraints.json（审核 P1-2）。"""
    stale = tmp_path / "constraints.json"
    stale.write_text('{"schema": "stale"}', encoding="utf-8")
    monkeypatch.setenv("LLM_ENABLED", "0")
    res = pc.write_evidence(PCB, "失败用例", evidence_dir=tmp_path, use_llm=True)
    assert res["generation"]["accepted"] is False
    assert not stale.exists(), "失败分支必须清理旧 constraints.json"
    assert (tmp_path / "bad_constraints.json").is_file()
    assert (tmp_path / "llm_call.json").is_file()
    assert res["constraints_file"] is None
