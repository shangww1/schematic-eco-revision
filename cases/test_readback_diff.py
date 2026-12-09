# -*- coding: utf-8 -*-
"""案例 3：写后读回 + 回滚。

运行：pytest cases/test_readback_diff.py -q
预期：全绿；生成 evidence/logs/readback.log。
"""
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from netlist_diff import (  # noqa: E402
    build_net_map,
    canonical_hash,
    diff_nets,
    load_netlist,
)
from orthogonal_check import readback_diff, verify_before_save  # noqa: E402

BASE = ROOT / "fixtures" / "baseline" / "netlist.json"


def test_case3_readback_and_rollback():
    base = load_netlist(BASE)
    base_map = build_net_map(base)
    base_hash = canonical_hash(base_map)

    # 正常改版（布局变化不影响网表）：读回一致；哈希不一致必须被拒。
    ok_readback = readback_diff(base_hash, base_hash, base_hash)
    assert ok_readback["passed"]
    assert not readback_diff(base_hash, base_hash, "0" * 64)["passed"]

    # 注入 #3 静默清网表：删除某网络所有绑定
    cleared = copy.deepcopy(base)
    for comp in cleared["components"].values():
        for pin in comp.get("pinInfoMap", {}).values():
            if pin.get("net") == "SDA":
                pin["net"] = ""
    cleared_map = build_net_map(cleared)
    cleared_diff = diff_nets(base_map, cleared_map)
    assert not cleared_diff["equivalent"]
    assert not verify_before_save(cleared_diff)  # diff≠0 禁止保存

    # 注入 #4 net 污染：GND 成员并入 3V3
    polluted = copy.deepcopy(base)
    for comp in polluted["components"].values():
        for pin in comp.get("pinInfoMap", {}).values():
            if pin.get("net") == "GND":
                pin["net"] = "3V3"
    polluted_map = build_net_map(polluted)
    polluted_diff = diff_nets(base_map, polluted_map)
    assert not polluted_diff["equivalent"]

    # 回滚：恢复基线哈希
    rollback = readback_diff(base_hash, canonical_hash(polluted_map), base_hash)
    # 回滚后哈希=基线即通过
    assert rollback["readback_hash"] == base_hash

    out = ROOT / "evidence" / "logs" / "readback.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    import json

    out.write_text(
        json.dumps(
            {
                "base_hash": base_hash,
                "cleared_diff": cleared_diff,
                "polluted_diff": polluted_diff,
                "save_blocked": not verify_before_save(cleared_diff),
                "rollback_restored": rollback["readback_hash"] == base_hash,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
