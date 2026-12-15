# -*- coding: utf-8 -*-
"""约束 → engineConfig 翻译（M2 / P4）。

纯函数：无 IO / 无 LLM / 无 EDA。输入是已通过 P3 校验的约束对象，
输出是可直接交给 `eda.pcb_Document.startAutoRouting(props)` 的 props
（M4 编排消费），并给出逐字段映射表与告警。

映射口径（tier 说明，见 evidence/pcb/S0/probe6_engine_config.json）：
- verified：S0 探针 6 实测生效（classes.width、skipNets、existingPrimitiveMode、optimization 枚举）；
- accepted_unmeasured：探针 6 下发过、字段已被接受，但未单独度量效果（priority、layers）；
- unverified：S0 明确未测（pairClasses）→ 仍翻译但写 warning；
- deferred_unverified：无已实测画布 API，**不硬塞进 engineConfig**（keepouts → prologue_ops）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import pcb_constraints as pc  # noqa: E402

EVIDENCE_DIR = ROOT / "evidence" / "pcb" / "M2"
PROBE6_REF = "evidence/pcb/S0/probe6_engine_config.json"
PROBE1_REF = "evidence/pcb/S0/probe1_open_document.json"
PROBE_PAIRCLASS_REF = "evidence/pcb/M4/pairclass_probe.json"

OPTIMIZATION_ENUM = {"ultra_fast": 2, "completion": 1}
EXISTING_COPPER_ENUM = {"keep": "keep", "remove": "remove"}

# 逐字段映射表（P4 单测逐行核对）
FIELD_MAP_SPEC: list[dict[str, Any]] = [
    {"from": "net_classes[].name", "to": "engineConfig.classes[].name",
     "tier": "verified", "ref": PROBE6_REF},
    {"from": "net_classes[].nets", "to": "engineConfig.classes[].nets",
     "tier": "verified", "ref": PROBE6_REF},
    {"from": "net_classes[].width_mil", "to": "engineConfig.classes[].width",
     "tier": "verified", "ref": PROBE6_REF,
     "note": "同数值，单位 mil（探针 6 实测 width 10→20 生效）"},
    {"from": "net_classes[].priority", "to": "engineConfig.classes[].priority",
     "tier": "accepted_unmeasured", "ref": PROBE6_REF,
     "note": "探针 6 下发 priority=100 被接受，未单独度量优先级效果"},
    {"from": "skip_nets", "to": "engineConfig.skipNets",
     "tier": "verified", "ref": PROBE6_REF,
     "note": "探针 6 实测跳过其余网后总线数 2263→27"},
    {"from": "layer_dirs", "to": "engineConfig.layers",
     "tier": "accepted_unmeasured", "ref": PROBE6_REF,
     "note": "探针 6 下发 1/2/15/16 的 V/H，未单独度量方向效果"},
    {"from": "diff_pairs", "to": "engineConfig.pairClasses",
     "tier": "verified_conditional", "ref": PROBE_PAIRCLASS_REF,
     "note": "探针实测：pairClasses 接受（layers 必须是数字数组，对象型直接 INVALID_PARAM）；"
             "仅当差分对存在（板内既有或 extraPairs）时才匹配；匹配后 width 生效（12 覆盖 class 8）；"
             "pairs 可按差分对名或 P 网络名匹配；无 extraPairs 且板内无同名对 → 静默不生效；gap(20 vs 40) 无可观测差异"},
    {"from": "diff_pairs[].positive_net/.negative_net", "to": "engineConfig.extraPairs",
     "tier": "verified", "ref": PROBE_PAIRCLASS_REF,
     "note": "探针实测：extraPairs + pairClasses 时 width=12 生效（覆盖 class width 8）；"
             "未给 nets 且板内无既有差分对时 pairClasses 静默不生效（宽度仍 8）"},
    {"from": "existing_copper", "to": "props.existingPrimitiveMode",
     "tier": "verified", "ref": PROBE6_REF,
     "note": "探针 6 以 \"remove\" 成功启动"},
    {"from": "optimization", "to": "props.optimization",
     "tier": "verified", "ref": PROBE1_REF,
     "note": "枚举实读：FASTER=0 / COMPLETION=1 / ULTRA_FAST=2（探针 1/6 用 2）"},
    {"from": "keepouts", "to": "prologue_ops[]", "tier": "deferred_unverified",
     "ref": "evidence/pcb/S0_FINDINGS.md",
     "note": "需画布 Region API，S0 未实测；不硬塞进 engineConfig"},
]


def _present_fields(constraints: dict[str, Any]) -> set[str]:
    present: set[str] = set()
    if constraints.get("net_classes"):
        present |= {"net_classes[].name", "net_classes[].nets"}
        if any("width_mil" in c for c in constraints["net_classes"] if isinstance(c, dict)):
            present.add("net_classes[].width_mil")
        if any("priority" in c for c in constraints["net_classes"] if isinstance(c, dict)):
            present.add("net_classes[].priority")
    if any(isinstance(d, dict) and d.get("positive_net") and d.get("negative_net")
           for d in (constraints.get("diff_pairs") or [])):
        present.add("diff_pairs[].positive_net/.negative_net")
    for key, name in (("skip_nets", "skip_nets"), ("layer_dirs", "layer_dirs"),
                      ("diff_pairs", "diff_pairs"), ("keepouts", "keepouts"),
                      ("existing_copper", "existing_copper"), ("optimization", "optimization")):
        if constraints.get(key) is not None and constraints.get(key) != []:
            present.add(name)
    return present


def translate(constraints: dict[str, Any], board: dict[str, Any]) -> dict[str, Any]:
    """约束 → props / prologue_ops / warnings；不编造缺省字段。"""
    geom = pc.validate_no_geometry(constraints)
    if geom:
        raise ValueError("constraints contain geometry fields: %s" % geom[:3])

    warnings: list[str] = []
    skipped: list[dict[str, Any]] = []

    props: dict[str, Any] = {}
    engine_config: dict[str, Any] = {}

    net_classes = constraints.get("net_classes")
    if net_classes:
        classes = []
        for cls in net_classes:
            if not isinstance(cls, dict):
                continue
            item: dict[str, Any] = {"name": cls.get("name"), "nets": list(cls.get("nets") or [])}
            if "width_mil" in cls:
                item["width"] = cls["width_mil"]
            if "priority" in cls:
                item["priority"] = cls["priority"]
            classes.append(item)
        engine_config["classes"] = classes

    if constraints.get("skip_nets") is not None:
        engine_config["skipNets"] = list(constraints.get("skip_nets") or [])

    layer_dirs = constraints.get("layer_dirs")
    if layer_dirs:
        engine_config["layers"] = [
            {"id": ld.get("layer_id"), "dir": ld.get("dir")}
            for ld in layer_dirs if isinstance(ld, dict)
        ]

    diff_pairs = constraints.get("diff_pairs")
    if diff_pairs:
        engine_config["pairClasses"] = [
            {**{"pairs": [dp.get("name")]}, **({"layers": list(dp["layers"])} if "layers" in dp else {})}
            for dp in diff_pairs if isinstance(dp, dict)
        ]
        # extraPairs：由 diff_pairs[].positive_net/negative_net 定义差分对（板内无既有差分对时必需）
        extra_pairs: list[dict[str, Any]] = []
        missing_nets: list[Any] = []
        board_diff_pairs = {str(x) for x in (board.get("diff_pairs") or [])}
        for dp in diff_pairs:
            if not isinstance(dp, dict):
                continue
            pos = dp.get("positive_net")
            neg = dp.get("negative_net")
            if isinstance(pos, str) and isinstance(neg, str) and pos and neg:
                extra_pairs.append({"name": dp.get("name"), "p": pos, "n": neg})
            elif dp.get("name") not in board_diff_pairs:
                missing_nets.append(dp.get("name"))
        if extra_pairs:
            engine_config["extraPairs"] = extra_pairs
        warnings.append(
            "diff_pairs → engineConfig.pairClasses：M4 探针对照实测——需「差分对存在」才生效"
            "（extraPairs 或板内既有对）；匹配后 width 生效；gap 未观测到差异（unverified）；"
            "layers 必须是数字数组（对象型会同步 INVALID_PARAM）")
        if missing_nets:
            warnings.append(
                "diff_pairs %s 未给 positive_net/negative_net 且板内无同名差分对（现有: %s）："
                "pairClasses 将静默不生效" % (missing_nets, sorted(board_diff_pairs)))

    existing_copper = constraints.get("existing_copper")
    if existing_copper is not None:
        props["existingPrimitiveMode"] = EXISTING_COPPER_ENUM.get(existing_copper, existing_copper)

    optimization = constraints.get("optimization")
    if optimization is not None:
        props["optimization"] = OPTIMIZATION_ENUM.get(optimization, optimization)

    props["engineConfig"] = engine_config

    keepouts = constraints.get("keepouts")
    prologue_ops: list[dict[str, Any]] = []
    if keepouts:
        for ko in keepouts:
            if not isinstance(ko, dict):
                continue
            op: dict[str, Any] = {
                "op": "create_keepout_region",
                "anchor_ref": ko.get("anchor_ref"),
                "rule_type": ko.get("rule_type"),
                "status": "deferred_unverified",
            }
            if "radius_mil" in ko:
                op["radius_mil"] = ko["radius_mil"]
            prologue_ops.append(op)
        warnings.append(
            "keepouts 需要画布 Region API（S0 未实测）→ 只进 prologue_ops 并标 deferred_unverified，"
            "未塞入 engineConfig")
        skipped.append({
            "field": "keepouts",
            "reason": "需要画布 Region API，S0 未实测；不硬塞进 engineConfig（M4 前不落地）",
            "count": len(prologue_ops),
        })

    present = _present_fields(constraints)
    field_map = []
    for spec in FIELD_MAP_SPEC:
        row = dict(spec)
        row["present"] = spec["from"] in present
        field_map.append(row)

    return {
        "schema": "pcb-translation/1",
        "props": props,
        "prologue_ops": prologue_ops,
        "warnings": warnings,
        "skipped": skipped,
        "field_map": field_map,
        "counts": {
            "classes": len(engine_config.get("classes") or []),
            "skip_nets": len(engine_config.get("skipNets") or []),
            "layers": len(engine_config.get("layers") or []),
            "pair_classes": len(engine_config.get("pairClasses") or []),
            "extra_pairs": len(engine_config.get("extraPairs") or []),
            "keepouts": len(prologue_ops),
        },
    }


def write_translation_evidence(constraints_path: str | Path, pcb_path: str | Path, *,
                               out_dir: str | Path | None = None,
                               board: dict[str, Any] | None = None,
                               constraint_source: str | None = None) -> dict[str, Any]:
    """读 constraints.json → translate → 写 translation.json（P4）。"""
    cpath = Path(constraints_path)
    raw = json.loads(cpath.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("constraints"), dict):
        constraints = raw["constraints"]
    else:
        constraints = raw
    board = board or pc.load_board_summary(pcb_path)
    trans = translate(constraints, board)

    out = Path(out_dir) if out_dir else EVIDENCE_DIR
    out.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(cpath.read_bytes()).hexdigest()
    src = constraint_source or str(cpath.as_posix())
    doc = {
        "schema": "pcb-translation-evidence/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "pcb": board.get("pcb"),
        "pcbSha256": board.get("pcbSha256"),
        "boardId": board.get("board_id"),
        "constraintSource": src,
        "constraintSourceSha256": sha,
        "translation": trans,
        "checks": {
            "noGeometryInOutput": not pc.validate_no_geometry(trans),
            "fieldMapComplete": all(
                any(r["from"] == spec["from"] for r in trans["field_map"])
                for spec in FIELD_MAP_SPEC
            ),
        },
        "probeRefs": [PROBE6_REF, PROBE1_REF],
    }
    (out / "translation.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PCB 约束翻译（M2 / P4）")
    ap.add_argument("--constraints", required=True, help="constraints.json 路径")
    ap.add_argument("--pcb", required=True, help=".epcb2 路径（只读）")
    ap.add_argument("--out-dir", default=str(EVIDENCE_DIR))
    args = ap.parse_args(argv)
    doc = write_translation_evidence(args.constraints, args.pcb, out_dir=args.out_dir)
    print(json.dumps({
        "schema": doc["schema"],
        "counts": doc["translation"]["counts"],
        "warnings": doc["translation"]["warnings"],
        "checks": doc["checks"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
