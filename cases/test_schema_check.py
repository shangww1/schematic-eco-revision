# -*- coding: utf-8 -*-
"""eco-schema.json 真加载与校验测试（此前 schema 只是摆设）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from schema_check import load_schema, validate_record  # noqa: E402


def _valid_record() -> dict:
    return {
        "schema": "eco/1",
        "case": "schema_smoke",
        "mode": "B",
        "reason": "schema test",
        "source_refs": ["U1"],
        "component_changes": [{"action": "replace", "ref": "U1", "new_part": "X"}],
        "pin_map": [{"net": "SDA", "from": "U1.1", "to": "U1.2", "electrical_match": True}],
        "net_changes": {"removed": [], "added": [], "member_changed": []},
        "bom_delta": {"removed": 1, "added": 1, "cost_delta_note": "none"},
        "verification": {
            "guard_pin": "PASS", "diff_match": True, "sch_drc": "PASS",
            "netcheck": "SKIP", "format_validate": "SKIP",
        },
        "verdict": "COMMIT",
    }


def test_schema_loads():
    schema = load_schema()
    assert schema["title"] == "ECO 变更记录 schema/1"
    assert schema["properties"]["mode"]["const"] == "B"


def test_valid_record_passes():
    assert validate_record(_valid_record()) == []


def test_invalid_record_rejected():
    rec = _valid_record()
    rec.pop("verdict")
    errors = validate_record(rec)
    assert errors and any("verdict" in e for e in errors)


def test_invalid_enum_rejected():
    rec = _valid_record()
    rec["verification"]["guard_pin"] = "MAYBE"
    errors = validate_record(rec)
    assert errors and any("guard_pin" in e for e in errors)
