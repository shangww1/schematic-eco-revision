# -*- coding: utf-8 -*-
"""还原 `pack_evidence.py` 压缩的证据，并可选校验 sha256。

用法
----
    python scripts/unpack_evidence.py evidence/multimodel/kimi_kimi-k3.1-pro
    python scripts/unpack_evidence.py --all --verify

`--verify` 会对照 MANIFEST 里的原始 sha256 核对解压结果，
用于第三方复核"压缩后的证据确实没被改过"。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MULTIMODEL = REPO_ROOT / "evidence" / "multimodel"
MANIFEST_NAME = "MANIFEST.sha256.json"


def unpack_dir(root: Path, *, verify: bool) -> dict:
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        return {"dir": root.name, "restored": 0, "mismatch": [], "note": "无清单，跳过"}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files") or {}
    restored = 0
    mismatch: list[str] = []

    for rel, info in sorted(files.items()):
        gz_path = root / info["packed"]
        raw_path = root / rel
        if not gz_path.is_file():
            if raw_path.is_file():
                continue  # 已经解压过
            mismatch.append(rel + " (压缩包缺失)")
            continue
        data = gzip.decompress(gz_path.read_bytes())
        if verify:
            got = hashlib.sha256(data).hexdigest()
            if got != info["sha256"]:
                mismatch.append("%s (sha256 不符)" % rel)
                continue
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(data)
        restored += 1

    return {"dir": root.name, "restored": restored, "mismatch": mismatch, "note": ""}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="还原压缩的证据文件")
    parser.add_argument("dirs", nargs="*", help="证据目录")
    parser.add_argument("--all", action="store_true", help="处理 evidence/multimodel 下所有目录")
    parser.add_argument("--verify", action="store_true", help="对照 sha256 校验")
    args = parser.parse_args(argv)

    targets = [Path(d) for d in args.dirs]
    if args.all:
        targets += [p for p in sorted(MULTIMODEL.iterdir()) if p.is_dir()]
    if not targets:
        parser.error("请给出目录，或用 --all")

    bad = 0
    for root in targets:
        if not root.is_dir():
            continue
        result = unpack_dir(root, verify=args.verify)
        status = "OK" if not result["mismatch"] else "MISMATCH"
        print("%-42s 还原 %2d 个  %s %s" % (result["dir"], result["restored"],
                                            status, result["note"]))
        for m in result["mismatch"]:
            print("   ! %s" % m)
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
