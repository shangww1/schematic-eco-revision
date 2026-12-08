# -*- coding: utf-8 -*-
"""案例 2：正交与端点保持护栏。

运行：pytest cases/test_orthogonal_guard.py -q
预期：全绿；生成 evidence/logs/reject.log。
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from netlist_diff import build_net_map, load_netlist  # noqa: E402
from orthogonal_check import (  # noqa: E402
    check_stub_integrity,
    guard_wires,
    is_orthogonal,
    manhattan_split,
)


def test_case2_orthogonal_and_stub():
    snapshot = json.loads(
        (ROOT / "fixtures" / "baseline" / "snapshot.json").read_text(encoding="utf-8")
    )
    wires = snapshot["wires"]

    # 基线 123 条 wire 全正交
    assert all(is_orthogonal(w) for w in wires)

    # 注入两类故障：#5 斜线、#2 stub 丢失
    faulty = wires + [{"id": "INJECT_DIAG", "line": [10, 20, 30, 40]}]
    guard = guard_wires(faulty)
    assert guard["diagonal_count"] == 1
    assert guard["passed_after_repair"]
    assert all(is_orthogonal(w) for w in guard["repaired_wires"])

    # 拆分后必须保持端点：两段首尾相接覆盖原斜线两端
    split = manhattan_split({"id": "X", "line": [10, 20, 30, 40]})
    assert split[0]["line"] == [10, 20, 30, 20]
    assert split[1]["line"] == [30, 20, 30, 40]

    # stub 端点保持：与改版前对比，端点减少才判丢失
    # （基线含 UART_RX/UART_TX 等合法单点网络，不能用固定成员数阈值）
    netlist = load_netlist(ROOT / "fixtures" / "baseline" / "netlist.json")
    net_map = build_net_map(netlist)
    ok = check_stub_integrity(net_map, before_map=net_map)
    assert ok["passed"]
    # 注入 #2：某网络丢一个端点
    broken = copy.deepcopy(net_map)
    broken["3V3"] = broken["3V3"] - {next(iter(broken["3V3"]))}
    bad = check_stub_integrity(broken, before_map=net_map)
    assert not bad["passed"]
    assert "3V3" in bad["isolated_networks"]

    out = ROOT / "evidence" / "logs" / "reject.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "baseline_wires": len(wires),
                "injected_diagonal": guard["rejected"],
                "repaired": guard["repaired_wires"],
                "stub_normal": ok,
                "stub_broken": bad,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
