# -*- coding: utf-8 -*-
"""gen_apply.js 离线展开测试：不调用 EDA，只验契约→placement 的确定性。

重点锁死三件事：
1. 坐标由代码分配，模型给的 placement/x/y 一律忽略
2. attach 接已有网不加 flag（阶段一实证 wire-only 可行）
3. ncPlan 原样透传
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "gen_apply.js"

CONTRACT = {
    "schema": "gen/1",
    "intent": "加一路 I2C 温湿度",
    "source": "rule",
    "selectionMode": "free",
    "devices": [
        {"key": "C9900176667", "want": "SHTC3 I2C temperature humidity sensor",
         "designator": "U90", "lcsc": "C9900176667", "role": "sensor"}
    ],
    # 模型试图越权给坐标——必须被忽略
    "placement": {"x": 999999, "y": 888888},
    "newRefs": ["U90"],
    "attach": [
        {"ref": "U90", "pin": "1", "net": "IMU_3V3"},
        {"ref": "U90", "pin": "2", "net": "IMU_SCL"},
        {"ref": "U90", "pin": "3", "net": "IMU_SDA"},
        {"ref": "U90", "pin": "4", "net": "GND"},
    ],
    "newNets": [],
    "ncPlan": [{"designator": "U90", "pins": ["5"]}],
    "rationale": "SHTC3 接 I2C 总线",
    "verification": {"verified": True, "source": "resolver", "checkedAt": "t"},
    "verdict": "COMMIT",
}

# 与 resolve_devices.js 输出同构；引脚形态取真实 SHTC3
RESOLVED = {
    "schema": "device-resolve/1", "count": 1, "okCount": 1,
    "candidates": [{
        "key": "C9900176667", "name": "SHTC3", "uuid": "u1",
        "libraryUuid": "lib1", "designator": "U?", "supplierId": "C9900176667",
        "symbolName": "SHTC3", "footprintName": "DFN-6", "pinCount": 5,
        # 几何字段与真实 resolve_devices.js 输出同构（pinTip 必需）
        "pins": [
            {"pinNumber": "1", "pinName": "VDD", "side": "left", "x": -40, "y": 10, "length": 10},
            {"pinNumber": "2", "pinName": "SCL", "side": "left", "x": -40, "y": 0, "length": 10},
            {"pinNumber": "3", "pinName": "SDA", "side": "left", "x": -40, "y": -10, "length": 10},
            {"pinNumber": "4", "pinName": "VSS", "side": "right", "x": 40, "y": 0, "length": 10},
            {"pinNumber": "5", "pinName": "EP", "side": "right", "x": 40, "y": 10, "length": 10},
        ],
    }],
}


def _dry_run(tmp_path, contract=None, resolved=None):
    c = tmp_path / "contract.json"
    r = tmp_path / "resolved.json"
    o = tmp_path / "placement.json"
    c.write_text(json.dumps(contract or CONTRACT, ensure_ascii=False) + "\n", encoding="utf-8")
    r.write_text(json.dumps(resolved or RESOLVED, ensure_ascii=False) + "\n", encoding="utf-8")
    proc = subprocess.run(
        ["node", str(SCRIPT), "--dry-run", "--contract", str(c),
         "--resolved", str(r), "--out", str(o), "--x", "2800", "--y", "2000"],
        capture_output=True, text=True, timeout=60)
    assert o.is_file(), proc.stderr
    return json.loads(o.read_text(encoding="utf-8"))


def test_gen_apply_contract_expands_attach_without_flag(tmp_path):
    """attach 展开为 4 根已有网导线，且不加任何 flag。"""
    r = _dry_run(tmp_path)
    assert r["ok"] is True
    assert len(r["sch"]) == 1
    assert len(r["wirePlan"]) == 4
    assert r["flagPlan"] == []
    assert {w["net"] for w in r["wirePlan"]} == {"IMU_3V3", "IMU_SCL", "IMU_SDA", "GND"}
    assert all(w["source"] == "attach" for w in r["wirePlan"])


def test_gen_apply_contract_code_assigns_coordinates(tmp_path):
    """坐标来自代码 grid，模型给的 placement 被忽略。"""
    r = _dry_run(tmp_path)
    assert r["sch"][0]["x"] == 2800 and r["sch"][0]["y"] == 2000
    assert r["origin"] == {"x": 2800, "y": 2000}
    text = json.dumps(r, ensure_ascii=False)
    assert "999999" not in text and "888888" not in text


def test_gen_apply_contract_nc_passthrough(tmp_path):
    """ncPlan 原样透传，且引脚号归一化成 str。"""
    r = _dry_run(tmp_path)
    assert r["ncPlan"] == [{"designator": "U90", "pins": ["5"], "pageName": "DEVICE"}]
    assert r["pinTips"]["U90"][4]["pinNumber"] == "5"


def test_gen_apply_contract_new_net_uses_flag(tmp_path):
    """newNets 用 G17 已验证的 flag + wire 做法。"""
    c = json.loads(json.dumps(CONTRACT))
    c["attach"] = []
    c["newNets"] = [{"name": "TH_ALERT", "members": [
        {"ref": "U90", "pin": "2"}, {"ref": "U90", "pin": "3"}]}]
    c["ncPlan"] = [{"designator": "U90", "pins": ["1", "4", "5"]}]
    r = _dry_run(tmp_path, contract=c)
    assert r["flagPlan"] and r["flagPlan"][0]["net"] == "TH_ALERT"
    assert len(r["wirePlan"]) == 2
    assert all(w["source"] == "newNet" for w in r["wirePlan"])


def test_gen_apply_contract_accepts_bare_resolver_array(tmp_path):
    """node_resolver() 返回裸数组，不是 {candidates:[...]} 包装——必须兼容。"""
    bare = RESOLVED["candidates"]
    r = _dry_run(tmp_path, resolved=bare)
    assert r["ok"] is True and len(r["wirePlan"]) == 4


def test_gen_apply_contract_unresolved_device_warns(tmp_path):
    """器件未解析时警告并拒绝，绝不静默产出空 placement。"""
    bad = json.loads(json.dumps(RESOLVED))
    bad["candidates"][0]["error"] = "not found"
    r = _dry_run(tmp_path, resolved=bad)
    assert r["ok"] is False
    assert any("not resolved" in w for w in r["warnings"])
