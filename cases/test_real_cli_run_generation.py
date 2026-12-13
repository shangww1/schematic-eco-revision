# -*- coding: utf-8 -*-
"""阶段三真实门：加一路 I2C 温湿度的完整闭环。

运行：
  EPRJ3_PRISTINE_DIR=<pristine> LCEDA_PRO_EXE=<cli> \
  RUN_REAL_CLI=1 pytest cases/test_real_cli_run_generation.py -q

verdict=COMMIT 才通过；任何 REJECT_* 都如实落证并保留工作副本供诊断。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cli_bridge import CLIBridge  # noqa: E402
from gen_compiler import load_pool, node_resolver  # noqa: E402
from generation_chain import run_generation  # noqa: E402
from project_paths import cli_exe, pristine_dir, project_index, run_workspace  # noqa: E402
from workspace import reset_workspace  # noqa: E402

REAL = os.environ.get("RUN_REAL_CLI") == "1"
EV = ROOT / "evidence" / "generation" / "run"


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI not set")
def test_real_cli_run_generation():
    """真实闭环：SHTC3 接入 IMU I2C 总线，四门全过且落盘。

    意图里**显式给出型号（SHTC3）**，这是决策边界的要求：拓扑与型号由人定，
    AI 负责编译成受约束变更并做真实搜库核验。若只写"加一路温湿度传感器"，
    模型会自行猜型号（实测猜 SHT40-AD1B-R2，而商城无此料），resolve 必然失败并
    REJECT——那是边界生效的正确表现，但不是本用例要验证的 COMMIT 路径。
    """
    if not REAL:
        pytest.skip()
    try:
        cli = cli_exe()
        pristine = pristine_dir()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    if not cli.is_file() or not pristine.is_dir():
        pytest.skip("CLI or pristine missing")

    doctor = subprocess.run([str(cli), "doctor"], capture_output=True, text=True, timeout=60)
    try:
        if not json.loads(doctor.stdout)["value"]["connected"]:
            pytest.skip("EDA not connected")
    except Exception:  # noqa: BLE001
        pytest.skip("doctor failed")

    stamp = "run-gen-%d" % (int(time.time() * 1000) % 10_000_000)
    work = run_workspace(stamp=stamp)
    print("\nworkspace:", work)
    reset_workspace(pristine, work)
    project = project_index(work)
    evidence = EV / stamp
    evidence.mkdir(parents=True, exist_ok=True)
    bridge = CLIBridge(cli, ROOT, evidence / "logs")

    result = run_generation(
        bridge, project,
        intent_text=(
            "加一路 SHTC3 I2C 温湿度传感器：VDD 接 IMU_3V3、SCL 接 IMU_SCL、"
            "SDA 接 IMU_SDA、VSS 接 GND、EP 接 GND"
        ),
        resolver=node_resolver(cli=cli, timeout=300),
        pool=load_pool(),
        evidence_dir=evidence,
        pristine=pristine,
    )
    from redact import redact

    report_path = evidence / "run_loop_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(redact(result), ensure_ascii=False, indent=2,
                                      sort_keys=True) + "\n", encoding="utf-8")
    print("\nverdict:", result["verdict"])
    print("guards:", result.get("guards"))
    print("steps:", [(s["step"], s["ok"]) for s in result["steps"]])

    assert result["verdict"] == "COMMIT", (
        "闭环未通过: %s / steps=%s" % (
            result["verdict"],
            [(s["step"], s["ok"], s.get("failures")) for s in result["steps"]]))
    assert all(result["guards"].values())
    # 阶段2 起 G18 由 LLM 驱动；require_llm=True 时 source 必须是 llm。
    assert result.get("intentSource") == "llm", (
        "闭环未由 LLM 驱动: intentSource=%r fallback_reason=%r" % (
            result.get("intentSource"), result.get("fallback_reason")))
    assert result.get("persisted") is True
    assert result["afterHash"] == result["readbackHash"]
    assert any(s["step"] == "non_circular" and not s["ok"] for s in result["steps"]) is False
    # 非循环论证那一步的断言是「护栏必须失败」→ step(ok=False) 会被记为失败步骤，
    # 但 run_generation 内部用 not self_check.can_save 判 ok=True。上面再确认一次：
    nc = next(s for s in result["steps"] if s["step"] == "non_circular")
    assert nc["ok"] is True, "非循环论证没有拦住同一份网表"


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI not set")
def test_real_cli_run_generation_no_llm_rejects(monkeypatch):
    """严格模式负对照：无 LLM 时必须 REJECT_NO_LLM，且绝不进入 apply。

    这条用例防的是"悄悄降级成规则兜底还宣称成功"——那种情况下
    材料会写成 LLM 驱动，但实际没有任何模型参与。
    """
    if not REAL:
        pytest.skip()
    try:
        cli = cli_exe()
        pristine = pristine_dir()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    if not cli.is_file() or not pristine.is_dir():
        pytest.skip("CLI or pristine missing")

    doctor = subprocess.run([str(cli), "doctor"], capture_output=True, text=True, timeout=60)
    try:
        if not json.loads(doctor.stdout)["value"]["connected"]:
            pytest.skip("EDA not connected")
    except Exception:  # noqa: BLE001
        pytest.skip("doctor failed")

    import llm_client

    monkeypatch.setenv("LLM_ENABLED", "0")
    monkeypatch.setattr(llm_client, "api_key", lambda: "")

    stamp = "run-gen-nollm-%d" % (int(time.time() * 1000) % 10_000_000)
    work = run_workspace(stamp=stamp)
    reset_workspace(pristine, work)
    project = project_index(work)
    evidence = EV / stamp
    evidence.mkdir(parents=True, exist_ok=True)
    bridge = CLIBridge(cli, ROOT, evidence / "logs")

    result = run_generation(
        bridge, project,
        intent_text=(
            "加一路 SHTC3 I2C 温湿度传感器：VDD 接 IMU_3V3、SCL 接 IMU_SCL、"
            "SDA 接 IMU_SDA、VSS 接 GND、EP 接 GND"
        ),
        resolver=node_resolver(cli=cli, timeout=300),
        pool=load_pool(),
        evidence_dir=evidence,
        pristine=pristine,
        require_llm=True,
    )

    print("\nverdict:", result["verdict"], "| intentSource:", result.get("intentSource"))
    assert result["verdict"] == "REJECT_NO_LLM", (
        "无 LLM 时不得继续: %s" % result["verdict"])
    assert result.get("intentSource") == "llm"
    steps = [s["step"] for s in result["steps"]]
    assert "apply" not in steps, "无 LLM 时不得写入工程"
    assert not (evidence / "llm_call_fallback.json").exists()
