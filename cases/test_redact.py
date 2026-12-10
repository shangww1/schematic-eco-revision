# -*- coding: utf-8 -*-
"""证据脱敏回归测试。

锁定一个真实漏洞：CLI 会把 Windows 路径里的 `/` 翻倍输出（`C://Users//x`），
旧实现只替换单斜杠与反斜杠两种形态，导致公开仓库证据里残留个人目录与用户名。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import redact  # noqa: E402


def test_redacts_all_path_variants(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    pristine = tmp_path / "pristine"
    repo.mkdir()
    pristine.mkdir()
    monkeypatch.setattr(redact, "REPO_ROOT", repo)
    monkeypatch.setenv("EPRJ3_PRISTINE_DIR", str(pristine))

    forms = [
        str(repo / "a.esch2"),
        str(repo / "a.esch2").replace("\\", "/"),
        str(repo / "a.esch2").replace("\\", "/").replace("/", "//"),
        str(pristine / "b.eprj3"),
        str(pristine / "b.eprj3").replace("\\", "/").replace("/", "//"),
        # JSON 文本内的转义形态：C:\\Users\\x
        str(repo / "a.esch2").replace("\\", "\\\\"),
        str(pristine / "b.eprj3").replace("\\", "\\\\"),
    ]
    for text in forms:
        out = redact.redact_text(text)
        assert str(repo) not in out
        assert str(pristine) not in out
        assert ("<REPO>" in out) or ("<PRISTINE>" in out)


def test_redact_recurses_into_structures(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(redact, "REPO_ROOT", repo)
    payload = {
        str(repo / "x.json"): [str(repo / "y.esch2"), {"p": str(repo / "z.log")}],
        "n": 1,
        "b": True,
    }
    out = redact.redact(payload)
    assert str(repo) not in str(out)
    assert out["n"] == 1 and out["b"] is True


def _tracked_evidence() -> list[Path]:
    """只扫已入库文件：本地被 gitignore 的调试产物不构成公开泄漏风险。"""
    import subprocess

    try:
        out = subprocess.run(
            ["git", "ls-files", "evidence"],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        if out.returncode == 0 and out.stdout.strip():
            return [ROOT / line.strip() for line in out.stdout.splitlines() if line.strip()]
    except Exception:  # noqa: BLE001 - git 不可用时回退到全量扫描
        pass
    return [p for p in (ROOT / "evidence").rglob("*") if p.is_file()]


def test_no_personal_path_in_tracked_evidence():
    """入库证据不得含用户名/个人绝对路径。"""
    home = Path.home()
    suspects = [str(home), home.name]
    hits = []
    for path in _tracked_evidence():
        if not path.is_file() or path.suffix.lower() not in (".json", ".md", ".log"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(s and s in text for s in suspects):
            hits.append(str(path.relative_to(ROOT)))
    assert hits == [], "personal path leaked in: " + repr(hits)


def _git(*args: str) -> tuple[int, str]:
    import subprocess

    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                             text=True, timeout=120)
    except Exception:  # noqa: BLE001
        return 1, ""
    return out.returncode, out.stdout


def test_no_personal_path_in_git_history():
    """历史提交里也不得含用户名/个人路径。

    为什么必须单独测历史（真实教训）：
    `test_no_personal_path_in_tracked_evidence` 只扫**当前树**，所以
    "当前版本已脱敏、历史仍含 3365 处真实用户名"这种情况它完全发现不了。
    公开仓库里 `git log -S<用户名>` 一翻就能看到，等于没脱敏。
    本用例锁死这一点：只要历史里还有，就红。
    """
    code, _ = _git("rev-parse", "--git-dir")
    if code != 0:
        import pytest

        pytest.skip("not a git repository")

    home = Path.home()
    # 用户名与完整家目录都要查；短于 3 字符的用户名跳过，避免海量误报
    needles = [n for n in (home.name, str(home), str(home).replace("\\", "/"))
               if n and len(n) >= 3]

    leaks = []
    for needle in needles:
        code, out = _git("log", "--all", "--oneline", "-S", needle)
        if code != 0:
            continue
        if out.strip():
            # 只报提交 sha 与条数，不回显 needle 本身（避免测试输出二次泄漏）
            leaks.append("%d commits" % len(out.strip().splitlines()))
    assert leaks == [], (
        "git history still contains personal identifiers (%s); "
        "需要重写历史（filter-branch / filter-repo），仅改当前版本不算修好"
        % ", ".join(leaks)
    )
