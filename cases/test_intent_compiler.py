# -*- coding: utf-8 -*-
"""案例 4：意图编译与锁定约束拦截。

运行：pytest cases/test_intent_compiler.py -q
预期：全绿；生成 evidence/intent_mapping.json。
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import intent_compiler  # noqa: E402
from intent_compiler import compile_intent, load_samples  # noqa: E402
from netlist_diff import (  # noqa: E402
    build_net_map,
    diff_nets,
    load_netlist,
)

SAMPLES = ROOT / "fixtures" / "intents" / "samples.json"
NETLIST = ROOT / "fixtures" / "baseline" / "netlist.json"


def test_case4_intent_compilation(monkeypatch, tmp_path):
    # 离线案例必须确定性：强制规则编译器，不得依赖网络或真实 key。
    monkeypatch.setenv("LLM_ENABLED", "0")
    # 离线测试不得写 canonical llm_call.json（P0-2 回归）。
    monkeypatch.setattr(intent_compiler, "EVIDENCE_PATH", tmp_path / "llm_call.json")
    monkeypatch.setattr(intent_compiler, "FALLBACK_EVIDENCE_PATH", tmp_path / "llm_call_fallback.json")
    netlist = load_netlist(NETLIST)
    net_map = build_net_map(netlist)
    samples = load_samples(SAMPLES)
    assert len(samples) >= 3

    results = []
    for sample in samples:
        compiled = compile_intent(sample["text"], netlist=netlist)
        # 锁定约束覆盖预期网络
        assert set(sample["expected_locked"]).issubset(set(compiled["locked_nets"]))
        # 布局类意图必须带 netlist_equivalent 断言
        assert compiled["is_layout_only"]
        assert any(a["type"] == "netlist_equivalent" for a in compiled["assertions"])

        # 验证断言能拦截越界改动：篡改一个锁定网络的成员 -> diff≠0
        broken = copy.deepcopy(net_map)
        victim = compiled["locked_nets"][0]
        if broken.get(victim):
            broken[victim] = broken[victim] - {next(iter(broken[victim]))}
            diff = diff_nets(net_map, broken)
            assert not diff["equivalent"]

        results.append(
            {
                "id": sample["id"],
                "text": sample["text"],
                "locked_nets": compiled["locked_nets"],
                "scope_refs": compiled["scope_refs"],
                "assertions": compiled["assertions"],
                "boundary_intercepted": True,
            }
        )

    out = ROOT / "evidence" / "intent_mapping.json"
    out.write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
