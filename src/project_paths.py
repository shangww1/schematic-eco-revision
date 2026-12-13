# -*- coding: utf-8 -*-
"""工程与客户端路径解析：全部支持环境变量覆盖，避免把个人绝对路径写死进仓库。

第三方复现时只需设置：
- LCEDA_PRO_EXE        嘉立创 EDA 专业版可执行文件
- EPRJ3_PRISTINE_DIR   原始示例工程目录（只读母本，绝不被改动）
- EPRJ3_WORKSPACE      工作副本目录（每轮运行前从母本重置）
"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

CLI_EXE_ENV = "LCEDA_PRO_EXE"
PRISTINE_ENV = "EPRJ3_PRISTINE_DIR"
WORKSPACE_ENV = "EPRJ3_WORKSPACE"


def cli_exe() -> Path:
    raw = os.environ.get(CLI_EXE_ENV)
    if not raw:
        raise RuntimeError(
            "%s 未设置：请指向本机已安装的 lceda-pro 可执行文件"
            "（例如 C:/eda/lceda-pro-<版本>/lceda-pro.exe，版本以实际安装为准）"
            % CLI_EXE_ENV
        )
    return Path(raw)


def pristine_dir() -> Path:
    """原始示例工程目录（母本）。只读，任何运行都不得写入。"""
    raw = os.environ.get(PRISTINE_ENV)
    if not raw:
        raise RuntimeError(
            "%s 未设置：请指向 esp32-s31 示例工程目录" % PRISTINE_ENV
        )
    return Path(raw)


def workspace_dir() -> Path:
    raw = os.environ.get(WORKSPACE_ENV)
    return Path(raw) if raw else REPO_ROOT / ".work" / "eprj3" / "esp32-s31"


def run_workspace(name: str = "esp32-s31", *, stamp: str | None = None) -> Path:
    """为单轮真实运行分配独立工作目录。

    复用同一路径会让客户端按路径缓存的工程状态与磁盘重置打架，
    导致"重置了但导出仍是旧状态"。每轮一个干净目录可消除这类污染。
    """
    import time as _time

    tag = stamp or _time.strftime("%Y%m%d-%H%M%S")
    root = os.environ.get("EPRJ3_WORKSPACE_ROOT")
    base = Path(root) if root else REPO_ROOT / ".work" / "runs"
    return base / tag / name


def project_index(directory: Path | None = None) -> Path:
    d = Path(directory) if directory else workspace_dir()
    return d / (d.name + ".eprj3")


def validate_js() -> Path:
    """仓库内自带的 .eprj3 结构校验脚本（不再依赖个人 skill 目录）。"""
    return REPO_ROOT / "scripts" / "validate.js"
