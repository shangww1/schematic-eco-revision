# -*- coding: utf-8 -*-
"""工作副本卫生：每轮真实运行必须从只读母本重置，否则"前后对比"会被历史污染。

背景（真实踩坑）：
上一轮不带重置地反复运行，`mutate_layout.js` 移动 U2 后的状态被保存进
`ESP32-S31.esch2`，于是下一轮导出的 "before" 已经是 173 网 / 680 端（而非母本的
176 网 / 759 端）。这既让危险探针失去可复现性（U2 早已脱线，再移 200 单位网表不变），
也让"diff=0"变成在一个已损坏工程上的自证。

因此：真实 CLI 闭环与危险探针都必须先 reset，并留下三重指纹：
母本 → 运行前副本 → 落盘后副本。
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

SCHEMATIC_GLOBS = ("*.esch2", "*.ecfg", "*.eprj3")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(root: str | Path) -> dict[str, dict[str, Any]]:
    """对工程文件做 size/mtime/sha256 指纹，键为相对路径。"""
    base = Path(root)
    out: dict[str, dict[str, Any]] = {}
    if not base.is_dir():
        return out
    for pattern in SCHEMATIC_GLOBS:
        for p in sorted(base.rglob(pattern)):
            st = p.stat()
            out[p.relative_to(base).as_posix()] = {
                "size": st.st_size,
                "mtime": round(st.st_mtime, 3),
                "sha256": _sha256(p),
            }
    return out


def reset_workspace(pristine: str | Path, workspace: str | Path) -> dict[str, Any]:
    """把工作副本重置为母本内容（不删除母本，不做 rm -rf）。"""
    src, dst = Path(pristine), Path(workspace)
    if not src.is_dir():
        raise RuntimeError("母本工程目录不存在: %s" % src)
    if src.resolve() == dst.resolve():
        raise RuntimeError("工作副本不能等于母本（母本必须只读）")
    dst.mkdir(parents=True, exist_ok=True)
    for pattern in ("*",):
        for item in src.glob(pattern):
            target = dst / item.name
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            else:
                shutil.copy2(item, target)
    return {
        "pristine": str(src),
        "workspace": str(dst),
        "pristineManifest": manifest(src),
        "workspaceManifest": manifest(dst),
    }


def diff_manifests(before: dict[str, dict[str, Any]],
                   after: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """比对两份指纹，给出 changed / added / removed（按内容哈希，非 mtime）。"""
    changed = sorted(
        k for k in before
        if k in after and before[k]["sha256"] != after[k]["sha256"]
    )
    added = sorted(k for k in after if k not in before)
    removed = sorted(k for k in before if k not in after)
    return {"changed": changed, "added": added, "removed": removed}


def is_clean(workspace: str | Path, expected: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """工作副本是否与给定指纹完全一致（用于拒绝在污染工程上做验收）。"""
    actual = manifest(workspace)
    delta = diff_manifests(expected, actual)
    clean = not (delta["changed"] or delta["added"] or delta["removed"])
    return {"clean": clean, "delta": delta}
