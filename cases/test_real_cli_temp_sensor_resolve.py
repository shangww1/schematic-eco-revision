# -*- coding: utf-8 -*-
"""阶段二真实门：温湿度芯片必须是系统库真实存在的器件，不许拿 ADC 冒充。

运行：RUN_REAL_CLI=1 pytest cases/test_real_cli_temp_sensor_resolve.py -q
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from project_paths import cli_exe  # noqa: E402

PROBE = ROOT / "scripts" / "resolve_devices.js"
EV = ROOT / "evidence" / "generation" / "candidates"
REQUESTS = EV / "temp_humidity_requests.json"
RESULT = EV / "temp_humidity_resolve.json"
REAL = os.environ.get("RUN_REAL_CLI") == "1"
KEYWORDS = re.compile(r"SHT|BME280|BMP280|AHT|HDC", re.I)
ADC = re.compile(r"ADS1115|ADC", re.I)


@pytest.mark.skipif(not REAL, reason="RUN_REAL_CLI not set")
def test_real_cli_temp_sensor_resolve(tmp_path):
    """真实搜库：至少 1 个温湿度芯片，且没有用 ADC 冒充。"""
    try:
        cli = cli_exe()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    doctor = subprocess.run([str(cli), "doctor"], capture_output=True, text=True, timeout=60)
    try:
        if not json.loads(doctor.stdout)["value"]["connected"]:
            pytest.skip("EDA not connected")
    except Exception:  # noqa: BLE001
        pytest.skip("doctor failed")

    out = tmp_path / "resolve.json"  # 不覆盖 canonical 证据
    cmd = ["node", str(PROBE), "--cli", str(cli),
           "--requests", str(REQUESTS), "--out", str(out), "--timeout", "300000"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=420)
    assert out.is_file(), "探针未产出: %s / %s" % (proc.stdout[:400], proc.stderr[:400])
    data = json.loads(out.read_text(encoding="utf-8"))

    ok = [c for c in data["candidates"]
          if not c.get("error")
          and c.get("uuid") and c.get("libraryUuid") and c.get("supplierId")
          and KEYWORDS.search(str(c.get("name", "")))
          and not ADC.search(str(c.get("name", "")))
          and c.get("pinCount", 0) >= 4]
    assert ok, "没有真实温湿度芯片通过（禁止用 ADC 替代）"
    names = [c["name"] for c in ok]
    assert any("SHT" in n for n in names), names

    # canonical 证据与池保持不变
    manifest = json.loads((EV / "temp_humidity_sha256.json").read_text(encoding="utf-8"))
    for name, expected in manifest["files"].items():
        assert hashlib.sha256((EV / name).read_bytes()).hexdigest() == expected

    pool = json.loads((ROOT / "rules" / "device-pool.json").read_text(encoding="utf-8"))
    assert pool["count"] == len(pool["devices"]) >= 9
    refs = {d["lcsc"] for d in pool["devices"]}
    for c in ok:
        if c["supplierId"] in refs:
            d = next(x for x in pool["devices"] if x["lcsc"] == c["supplierId"])
            assert d["verified"] is True
            assert d["supplierIdMatched"] is True
            assert d["pinCount"] == c["pinCount"]
