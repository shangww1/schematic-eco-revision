# -*- coding: utf-8 -*-
"""证据脱敏：把绝对路径替换为稳定占位符，避免公开仓库泄漏个人目录与用户名。

替换只作用于证据/日志的展示文本，不参与任何哈希判定。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

EDA_EXE_ENV = "LCEDA_PRO_EXE"
# 只匹配完整的「盘符 + eda + lceda-pro-<版本> + lceda-pro.exe」形态，
# 孤立的 lceda-pro 词（如「需安装 lceda-pro」）不误伤。
EDA_EXE_RE = re.compile(
    r"[A-Za-z]:[\\/]{1,2}eda[\\/]{1,2}lceda-pro-[0-9A-Za-z.\-]+[\\/]{1,2}lceda-pro\.exe",
    re.I,
)
VIDEO_WORK_RE = re.compile(r"[A-Za-z]:[\\/]{1,2}eda[\\/]{1,2}video_work", re.I)


def _prefixes() -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    pristine = os.environ.get("EPRJ3_PRISTINE_DIR")
    if pristine:
        pairs.append((pristine, "<PRISTINE>"))
    # 用户名：覆盖 pytest-of-<user> 这类 Path.home() 已替换但仍漏出的部分。
    # 长度门槛与黑名单避免短用户名/通用词被大量误替换。
    name = Path.home().name
    if name and len(name) >= 3 and name.lower() not in {"user", "home", "repo", "eda"}:
        pairs.append((name, "<USER>"))
    pairs.append((str(REPO_ROOT), "<REPO>"))
    pairs.append((str(Path.home()), "<HOME>"))
    exe = os.environ.get(EDA_EXE_ENV)
    if exe:
        pairs.append((exe, "<EDA_EXE>"))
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
    # 环境变量缺失或路径形态不同时的正则兜底
    for pattern, placeholder in ((EDA_EXE_RE, "<EDA_EXE>"),
                                 (VIDEO_WORK_RE, "<WORKDIR>")):
        out = pattern.sub(placeholder, out)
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
