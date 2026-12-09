# -*- coding: utf-8 -*-
"""工作区卫生与磁盘指纹的一致性测试（纯离线，无需 EDA 客户端）。

锁定本轮真实踩到的两个坑：
1. 指纹键分隔符不一致（/ vs \\）会让差异永远为空，从而误判"落盘失败/落盘成功"；
2. 工作副本复用历史状态会污染 before 基线。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import workspace as ws  # noqa: E402
from agent import _disk_fingerprint  # noqa: E402


def _fake_project(root: Path) -> Path:
    (root / "sch" / "S1").mkdir(parents=True, exist_ok=True)
    (root / "sch" / "S1" / "A.esch2").write_text("alpha", encoding="utf-8")
    (root / "sch" / "S1" / "B.esch2").write_text("beta", encoding="utf-8")
    (root / "sch" / "S1" / "S1.ecfg").write_text("cfg", encoding="utf-8")
    (root / "p.eprj3").write_text("{}", encoding="utf-8")
    return root


def test_fingerprint_keys_match_manifest(tmp_path):
    """_disk_fingerprint 与 workspace.manifest 必须是同一口径（键集合一致）。"""
    proj = _fake_project(tmp_path / "proj")
    assert set(_disk_fingerprint(proj)) == set(ws.manifest(proj))
    assert "p.eprj3" in _disk_fingerprint(proj), "manifest 必须包含工程索引文件"


def test_diff_detects_content_change(tmp_path):
    proj = _fake_project(tmp_path / "proj")
    before = _disk_fingerprint(proj)
    (proj / "sch" / "S1" / "A.esch2").write_text("alpha2", encoding="utf-8")
    after = _disk_fingerprint(proj)
    delta = ws.diff_manifests(before, after)
    assert delta["changed"] == ["sch/S1/A.esch2"]
    assert not delta["added"] and not delta["removed"]


def test_reset_workspace_restores_pristine(tmp_path):
    pristine = _fake_project(tmp_path / "pristine")
    work = tmp_path / "work" / "proj"
    record = ws.reset_workspace(pristine, work)
    assert set(record["workspaceManifest"]) == set(record["pristineManifest"])
    # 篡改工作副本后，重置必须能恢复，并且 is_clean 能识别污染
    (work / "sch" / "S1" / "A.esch2").write_text("tampered", encoding="utf-8")
    assert not ws.is_clean(work, record["pristineManifest"])["clean"]
    ws.reset_workspace(pristine, work)
    assert ws.is_clean(work, record["pristineManifest"])["clean"]


def test_reset_refuses_same_dir(tmp_path):
    pristine = _fake_project(tmp_path / "pristine")
    try:
        ws.reset_workspace(pristine, pristine)
    except RuntimeError as exc:
        assert "只读" in str(exc) or "母本" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("母本被当作工作副本使用时应拒绝")
