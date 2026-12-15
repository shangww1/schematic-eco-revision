# -*- coding: utf-8 -*-
"""M2 翻译层（P4）离线单测：约束 → engineConfig 字段映射、告警、证据。"""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pcb_constraints as pc  # noqa: E402
import pcb_translate as pt  # noqa: E402

PCB = ROOT / ".work" / "probe-persist" / "pcb" / "PCB2.epcb2"
EVID = ROOT / "evidence" / "pcb" / "M2"


@pytest.fixture(scope="module")
def board():
    return pc.load_board_summary(PCB)


@pytest.fixture()
def constraints(board):
    return copy.deepcopy(pc.valid_constraints(board))


def test_field_mapping_full(constraints, board):
    tr = pt.translate(constraints, board)
    assert tr["schema"] == "pcb-translation/1"
    props = tr["props"]
    assert props["optimization"] == 2                      # ultra_fast → 2
    assert props["existingPrimitiveMode"] == "remove"
    ec = props["engineConfig"]
    # net_classes → classes（width_mil → width）
    assert len(ec["classes"]) == len(constraints["net_classes"])
    for src, dst in zip(constraints["net_classes"], ec["classes"]):
        assert dst["name"] == src["name"]
        assert dst["nets"] == src["nets"]
        assert dst["width"] == src["width_mil"]
        assert dst["priority"] == src["priority"]
        assert "width_mil" not in dst
    assert ec["skipNets"] == constraints["skip_nets"]
    assert ec["layers"] == [
        {"id": ld["layer_id"], "dir": ld["dir"]} for ld in constraints["layer_dirs"]
    ]
    assert ec["pairClasses"] == [
        {"pairs": [dp["name"]], "layers": dp["layers"]} for dp in constraints["diff_pairs"]
    ]
    # diff_pairs 带 positive_net/negative_net → 同时写 extraPairs（差分对定义，M4 探针结论）
    assert ec["extraPairs"] == [
        {"name": dp["name"], "p": dp["positive_net"], "n": dp["negative_net"]}
        for dp in constraints["diff_pairs"]
    ]
    # keepouts 不进 engineConfig
    assert "keepouts" not in ec
    assert len(tr["prologue_ops"]) == 1
    op = tr["prologue_ops"][0]
    assert op["op"] == "create_keepout_region"
    assert op["anchor_ref"] == constraints["keepouts"][0]["anchor_ref"]
    assert op["status"] == "deferred_unverified"
    assert any("keepouts" in w for w in tr["warnings"])
    assert any(s["field"] == "keepouts" for s in tr["skipped"])


def test_field_map_tiers_and_completeness(constraints, board):
    tr = pt.translate(constraints, board)
    rows = {r["from"]: r for r in tr["field_map"]}
    expect_froms = {s["from"] for s in pt.FIELD_MAP_SPEC}
    assert set(rows) == expect_froms
    assert rows["net_classes[].width_mil"]["to"] == "engineConfig.classes[].width"
    assert rows["net_classes[].width_mil"]["tier"] == "verified"
    assert rows["skip_nets"]["to"] == "engineConfig.skipNets"
    assert rows["skip_nets"]["tier"] == "verified"
    assert rows["diff_pairs"]["tier"] == "verified_conditional"
    assert "pairclass_probe" in rows["diff_pairs"]["ref"]
    assert rows["diff_pairs[].positive_net/.negative_net"]["to"] == "engineConfig.extraPairs"
    assert rows["diff_pairs[].positive_net/.negative_net"]["tier"] == "verified"
    assert rows["keepouts"]["tier"] == "deferred_unverified"
    assert rows["keepouts"]["to"] == "prologue_ops[]"
    assert rows["layer_dirs"]["tier"] == "accepted_unmeasured"
    assert rows["net_classes[].priority"]["tier"] == "accepted_unmeasured"
    assert rows["optimization"]["tier"] == "verified"
    # 所有 present 行都真实出现
    assert all(rows[k]["present"] for k in expect_froms)


def test_diff_pairs_warnings_and_extra_pairs(constraints, board):
    # 带 positive_net/negative_net：写 extraPairs；仍有 pairClasses 条件性 warning；无「缺 nets」告警
    tr = pt.translate(constraints, board)
    assert "extraPairs" in tr["props"]["engineConfig"]
    assert any("pairClasses" in w for w in tr["warnings"])
    assert not any("未给 positive_net" in w for w in tr["warnings"])
    assert not any("静默不生效" in w for w in tr["warnings"])

    # 缺 positive_net/negative_net 且板内无同名差分对：不写 extraPairs，并额外告警
    c2 = copy.deepcopy(constraints)
    c2["diff_pairs"] = [{"name": "USB0", "layers": [1, 2]}]
    tr2 = pt.translate(c2, board)
    assert "extraPairs" not in tr2["props"]["engineConfig"]
    assert any("positive_net" in w and "静默不生效" in w for w in tr2["warnings"])

    # 给了 nets 就不会报「缺 nets」
    assert tr["counts"]["extra_pairs"] == len(constraints["diff_pairs"])


def test_minimal_constraints_does_not_invent_fields(board):
    minimal = {"schema": "pcb-constraint/1", "board_id": board["board_id"]}
    tr = pt.translate(minimal, board)
    assert tr["props"] == {"engineConfig": {}}
    assert tr["prologue_ops"] == []
    assert tr["warnings"] == []
    assert tr["skipped"] == []
    assert all(r["present"] is False for r in tr["field_map"])


def test_width_priority_omitted_when_absent(board):
    c = {"schema": "pcb-constraint/1", "board_id": board["board_id"],
         "net_classes": [{"name": "N", "nets": [board["nets"][0]]}]}
    tr = pt.translate(c, board)
    cls = tr["props"]["engineConfig"]["classes"][0]
    assert cls == {"name": "N", "nets": [board["nets"][0]]}
    assert "width" not in cls and "priority" not in cls


def test_completion_and_keep_enum(board):
    c = {"schema": "pcb-constraint/1", "board_id": board["board_id"],
         "existing_copper": "keep", "optimization": "completion"}
    props = pt.translate(c, board)["props"]
    assert props["existingPrimitiveMode"] == "keep"
    assert props["optimization"] == 1


def test_output_has_no_geometry(constraints, board):
    tr = pt.translate(constraints, board)
    assert pc.validate_no_geometry(tr) == []


def test_translate_rejects_geometry(constraints, board):
    bad = copy.deepcopy(constraints)
    bad["x"] = 1
    with pytest.raises(ValueError):
        pt.translate(bad, board)


def test_translation_evidence(board):
    p = EVID / "translation.json"
    assert p.is_file()
    doc = json.loads(p.read_text(encoding="utf-8"))
    assert doc["schema"] == "pcb-translation-evidence/1"
    assert doc["checks"]["noGeometryInOutput"] is True
    assert doc["checks"]["fieldMapComplete"] is True
    assert doc["probeRefs"]
    assert any("probe6" in r for r in doc["probeRefs"])
    cpath = EVID / "constraints.json"
    assert doc["constraintSourceSha256"] == hashlib.sha256(cpath.read_bytes()).hexdigest()
    tr = doc["translation"]
    assert tr["counts"]["classes"] >= 1
    assert tr["counts"]["skip_nets"] >= 1
    assert tr["props"]["engineConfig"]["classes"]
    assert any("width" in c for c in tr["props"]["engineConfig"]["classes"])
    # keepouts 在 prologue_ops 而非 engineConfig
    assert "keepouts" not in tr["props"]["engineConfig"]
