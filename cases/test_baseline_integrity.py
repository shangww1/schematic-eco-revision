# -*- coding: utf-8 -*-
"""案例 1：基线一致性检查。

运行：pytest cases/test_baseline_integrity.py -q
预期：全绿；生成 evidence/integrity.json。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from netlist_diff import check_baseline  # noqa: E402

NETLIST = ROOT / "fixtures" / "baseline" / "netlist.json"
SNAPSHOT = ROOT / "fixtures" / "baseline" / "snapshot.json"
OUT = ROOT / "evidence" / "integrity.json"


def test_baseline_integrity():
    result = check_baseline(NETLIST, SNAPSHOT)
    assert result["component_count"] == 38
    assert result["net_count"] == 23
    assert result["endpoint_count"] == 123
    assert result["snapshot_components_with_pins"] == 38
    assert result["wire_count"] == 123
    assert result["diagonal_wires"] == []
    assert "U1" in result["netlist_designators"]
    assert "U7" in result["netlist_designators"]  # 后增的 ADS1115
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
