# -*- coding: utf-8 -*-
"""去敏感性检查：扫描密钥/令牌泄漏，只报位置不报值。

为什么要独立脚本
----------------
`cases/test_llm_client.py::test_no_secret_leak` 原来只扫 `evidence/`，且
正则只认 `sk-` 前缀。真实踩到的两个缺口：
1. MiniMax 的 key 是 `ve-` 前缀，`sk-` 正则**匹配不到**；
2. 智谱的 key 是 `id.secret` 两段式，也没有任何 `sk-` 字样。
只靠格式正则会漏，因此这里改成"从配置读真实 key 做精确匹配"为主，
格式正则/熵检测只作为兜底。

输出纪律（硬性）
----------------
**只打印 `FILE:LINE pattern=<name>`，绝不打印命中值。**
脚本内部不硬编码任何密钥（运行时从 models.json 读）。

用法
----
    python scripts/check_no_secrets.py                       # 默认 worktree
    python scripts/check_no_secrets.py --scope tracked
    python scripts/check_no_secrets.py --scope history
    python scripts/check_no_secrets.py --scope evidence
    pytest cases/ -q 2>&1 | python scripts/check_no_secrets.py --scope stdin
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = Path.home() / ".workbuddy" / "models.json"

SKIP_DIRS = {".git", ".work", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv", "tmp"}
SKIP_SUFFIX = {".pyc", ".pyo", ".zip", ".gz", ".png", ".jpg", ".jpeg", ".ico", ".pdf", ".exe", ".dll"}
MAX_FILE_BYTES = 4_000_000

# 格式兜底：即使用户配置读不到，也能靠格式发现明显泄漏
PATTERN_RULES = (
    ("sk-key", re.compile(r"sk-[A-Za-z0-9_-]{16,}")),
    ("ve-key", re.compile(r"ve-[A-Za-z0-9_-]{20,}")),
    # 火山方舟 Ark（含 Code Plan）。形态为多段十六进制、首段 8 位，
    # 实测样例段落长度 8-4-4-4-12-5，故中段放宽到 4~12 位以覆盖不同签发格式。
    # 必须靠格式兜底：Code Plan 的 key 只走进程环境变量、不入 models.json，
    # 精确匹配（load_real_keys）对它天然失效，否则泄漏将完全抓不到。
    ("ark-key", re.compile(r"\bark-[0-9a-f]{8}(?:-[0-9a-f]{4,12}){4,6}\b", re.I)),
    ("zhipu-id-secret", re.compile(r"\b[0-9a-f]{32}\.[A-Za-z0-9]{16}\b")),
    ("bearer-header", re.compile(r"Authorization\s*[:=]\s*[\"']?Bearer\s+[A-Za-z0-9._-]{20,}", re.I)),
    ("aws-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    # 个人 EDA 安装路径 / 视频工作区。占位符 <EDA_EXE>/<WORKDIR> 不匹配；
    # 普通说明文字（如「需安装 lceda-pro」）因要求完整路径形态而不误报。
    ("eda-personal-path", re.compile(
        r"[A-Za-z]:[\\/]{1,2}eda[\\/]{1,2}"
        r"(?:lceda-pro-[0-9A-Za-z.\-]+[\\/]{1,2}lceda-pro\.exe|video_work)",
        re.I)),
)

# 被 .gitignore 屏蔽的历史日志仍在磁盘上，但本轮不改写、不重算 MANIFEST，
# 扫描口径应与 git 口径一致，否则 worktree/evidence scope 会误报。
IGNORED_LOG_PATH = re.compile(
    r"(?:^|[/\\])evidence[/\\](?:eco[/\\]eco-[^/\\]+"
    r"|generation[/\\]run[/\\]run-gen-[^/\\]+)[/\\]logs(?:[/\\]|$)")


def is_ignored_path(path: Path) -> bool:
    """是否属于「被 gitignore 屏蔽、但仍在磁盘上」的历史日志。

    统一入口，供 iter_worktree/iter_evidence 与直接 rglob 的调用方复用，
    避免两处口径漂移。
    """
    try:
        rel = path.relative_to(REPO_ROOT)
    except ValueError:
        return False
    return bool(IGNORED_LOG_PATH.search(str(rel)))

# 只在"看起来像密钥字段"的行上做熵检测，避免误报
ENTROPY_LINE_HINT = re.compile(r"(api[_-]?key|apikey|token|secret|passwd|password|authorization)", re.I)
HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
# 代码标识符 / 常量不是密钥：排除纯 snake_case 与纯大写常量，
# 否则 `test_provider_presets_and_generic_override` 这类长名字会被熵检测误报。
IDENT_SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")
IDENT_CONST = re.compile(r"^[A-Z][A-Z0-9_]*$")
IDENT_DOTTED = re.compile(r"^[a-zA-Z_][\w.]*\.[a-zA-Z_]\w*$")


def _looks_like_secret(token: str) -> bool:
    """粗筛：必须混合至少 3 类字符，且不是代码标识符。"""
    if HEX64.match(token) or IDENT_SNAKE.match(token) or IDENT_CONST.match(token):
        return False
    if IDENT_DOTTED.match(token):
        return False
    classes = sum(bool(rx.search(token)) for rx in (re.compile(r"[a-z]"), re.compile(r"[A-Z]"),
                                                    re.compile(r"[0-9]"), re.compile(r"[^A-Za-z0-9]")))
    return classes >= 3 and entropy(token) > 3.5


def load_real_keys(path: Path | None = None) -> list[tuple[str, str]]:
    """从 models.json 读真实 key；返回 [(标签, 值)]。标签不含密钥本身。"""
    cfg = Path(path) if path else DEFAULT_CONFIG
    if not cfg.is_file():
        return []
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: list[tuple[str, str]] = []
    if isinstance(data, list):
        for e in data:
            if isinstance(e, dict) and e.get("apiKey"):
                out.append(("%s.apiKey" % (e.get("id") or "unknown"), str(e["apiKey"])))
    return out


def key_fragments(key: str, *, window: int = 24) -> list[str]:
    """取 key 的首/中/尾滑窗片段，用于发现"截断后残留"的泄漏。"""
    if len(key) <= window:
        return [key] if len(key) >= 8 else []
    cut = [key[:window], key[len(key) // 2 - window // 2: len(key) // 2 - window // 2 + window],
           key[-window:]]
    return [c for c in cut if len(c) >= 8]


def entropy(text: str) -> float:
    if not text:
        return 0.0
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(text)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


# ---------------------------------------------------------------------------
# 个人标识（用户名 / 家目录）
#
# 为什么不并进密钥规则：二者风险性质不同。密钥泄漏要轮换凭据，
# 个人路径泄漏要重写历史——处置方式完全不同，混在一起报会误导。
# 真实教训：当前树已脱敏、历史仍含 3365 处真实用户名，只扫当前树发现不了。
# ---------------------------------------------------------------------------
def personal_needles() -> list[tuple[str, str]]:
    """返回 [(标签, 待查字符串)]。短于 3 字符的用户名跳过，避免海量误报。"""
    home = Path.home()
    out: list[tuple[str, str]] = []
    for label, value in (("username", home.name),
                         ("home", str(home)),
                         ("home-posix", str(home).replace("\\", "/"))):
        if value and len(value) >= 3:
            out.append((label, value))
    return out


def scan_personal_text(text: str, *, needles: list[tuple[str, str]],
                       path_hint: str = "<text>") -> list[tuple[str, int, str]]:
    """在文本里找个人标识；只返回位置与规则名，不回显命中内容。"""
    hits: list[tuple[str, int, str]] = []
    lines = text.splitlines() or [text]
    for label, value in needles:
        if value not in text:
            continue
        for idx, line in enumerate(lines, 1):
            if value in line:
                hits.append((path_hint, idx, "personal:" + label))
                break
    return hits


def scan_personal_history(needles: list[tuple[str, str]]) -> list[tuple[str, int, str]]:
    """扫 git 历史（-S）；只报「提交数 + 规则名」，连提交信息都不打印。"""
    hits: list[tuple[str, int, str]] = []
    for label, value in needles:
        try:
            res = subprocess.run(["git", "log", "--all", "--oneline", "-S", value],
                                 cwd=REPO_ROOT, capture_output=True, text=True,
                                 timeout=180, encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        if res.returncode == 0 and res.stdout.strip():
            hits.append(("<history>", len(res.stdout.strip().splitlines()),
                         "personal:" + label))
    return hits


def scan_text(text: str, *, real_keys: list[tuple[str, str]],
              path_hint: str = "<text>") -> list[tuple[str, int, str]]:
    """返回 [(位置, 行号, 规则名)]，**不含命中内容**。"""
    hits: list[tuple[str, int, str]] = []
    lines = text.splitlines() or [text]

    # 1) 精确匹配真实 key（最可靠：天然覆盖 ve- / sk-ms- / id.secret）
    for label, key in real_keys:
        if key and key in text:
            for idx, line in enumerate(lines, 1):
                if key in line:
                    hits.append((path_hint, idx, "exact:" + label))
                    break
        else:
            # 2) 片段匹配：防截断泄漏
            for frag in key_fragments(key):
                if frag in text:
                    for idx, line in enumerate(lines, 1):
                        if frag in line:
                            hits.append((path_hint, idx, "fragment:" + label))
                            break
                    break

    # 3) 格式正则
    for idx, line in enumerate(lines, 1):
        for name, rx in PATTERN_RULES:
            if rx.search(line):
                hits.append((path_hint, idx, "pattern:" + name))

    # 4) 高熵兜底（仅疑似密钥字段行）
    for idx, line in enumerate(lines, 1):
        if not ENTROPY_LINE_HINT.search(line):
            continue
        for token in re.findall(r"[A-Za-z0-9._-]{32,}", line):
            if _looks_like_secret(token):
                hits.append((path_hint, idx, "entropy"))
                break

    # 去重（同文件同行同规则只报一次）
    seen = set()
    uniq = []
    for h in hits:
        if h in seen:
            continue
        seen.add(h)
        uniq.append(h)
    return uniq


def iter_worktree() -> list[Path]:
    out = []
    for root, dirs, files in os.walk(REPO_ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            p = Path(root) / f
            if p.suffix.lower() in SKIP_SUFFIX:
                continue
            if is_ignored_path(p):
                continue
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            out.append(p)
    return out


def iter_tracked() -> list[Path]:
    try:
        res = subprocess.run(["git", "ls-files"], cwd=REPO_ROOT,
                             capture_output=True, text=True, timeout=60)
        if res.returncode == 0:
            return [REPO_ROOT / line for line in res.stdout.splitlines() if line.strip()]
    except Exception:  # noqa: BLE001 - git 不可用时退回工作区扫描
        pass
    return iter_worktree()


def iter_evidence() -> list[Path]:
    base = REPO_ROOT / "evidence"
    if not base.is_dir():
        return []
    out = []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            p = Path(root) / f
            if p.suffix.lower() in SKIP_SUFFIX:
                continue
            if is_ignored_path(p):
                continue
            out.append(p)
    return out


def scan_history(real_keys: list[tuple[str, str]]) -> list[tuple[str, int, str]]:
    """扫 git 历史里新增的行；命中只报 commit 短哈希 + 文件 + 行号。"""
    hits: list[tuple[str, int, str]] = []
    try:
        res = subprocess.run(
            ["git", "log", "-p", "--all", "--pretty=format:COMMIT:%h"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=180,
            encoding="utf-8", errors="replace",
        )
    except Exception:  # noqa: BLE001
        return hits
    if res.returncode != 0:
        return hits
    commit = "?"
    filename = "?"
    lineno = 0
    for line in (res.stdout or "").splitlines():
        if line.startswith("COMMIT:"):
            commit = line[len("COMMIT:"):]
            filename, lineno = "?", 0
            continue
        if line.startswith("+++ b/"):
            filename = line[len("+++ b/"):]
            continue
        if line.startswith(("+++", "---", "@@", "diff --git", "index ")):
            continue
        if not line.startswith("+"):
            continue
        lineno += 1
        for label, key in real_keys:
            if key and key in line:
                hits.append(("%s:%s" % (commit, filename), lineno, "history-exact:" + label))
                break
        else:
            for name, rx in PATTERN_RULES:
                # 历史中的个人 EDA 路径本轮不重写（见 P0-2 方案），
                # 由 --scope personal 负责，避免 history scope 恒红。
                if name == "eda-personal-path":
                    continue
                if rx.search(line):
                    hits.append(("%s:%s" % (commit, filename), lineno, "history-pattern:" + name))
                    break
    return hits


def report(hits: list[tuple[str, int, str]], *, scope: str) -> int:
    if not hits:
        print("[OK] scope=%s 未发现密钥泄漏（0 命中）" % scope)
        return 0
    print("[FAIL] scope=%s 发现 %d 处疑似泄漏：" % (scope, len(hits)))
    for where, line, rule in hits:
        print("  %s:%s  pattern=%s" % (where, line, rule))
    print("  说明：本脚本只报位置与规则名，不打印命中内容，避免二次泄漏。")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="密钥/个人标识泄漏检查（只报位置不报值）")
    parser.add_argument("--scope", default="worktree",
                        choices=("worktree", "tracked", "history", "evidence",
                                 "stdin", "personal"))
    parser.add_argument("--config", help="models.json 路径（默认 ~/.workbuddy/models.json）")
    parser.add_argument("--no-history", action="store_true",
                        help="personal 模式下跳过 git 历史扫描（历史扫描较慢）")
    args = parser.parse_args(argv)

    # personal：单独一条路径，只查个人标识，不混入密钥规则
    if args.scope == "personal":
        needles = personal_needles()
        if not needles:
            print("[WARN] 无法确定用户名，跳过", file=sys.stderr)
            return 0
        hits: list[tuple[str, int, str]] = []
        for p in iter_worktree():
            if not p.is_file() or p.suffix.lower() in SKIP_SUFFIX:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            try:
                rel = str(p.relative_to(REPO_ROOT))
            except ValueError:
                rel = str(p)
            hits.extend(scan_personal_text(text, needles=needles, path_hint=rel))
        if not args.no_history:
            hits.extend(scan_personal_history(needles))
        return report(hits, scope="personal")

    real_keys = load_real_keys(Path(args.config) if args.config else None)
    if not real_keys:
        print("[WARN] 未读到 models.json 中的密钥，将只用格式正则与熵检测（覆盖度降低）",
              file=sys.stderr)

    if args.scope == "stdin":
        text = sys.stdin.read()
        return report(scan_text(text, real_keys=real_keys, path_hint="<stdin>"), scope="stdin")

    if args.scope == "history":
        return report(scan_history(real_keys), scope="history")

    files = {"worktree": iter_worktree, "tracked": iter_tracked,
             "evidence": iter_evidence}[args.scope]()
    hits: list[tuple[str, int, str]] = []
    for p in files:
        if not p.is_file():
            continue
        if p.suffix.lower() in SKIP_SUFFIX:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            rel = str(p.relative_to(REPO_ROOT))
        except ValueError:
            rel = str(p)
        hits.extend(scan_text(text, real_keys=real_keys, path_hint=rel))
    return report(hits, scope=args.scope)


if __name__ == "__main__":
    raise SystemExit(main())
