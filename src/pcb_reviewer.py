# -*- coding: utf-8 -*-
"""PCB 审查器 / DFM 编排（M1，离线为主）。

职责：
- 调 node 离线脚本 `scripts/pcb_review.js`（R1–R5）与 `scripts/dfm_check.js`（25 项 DFM）；
- 把 P1 / P10 的 before 基线证据写到 `evidence/pcb/M1/`（含 sha256 指纹）；
- 不依赖 EDA 在线（离线解析 `.epcb2`）；在线交叉校验由 `scripts/pcb_review_invoke.js` 另行触发。

模块来源：
- R1–R5 定义：`rules/pcb-rules.json`（阈值 2026-12-15 在 PCB2.epcb2 标定，见 threshold_calibration.json）
- DFM 阈值：`rules/jlc-dfm-standards.json`（移植自官方开源扩展 standards.ts，Apache-2.0）
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RULES = ROOT / "rules" / "pcb-rules.json"
DEFAULT_STANDARDS = ROOT / "rules" / "jlc-dfm-standards.json"
EVIDENCE_DIR = ROOT / "evidence" / "pcb" / "M1"


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        raise RuntimeError("node 不在 PATH 上：离线审查/DFM 需要 node")
    return exe


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run_node(script: str, args: list[str], *, timeout: int = 300) -> dict[str, Any]:
    cmd = [_node(), str(ROOT / "scripts" / script)] + args
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError("%s failed (rc=%s): %s" % (script, proc.returncode, (proc.stderr or "")[-500:]))
    try:
        return json.loads(proc.stdout)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("%s produced non-JSON output: %r" % (script, (proc.stdout or "")[:300])) from exc


def run_review(pcb_path: str | Path, rules_path: str | Path | None = None,
               out: str | Path | None = None) -> dict[str, Any]:
    """R1–R5 审查（离线）。返回 review 结果 dict。"""
    args = ["--pcb", str(pcb_path), "--rules", str(rules_path or DEFAULT_RULES)]
    if out is not None:
        args += ["--out", str(out)]
    return _run_node("pcb_review.js", args)


def run_dfm(pcb_path: str | Path, standards_path: str | Path | None = None,
            out: str | Path | None = None, *, material: str = "FR4",
            thickness_mm: float = 1.6, smt_standard: str = "economy") -> dict[str, Any]:
    """25 项 DFM（离线）。返回 dfm 结果 dict。"""
    args = ["--pcb", str(pcb_path), "--standards", str(standards_path or DEFAULT_STANDARDS),
            "--material", material, "--thickness", str(thickness_mm), "--smt-standard", smt_standard]
    if out is not None:
        args += ["--out", str(out)]
    return _run_node("dfm_check.js", args)


def _geometry_before(pcb_path: str | Path, review: dict[str, Any]) -> dict[str, Any]:
    g = review.get("geometry") or {}
    return {
        "schema": "pcb-geometry/1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "pcb": review.get("pcb"),
        "pcbSha256": review.get("pcbSha256") or sha256_file(pcb_path),
        "counts": {
            "pads": g.get("pads"), "tracks": g.get("tracks"), "vias": g.get("vias"),
            "strings": g.get("strings"), "copper_polygons": g.get("copper_polygons"),
        },
        "outline": g.get("outline"),
        "unmatched_poured": g.get("unmatched_poured"),
        "parse_errors": g.get("parse_errors"),
        "tier": "offline-parse",
    }


def write_evidence(pcb_path: str | Path, evidence_dir: str | Path | None = None, *,
                   material: str = "FR4", thickness_mm: float = 1.6,
                   smt_standard: str = "economy") -> dict[str, Any]:
    """跑审查 + DFM，并把 P1 / P10(before) 证据写入 evidence/pcb/M1/。

    产物：
      review_before.json     R1–R5 结果（P1）
      geometry_before.json   几何摘要 + sha256（P1）
      dfm_before.json        25 项 DFM（P10 before）
    """
    out_dir = Path(evidence_dir) if evidence_dir else EVIDENCE_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    review = run_review(pcb_path, out=out_dir / "review_before.json")
    dfm = run_dfm(pcb_path, out=out_dir / "dfm_before.json",
                  material=material, thickness_mm=thickness_mm, smt_standard=smt_standard)
    geo = _geometry_before(pcb_path, review)
    (out_dir / "geometry_before.json").write_text(
        json.dumps(geo, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {"review": review, "dfm": dfm, "geometry": geo}
