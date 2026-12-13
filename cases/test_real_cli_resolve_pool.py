# -*- coding: utf-8 -*-
"""G18 真实搜库门：5 个候选必须用系统库真实搜到，不能靠池文件自证。

运行：RUN_REAL_CLI=1 pytest cases/test_real_cli_resolve_pool.py -q
前置：嘉立创 EDA 客户端运行且 doctor connected=true，否则 skip。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from project_paths import cli_exe  # noqa: E402

PROBE = ROOT / "scripts" / "resolve_devices.js"
EV = ROOT / "evidence" / "generation" / "candidates"
REQUESTS = EV / "requests.json"
MIN_OK = 3  # 5 个里至少 3 个成功；全失败则 No-Go


def _pool() -> dict:
    return json.loads((ROOT / "rules" / "device-pool.json").read_text(encoding="utf-8"))


@pytest.mark.skipif(not __import__("os").environ.get("RUN_REAL_CLI") == "1",
                    reason="RUN_REAL_CLI not set")
def test_real_cli_resolve_pool(tmp_path):
    """真实系统库搜库：supplierId 严格匹配 + 引脚数达标。

    输出写 tmp_path，不覆盖 canonical 搜库证据（否则池的 verifiedAt 与证据时间戳会漂移）。
    """
    try:
        cli = cli_exe()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    if not cli.is_file() or not PROBE.is_file():
        pytest.skip("CLI 或探针不存在")

    doctor = subprocess.run([str(cli), "doctor"], capture_output=True, text=True, timeout=60)
    try:
        connected = json.loads(doctor.stdout)["value"]["connected"]
    except Exception:  # noqa: BLE001
        connected = False
    if not connected:
        pytest.skip("EDA 客户端未连接")

    EV.mkdir(parents=True, exist_ok=True)
    reqs = json.loads(REQUESTS.read_text(encoding="utf-8"))
    out = tmp_path / "resolve_result.json"
    cmd = ["node", str(PROBE), "--cli", str(cli),
           "--requests", str(REQUESTS), "--out", str(out), "--timeout", "300000"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=420)
    assert out.is_file(), "探针未产出: %s / %s" % (proc.stdout[:500], proc.stderr[:500])
    result = json.loads(out.read_text(encoding="utf-8"))

    assert result.get("schema") == "device-resolve/1"
    assert result["okCount"] >= MIN_OK, (
        "真实搜库成功数不足: %d/%d（低于 %d，池不可信）"
        % (result["okCount"], result["count"], MIN_OK))

    pool = {d["lcsc"]: d for d in _pool()["devices"]}
    for cand in result["candidates"]:
        if cand.get("error"):
            continue  # 个别失败允许，只要 >= MIN_OK
        key = cand["key"]
        assert cand["supplierId"] == key, (key, cand["supplierId"])
        assert cand["uuid"] and cand["libraryUuid"], key
        assert cand["pinCount"] >= pool[key]["minPins"], (key, cand["pinCount"])

    # canonical 证据不写；只校验现有证据清单与文件一致。
    # 换行口径：Windows 上 core.autocrlf=true 会把检出内容转成 CRLF，而清单里两个
    # 文件的历史快照并不统一（requests.json 记的是 CRLF 版、resolve_result.json 记的
    # 是 LF 版）。因此按「原始字节」与「LF 归一化」两种形式各算一次，任一命中即视为
    # 内容未变——这才是清单要表达的意思，换行差异属检出产物而非篡改。
    manifest = json.loads((EV / "sha256.json").read_text(encoding="utf-8"))
    for name, expected in manifest["files"].items():
        raw = (EV / name).read_bytes()
        variants = {
            hashlib.sha256(raw).hexdigest(),
            hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(),
        }
        assert expected in variants, (
            "canonical evidence sha256 不匹配: %s（清单=%s，实际=%s）"
            % (name, expected[:16], sorted(variants)))
