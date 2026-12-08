# -*- coding: utf-8 -*-
"""从原始基线快照生成脱敏 fixture。

用法：python scripts/make_fixtures.py <原始netlist.json> <原始snapshot.json>
输出：fixtures/baseline/netlist.json、fixtures/baseline/snapshot.json
脱敏：projectId 替换为固定占位值；组件/网络/位号/型号原样保留。
"""
import json
import sys
from pathlib import Path

PLACEHOLDER_PROJECT_ID = "00000000000000000000000000000000"


def scrub(obj):
    if isinstance(obj, dict):
        return {
            k: (PLACEHOLDER_PROJECT_ID if k == "projectId" else scrub(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def main():
    if len(sys.argv) != 3:
        print("用法: python scripts/make_fixtures.py <netlist.json> <snapshot.json>")
        sys.exit(2)
    out = Path(__file__).resolve().parents[1] / "fixtures" / "baseline"
    out.mkdir(parents=True, exist_ok=True)
    for src, name in zip(sys.argv[1:], ("netlist.json", "snapshot.json")):
        data = json.loads(Path(src).read_text(encoding="utf-8"))
        (out / name).write_text(
            json.dumps(scrub(data), ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8",
        )
        print(f"已生成 {out / name}")


if __name__ == "__main__":
    main()
