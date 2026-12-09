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

from netlist_diff import check_baseline, load_netlist  # noqa: E402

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

    # 故障注入：篡改一个绑定的 net，检查器必须给出不同指纹（不是恒真自检）。
    import copy
    import tempfile

    broken = load_netlist(NETLIST)
    done = False
    for comp in broken.get("components", {}).values():
        for pin in comp.get("pinInfoMap", {}).values():
            if pin.get("net"):
                pin["net"] = pin["net"] + "__BROKEN"
                done = True
                break
        if done:
            break
    assert done, "no bound pin available for fault injection"
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(broken, fh, ensure_ascii=False)
        broken_path = fh.name
    try:
        broken_result = check_baseline(broken_path, SNAPSHOT)
        assert broken_result["canonical_hash"] != result["canonical_hash"]
    finally:
        Path(broken_path).unlink(missing_ok=True)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
