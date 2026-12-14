# -*- coding: utf-8 -*-
"""去敏感性硬门：仓库任何位置都不得出现真实密钥。

与 `cases/test_llm_client.py::test_no_secret_leak` 的分工：
- 那个是历史用例，只扫 `evidence/`；
- 本文件调用 `scripts/check_no_secrets.py` 扫**全工作区 + 已跟踪文件**，
  覆盖"README/src 里误贴 key"这类原来检不出的缺口。

检测能力由 `scripts/check_no_secrets.py` 保证（精确 key + 片段 + 格式正则 + 熵兜底），
因此这里不做任何正则重复实现，避免两处规则漂移。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import check_no_secrets as scanner  # noqa: E402


def _scan(scope: str):
    files = {"worktree": scanner.iter_worktree, "tracked": scanner.iter_tracked,
             "evidence": scanner.iter_evidence}[scope]()
    real_keys = scanner.load_real_keys()
    hits = []
    for p in files:
        if not p.is_file() or p.suffix.lower() in scanner.SKIP_SUFFIX:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            rel = str(p.relative_to(ROOT))
        except ValueError:
            rel = str(p)
        hits.extend(scanner.scan_text(text, real_keys=real_keys, path_hint=rel))
    return hits


@pytest.mark.parametrize("scope", ["worktree", "tracked", "evidence"])
def test_no_secret_anywhere(scope):
    """工作区 / 已跟踪 / 证据目录三面都不得有真实密钥。"""
    hits = _scan(scope)
    # 只报位置与规则名，不回显命中内容
    assert hits == [], "secret leak (scope=%s): %s" % (
        scope, [("%s:%s" % (w, n), r) for w, n, r in hits[:10]])


def _fake_keys():
    """运行时拼装假密钥，避免测试文件自身被扫描器命中（自检自抓）。"""
    hex32 = "9f3a" * 8
    return [("glm", hex32 + "." + "Q" * 16),
            ("mm", "v" + "e-" + "Z" * 22),
            ("kimi", "s" + "k-" + "m" * 24)]


def test_scanner_detects_known_formats():
    """反向自检：扫描器必须能认出三种已知的密钥形态。

    用运行时拼装的假 key 验证，不涉及任何真实凭据。
    """
    fake = _fake_keys()
    text = "\n".join([
        'apiKey = "%s"' % fake[0][1],
        "token: %s" % fake[1][1],
        fake[2][1],
    ])
    rules = {r for _, _, r in scanner.scan_text(text, real_keys=fake, path_hint="<self-test>")}
    assert "exact:glm" in rules, rules
    assert "exact:mm" in rules, rules
    assert "exact:kimi" in rules, rules


def test_scanner_ignores_sha256_and_identifiers():
    """不得把 sha256 与代码标识符误报成密钥（否则硬门会被关掉）。"""
    fake = [("x", "7c1d" * 8 + "." + "R" * 16)]
    text = "\n".join([
        'sha256 = "' + "0" * 64 + '"',
        "测试覆盖 test_provider_presets_and_generic_override 环境变量真实 key 值",
        "TOKEN_BUDGET_DEFAULT_LIMIT = 8000  # api key budget",
    ])
    assert scanner.scan_text(text, real_keys=fake, path_hint="<self-test>") == []


def test_scanner_detects_ark_key_format():
    """Ark / Code Plan 的 key 只走环境变量、不进 models.json，
    精确匹配天然失效，必须靠格式正则兜底 —— 否则泄漏抓不到。

    假 key 运行时拼装，避免测试文件自身被扫描器命中。
    """
    fake = "ar" + "k-" + "-".join(["a1b2c3d4", "e5f6", "7a8b", "9c0d",
                                   "1e2f3a4b5c6d", "0f1e2"])
    text = "ARK_API_KEY=" + fake
    rules = {r for _, _, r in
             scanner.scan_text(text, real_keys=[], path_hint="<self-test>")}
    assert "pattern:ark-key" in rules, rules


def test_scanner_ignores_ark_like_but_not_key():
    """ark 前缀的说明文字、指标名、短占位符不得误报（否则硬门会被关掉）。"""
    for text in ("ark-xxxx 只是占位符",
                 "ark_plan_v3_endpoint 走 /api/plan/v3",
                 "ark-2026-12-13",
                 "见 ark-key 规则"):
        assert scanner.scan_text(text, real_keys=[],
                                 path_hint="<self-test>") == [], text


# ---- 个人 EDA 路径：格式规则兜底 ---------------------------------------------
# 真实教训：四个 scope 只查密钥格式，对 C:/eda/... 一律 0 命中；
# 而 --scope personal 只按家目录名做精确匹配，抓不到 video_work 这类路径。
# 必须靠格式规则一次性覆盖 worktree/tracked/evidence/stdin 全部口径。


def test_scanner_detects_eda_personal_path_format():
    # 真实路径运行时拼装：测试文件自身若含连续字面量，会被本规则扫成泄漏。
    base = "C:" + "/eda/" + "lceda-pro-4.1.100/" + "lceda-pro.exe"
    variant = "C:" + r"\eda" + r"\lceda-pro-4.1.100" + r"\lceda-pro.exe"
    doubled = "C:" + "//eda//" + "lceda-pro-4.1.100//" + "lceda-pro.exe"
    workdir = "C:" + r"\eda" + r"\video_work"
    for text in ("COMMAND: %s doctor" % base,
                 "%s open" % variant,
                 "%s invoke" % doubled,
                 "# 全部在 %s 下" % workdir):
        rules = {r for _, _, r in
                 scanner.scan_text(text, real_keys=[], path_hint="<self-test>")}
        assert "pattern:eda-personal-path" in rules, (text, rules)


def test_scanner_ignores_eda_mentions_and_placeholders():
    """普通说明、占位符不得误报（否则硬门会被关掉）。"""
    for text in ('export LCEDA_PRO_EXE="<EDA_EXE>"',
                 "需安装 lceda-pro 客户端",
                 "路径全部走环境变量",
                 "<WORKDIR> 下保存证据",
                 "本机实测 4.1.128.eafc08c8"):
        assert scanner.scan_text(text, real_keys=[],
                                 path_hint="<self-test>") == [], text
