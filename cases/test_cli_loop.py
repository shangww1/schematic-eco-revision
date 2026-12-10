# -*- coding: utf-8 -*-
"""真实 CLI 闭环测试（默认 skip；RUN_REAL_CLI=1 且客户端可用时运行）。

本测试执行 run_real_revision()，所有 before/after 网表来自真实 CLI 导出，
负对照必须使 diff≠0。任一门失败即失败，不用离线结果冒充。

路径全部走环境变量（见 src/project_paths.py）：
- LCEDA_PRO_EXE        lceda-pro 可执行文件
- EPRJ3_PRISTINE_DIR   只读母本工程目录（每轮从它重置工作副本）
- EPRJ3_WORKSPACE      工作副本目录（可选）
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import project_paths  # noqa: E402

REAL = os.environ.get("RUN_REAL_CLI") == "1"


def _deepseek_key() -> str:
    """canonical 闭环由 DeepSeek 驱动：key 从环境变量取，取不到则从 models.json 兜底。

    没有 key 时闭环只能走 fallback，而本测试断言 intentSource=="llm"，
    因此必须在用例级 skip（记 BLOCKED），而不是让它失败成"代码回归"。
    """
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key
    try:
        import load_models_env as loader

        return str(loader.find_entry(loader.load_config(), "deepseek-flash").get("apiKey") or "")
    except Exception:  # noqa: BLE001 - 无配置即视为不可用
        return ""


def _bridge():
    from cli_bridge import CLIBridge

    return CLIBridge(project_paths.cli_exe(), ROOT, ROOT / "evidence" / "logs")


def _targets(name: str):
    """母本 + 每轮独立工作副本（避免客户端按路径缓存造成污染）。"""
    stamp = "%s-%d" % (name, int(time.time() * 1000) % 10_000_000)
    work = project_paths.run_workspace(stamp=stamp)
    return project_paths.pristine_dir(), project_paths.project_index(work)


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI not set")
def test_real_cli_closed_loop(monkeypatch):
    key = _deepseek_key()
    if not key:
        pytest.skip("DEEPSEEK_API_KEY unavailable (canonical loop needs a real LLM)")
    monkeypatch.setenv("DEEPSEEK_API_KEY", key)
    pristine, project = _targets("closed-loop")
    if not pristine.is_dir():
        pytest.skip("pristine .eprj3 source missing")
    from agent import run_real_revision

    bridge = _bridge()
    try:
        bridge.doctor()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("CLI bridge unavailable: %s" % exc)

    report = run_real_revision(
        bridge, project, "把 I2C 相关器件聚拢，其它别动", require_page_count=5,
        pristine_dir=pristine,
    )
    assert report["status"] == "PASS", json.dumps(report, ensure_ascii=False)[:2000]
    assert report["verdict"] == "COMMIT"
    assert report["intentSource"] == "llm", (
        "真实闭环必须由真实 LLM 调用驱动；fallback 只能留证，不能冒充验收结果"
    )
    # P0-3：落盘必须由磁盘指纹证明，而不是 save 的返回值。
    assert report["diskEvidence"]["persisted"] is True, "no file changed on disk after save"
    assert report["diskEvidence"]["differsFromPristine"], "saved copy equals pristine"
    assert report["netlistStats"]["before"]["nets"] > 0

    negative = json.loads((ROOT / "evidence" / "negative_control.json").read_text(encoding="utf-8"))
    assert negative["status"] == "PASS"
    assert negative["diff"]["equivalent"] is False, "negative control must break diff=0"
    assert negative["can_save"] is False

    guards = json.loads((ROOT / "evidence" / "guard_real_path.json").read_text(encoding="utf-8"))
    assert guards["stub"]["passed"] is True
    assert guards["readback"]["passed"] is True
    assert guards["can_save"] is True

    session_log = (ROOT / "evidence" / "logs" / "cli_session_list_after.json").read_text(encoding="utf-8")
    # closed 会话仍会留在列表里（status=closed），只有 alive 才算泄漏。
    idx = session_log.find("{")
    assert idx >= 0
    session_data, _ = json.JSONDecoder().raw_decode(session_log[idx:])
    alive = [
        str(s.get("sessionId"))
        for s in (session_data.get("value") or [])
        if isinstance(s, dict) and s.get("status") == "alive"
    ]
    assert report["sessionId"] not in alive, "session leaked"


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI not set")
def test_layout_hazard_probe_is_rejected():
    """安全测试：单独移动高引脚元件必须被护栏拦截，而不是被误当成净等价改动。"""
    pristine, project = _targets("hazard-probe")
    if not pristine.is_dir():
        pytest.skip("pristine .eprj3 source missing")
    from agent import run_layout_hazard_probe

    bridge = _bridge()
    try:
        bridge.doctor()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("CLI bridge unavailable: %s" % exc)

    record = run_layout_hazard_probe(bridge, project, pristine_dir=pristine)
    assert record["status"] == "PASS", json.dumps(record, ensure_ascii=False)[:2000]
    assert record["diff"]["equivalent"] is False
    assert record["can_save"] is False
    assert record["stub"]["passed"] is False
    assert record["verdict"] == "ROLLBACK"
    # 直接证据：U2 的有线引脚必须显著减少（母本实测 79 -> 4）。
    assert record["wiredPins"]["after"] < record["wiredPins"]["before"]
