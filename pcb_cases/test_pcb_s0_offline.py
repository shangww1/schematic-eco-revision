# -*- coding: utf-8 -*-
"""PCB S0 探针 · 离线部分（不需要 EDA）。

覆盖：
- 探针 4：drc.js 的 pcbGeometry 对 FILL / POURED 的解析能力（离线 node 跑真实母本）
- 探针脚本的静态约束：渲染侧脚本必须「无 require」（渲染沙箱没有 CommonJS）
- 母本 PCB 文件存在且可读

这些用例进 `pytest pcb_cases/ -q` 默认运行（离线），不污染 `cases/` 的 102/25 基线。
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

EVID = ROOT / "evidence" / "pcb" / "S0"
PCB_PRISTINE = ROOT / ".work" / "probe-persist" / "pcb" / "PCB2.epcb2"


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node not on PATH")
    return exe


def test_pristine_pcb_present_and_readable():
    assert PCB_PRISTINE.is_file(), "母本 PCB2.epcb2 不在预期位置（.work/probe-persist/pcb/）"
    assert PCB_PRISTINE.stat().st_size > 1_000_000


def test_probe4_geometry_parse_offline(tmp_path):
    """探针 4：跑真实的 pcb_s0_geometry.js，结果落 evidence/pcb/S0/probe4_geometry_parse.json。"""
    out = tmp_path / "probe4.json"
    proc = subprocess.run(
        [_node(), str(ROOT / "scripts" / "pcb_s0_geometry.js"),
         "--pcb", str(PCB_PRISTINE), "--out", str(out)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[:500]
    data = json.loads(out.read_text(encoding="utf-8"))

    # 结构断言（只断言「探针执行了、字段在」，不对结论 Yes/No 下判断）
    assert data.get("probe") == "S0-4"
    assert isinstance(data.get("recordTypes"), dict)
    assert data["recordTypes"].get("LINE", 0) > 0
    geo = data["pcbGeometry"]
    assert isinstance(geo.get("counts"), dict)
    assert isinstance(geo.get("poursKeys"), list)

    # 落盘到 evidence（若字段缺失会抛 KeyError，让问题暴露）
    EVID.mkdir(parents=True, exist_ok=True)
    (EVID / "probe4_geometry_parse.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def test_render_scripts_have_no_require():
    """渲染侧脚本必须无 require（渲染沙箱没有 CommonJS）；离线宿主脚本除外。"""
    render_side = ["pcb_s0_env.js", "pcb_s0_job.js", "pcb_s0_save.js", "pcb_s0_build.js", "pcb_s0_gerber.js"]
    for name in render_side:
        p = ROOT / "scripts" / name
        assert p.is_file(), "missing %s" % name
        text = p.read_text(encoding="utf-8")
        assert "require(" not in text, "%s 不应 require（渲染侧无 CommonJS）" % name


def test_s0_probe_scripts_all_present():
    for name in ("pcb_s0_env.js", "pcb_s0_job.js", "pcb_s0_save.js",
                 "pcb_s0_build.js", "pcb_s0_gerber.js", "pcb_s0_geometry.js"):
        p = ROOT / "scripts" / name
        assert p.is_file() and p.stat().st_size > 200, name
