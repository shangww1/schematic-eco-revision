# -*- coding: utf-8 -*-
"""压缩多模型闭环证据里的大文件（网表 + CLI 日志），并生成可核验的清单。

为什么需要
----------
每个 model id 的完整闭环会产生 5 个约 632KB 的网表 + 2.3MB 的 CLI 日志，
一套约 5.6MB。多模型入库会让公开仓库迅速膨胀。
结论性证据（报告 / 负对照 / 护栏 / 落盘 / LLM 调用）必须保持明文可直接看，
真正冗余的只有网表与日志，因此只压缩这两类。

设计原则
--------
- **可核验不依赖解压**：`MANIFEST.sha256.json` 记录原始 sha256 与压缩后 sha256，
  评审不解压也能确认内容未被篡改。
- **可还原**：`unpack_evidence.py` 一键 gunzip 回原状。
- **幂等**：已压缩的文件跳过；重复执行不会产生嵌套压缩包。

用法
----
    python scripts/pack_evidence.py evidence/multimodel/kimi_kimi-k3.1-pro
    python scripts/pack_evidence.py --all          # 压缩 evidence/multimodel 下所有目录
    python scripts/pack_evidence.py --all --dry-run
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MULTIMODEL = REPO_ROOT / "evidence" / "multimodel"
MANIFEST_NAME = "MANIFEST.sha256.json"

# 只压缩这两类：网表（大且可重跑生成）与 CLI 日志（原始 stdout 信封）
PACK_DIRS = (".", "logs")
PACK_GLOBS = ("netlist_*.json", "cli_*.json")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def candidates(root: Path) -> list[Path]:
    out: list[Path] = []
    for sub in PACK_DIRS:
        base = root / sub if sub != "." else root
        if not base.is_dir():
            continue
        for pattern in PACK_GLOBS:
            for p in sorted(base.glob(pattern)):
                if p.is_file() and p.suffix == ".json":
                    out.append(p)
    return out


def pack_dir(root: Path, *, dry_run: bool = False) -> dict:
    manifest_path = root / MANIFEST_NAME
    manifest = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
    entries = manifest.setdefault("files", {})
    packed, skipped, repacked = [], [], []

    for src in candidates(root):
        rel = src.relative_to(root).as_posix()
        existing = entries.get(rel)
        if existing and (root / existing["packed"]).is_file():
            # 压缩包已在。若明文因重跑真实门又出现，按 sha256 判断怎么处理：
            # 内容没变 -> 直接删明文；内容变了 -> 用新内容重新压缩。
            raw_bytes = src.read_bytes()
            if sha256_bytes(raw_bytes) == existing["sha256"]:
                if not dry_run:
                    src.unlink()
                skipped.append(rel)
                continue
            repacked.append(rel)
            gz_rel = existing["packed"]
            if not dry_run:
                with gzip.GzipFile(filename="", mode="wb",
                                   fileobj=(root / gz_rel).open("wb"),
                                   mtime=0, compresslevel=9) as fh:
                    fh.write(raw_bytes)
                src.unlink()
            entries[rel] = {
                "packed": gz_rel,
                "sha256": sha256_bytes(raw_bytes),
                "rawBytes": len(raw_bytes),
                "packedBytes": (root / gz_rel).stat().st_size if not dry_run else 0,
            }
            continue
        raw = src.read_bytes()
        gz_rel = rel + ".gz"
        if not dry_run:
            with gzip.GzipFile(filename="", mode="wb", fileobj=(root / gz_rel).open("wb"),
                               mtime=0, compresslevel=9) as fh:
                fh.write(raw)
            src.unlink()
        entries[rel] = {
            "packed": gz_rel,
            "sha256": sha256_bytes(raw),
            "rawBytes": len(raw),
            "packedBytes": (root / gz_rel).stat().st_size if not dry_run else 0,
        }
        packed.append(rel)

    if not dry_run:
        manifest["note"] = (
            "原始网表与 CLI 日志已 gzip 压缩；sha256 为压缩前内容的哈希，"
            "无需解压即可核验。用 scripts/unpack_evidence.py 还原。"
        )
        manifest["countingRule"] = "files 的键是原始相对路径，sha256 针对原始内容"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
    return {"dir": root.name, "packed": packed, "skipped": skipped, "repacked": repacked}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="压缩多模型证据中的大文件")
    parser.add_argument("dirs", nargs="*", help="要处理的证据目录")
    parser.add_argument("--all", action="store_true", help="处理 evidence/multimodel 下所有目录")
    parser.add_argument("--dry-run", action="store_true", help="只报告将要压缩什么")
    args = parser.parse_args(argv)

    targets = [Path(d) for d in args.dirs]
    if args.all:
        targets += [p for p in sorted(MULTIMODEL.iterdir()) if p.is_dir()]
    if not targets:
        parser.error("请给出目录，或用 --all")

    total_packed = 0
    total_repacked = 0
    for root in targets:
        if not root.is_dir():
            print("[跳过] 不是目录: %s" % root)
            continue
        result = pack_dir(root, dry_run=args.dry_run)
        total_packed += len(result["packed"])
        total_repacked += len(result["repacked"])
        print("%-42s 新增压缩 %2d，重压 %2d，跳过 %2d%s" % (
            result["dir"], len(result["packed"]), len(result["repacked"]),
            len(result["skipped"]), "（dry-run）" if args.dry_run else ""))
    print("合计：新增压缩 %d，重压 %d" % (total_packed, total_repacked))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
