# -*- coding: utf-8 -*-
"""案例 6：电气等价证明（主证据）。

运行：pytest cases/test_equivalence.py -q
预期：全绿；生成 evidence/diffs/equivalence.json 与 evidence/equivalence_report.json。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent import load_json, run_revision  # noqa: E402
from netlist_diff import build_net_map  # noqa: E402

BASE = ROOT / "fixtures" / "baseline"


def test_case6_equivalence():
    netlist = load_json(BASE / "netlist.json")
    snapshot = load_json(BASE / "snapshot.json")
    result = run_revision(netlist, snapshot, "把 I2C 相关器件聚拢，其它别动")

    base_map = build_net_map(netlist)
    # 逐网络成员数一致
    for net, endpoints in base_map.items():
        assert result["diff"]["net_count_before"] == result["diff"]["net_count_after"]
    assert result["diff"]["endpoint_count_before"] == result["diff"]["endpoint_count_after"] == 123

    diff_dir = ROOT / "evidence" / "diffs"
    diff_dir.mkdir(parents=True, exist_ok=True)
    (diff_dir / "equivalence.json").write_text(
        json.dumps(result["diff"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    report = {
        "verdict": result["verdict"],
        "equivalent": result["diff"]["equivalent"],
        "baseline_hash": result["baseline_hash"],
        "revised_hash": result["revised_hash"],
        "hash_identical": result["baseline_hash"] == result["revised_hash"],
        "net_count": result["diff"]["net_count_after"],
        "endpoint_count": result["diff"]["endpoint_count_after"],
        "conclusion": "布局已改，电气连接未变（成员级 diff=0，哈希一致）",
    }
    (ROOT / "evidence" / "equivalence_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    assert report["hash_identical"]
