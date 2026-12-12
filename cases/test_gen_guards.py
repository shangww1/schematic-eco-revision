# -*- coding: utf-8 -*-
"""gen_guards 离线测试：正例 + 三个负对照（NC-G1/G2/G3）+ 边界。

为什么必须有负对照：
    只有「校验通过」的护栏和没有护栏一样不可证伪。
    本文件故意做错三件事，要求护栏**必须**拦住；拦不住就不许进入下一步。

本文件全部是离线纯函数测试，不调用 LLM、不调用 EDA。
证据目录可用 GEN_GUARD_EVIDENCE_DIR 覆盖（CI 可指 tmp_path）。
"""
from __future__ import annotations

import copy
import gzip
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from gen_guards import build_pin_inventory, evaluate_gen_guards  # noqa: E402
from netlist_diff import build_net_map  # noqa: E402
import pack_evidence  # noqa: E402

GUARD_EV = Path(os.environ.get(
    "GEN_GUARD_EVIDENCE_DIR",
    str(ROOT / "evidence" / "generation" / "guards"),
))

REAL_BEFORE_GZ = ROOT / "evidence" / "generation" / "spike" / "netlist_before.json.gz"


# ---------------------------------------------------------------------------
# 测试数据：把真实工程的局部抽象成小字典
# before 有两网：IMU_SCL（将被接入）、GND（锁定不动）
# after 新增 U9/R30 两元件：U9.1 接 IMU_SCL、U9/R30 各一脚组成 TH_ALERT
# ---------------------------------------------------------------------------
def _before() -> dict:
    return {
        "IMU_SCL_FIX": set(),  # 占位防止空字典；下面立即删掉
        "IMU_SCL": {("U8", "2", "SCX")},
        "GND": {("U8", "6", "GND"), ("U8", "7", "GND")},
    }


def _before_clean() -> dict:
    d = _before()
    d.pop("IMU_SCL_FIX")
    return d


def _after() -> dict:
    return {
        "IMU_SCL": {("U8", "2", "SCX"), ("U9", "1", "SDA")},
        "GND": {("U8", "6", "GND"), ("U8", "7", "GND")},
        "TH_ALERT": {("U9", "5", "ALERT"), ("R30", "1", "1")},
    }


def _plan() -> dict:
    return {
        "attach": [{"ref": "U9", "pin": "1", "net": "IMU_SCL"}],
        "newNets": [{"name": "TH_ALERT", "members": [{"ref": "U9", "pin": "5"}]}],
        "newRefs": ["U9", "R30"],
        "ncPlan": [
            {"designator": "U9", "pins": ["3", "6"]},
            {"designator": "R30", "pins": ["2"]},
        ],
    }


def _inventory() -> dict:
    return {"U9": {"1", "3", "5", "6"}, "R30": {"1", "2"}}


def _guard(*, before=None, after=None, plan=None, inv=None, before_inv=None) -> dict:
    return evaluate_gen_guards(
        before if before is not None else _before_clean(),
        after if after is not None else _after(),
        plan if plan is not None else _plan(),
        inv if inv is not None else _inventory(),
        before_inv,
    )


def _jsonable_netmap(net_map: dict) -> dict:
    """网表映射里的 set 转 sorted list，才能写进 JSON 证据。"""
    return {
        net: sorted(map(list, eps))
        for net, eps in sorted(net_map.items())
    }


# ---------------------------------------------------------------------------
# 正例
# ---------------------------------------------------------------------------
def test_gen_guards_positive_full():
    """正例：四门全过、无未声明接入。"""
    r = _guard()
    assert r["can_save"] is True
    assert r["A1"]["passed"] and r["A2"]["passed"]
    assert r["B"]["passed"] and r["C"]["passed"]
    assert r["C"]["undeclaredAttach"] == []
    assert r["A1"]["locked_nets"] == ["GND"]  # IMU_SCL 已声明接入，不算锁定


# ---------------------------------------------------------------------------
# 三个负对照：必须被拦住，否则护栏无效
# ---------------------------------------------------------------------------
def test_gen_guards_nc_g1_attach_missing():
    """NC-G1：声明接 IMU_SCL，实际没接（引脚改为 NC 让 B 不干扰）→ A2 必须拦。"""
    after = copy.deepcopy(_after())
    after["IMU_SCL"].discard(("U9", "1", "SDA"))
    plan = _plan()
    plan["ncPlan"][0]["pins"] = ["1", "3", "6"]  # 隔离 A2：让引脚覆盖门保持通过

    r = _guard(after=after, plan=plan)
    assert r["can_save"] is False
    assert r["A2"]["passed"] is False
    assert r["B"]["passed"] is True  # 确认不是 B 顺带失败，而是 A2 真的有牙
    assert any(x.get("reason") == "endpoint_absent" for x in r["A2"]["mismatches"])


def test_gen_guards_nc_g2_single_endpoint_net():
    """NC-G2：新网只有 1 个端点 → B 必须拦（undersized）。"""
    after = copy.deepcopy(_after())
    after["TH_ALERT"] = {("U9", "5", "ALERT")}
    plan = _plan()
    plan["ncPlan"][1]["pins"] = ["1", "2"]  # 隔离：让 R30 不因悬空触发 B 的另一项

    r = _guard(after=after, plan=plan)
    assert r["can_save"] is False
    assert r["B"]["passed"] is False
    assert "TH_ALERT" in r["B"]["details"]["undersized"]


def test_gen_guards_nc_g3_floating_pin_undeclared():
    """NC-G3：新元件 U9 的物理脚 4 悬空且未声明 NC → B 必须拦。"""
    inv = _inventory()
    inv["U9"].add("4")  # 网表里找不到它，ncPlan 也没声明

    r = _guard(inv=inv)
    assert r["can_save"] is False
    assert r["B"]["passed"] is False
    assert ["U9", "4"] in r["B"]["details"]["floating"]


# ---------------------------------------------------------------------------
# 其它门与边界
# ---------------------------------------------------------------------------
def test_gen_guards_a1_locked_net_drift():
    """A1：未声明接入的 GND 少一个端点 → A1 必须拦。"""
    after = copy.deepcopy(_after())
    after["GND"].discard(("U8", "7", "GND"))
    r = _guard(after=after)
    assert r["A1"]["passed"] is False
    assert any(x["net"] == "GND" for x in r["A1"]["mismatches"])
    assert r["can_save"] is False


def test_gen_guards_c_removed_and_undeclared():
    """C：删掉旧网 + 旧网多出未声明接入 → C 明细必须同时记录两类违规。"""
    after = copy.deepcopy(_after())
    del after["GND"]                                  # 删旧网
    after["IMU_SCL"].add(("U9", "6", ""))             # 未声明接入（U9.6 已声明 NC）

    r = _guard(after=after)
    assert r["C"]["passed"] is False
    assert "GND" in r["C"]["removed_nets"]
    assert any(x["net"] == "IMU_SCL" for x in r["C"]["undeclaredAttach"])
    assert r["can_save"] is False


def test_gen_guards_boundary_pin_string_norm():
    """边界：plan/ncPlan 用 int 引脚号、inventory 用 str，必须归一化后仍通过。"""
    plan = _plan()
    plan["attach"][0]["pin"] = 1
    plan["ncPlan"][0]["pins"] = [3, 6]
    plan["ncPlan"][1]["pins"] = [2]

    r = _guard(plan=plan)
    assert r["can_save"] is True, r["failures"]


def test_gen_guards_positive_real_scale():
    """真实规模正例：176 网全部进 A1 锁定集且逐网哈希全等。"""
    if not REAL_BEFORE_GZ.is_file():
        pytest.skip("G17 spike 网表不存在")

    raw = json.loads(gzip.decompress(REAL_BEFORE_GZ.read_bytes()).decode("utf-8"))
    netlist = raw["netlist"]
    before = build_net_map(netlist)
    inv = build_pin_inventory(netlist)
    assert len(before) == 176

    after = copy.deepcopy(before)
    after["PROBE_NET"] = {("RPROBE1", "2", "2"), ("RPROBE2", "1", "1")}
    inv["RPROBE1"] = {"1", "2"}
    inv["RPROBE2"] = {"1", "2"}
    plan = {
        "attach": [],
        "newNets": [{"name": "PROBE_NET", "members": [{"ref": "RPROBE1", "pin": "2"}]}],
        "newRefs": ["RPROBE1", "RPROBE2"],
        "ncPlan": [
            {"designator": "RPROBE1", "pins": ["1"]},
            {"designator": "RPROBE2", "pins": ["2"]},
        ],
    }
    r = evaluate_gen_guards(before, after, plan, inv)
    assert len(r["A1"]["locked_nets"]) == 176
    assert r["A1"]["passed"] is True
    assert r["can_save"] is True, r["failures"]


def test_gen_guards_evidence_persist():
    """负对照落盘：3 份判定报告 + 6 份网表快照 + sha256 清单。"""
    GUARD_EV.mkdir(parents=True, exist_ok=True)

    cases = {
        "nc_g1": "声明接 IMU_SCL 但实际未接 → A2 必须拦",
        "nc_g2": "新网只有 1 个端点 → B 必须拦",
        "nc_g3": "新元件悬空脚未声明 NC → B 必须拦",
    }
    summary = []
    for key, expectation in cases.items():
        if key == "nc_g1":
            after = copy.deepcopy(_after())
            after["IMU_SCL"].discard(("U9", "1", "SDA"))
            plan = _plan()
            plan["ncPlan"][0]["pins"] = ["1", "3", "6"]
            r = _guard(after=after, plan=plan)
            expect_gate = "A2"
        elif key == "nc_g2":
            after = copy.deepcopy(_after())
            after["TH_ALERT"] = {("U9", "5", "ALERT")}
            plan = _plan()
            plan["ncPlan"][1]["pins"] = ["1", "2"]
            r = _guard(after=after, plan=plan)
            expect_gate = "B"
        else:
            inv = _inventory()
            inv["U9"].add("4")
            r = _guard(inv=inv)
            after = _after()
            expect_gate = "B"

        assert expect_gate in r["failures"], (key, r["failures"])
        assert r["can_save"] is False

        report = dict(r["report"])
        report.update({"case": key, "expectation": expectation,
                       "expectedGate": expect_gate, "verdict": "GUARD_BLOCKED"})
        (GUARD_EV / ("guard_%s.json" % key)).write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")

        # 快照必须命名 netlist_*.json 才会被 pack_dir 压缩
        (GUARD_EV / ("netlist_%s_before.json" % key)).write_text(
            json.dumps(_jsonable_netmap(_before_clean()), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
        (GUARD_EV / ("netlist_%s_after.json" % key)).write_text(
            json.dumps(_jsonable_netmap(after), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
        summary.append({"case": key, "gate": expect_gate,
                        "failures": r["failures"], "verdict": "GUARD_BLOCKED"})

    (GUARD_EV / "guard_summary.json").write_text(
        json.dumps({"schema": "gen_guards_negative_controls/1", "cases": summary},
                   ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")

    pack_evidence.pack_dir(GUARD_EV)

    manifest = json.loads((GUARD_EV / "MANIFEST.sha256.json").read_text(encoding="utf-8"))
    packed = manifest["files"]
    assert len(packed) == 6
    for key in cases:
        assert (GUARD_EV / ("guard_%s.json" % key)).is_file()
        for suffix in ("before", "after"):
            rel = "netlist_%s_%s.json" % (key, suffix)
            assert rel in packed
            assert (GUARD_EV / packed[rel]["packed"]).is_file()
    assert (GUARD_EV / "guard_summary.json").is_file()
