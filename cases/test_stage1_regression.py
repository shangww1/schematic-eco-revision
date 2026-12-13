# -*- coding: utf-8 -*-
"""阶段1 回归：persisted 权威口径 + crossCheck 静默跳过补漏。

三个用例锁死语义，防止未来再次出现「三套落盘判据」或「静默跳过」。
全部离线，不依赖 EDA。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import generation_chain as GC  # noqa: E402
from schema_check import GEN_SCHEMA_PATH, validate_record  # noqa: E402


def _load_schema() -> dict:
    import json
    return json.loads(GEN_SCHEMA_PATH.read_text(encoding="utf-8"))


def test_running_has_authoritative_persisted_rule():
    """run_generation 必须支持 pristine 并声明权威落盘判据。"""
    src = (ROOT / "src" / "generation_chain.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "run_generation")
    args = {a.arg for a in fn.args.args} | {a.arg for a in fn.args.kwonlyargs}
    assert "pristine" in args, "run_generation 缺少 pristine 参数"
    assert "postSave vs pristine sha256 diff" in src
    assert "readback newRefs fallback" in src


def test_crosscheck_never_silently_skips():
    """找不到条目 / 无 verification 必须记 mismatch，不得 continue 跳过。"""
    src = (ROOT / "src" / "generation_chain.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "run_generation")
    seg = ast.get_source_segment(src, fn)
    assert "resolve_entry_missing" in seg
    assert "verification_missing" in seg
    assert "supplier_id_mismatch" in seg
    # 原缺陷：continue 后无任何记录；现在每个 continue 前都必须 append mismatch
    assert seg.count('mismatches.append') >= 3


def test_crosscheck_schema_accepts_reason():
    """crossCheck 的 reason 字段必须在 schema 中声明，否则会被 additionalProperties 拒绝。"""
    schema = _load_schema()
    cc = schema["properties"]["crossCheck"]["items"]["properties"]
    assert "reason" in cc
    enum = cc["reason"]["enum"]
    assert set(enum) == {"resolve_entry_missing", "verification_missing",
                         "supplier_id_mismatch"}


def test_persisted_root_handles_eprj3_file_path():
    """project_index() 返回的是 .eprj3 文件路径，manifest() 必须取父目录。

    回归背景：直接把文件路径传给 manifest() 会返回空字典，使母本全部被算成
    removed，persisted 被误判为 True（实测在真实闭环中踩到）。
    """
    import tempfile
    from workspace import manifest

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "proj"
        (root / "sch").mkdir(parents=True)
        (root / "proj.eprj3").write_text("x", encoding="utf-8")
        (root / "sch" / "a.esch2").write_text("y", encoding="utf-8")

        def _root(p):
            p = Path(p)
            return p.parent if p.is_file() else p

        proj_file = root / "proj.eprj3"
        assert manifest(proj_file) == {}, "对照：文件路径直接传应返回空（这就是坑）"
        assert len(manifest(_root(proj_file))) == 2, "取父目录后应拿到 2 个条目"


def test_persisted_false_when_manifest_empty():
    """任一侧 manifest 为空时不得判 persisted=True。"""
    src = (ROOT / "src" / "generation_chain.py").read_text(encoding="utf-8")
    assert "manifests_ok" in src
    assert "bool(manifests_ok and" in src


def test_resolve_artifacts_single_source():
    """resolve.json 与 crossCheck 索引必须出自同一份数据；复验结果后置覆盖。"""
    import generation_chain as GC

    selected = {
        "resolved": {"K": {"key": "K", "supplierId": "C_BAD", "name": "DHT11",
                           "error": None}},
        "fallbackResolved": {"K": {"key": "K", "supplierId": "C_GOOD",
                                   "name": "SHTC3", "error": None}},
    }
    lst, fm = GC._resolve_artifacts(selected)

    assert len(lst) == 1, "同 key 应合并为一条"
    assert lst[0]["supplierId"] == "C_GOOD", "复验结果必须覆盖首轮错名器件"
    assert fm["K"]["supplierId"] == "C_GOOD"
    assert fm["C_GOOD"]["supplierId"] == "C_GOOD", "supplierId 也应可索引"


def test_run_generation_is_llm_only():
    """run_generation 必须由 compile_gen_intent 驱动，且保留硬编码/双搜即为回归。"""
    src = (ROOT / "src" / "generation_chain.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "run_generation")
    seg = ast.get_source_segment(src, fn)

    assert "require_llm" in seg
    assert "REJECT_NO_LLM" in seg
    assert "compile_gen_intent(" in seg
    # 旧缺陷：硬编码 SHTC3 搜库请求 + 第二次 select_devices
    assert 'reqs = [{"key": "SHTC3"' not in seg
    assert "selected = select_devices(" not in seg


def test_run_generation_records_fallback():
    """显式降级路径必须留痕，便于事后区分偶发故障与架构问题。"""
    src = (ROOT / "src" / "generation_chain.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "run_generation")
    seg = ast.get_source_segment(src, fn)

    for key in ("intentSource", "llmRequired", "fallback_reason"):
        assert key in seg, "report 缺少 %s" % key


def test_resolve_artifacts_single_source():
    """resolve.json 与 crossCheck 索引必须出自同一份数据；复验结果后置覆盖。"""
    import generation_chain as GC

    selected = {
        "resolved": {"K": {"key": "K", "supplierId": "C_BAD", "name": "DHT11",
                           "error": None}},
        "fallbackResolved": {"K": {"key": "K", "supplierId": "C_GOOD",
                                   "name": "SHTC3", "error": None}},
    }
    lst, fm = GC._resolve_artifacts(selected)

    assert len(lst) == 1, "同 key 应合并为一条"
    assert lst[0]["supplierId"] == "C_GOOD", "复验结果必须覆盖首轮错名器件"
    assert fm["K"]["supplierId"] == "C_GOOD"
    assert fm["C_GOOD"]["supplierId"] == "C_GOOD", "supplierId 也应可索引"


def test_run_generation_is_llm_only():
    """run_generation 必须由 compile_gen_intent 驱动，且保留硬编码/双搜即为回归。"""
    src = (ROOT / "src" / "generation_chain.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "run_generation")
    seg = ast.get_source_segment(src, fn)

    assert "require_llm" in seg
    assert "REJECT_NO_LLM" in seg
    assert "compile_gen_intent(" in seg
    # 旧缺陷：硬编码 SHTC3 搜库请求 + 第二次 select_devices
    assert 'reqs = [{"key": "SHTC3"' not in seg
    assert "selected = select_devices(" not in seg


def test_run_generation_records_fallback():
    """显式降级路径必须留痕，便于事后区分偶发故障与架构问题。"""
    src = (ROOT / "src" / "generation_chain.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "run_generation")
    seg = ast.get_source_segment(src, fn)

    for key in ("intentSource", "llmRequired", "fallback_reason"):
        assert key in seg, "report 缺少 %s" % key


def test_nc_plan_unknown_pin_is_dropped_not_fatal():
    """回归：ncPlan 声明了器件上不存在的引脚时，只能丢弃，不能判定契约失败。

    真实踩点：MiniMax 把 SHTC3 当 DFN-6，多写 ncPlan=[{pins:["NC"]}]，而 SHTC3
    只有 5 脚（VDD/SCL/SDA/VSS/EP）。若按错误处理，整条闭环在 pin_map 就断了。
    语义上 NC 是「声明此脚不接」，声明一个不存在的脚既不能让真实引脚悬空，
    也不能掩盖悬空——真实引脚是否落网仍由 B 门 floating 检查兜底。
    """
    import generation_chain as GC

    contract = {
        "devices": [{"key": "shtc3", "designator": "U999"}],
        "attach": [{"ref": "U999", "pin": "VDD", "net": "A"},
                   {"ref": "U999", "pin": "EP", "net": "G"}],
        "ncPlan": [{"designator": "U999", "pins": ["NC"]}],
    }
    resolved = [{"key": "shtc3", "name": "SHTC3", "pins": [
        {"pinNumber": "1", "pinName": "VDD"}, {"pinNumber": "5", "pinName": "EP"}]}]

    problems, warnings = GC._normalize_pins(contract, resolved)
    assert problems == [], "无效 NC 不应判定为契约错误"
    assert contract["ncPlan"][0]["pins"] == [], "无效 NC 应被剔除"
    assert any("dropped unknown pin" in w for w in warnings), "丢弃必须留痕"
    # attach 的引脚名仍要正确映射成编号
    assert contract["attach"][0]["pin"] == "1"
    assert contract["attach"][1]["pin"] == "5"
    # 契约不得被塞入 schema 之外的键（gen-schema 是 additionalProperties:false）
    assert "warnings" not in contract


def test_nc_plan_unknown_pin_does_not_mask_floating():
    """丢弃无效 NC 不能削弱 B 门：真实悬空引脚仍必须被 floating 检出。"""
    from gen_guards import evaluate_gen_guards

    before = {"GND": {("R1", "2", "gnd")}}
    after = {"GND": {("R1", "2", "gnd")}, "NET_A": {("U100", "1", "a")}}
    plan = {"attach": [{"ref": "U100", "pin": "1", "net": "NET_A"}],
            "newNets": [{"name": "NET_A", "members": ["U100.1", "R1.2"]}],
            "newRefs": ["U100"], "ncPlan": []}
    res = evaluate_gen_guards(before, after, plan, {"U100": {"1", "2"}})
    assert res["B"]["passed"] is False, "悬空引脚必须被 B 门拦下"
    assert ["U100", "2"] in res["B"]["details"]["floating"]
