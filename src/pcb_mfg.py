# -*- coding: utf-8 -*-
"""M5 制造数据导出与四级一致性校验（P8）。

一次 run 的流程：
  1) 打开工作副本（CLIBridge.open_project）；
  2) invoke `scripts/pcb_mfg_invoke.js`（渲染侧，无 require）逐个导出：
       gerber  → manufacture/gerber.zip（base64 解码）
       bom     → manufacture/bom.csv
       pnp     → manufacture/pnp.csv
       layers  → manufacture/layers.json（getAllLayers，含 layerStatus）
       vias    → manufacture/vias_online.json（在线过孔计数，L3 交叉）
       netlist → manufacture/netlist_online.json（EasyEDA Pro netlist 2.0.0 JSON 字符串）
  3) 离线事实（只读、不碰 EDA）：
       scripts/pcb_pad_netlist.js → manufacture/offline_pad_netlist.json（焊盘网表）
       scripts/pcb_mfg_offline.js → manufacture/offline_facts.json（过孔/THT 孔/层事实）
  4) `pcb_mfg_validate.evaluate_all`（L1–L4）→ manufacture_consistency.json；
     `negative_control()` → negative_control.json；
     run 汇总 → pcb_mfg_report.json；
     递归 MANIFEST.sha256.json（覆盖 evidence 目录全部文件）。
"""
from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import pcb_mfg_validate as mv  # noqa: E402
import pcb_orchestrator as po  # noqa: E402
from pcb_reviewer import sha256_file  # noqa: E402

INVOKE_JS = "pcb_mfg_invoke.js"
OFFLINE_JS = ROOT / "scripts" / "pcb_mfg_offline.js"
EVIDENCE_DIR = ROOT / "evidence" / "pcb" / "M5"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _write_json(path: str | Path, data: Any) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def write_manifest(root: str | Path) -> Path:
    """递归 MANIFEST：覆盖 evidence 目录下全部文件（相对路径 posix）。"""
    r = Path(root)
    files: dict[str, Any] = {}
    for p in sorted(r.rglob("*")):
        if not p.is_file() or p.name == "MANIFEST.sha256.json":
            continue
        rel = p.relative_to(r).as_posix()
        files[rel] = {"sha256": sha256_file(p), "size": p.stat().st_size}
    return _write_json(r / "MANIFEST.sha256.json", {
        "schema": "pcb-manifest/1", "generatedAt": _now(), "files": files,
    })


def _invoke(bridge: Any, session: str, action: str, *, timeout_ms: int = 240000) -> dict[str, Any]:
    return bridge.invoke(session, INVOKE_JS, args={"action": action}, timeout_ms=timeout_ms,
                         log_name="m5_%s.json" % action)


def export_manufacture(bridge: Any, board_dir: str | Path, out_dir: str | Path, *,
                       board_id: str = "ina199_demo", timeout_ms: int = 240000,
                       log_dir: str | Path | None = None) -> dict[str, Any]:
    """导出制造数据 + L1–L4 校验，写 evidence（out_dir），返回 run 报告。"""
    t0 = time.time()
    out = Path(out_dir)
    man = out / "manufacture"
    man.mkdir(parents=True, exist_ok=True)
    pcb = po.find_pcb(board_dir)
    project = po.find_project(board_dir)
    pcb_sha = sha256_file(pcb)

    session = bridge.open_project(project)
    try:
        r_gerber = _invoke(bridge, session, "gerber", timeout_ms=timeout_ms)
        if not r_gerber.get("ok") or not r_gerber.get("base64"):
            raise RuntimeError("gerber 导出失败：%s" % json.dumps(r_gerber.get("exportError") or r_gerber, ensure_ascii=False)[:300])
        gerber_bytes = base64.b64decode(r_gerber["base64"])
        (man / "gerber.zip").write_bytes(gerber_bytes)

        r_bom = _invoke(bridge, session, "bom", timeout_ms=timeout_ms)
        if not r_bom.get("ok") or r_bom.get("text") is None:
            raise RuntimeError("BOM 导出失败：%s" % json.dumps(r_bom.get("exportError") or r_bom, ensure_ascii=False)[:300])
        bom_text = r_bom["text"]
        (man / "bom.csv").write_text(bom_text, encoding="utf-8")

        r_pnp = _invoke(bridge, session, "pnp", timeout_ms=timeout_ms)
        if not r_pnp.get("ok") or r_pnp.get("text") is None:
            raise RuntimeError("PnP 导出失败：%s" % json.dumps(r_pnp.get("exportError") or r_pnp, ensure_ascii=False)[:300])
        pnp_text = r_pnp["text"]
        (man / "pnp.csv").write_text(pnp_text, encoding="utf-8")

        r_layers = _invoke(bridge, session, "layers", timeout_ms=timeout_ms)
        _write_json(man / "layers.json", r_layers)

        r_vias = _invoke(bridge, session, "vias", timeout_ms=timeout_ms)
        _write_json(man / "vias_online.json", r_vias)

        r_nl = _invoke(bridge, session, "netlist", timeout_ms=timeout_ms)
        if not r_nl.get("ok") or not r_nl.get("text"):
            raise RuntimeError("在线网表导出失败：%s" % json.dumps(r_nl.get("error") or r_nl, ensure_ascii=False)[:300])
        netlist_text = r_nl["text"]
        (man / "netlist_online.json").write_text(netlist_text, encoding="utf-8")
    finally:
        try:
            bridge.close_session(session)
        except Exception:  # noqa: BLE001
            pass

    # 离线事实
    offline_nl = po.pad_netlist(pcb)
    _write_json(man / "offline_pad_netlist.json", offline_nl)
    offline_facts = po._run_node_json(OFFLINE_JS, ["--pcb", str(pcb)])
    _write_json(man / "offline_facts.json", offline_facts)

    # 解析 + 判据
    gerber = mv.parse_gerber_zip(gerber_bytes)
    online_nl = mv.parse_online_netlist(netlist_text)
    bom = mv.parse_bom_csv(bom_text)
    pnp = mv.parse_pnp_csv(pnp_text)
    online_vias = r_vias.get("count") if isinstance(r_vias.get("count"), int) else None

    sources = {
        "gerber": {"path": "manufacture/gerber.zip", "sha256": sha256_file(man / "gerber.zip"),
                   "bytes": len(gerber_bytes), "zipEntries": gerber.get("archiveEntries"),
                   "meta": r_gerber.get("meta")},
        "bom": {"path": "manufacture/bom.csv", "sha256": sha256_file(man / "bom.csv")},
        "pnp": {"path": "manufacture/pnp.csv", "sha256": sha256_file(man / "pnp.csv")},
        "netlistOnline": {"path": "manufacture/netlist_online.json",
                          "sha256": sha256_file(man / "netlist_online.json"),
                          "version": online_nl.get("version")},
        "offlinePadNetlist": {"path": "manufacture/offline_pad_netlist.json",
                              "sha256": sha256_file(man / "offline_pad_netlist.json")},
        "offlineFacts": {"path": "manufacture/offline_facts.json",
                         "sha256": sha256_file(man / "offline_facts.json")},
    }
    board = {"boardId": board_id, "pcb": pcb.name, "sha256": pcb_sha, "size": pcb.stat().st_size}

    doc = mv.evaluate_all(
        gerber=gerber, layers=r_layers, online_netlist=online_nl,
        offline_pad_netlist=offline_nl, bom=bom, pnp=pnp, offline_facts=offline_facts,
        board=board, sources=sources, online_vias_count=online_vias,
    )
    _write_json(out / "manufacture_consistency.json", doc)
    neg = mv.negative_control()
    _write_json(out / "negative_control.json", neg)

    report = {
        "schema": "pcb-mfg-report/1",
        "generatedAt": _now(),
        "runId": out.name,
        "board": board,
        "tier": "offline-parse+eda-export",
        "verdict": doc["verdict"],
        "summary": doc["summary"],
        "checks": {k: v.get("passed") for k, v in doc["checks"].items()},
        "negativeControl": {"cases": len(neg["cases"]), "allBlocked": neg["allBlocked"],
                            "allAsExpected": neg["allAsExpected"],
                            "baselineVerdict": neg["baselineVerdict"]},
        "sources": sources,
        "timingMs": int((time.time() - t0) * 1000),
    }
    _write_json(out / "pcb_mfg_report.json", report)
    write_manifest(out)
    return report


def run_mfg(board_dir: str | Path, out_dir: str | Path = EVIDENCE_DIR, *,
            board_id: str = "ina199_demo", cli: str | Path | None = None,
            log_dir: str | Path | None = None, timeout_ms: int = 240000) -> dict[str, Any]:
    """CLI 入口：开真实 EDA 会话跑一次 M5 导出 + 校验。"""
    from cli_bridge import CLIBridge  # pylint: disable=import-outside-toplevel
    from project_paths import cli_exe  # pylint: disable=import-outside-toplevel

    out = Path(out_dir)
    logs = Path(log_dir) if log_dir else (out / "logs")
    bridge = CLIBridge(str(cli or cli_exe()), ROOT, logs)
    bridge.doctor()
    return export_manufacture(bridge, board_dir, out, board_id=board_id, timeout_ms=timeout_ms)


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="M5 制造数据导出 + L1–L4 一致性校验")
    ap.add_argument("--board-dir", required=True, help="工程目录（含 *.eprj3 与 pcb/*.epcb2）")
    ap.add_argument("--out-dir", default=str(EVIDENCE_DIR))
    ap.add_argument("--board-id", default="ina199_demo")
    ap.add_argument("--timeout-ms", type=int, default=240000)
    args = ap.parse_args(argv)
    report = run_mfg(args.board_dir, args.out_dir, board_id=args.board_id,
                     timeout_ms=args.timeout_ms)
    print(json.dumps({"verdict": report["verdict"], "summary": report["summary"],
                      "checks": report["checks"], "negativeControl": report["negativeControl"]},
                     ensure_ascii=False, indent=2))
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
