# -*- coding: utf-8 -*-
"""案例 5：端到端改版（离线模式）。

运行：pytest cases/test_end_to_end.py -q
预期：全绿；生成 evidence/logs/validate.log。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent import load_json, run_revision  # noqa: E402

BASE = ROOT / "fixtures" / "baseline"


def test_case5_end_to_end(monkeypatch, tmp_path):
    # 离线用例必须确定性：强制规则编译器，且不写 canonical LLM 证据。
    # 否则在全量运行（环境里有真实 key）时会误走真实 LLM，断言随模型输出漂移。
    monkeypatch.setenv("LLM_ENABLED", "0")
    import intent_compiler

    monkeypatch.setattr(intent_compiler, "EVIDENCE_PATH", tmp_path / "llm_call.json")
    monkeypatch.setattr(intent_compiler, "FALLBACK_EVIDENCE_PATH", tmp_path / "fb.json")

    netlist = load_json(BASE / "netlist.json")
    snapshot = load_json(BASE / "snapshot.json")
    result = run_revision(netlist, snapshot, "把 I2C 相关器件聚拢，其它别动")

    assert result["verdict"] == "PASS"
    assert result["diff"]["equivalent"]
    assert result["can_save"]
    assert result["baseline_hash"] == result["revised_hash"]
    assert result["wire_guard"]["passed_after_repair"]
    # 真正的约束：移动集合必须非空，且只能落在意图声明的 scope 内。
    # 不写死"≤5 个"这种与 LLM 输出位数绑定的脆弱断言。
    moved = set(result["layout"]["new_positions"].keys())
    assert moved, "layout plan must move at least one component"
    scope = {str(r) for r in result["intent"].get("scope_refs", [])}
    assert scope, "intent must declare a non-empty scope"
    moved_des = {
        str(netlist["components"][cid].get("props", {}).get("Designator"))
        for cid in moved
    }
    assert moved_des <= scope, "only in-scope components may be moved"

    out = ROOT / "evidence" / "logs" / "validate.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
