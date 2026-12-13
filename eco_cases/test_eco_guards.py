# -*- coding: utf-8 -*-
"""Mode B（ECO）离线用例：契约编译 + 引脚映射 + 三重护栏 + 负对照。

只跑离线部分（不连 EDA），所以进 `pytest cases/` 不会污染既有 94 例。
真实闭环见 `eco_cases/test_real_cli_eco.py`（需 RUN_REAL_CLI_ECO=1）。
"""
import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import eco_compiler as EC  # noqa: E402
import eco_guards as EG  # noqa: E402


# ---------------------------------------------------------------- 引脚映射

def test_auto_pin_map_passive_by_number():
    """无源件引脚名就是编号（"1"/"2"），应按编号直配，不能当成功能名。"""
    old = [{"pinNumber": "1", "pinName": "1"}, {"pinNumber": "2", "pinName": "2"}]
    new = [{"pinNumber": "1", "pinName": "1"}, {"pinNumber": "2", "pinName": "2"}]
    rows, unres = EC.auto_pin_map(old, new, {"1": "N_A", "2": "AGND"}, ref="C47")

    assert unres == []
    assert [r["to"] for r in rows] == ["1", "2"]
    assert [r["net"] for r in rows] == ["N_A", "AGND"]
    assert all(r["ref"] == "C47" for r in rows)
    assert all(r["electrical_match"] for r in rows)


def test_auto_pin_map_resolves_aliases():
    """SCX/VDDIO 等别名应归一到 SCL/VDD，并按真实引脚号给出目标。"""
    old = [{"pinNumber": "3", "pinName": "SCX"},
           {"pinNumber": "8", "pinName": "VDD"}]
    new = [{"pinNumber": "13", "pinName": "SCL"},
           {"pinNumber": "5", "pinName": "VDDIO"}]
    rows, unres = EC.auto_pin_map(old, new,
                                  {"3": "IMU_SCL", "8": "IMU_3V3"}, ref="U8")

    assert unres == []
    by_net = {r["net"]: r["to"] for r in rows}
    assert by_net == {"IMU_SCL": "13", "IMU_3V3": "5"}


def test_auto_pin_map_reports_unresolved_instead_of_guessing():
    """找不到对应新引脚时必须如实报告，不得猜一个编号塞进去。

    这是 SHTC3 那次的教训：模型按封装直觉把 pin3 当 GND 接错了线。
    代码这条路宁可失败也不猜。
    """
    old = [{"pinNumber": "3", "pinName": "SCX"},
           {"pinNumber": "14", "pinName": "SDA"}]
    new = [{"pinNumber": "13", "pinName": "SCL"}]     # 缺 SDA
    rows, unres = EC.auto_pin_map(old, new, {"3": "IMU_SCL", "14": "IMU_SDA"},
                                  ref="U8")

    assert [r["net"] for r in rows] == ["IMU_SCL"]
    assert unres == ["14:SDA"]


def test_auto_pin_map_ignores_unconnected_pins():
    """老器件上本就没接线的脚不参与映射——它没有网络可保。"""
    old = [{"pinNumber": "1", "pinName": "VDD"}, {"pinNumber": "4", "pinName": "INT1"}]
    new = [{"pinNumber": "1", "pinName": "VDD"}]
    rows, unres = EC.auto_pin_map(old, new, {"1": "VDD_3V3"}, ref="U1")

    assert unres == []
    assert len(rows) == 1


def test_semantic_match_prefers_real_electrical_type_when_available():
    """两侧都有真实电气类型时按类型判，不被引脚名误导。"""
    old = {"pinNumber": "1", "pinName": "X", "direction": "OUT"}
    new = {"pinNumber": "1", "pinName": "X", "direction": "IN"}
    assert EC._semantic_match(old, new, "X") is True

    bad = {"pinNumber": "1", "pinName": "X", "direction": "POWER"}
    assert EC._semantic_match(old, bad, "X") is False


# ---------------------------------------------------------------- 契约校验

def _contract(**over):
    c = {
        "schema": "eco/1", "case": "t", "mode": "B", "reason": "r",
        "source_refs": ["C47"], "identityPreserved": True,
        "component_changes": [{"action": "replace", "ref": "C47",
                               "part": "OLD", "lcsc": "C1",
                               "new_part": "NEW", "new_lcsc": "C2"}],
        # net 必须与 _before_after_same() 里的真实网络名一致：护栏会回网表核验落点
        "pin_map": [{"ref": "C47", "net": "N_A", "from": "1(1)", "to": "1",
                     "electrical_match": True, "basis": "pin-name-semantic"},
                    {"ref": "C47", "net": "AGND", "from": "2(2)", "to": "2",
                     "electrical_match": True, "basis": "pin-name-semantic"}],
        "net_changes": {"removed": [], "added": [], "member_changed": []},
        "bom_delta": {"removed": 1, "added": 1, "cost_delta_note": ""},
        "verification": {"guard_pin": "PASS", "diff_match": True,
                         "sch_drc": "PASS", "netcheck": "SKIP",
                         "format_validate": "SKIP"},
        "verdict": "COMMIT",
    }
    c.update(over)
    return c


def test_valid_eco_contract_passes():
    assert EC.validate_eco_contract(_contract()) == []


def test_replace_without_new_part_rejected():
    """replace 不给 new_part/new_lcsc 等于没换，必须拒。"""
    c = _contract()
    c["component_changes"][0].pop("new_part")
    c["component_changes"][0].pop("new_lcsc")
    errs = EC.validate_eco_contract(c)
    assert any("new_part" in e or "new_lcsc" in e for e in errs)


def test_replace_without_old_part_rejected():
    """replace 不注明原器件，就无法核验"从什么换成什么"。"""
    c = _contract()
    c["component_changes"][0].pop("part")
    c["component_changes"][0].pop("lcsc")
    errs = EC.validate_eco_contract(c)
    assert any("原器件" in e for e in errs)


def test_mismatched_pin_map_forbids_commit():
    """引脚语义不匹配却标 COMMIT，必须被拒。"""
    c = _contract()
    c["pin_map"][0]["electrical_match"] = False
    errs = EC.validate_eco_contract(c)
    assert any("引脚语义不匹配" in e for e in errs)


def test_schema_forbids_extra_keys():
    """契约不得塞 schema 之外的键（additionalProperties:false）。"""
    c = _contract()
    c["unknown_key"] = 1
    errs = EC.validate_eco_contract(c)
    assert errs


# ---------------------------------------------------------------- 三重护栏

def _nets(ref_pin_pairs):
    """按 (ref, pin, net) 三元组构造 net_map。"""
    out: dict[str, set] = {}
    for ref, pin, net in ref_pin_pairs:
        out.setdefault(net, set()).add((ref, pin, net.lower()))
    return out


def _before_after_same():
    m = _nets([("C47", "1", "N_A"), ("C47", "2", "AGND"),
               ("R1", "2", "AGND"), ("U1", "5", "N_A")])
    return m, copy.deepcopy(m)


def test_guards_pass_on_identical_netlist():
    """同封装替料：网表不变，三重护栏应全绿。"""
    before, after = _before_after_same()
    res = EG.evaluate_eco(_contract(), before, after)
    assert res["G10"]["passed"] and res["G11"]["passed"] and res["G12"]["passed"]
    assert res["verdict"] == "COMMIT"


def test_g10_catches_wrong_landing_pin():
    """引脚映射指向的引脚实测不在该网上 → G10 必须 FAIL。

    这条是负对照的地基：只比对契约字段的话，改个 net 名也照样 PASS。
    """
    before, after = _before_after_same()
    c = _contract()
    c["pin_map"][0]["to"] = "3"          # 实测 C47 只有 1/2 脚
    res = EG.evaluate_eco(c, before, after)
    assert res["G10"]["passed"] is False
    assert res["G10"]["land_mismatch"]
    assert res["verdict"] == "ROLLBACK"


def test_g11_catches_undeclared_net_change():
    """实测网表变了但契约没声明 → G11 必须 FAIL。"""
    before, _ = _before_after_same()
    after = copy.deepcopy(before)
    after["AGND"].discard(("C47", "2", "agnd"))
    res = EG.evaluate_eco(_contract(), before, after)
    assert res["G11"]["passed"] is False
    assert "AGND" in res["G11"]["unexpected"]


def test_g12_catches_bom_count_mismatch():
    """bom_delta 声明的数量与实际变更条目不符 → G12 必须 FAIL。"""
    before, after = _before_after_same()
    c = _contract()
    c["bom_delta"]["removed"] = 5       # 实际只有 1 条 replace
    res = EG.evaluate_eco(c, before, after)
    assert res["G12"]["passed"] is False


def test_g12_catches_lost_ref():
    """位号被换掉（而不是原地替换）→ G12 必须 FAIL。"""
    before, _ = _before_after_same()
    after = copy.deepcopy(before)
    for net in after:
        after[net] = {(("C99" if r == "C47" else r), p, e)
                      for (r, p, e) in after[net]}
    res = EG.evaluate_eco(_contract(), before, after)
    assert res["G12"]["passed"] is False
    assert res["G12"]["refs_lost"] == ["C47"]


def test_negative_control_blocks_tampered_net():
    """负对照：篡改一行 net，护栏必须打回。"""
    before, after = _before_after_same()
    neg = EG.negative_control(_contract(), before, after)
    assert neg["blocked"] is True
    assert neg["verdict"] == "ROLLBACK"


def test_negative_control_reports_when_it_cannot_build():
    """无法构造负对照时要如实说明，不能假装"已拦下"。"""
    before, after = _before_after_same()
    c = _contract()
    c["pin_map"] = []
    neg = EG.negative_control(c, before, after)
    assert neg["blocked"] is False
    assert "pin_map" in neg["reason"]


# ---- 型号/料号自相矛盾必须拒绝 ------------------------------------------------
#
# 真实踩点：模型写 new_part=CL05A105KA5NQNC（1uF）却把 new_lcsc 写成 C19702
# （实际是 CL10A106KP8NNNC / 10uF）。搜库按料号精确查 → 契约里落了 10uF；
# 同封装无源件的 replace 一律放行，于是**静默换错料**，护栏全绿却换了错东西。
# 所以冲突检查必须独立于三重护栏，在 resolve 之后立刻判死。


def test_resolve_conflict_name_vs_lcsc_is_rejected():
    import eco_chain as EC

    changes = [{"ref": "C47", "new_part": "CL05A105KA5NQNC", "new_lcsc": "C19702"}]
    resolved = [{"key": "C47_new", "name": "CL10A106KP8NNNC", "supplierId": "C19702"}]
    conflicts = EC._resolve_conflicts(changes, resolved)
    assert conflicts, "型号与料号指向不同器件时必须报冲突"
    assert "CL05A105KA5NQNC" in conflicts[0]


def test_resolve_consistent_identity_passes():
    import eco_chain as EC

    changes = [{"ref": "C47", "new_part": "CL05A105KA5NQNC", "new_lcsc": "C52923"}]
    resolved = [{"key": "C47_new", "name": "CL05A105KA5NQNC", "supplierId": "C52923"}]
    assert EC._resolve_conflicts(changes, resolved) == []


def test_resolve_name_only_is_allowed():
    """用户没给料号时只按型号解析，不该被判冲突（料号本就由搜库取得）。"""
    import eco_chain as EC

    changes = [{"ref": "C47", "new_part": "CL05A105KA5NQNC", "new_lcsc": ""}]
    resolved = [{"key": "C47_new", "name": "CL05A105KA5NQNC", "supplierId": "C52923"}]
    assert EC._resolve_conflicts(changes, resolved) == []


def test_resolve_lcsc_mismatch_is_rejected():
    """料号写错（解析出的料号与所写不同）同样要拒。"""
    import eco_chain as EC

    changes = [{"ref": "C47", "new_part": "", "new_lcsc": "C19702"}]
    resolved = [{"key": "C47_new", "name": "CL05A105KA5NQNC", "supplierId": "C52923"}]
    conflicts = EC._resolve_conflicts(changes, resolved)
    assert conflicts and "C19702" in conflicts[0]
