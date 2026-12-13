# -*- coding: utf-8 -*-
"""gen_compiler 离线测试：防编造器件 + 混合搜库 + 证据隔离。

核心负对照：模型/调用方自报的 LCSC 未经验证**不得落地**。
全部离线，resolver 注入 fake；真实搜库门单独放 test_real_cli_*。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import gen_compiler as G  # noqa: E402
from schema_check import GEN_SCHEMA_PATH, validate_record  # noqa: E402

CANONICAL = ROOT / "evidence" / "llm_call.json"
EXISTING_NETS = {"GND", "IMU_SCL", "ESP_3V3"}


@pytest.fixture(autouse=True)
def _force_offline(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "0")


def _pool() -> dict:
    return G.load_pool()


def _ok_result(req: dict, name: str | None = None) -> dict:
    """模拟真实搜库成功。

    name 默认取池中该料号的 resolvedName，而不是恒定的 "resolved-name"——
    否则无法模拟「搜到的器件名与请求对不上」这一真实场景。
    """
    lcsc = req.get("lcsc") or "C25804"
    if name is None:
        hit = next((d for d in _pool()["devices"] if d["lcsc"] == lcsc), None)
        name = hit["resolvedName"] if hit else "resolved-name"
    return {
        "key": req["key"], "uuid": "runtime-uuid", "libraryUuid": "runtime-lib",
        "supplierId": lcsc, "name": name, "symbolName": "SYM",
        "footprintName": "R0603", "pinCount": 2,
    }


def _miss_result(req: dict) -> dict:
    return {"key": req["key"], "error": "not found", "name": req.get("name", "")}


def _plan(rc: str = "C25804") -> dict:
    return {
        "schema": "gen/1",
        "intent": "加一个电阻",
        "devices": [{"key": rc, "want": "0603 10k resistor",
                     "designator": "R90", "lcsc": rc}],
        "newRefs": ["R90"],
        "attach": [],
        "newNets": [{"name": "TH_ALERT", "members": [{"ref": "R90", "pin": "1"},
                                                     {"ref": "R90", "pin": "2"}]}],
        "ncPlan": [],
        "rationale": "test",
    }


def _compile(monkeypatch, tmp_path, *, resolver, plan=None, net_map=None):
    """绕过 LLM 调用，直接把 plan 送进 select_devices + 校验管线。"""
    from redact import redact

    pool = _pool()
    selected = G.select_devices(plan or _plan(), resolver, pool)
    record = {
        "schema": "gen/1", "intent": "test", "source": "rule",
        "devices": selected["devices"],
        "newRefs": (plan or _plan())["newRefs"],
        "attach": (plan or _plan())["attach"],
        "newNets": (plan or _plan())["newNets"],
        "ncPlan": (plan or _plan())["ncPlan"],
        "rationale": "test", "selectionMode": selected["selectionMode"],
        "verification": {"verified": selected["allVerified"],
                         "source": "resolver" if selected["selectionMode"] == "free" else "pool",
                         "checkedAt": "2026-01-01T00:00:00+00:00"},
        "verdict": "COMMIT",
    }
    errs = G.validate_gen_contract(
        record,
        verified={d["key"]: bool(d.get("verification")) for d in selected["devices"]},
        pool=pool, existing_nets=EXISTING_NETS, existing_refs={"U8", "Q4"},
    )
    record["errors"] = errs
    record["verdict"] = "COMMIT" if not errs else "REJECT"
    record["evidencePath"] = str(tmp_path / "llm.json")
    return record


# ---------------------------------------------------------------------------
# 核心：防编造
# ---------------------------------------------------------------------------
def test_gen_compiler_positive_free(tmp_path):
    """自由选命中 → free / COMMIT，verification 来自 resolver。"""
    r = _compile(None, tmp_path, resolver=lambda reqs: [_ok_result(x) for x in reqs])
    assert r["verdict"] == "COMMIT"
    assert r["selectionMode"] == "free"
    assert r["devices"][0]["verification"]["source"] == "resolver"


def test_gen_compiler_fabricated_lcsc_rejected(tmp_path):
    """虚构 LCSC 且池里没有 → verified=false，REJECT，不落地。"""
    r = _compile(None, tmp_path, resolver=lambda reqs: [_miss_result(x) for x in reqs],
                 plan=_plan("C999999"))
    assert r["verdict"] == "REJECT"
    assert r["devices"][0]["verification"] is None
    assert any("not verified" in e for e in r["errors"])


def test_gen_compiler_fallback_marks_mode(tmp_path):
    """自由选失败 → 池命中并复验成功 → fallback/source=pool。"""
    calls = []

    def resolver(reqs):
        calls.append(list(reqs))
        if len(calls) == 1:
            return [_miss_result(x) for x in reqs]
        return [_ok_result(x) for x in reqs]

    r = _compile(None, tmp_path, resolver=resolver, plan=_plan("C14663"))
    assert r["selectionMode"] == "fallback"
    assert r["devices"][0]["verification"]["source"] == "pool"
    assert r["devices"][0]["verification"]["supplierId"] == "C14663"
    assert len(calls) == 2  # 自由选 + 池复验，都是批量一次


def test_gen_compiler_pool_reverify_failure_rejected(tmp_path):
    """池里存在但复验失败 → 仍 REJECT（池不是免检通道）。"""
    def resolver(reqs):
        return [_ok_result(x) for x in reqs] if len(reqs) == 0 else [_miss_result(x) for x in reqs]

    r = _compile(None, tmp_path, resolver=resolver, plan=_plan("C25804"))
    assert r["verdict"] == "REJECT"
    assert r["devices"][0]["verification"] is None


def test_gen_compiler_model_spoof_verification(monkeypatch, tmp_path):
    """模型自报 verification/uuid/verdict → 编排入口必须剥离，伪值不进契约。"""
    import llm_client

    spoofed = _plan()
    spoofed["verification"] = {"verified": True, "source": "resolver", "uuid": "spoofed-root"}
    spoofed["selectionMode"] = "free"
    spoofed["verdict"] = "COMMIT"
    spoofed["uuid"] = "spoofed-root-uuid"
    spoofed["devices"][0]["verification"] = {"verified": True, "uuid": "spoofed-dev"}
    spoofed["devices"][0]["uuid"] = "spoofed-dev-uuid"

    monkeypatch.setenv("LLM_ENABLED", "1")
    monkeypatch.setattr(llm_client, "api_key", lambda: "dummy-for-test")
    monkeypatch.setattr(
        G, "compile_gen_llm",
        lambda text, net_map: (copy.deepcopy(spoofed), {
            "provider": "fake", "model": "fake", "timestamp": "t",
            "success": True, "mode": "llm", "response_raw": "{}",
        }),
    )

    record = G.compile_gen_intent(
        "加个电阻", {}, resolver=lambda reqs: [_ok_result(x) for x in reqs],
        pool=_pool(), evidence_path=tmp_path / "llm.json",
    )
    assert record["source"] == "llm"
    assert record["verdict"] == "COMMIT"
    assert "uuid" not in record
    assert "uuid" not in record["devices"][0]
    assert record["devices"][0]["verification"]["source"] == "resolver"
    assert "spoofed" not in json.dumps(record, ensure_ascii=False)


def test_gen_compiler_spoofed_supplier_mismatch():
    """resolver 返回的 supplierId 与提示 LCSC 不等 → 不算命中。"""
    def resolver(reqs):
        return [{**_ok_result(x), "supplierId": "C000000"} for x in reqs]

    sel = G.select_devices(_plan("C25804"), resolver, _pool())
    assert sel["devices"][0]["verification"] is None or sel["devices"][0]["verification"]["source"] == "pool"


# ---------------------------------------------------------------------------
# 契约级规则
# ---------------------------------------------------------------------------
def test_gen_compiler_new_net_allowed_but_collision_rejected(tmp_path):
    """新网名允许；与既有网 GND 撞名 → 错误。"""
    r = _compile(None, tmp_path, resolver=lambda reqs: [_ok_result(x) for x in reqs])
    assert r["verdict"] == "COMMIT"

    plan = _plan()
    plan["newNets"][0]["name"] = "GND"
    r2 = _compile(None, tmp_path, resolver=lambda reqs: [_ok_result(x) for x in reqs], plan=plan)
    assert r2["verdict"] == "REJECT"
    assert any("collides" in e for e in r2["errors"])


def test_gen_compiler_newref_collision(tmp_path):
    """新位号与现有位号冲突 → REJECT。"""
    plan = _plan()
    plan["newRefs"] = ["U8"]
    plan["devices"][0]["designator"] = "U8"
    plan["newNets"][0]["members"][0]["ref"] = "U8"
    plan["newNets"][0]["members"][1]["ref"] = "U8"
    r = _compile(None, tmp_path, resolver=lambda reqs: [_ok_result(x) for x in reqs], plan=plan)
    assert r["verdict"] == "REJECT"
    assert any("collides" in e for e in r["errors"])


def test_gen_compiler_attach_unknown_net(tmp_path):
    """attach 指向既非现有也未声明的网络 → REJECT。"""
    plan = _plan()
    plan["attach"] = [{"ref": "R90", "pin": "1", "net": "NEVER_DECLARED"}]
    r = _compile(None, tmp_path, resolver=lambda reqs: [_ok_result(x) for x in reqs], plan=plan)
    assert r["verdict"] == "REJECT"
    assert any("unknown net" in e for e in r["errors"])


def test_gen_compiler_nc_coverage_contract():
    """ncPlan 的位号必须在 newRefs（契约级 NC-G3）。"""
    plan = _plan()
    plan["ncPlan"] = [{"designator": "U99", "pins": ["3"]}]
    selected = G.select_devices(plan, lambda reqs: [_ok_result(x) for x in reqs], _pool())
    record = {
        "schema": "gen/1", "intent": "t", "source": "rule", "devices": selected["devices"],
        "newRefs": plan["newRefs"], "attach": plan["attach"], "newNets": plan["newNets"],
        "ncPlan": plan["ncPlan"], "rationale": "t", "selectionMode": "free",
        "verification": {"verified": True, "source": "resolver", "checkedAt": "t"},
        "verdict": "COMMIT",
    }
    errs = G.validate_gen_contract(record, verified={"C25804": True}, pool=_pool(),
                                   existing_nets=EXISTING_NETS, existing_refs={"U8"})
    assert any("ncPlan" in e for e in errs)


def test_gen_compiler_schema_parameterized():
    """gen-schema 生效；eco-schema 默认路径未退化。"""
    from schema_check import validate_record as eco_validate

    good = {
        "schema": "gen/1", "intent": "x", "source": "rule", "selectionMode": "free",
        "devices": [{"key": "C25804", "want": "10k", "designator": "R90"}],
        "newRefs": ["R90"], "attach": [], "newNets": [], "ncPlan": [],
        "rationale": "x", "verification": {"verified": True, "source": "resolver"},
        "verdict": "COMMIT",
    }
    assert validate_record(good, GEN_SCHEMA_PATH) == []
    assert eco_validate({"schema": "not-eco"})  # ECO 默认仍会报错


def test_gen_compiler_evidence_isolation(tmp_path):
    """生成式证据不得写 canonical evidence/llm_call.json。"""
    before = hashlib.sha256(CANONICAL.read_bytes()).hexdigest() if CANONICAL.is_file() else None
    with pytest.raises(ValueError, match="canonical"):
        G.compile_gen_intent("x", {}, resolver=lambda reqs: [_ok_result(r) for r in reqs],
                             evidence_path=CANONICAL)
    after = hashlib.sha256(CANONICAL.read_bytes()).hexdigest() if CANONICAL.is_file() else None
    assert after == before


def test_gen_compiler_rule_fallback(tmp_path):
    """LLM_ENABLED=0 → 确定性兜底契约，仍能完成器件校验。"""
    target = tmp_path / "llm.json"
    r = G.compile_gen_intent("加一个上拉电阻", {}, resolver=lambda reqs: [_ok_result(x) for x in reqs],
                             pool=_pool(), evidence_path=target)
    assert r["source"] == "rule"
    assert r["verdict"] == "COMMIT"
    assert target.is_file() and (tmp_path / "llm_fallback.json").is_file()


# ---------------------------------------------------------------------------
# 回归：防编造器件必须在「搜到的名字与请求不符」时失效
# 背景：旧实现 hint 为 None 时跳过全部校验，want="SHTC3 I2C ..." 被
# 模糊搜到的 DHT11 冒充，契约记 DHT11 而实际放置 SHTC3 仍 COMMIT。
# ---------------------------------------------------------------------------
def test_gen_compiler_model_tokens_and_name_match():
    """型号 token 提取与名字一致性判定。"""
    assert G.model_tokens("SHTC3 I2C temperature humidity sensor") == {"shtc3"}
    assert G.model_tokens("MPU-6500 6-axis IMU") == {"mpu6500"}
    # 纯数字/无字母前缀的不算型号；I2C 这类总线词必须排除
    assert G.model_tokens("0603 10k resistor") == set()

    assert G.name_matches("SHTC3 I2C temperature humidity sensor", "SHTC3") is True
    assert G.name_matches("SHTC3 I2C temperature humidity sensor", "SHTC3_C9900176667") is True
    assert G.name_matches("SHTC3 I2C temperature humidity sensor",
                          "DHT11 Temperature-Humidity Sensor") is False
    # i2c 不是型号 token，故同含 I2C 的兄弟型号不得被放行
    assert G.name_matches("SHTC3 I2C temperature humidity sensor",
                          "SHT30 I2C temperature humidity sensor") is False
    assert G.name_matches("SHTC3 I2C temperature humidity sensor", "AHT20 I2C temperature humidity sensor") is False
    assert G.name_matches("SHTC3 I2C temperature humidity sensor", "ADS1115 I2C ADC") is False
    # want 提不出型号时放行（交给 hint / 池）
    assert G.name_matches("0603 10k resistor", "0603WAF1002T5E") is True


def test_gen_compiler_pool_lookup_prefers_exact_model():
    """池匹配必须按型号精确命中，不能因 want 含 "sensor" 就返回靠前的 MPU-6500。"""
    pool = _pool()
    assert G._pool_lookup(pool, "SHTC3 I2C temperature humidity sensor", None)["lcsc"] == "C9900176667"
    assert G._pool_lookup(pool, "SHT30 I2C temperature humidity sensor", None)["lcsc"] == "C7461831"
    assert G._pool_lookup(pool, "0603 10k resistor", None)["lcsc"] == "C25804"
    assert G._pool_lookup(pool, "MPU-6500 6-axis IMU", None)["lcsc"] == "C50278"
    # 料号提示优先级最高
    assert G._pool_lookup(pool, "whatever", "C14663")["lcsc"] == "C14663"


def test_gen_compiler_resolved_name_mismatch_rejected(tmp_path):
    """搜到的器件名与 want 型号不符 → 判未命中，绝不落地成 verified。"""
    plan = {
        "schema": "gen/1", "intent": "加一路 I2C 温湿度",
        "devices": [{"key": "C9900176667", "want": "SHTC3 I2C temperature humidity sensor",
                     "designator": "U90", "role": "sensor"}],  # 故意不带 lcsc，模拟 LLM 路径
        "newRefs": ["U90"], "attach": [], "newNets": [],
        "ncPlan": [], "rationale": "test",
    }

    def resolver(reqs):
        # 模拟系统库模糊搜索返回 DHT11（旧实现会把它当成 SHTC3 的命中）
        return [{"key": r["key"], "uuid": "u", "libraryUuid": "l",
                 "supplierId": "C431941", "name": "DHT11 Temperature-Humidity Sensor",
                 "pinCount": 1} for r in reqs]

    sel = G.select_devices(plan, resolver, _pool())
    assert sel["devices"][0]["verification"] is None
    assert sel["allVerified"] is False


def test_gen_compiler_strict_no_fallback(monkeypatch, tmp_path):
    """严格模式：LLM 不可用必须抛 LLMGenerationError，不得降级、不得写 _fallback。"""
    import llm_client

    monkeypatch.setenv("LLM_ENABLED", "0")
    monkeypatch.setattr(llm_client, "api_key", lambda: "")

    target = tmp_path / "llm.json"
    with pytest.raises(G.LLMGenerationError):
        G.compile_gen_intent(
            "加一路 I2C 温湿度", {}, resolver=lambda reqs: [_ok_result(r) for r in reqs],
            pool=_pool(), evidence_path=target, allow_fallback=False,
        )

    ev = json.loads(target.read_text(encoding="utf-8"))
    assert ev["success"] is False
    assert ev["mode"] == "llm"
    assert ev["intentSource"] == "llm"
    assert "fallback_reason" in ev
    # 严格模式不产生降级证据文件
    assert not target.with_name(target.stem + "_fallback.json").exists()


def test_compile_gen_intent_exposes_selection(monkeypatch, tmp_path):
    """selection_out 必须回填同一次搜库结果，供调用方写 resolve.json 与 crossCheck。"""
    import llm_client

    monkeypatch.setenv("LLM_ENABLED", "1")
    monkeypatch.setattr(llm_client, "api_key", lambda: "dummy-key-for-test")
    monkeypatch.setattr(G, "compile_gen_llm", lambda text, net_map: (
        copy.deepcopy(_plan()),
        {"provider": "fake", "model": "fake", "success": True,
         "mode": "llm", "response_raw": "{}"},
    ))

    out: dict = {}
    target = tmp_path / "llm.json"
    rec = G.compile_gen_intent(
        "加一路 I2C 温湿度", {}, resolver=lambda reqs: [_ok_result(r) for r in reqs],
        pool=_pool(), evidence_path=target, selection_out=out,
    )

    assert rec["source"] == "llm"
    for k in ("requests", "resolved", "fallbackResolved", "devices", "allVerified"):
        assert k in out, "selection_out 缺少 %s" % k
    assert json.loads(target.read_text(encoding="utf-8"))["intentSource"] == "llm"


def test_pool_lookup_category_does_not_bypass_generic_filter():
    """回归：category 也是泛类词时必须被过滤，否则会跨品类乱配。

    真实闭环踩到过：LLM 要 SHT40（池里没有），泛类兜底用 C50278 的
    category="sensor" 命中 want 里的 "sensor"，把 25 脚 MPU-6500 当成
    4 脚温湿度传感器返回且 verified=True，最终被 B 门拦下。
    正确行为是返回 None，让 allVerified=False → REJECT_CONTRACT。
    """
    pool = _pool()
    assert G._pool_lookup(
        pool, "SHT40-AD1B-R2 digital humidity/temperature sensor, I2C, DFN-4", None
    ) is None

    # 池内器件仍必须能精确命中，不能被过度收紧
    hits = {
        "SHTC3 I2C temperature humidity sensor": "C9900176667",
        "SHT30 I2C temperature humidity sensor": "C7461831",
        "BME280 I2C temperature humidity pressure sensor": "C92489",
    }
    for want, lcsc in hits.items():
        got = G._pool_lookup(pool, want, None)
        assert got is not None and got["lcsc"] == lcsc, "%s 应命中 %s" % (want, lcsc)


def test_pool_lookup_category_does_not_bypass_generic_filter():
    """回归：category 也是泛类词时必须被过滤，否则会跨品类乱配。

    真实闭环踩到过：LLM 要 SHT40（池里没有），泛类兜底用 C50278 的
    category="sensor" 命中 want 里的 "sensor"，把 25 脚 MPU-6500 当成
    4 脚温湿度传感器返回且 verified=True，最终被 B 门拦下。
    正确行为是返回 None，让 allVerified=False → REJECT_CONTRACT。
    """
    pool = _pool()
    assert G._pool_lookup(
        pool, "SHT40-AD1B-R2 digital humidity/temperature sensor, I2C, DFN-4", None
    ) is None

    # 池内器件仍必须能精确命中，不能被过度收紧
    hits = {
        "SHTC3 I2C temperature humidity sensor": "C9900176667",
        "SHT30 I2C temperature humidity sensor": "C7461831",
        "BME280 I2C temperature humidity pressure sensor": "C92489",
    }
    for want, lcsc in hits.items():
        got = G._pool_lookup(pool, want, None)
        assert got is not None and got["lcsc"] == lcsc, "%s 应命中 %s" % (want, lcsc)


def test_pool_not_injected_into_llm_prompt():
    """池不得再被塞进 LLM prompt：那会把搜索空间从整个商城收窄成 9 个器件。

    真实踩点：喂池后模型只在池内选；而业界做法是让模型给型号关键字、
    由商城真实返回候选。池只保留「搜不到时兜底」的角色。
    """
    src = (ROOT / "src" / "gen_compiler.py").read_text(encoding="utf-8")
    assert "_pool_brief" not in src, "_pool_brief 应已删除"
    assert "优先从中选型" not in src
    assert "可用候选器件" not in src
    # compile_gen_llm 不应再接收 pool
    assert "def compile_gen_llm(text: str, net_map: dict[str, Any])" in src


def test_prompt_declares_decision_boundary_and_want_requirement():
    """prompt 必须声明决策边界：拓扑由用户定，器件须写可核验的具体型号。"""
    p = G.GEN_SYSTEM_PROMPT
    assert "边界声明" in p
    assert "拓扑结构由用户决定" in p
    assert "不得新增电源" in p
    assert "具体型号 + 关键规格 + 封装" in p
    # 泛词必须被明确排除，否则模型会写「温湿度传感器」这种搜不准的意图
    assert "泛词" in p
    # 但也不能因为「不该替用户决定」就干脆不给器件（实测踩到：devices 为空）
    assert "必须写成可搜库核验的具体型号" in p
