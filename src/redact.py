# -*- coding: utf-8 -*-
"""证据脱敏：把绝对路径替换为稳定占位符，避免公开仓库泄漏个人目录与用户名。

替换只作用于证据/日志的展示文本，不参与任何哈希判定。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]


def _prefixes() -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    pristine = os.environ.get("EPRJ3_PRISTINE_DIR")
    if pristine:
        pairs.append((pristine, "<PRISTINE>"))
    pairs.append((str(REPO_ROOT), "<REPO>"))
    pairs.append((str(Path.home()), "<HOME>"))
    # 长前缀优先替换，避免 <HOME> 抢先吃掉 <REPO>
    return sorted(pairs, key=lambda p: len(p[0]), reverse=True)


def redact_text(text: str) -> str:
    out = text
    for real, placeholder in _prefixes():
        variants = {
            real,
            real.replace("\\", "/"),
            real.replace("/", "\\"),
            # CLI 会把路径里的 / 翻倍（C://Users//x）
            real.replace("\\", "/").replace("/", "//"),
            # JSON 文本里反斜杠会被转义成 \\，需匹配双反斜杠形态
            real.replace("\\", "\\\\"),
        }
        for variant in sorted((v for v in variants if v), key=len, reverse=True):
            out = out.replace(variant, placeholder)
    return out


def redact(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        return {redact_text(str(k)): redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(redact(v) for v in obj)
    return obj
