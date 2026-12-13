# -*- coding: utf-8 -*-
"""Mode B（ECO）真实闭环：在只读母本的副本上真的换一次器件。

门槛：`RUN_REAL_CLI_ECO=1` 且 EDA 在线，否则 skip（不伪造通过）。

为什么单独一个文件：`pytest cases/` 是纯离线套件（94 passed），
把需要 EDA 的用例混进去会让没装客户端的人无法复现基线。
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

REAL = os.environ.get("RUN_REAL_CLI_ECO") == "1"
EV = ROOT / "evidence" / "eco"


def _cli() -> Path:
    from project_paths import cli_exe

    return Path(cli_exe())


def _pristine() -> Path:
    from project_paths import pristine_dir

    return Path(pristine_dir())


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI_ECO not set")
def test_real_cli_eco_swap(tmp_path):
    """C47 100nF → 1µF 同封装替料：应 COMMIT，且网表零变化、位号保留。

    案例选择依据见 evidence/eco/S0_FINDINGS.md：
    `replace` 的容差是「引脚号集合一致 + 符号体宽/高偏差 ≤5%」，
    只有同封装替料能过。这不是妥协，而是把工具的真实边界写进验收。
    """
    if not REAL:
        pytest.skip()
    try:
        cli = _cli()
        pristine = _pristine()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    if not cli.is_file():
        pytest.skip("CLI missing: %s" % cli)
    if not pristine.is_dir():
        pytest.skip("pristine missing: %s" % pristine)

    # 从只读母本复制一份工作副本（母本绝不被写）
    work = tmp_path / "eco-work"
    shutil.copytree(pristine, work)
    project = next(work.glob("*.eprj3"))
    assert project.is_file()

    from cli_bridge import CLIBridge
    from eco_chain import run_eco
    from gen_compiler import load_pool, node_resolver

    stamp = "eco-%d" % (int(time.time() * 1000) % 10_000_000)
    evidence = EV / stamp
    evidence.mkdir(parents=True, exist_ok=True)
    bridge = CLIBridge(cli, ROOT, evidence / "logs")

    # bridge.doctor() 未连接时**抛 CLIError**（不是返回 connected=False），
    # 所以必须用异常判断；写成 .get("connected") 会让 skip 永远命中。
    try:
        bridge.doctor()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("EDA not connected: %s" % str(exc)[:120])

    # 固定意图：型号由人给定（AI 不替人选题），只描述"换什么"
    intent = ("C47 100nF 换成 CL05A105KA5NQNC（1uF）：同封装 0402 替料，"
              "提升去耦余量，不改网络拓扑")

    result = run_eco(
        bridge, project,
        intent_text=intent,
        resolver=node_resolver(cli=cli, timeout=300),
        pool=load_pool(),
        evidence_dir=evidence,
    )

    print("\nverdict:", result.get("verdict"))
    print("steps:", [(s["step"], s["ok"]) for s in result.get("steps", [])])
    print("guards:", result.get("guards"))

    assert result.get("verdict") == "COMMIT", (
        "ECO 未通过: %s / steps=%s" % (
            result.get("verdict"),
            [(s["step"], s["ok"]) for s in result.get("steps", [])]))

    # 三重护栏全绿
    guards = result.get("guards") or {}
    assert guards.get("G10") and guards.get("G11") and guards.get("G12"), guards

    # 同封装替料：网表应零变化（换料不动网）
    diff = result.get("diff") or {}
    assert diff.get("equivalent") is True, "替料不应改变网表: %s" % diff.get("changes")
    assert diff.get("net_count_before") == diff.get("net_count_after")
    assert diff.get("endpoint_count_before") == diff.get("endpoint_count_after")

    # 器件身份保持（replace 而非 remove+add）
    assert result.get("identityPreserved") is True, "replace 应保持 primitiveId"

    # 负对照必须被打回
    neg = json.loads((evidence / "eco_negative_control.json").read_text(encoding="utf-8"))
    assert neg.get("blocked") is True, "负对照没拦住，护栏恒真不可信"

    # 契约落盘且被回填为 COMMIT
    final = json.loads((evidence / "eco_contract_final.json").read_text(encoding="utf-8"))
    assert final["verdict"] == "COMMIT"
    assert final["verification"]["guard_pin"] == "PASS"
    assert final["verification"]["diff_match"] is True
    assert all(r.get("basis") == "pin-name-semantic" for r in final["pin_map"])
