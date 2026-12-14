# -*- coding: utf-8 -*-
"""pcb_cases 夹具：PCB S0 探针。

原则（与 cases/conftest.py 同款）：
- 离线用例一律不碰 EDA；在线用例只在 `RUN_REAL_CLI_PCB=1` 且 EDA 在线时跑，否则 skip（不伪造）。
- 每个探针用独立工作副本（`project_paths.run_workspace`），母本只读。
- CLI 日志落到 `evidence/pcb/S0/logs/`，不覆盖 `evidence/logs/` 里已跟踪的旧日志。
- 证据落 `evidence/pcb/S0/`，JSON 只写脱敏后的内容（CLI 日志在 cli_bridge 里已 redact）。
"""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

REAL = os.environ.get("RUN_REAL_CLI_PCB") == "1"
EVID = ROOT / "evidence" / "pcb" / "S0"


def write_evidence(name: str, data: dict) -> Path:
    """把探针结果写入 evidence/pcb/S0/<name>.json（可复现、已脱敏）。"""
    p = EVID / (name if name.endswith(".json") else name + ".json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def _gate_ready():
    """返回 (cli, pristine)；任一缺失则 None（调用方 skip）。"""
    from project_paths import cli_exe, pristine_dir

    try:
        cli = Path(cli_exe())
        pristine = Path(pristine_dir())
    except RuntimeError:
        return None
    if not cli.is_file() or not pristine.is_dir():
        return None
    return cli, pristine


@pytest.fixture(scope="session")
def gate():
    if not REAL:
        pytest.skip("RUN_REAL_CLI_PCB not set")
    got = _gate_ready()
    if got is None:
        pytest.skip("LCEDA_PRO_EXE / EPRJ3_PRISTINE_DIR not set or missing")


@pytest.fixture
def env_ready(gate):
    return True


class BridgeCtx:
    """一个探针的 CLI 会话上下文：打开工作副本副本 → invoke → 关闭释放。"""

    def __init__(self, *, work_dir: Path, log_dir: Path, cli: Path):
        from cli_bridge import CLIBridge

        self.work = work_dir
        self.log_dir = log_dir
        self.bridge = CLIBridge(cli, ROOT, log_dir)
        self.session = None

    def __enter__(self):
        self.bridge.doctor()
        self.session = self.bridge.open_project(self.work)
        return self

    def invoke(self, js: str, **args):
        return self.bridge.invoke(self.session, js, args=args or None,
                                  log_name="s0_%s.json" % js.replace(".js", ""))

    def __exit__(self, *exc):
        try:
            if self.session:
                self.bridge.close_session(self.session)
        finally:
            self.session = None
        return False


def _fresh_work(name: str) -> Path:
    """每探针一份独立工作副本（从只读母本重置），返回目录。"""
    from project_paths import pristine_dir, run_workspace
    import workspace as WS

    pristine = Path(pristine_dir())
    stamp = "pcb-s0-%s-%d" % (name, int(__import__("time").time() * 1000) % 10_000_000)
    work = run_workspace(stamp=stamp)
    WS.reset_workspace(pristine, work)
    return work


@pytest.fixture
def fresh_work():
    """按测试函数名生成一份干净的工作副本。"""
    import inspect

    caller = inspect.stack()
    name = "x"
    for fr in caller[:6]:
        if fr.function.startswith("test_"):
            name = fr.function.replace("test_", "")[:24]
            break
    return _fresh_work(name)
