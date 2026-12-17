# -*- coding: utf-8 -*-
"""PCB 自动布线编排 + 护栏（M4 / P5 / P6 / P7 / P10）。

设计依据：
- 总计划 `electric-aurora-einstein-MJKMM3HX.md` §4.1 十二步时序 / §4.4 证据目录；
- M4 计划 `cosmic-nebula-tesla-h1b5Qp5-.md`（决策：仅 INA199 板、先布关键网、离线 DFM、keepouts deferred）；
- S1 回滚语义探针 `evidence/pcb/M4/rollback_probe.json` + `M4_ROLLBACK_PRECHECK.md`：
  **命令组能包住 `startAutoRouting` 但 rollback/undo 残留 2 条线** → 回滚主路径 = 字节级恢复
  （before 副本覆盖 + sha256 对比）；`rollbackCommandGroup` 只作辅助记录，不作 P7 唯一依据。

本模块提供：
- 纯函数判据 `evaluate_p5 / p6 / p7 / p10`（返回 `{P?: {passed, detail}}` 风格）+ `negative_control()`；
- 离线落盘核验 `verify_disk` / `restore_from_copy`；
- EDA 调用封装（每次一个 invoke，复用 `scripts/pcb_autoroute_invoke.js`）；
- 入口 `run_pcb_route(...)`：一次完整运行，产出 `evidence` 目录全套 JSON。

离线可测：`semantic_fingerprint / pad_netlist / route_rate / run_review / run_dfm` 均为普通函数，
单测可用 monkeypatch 替换 + FakeBridge 驱动状态机（不需要 EDA 在线）。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import pcb_reviewer as pv  # noqa: E402
import pcb_translate  # noqa: E402
from pcb_constraints import load_board_summary  # noqa: E402
from pcb_reviewer import sha256_file  # noqa: E402

INVOKE_JS = "pcb_autoroute_invoke.js"
PAD_NETLIST_SCRIPT = ROOT / "scripts" / "pcb_pad_netlist.js"
ROUTE_RATE_SCRIPT = ROOT / "scripts" / "pcb_route_rate.js"
DRC_FULL_SCRIPT = ROOT / "scripts" / "pcb_drc_full.js"
INA_RULES = ROOT / "rules" / "pcb-rules.ina199.json"
EVIDENCE_DIR = ROOT / "evidence" / "pcb" / "M4"

# M4 首跑参数（M4 计划 §4）：4 个关键网 + skipNets 其余 10 网（INA199 after 板）
KEY_NETS_DEFAULT = ["ADC_IN", "INA_OUT", "SENSE_IN_N", "SENSE_IN_P"]

# P6 逐码门禁口径：默认只拦 error 级新增；warn 码默认只记录不拦（D012 折角即 warn）。
# 若后续要把某 warn 纳入门禁，在此集合里按码加入即可（不传 level 的合成记录按 error 处理）。
BLOCK_WARN_CODES: frozenset[str] = frozenset()
TERMINAL_STATES = ("completed", "failed", "cancelled", "canceled", "error")

# 见证状态名（与 M4 计划 §2 的 STATES 对齐；LOAD/PROPS/BEFORE/EVAL 为编排附加步骤）
STATES = ["OPEN", "GROUP", "START", "POLL", "CANCEL", "COMMIT", "SAVE",
          "VERIFY_DISK", "REVIEW", "ROLLBACK", "EVIDENCE"]


# ---------------------------------------------------------------------------
# 基础小工具
# ---------------------------------------------------------------------------

def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _write_json(path: str | Path, data: Any) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        raise RuntimeError("node 不在 PATH 上：布通率/网表/语义指纹需要 node")
    return exe


def _run_node_json(script: Path, args: list[str], *, timeout: int = 300) -> dict[str, Any]:
    proc = subprocess.run(
        [_node(), str(script)] + [str(a) for a in args],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError("%s failed (rc=%s): %s" % (script.name, proc.returncode, (proc.stderr or "")[-500:]))
    try:
        return json.loads(proc.stdout)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("%s produced non-JSON output: %r" % (script.name, (proc.stdout or "")[:300])) from exc


# ---------------------------------------------------------------------------
# 路径 / 离线度量（走已验收的 CLI）
# ---------------------------------------------------------------------------

def find_pcb(board_dir: str | Path) -> Path:
    """board_dir 可为工程目录（找 pcb/*.epcb2）或直接 .epcb2 路径。"""
    d = Path(board_dir)
    if d.suffix.lower() == ".epcb2" and d.is_file():
        return d
    cands = sorted((d / "pcb").glob("*.epcb2"))
    if not cands:
        raise FileNotFoundError("no pcb/*.epcb2 under %s" % d)
    return cands[0]


def find_project(board_dir: str | Path) -> Path:
    """board_dir 下的 *.eprj3 工程文件（给 bridge.open_project 用）。"""
    d = Path(board_dir)
    cands = sorted(d.glob("*.eprj3"))
    if not cands:
        raise FileNotFoundError("no *.eprj3 under %s" % d)
    return cands[0]


def semantic_fingerprint(pcb_path: str | Path) -> dict[str, Any]:
    """语义指纹 + 焊盘级网表摘要（调 scripts/pcb_pad_netlist.js；离线只读）。"""
    doc = _run_node_json(PAD_NETLIST_SCRIPT, ["--pcb", str(pcb_path)])
    sem = doc.get("semantic") or {}
    st = Path(pcb_path).stat()
    return {
        "semantic_sha256": sem.get("sha256"),
        "counts": sem.get("counts") or {},
        "parts": sem.get("parts") or {},
        "pad_digest": doc.get("digest"),
        "file_sha256": doc.get("pcbSha256"),
        "size": st.st_size,
    }


def pad_netlist(pcb_path: str | Path) -> dict[str, Any]:
    """焊盘级网表（调 scripts/pcb_pad_netlist.js）：摘要 + digest + items。"""
    doc = _run_node_json(PAD_NETLIST_SCRIPT, ["--pcb", str(pcb_path)])
    sem = doc.get("semantic") or {}
    return {
        "schema": doc.get("schema"),
        "digest": doc.get("digest"),
        "counts": doc.get("counts") or {},
        "nets": doc.get("nets") or {},
        "items": doc.get("items") or [],
        "semantic_sha256": sem.get("sha256"),
        "file_sha256": doc.get("pcbSha256"),
        "tier": doc.get("tier"),
    }


def route_rate(pcb_path: str | Path, nets: list[str] | None = None) -> dict[str, Any]:
    """布通率（调 scripts/pcb_route_rate.js；离线只读）。"""
    args = ["--pcb", str(pcb_path)]
    if nets:
        args += ["--nets", ",".join(str(n) for n in nets)]
    return _run_node_json(ROUTE_RATE_SCRIPT, args)


def run_drc_full(pcb_path: str | Path, rules_path: str | Path | None = None, *,
                 placed_only: bool | None = None) -> dict[str, Any]:
    """全量 DRC 明细（调 scripts/pcb_drc_full.js；与 R5 同源，输出全部 code 的 findings）。

    placed_only：True → forced placed-only；False → 强制 routed 规则集（含 D004/D006，
    用于 P6 同口径比较——0 走线的 before 板也按同一规则集评）；None → auto（drc 默认）。
    """
    args = ["--pcb", str(pcb_path)]
    if rules_path:
        args += ["--rules", str(rules_path)]
    if placed_only is True:
        args += ["--mode", "placed-only"]
    elif placed_only is False:
        args += ["--mode", "routed"]
    return _run_node_json(DRC_FULL_SCRIPT, args)


def drc_summary_from_full(full_doc: dict[str, Any] | None) -> dict[str, Any]:
    """从 drc_full 文档（findings）汇总 P6 用的 DRC 计数（同口径比较的 before/after 都用它）。"""
    dr = (full_doc or {}).get("drc") or {}
    findings = dr.get("findings") or []
    counts: dict[str, int] = {}
    levels: dict[str, str] = {}
    for f in findings:
        if not isinstance(f, dict):
            continue
        c = str(f.get("code"))
        counts[c] = counts.get(c, 0) + 1
        # 逐码严重度：P6 门禁区分 error / warn（同一 code 只保留更高严重度）
        lvl = str(f.get("level") or "").lower()
        if lvl:
            if lvl == "error" or c not in levels:
                levels[c] = lvl
    return {
        "schema": "pcb-drc-summary/1",
        "total": len(findings),
        "counts": counts,
        "levels": levels,
        "mode": dr.get("mode"),
        "skipped": dr.get("skipped") or [],
        "errors": dr.get("errors"),
        "warnings": dr.get("warnings"),
        "source": "pcb_drc_full.js (drc.runDrc, same-mode)",
        "tier": "offline-parse",
    }


def props_from_key_nets(board: dict[str, Any], key_nets: list[str] | None = None, *,
                        width: float = 8, priority: int = 50, name: str = "M4_KEY") -> dict[str, Any]:
    """按关键网构造最小 props（不传 layers/pairClasses/extraPairs/gap —— 未实测项不污染首跑）。"""
    nets = [str(n) for n in (board.get("nets") or [])]
    keys = [str(n) for n in (key_nets or KEY_NETS_DEFAULT)]
    missing = [n for n in keys if n not in nets]
    if missing:
        raise ValueError("key_nets not in board nets: %s" % missing)
    skip = [n for n in nets if n not in keys]
    return {
        "optimization": 2,
        "existingPrimitiveMode": "remove",
        "engineConfig": {
            "classes": [{"name": name, "nets": keys, "width": width, "priority": priority}],
            "skipNets": skip,
        },
    }


# ---------------------------------------------------------------------------
# DRC 摘要 / 判定函数（纯函数，风格对齐 pcb_constraints 的护栏）
# ---------------------------------------------------------------------------

def drc_summary(review_doc: dict[str, Any] | None) -> dict[str, Any]:
    """从 review（R1–R5）里抽 DRC 全码计数（`rules.R5.drc_all_codes`）。"""
    rules = (review_doc or {}).get("rules") or {}
    r5 = rules.get("R5") or {}
    codes = r5.get("drc_all_codes")
    if not isinstance(codes, dict):
        codes = r5.get("counts") or {}
    counts = {}
    for k, v in codes.items():
        if isinstance(v, (int, float)):
            counts[str(k)] = int(v)
    return {
        "schema": "pcb-drc-summary/1",
        "total": int(sum(counts.values())),
        "counts": counts,
        "r5_counts": r5.get("counts") or {},
        "r5_status": r5.get("status"),
        "thresholds": r5.get("thresholds"),
        "source": "review.rules.R5.drc_all_codes",
        "tier": "offline-parse",
    }


def _dfm_stats(doc: dict[str, Any] | None) -> dict[str, int]:
    items = (doc or {}).get("items") or []
    summary = (doc or {}).get("summary") or {}
    violations = 0
    for it in items:
        vc = it.get("violations_count") if isinstance(it, dict) else None
        if isinstance(vc, (int, float)):
            violations += int(vc)
    return {
        "total": int(summary.get("total") or len(items)),
        "success": int(summary.get("success") or 0),
        "warning": int(summary.get("warning") or 0),
        "error": int(summary.get("error") or 0),
        "skip": int(summary.get("skip") or 0),
        "violations": violations,
    }


def evaluate_p5(route_rate_doc: dict[str, Any] | None, job_final: dict[str, Any] | None) -> dict[str, Any]:
    """P5：官方 autoRouting 在板上跑通 + 布通率可量化（>0，且目标网全部 present）。

    数据源：离线解析磁盘 `.epcb2` 的 route_rate（不用作业自述的 progress/partial 当布通率）。
    """
    jf = job_final or {}
    state = jf.get("state")
    partial = jf.get("partial")
    doc = route_rate_doc or {}
    totals = doc.get("totals") or {}
    nets = doc.get("nets") or []
    rate = totals.get("rate")
    targets = [n for n in nets if (n.get("required") or 0) > 0]

    reasons: list[str] = []
    if state != "completed":
        reasons.append("job state=%r != completed" % (state,))
    if partial is True:
        reasons.append("partial is True（中间结果不可信，不 commit）")
    if not isinstance(rate, (int, float)):
        reasons.append("布通率不可量化（rate=%r）" % (rate,))
    elif rate <= 0:
        reasons.append("布通率 = 0（无可观测布线）")
    if not targets:
        reasons.append("无 required>0 的目标网（targetNets 缺失）")
    missing = [n.get("net") for n in targets if not n.get("present")]
    if missing:
        reasons.append("目标网无焊盘/缺失: %s" % missing)

    return {"P5": {"passed": not reasons, "detail": {
        "criterion": "autoRouting state=completed 且 partial!=true 且 布通率(离线几何 routed/required)>0 且 目标网全部 present",
        "jobState": state, "partial": partial,
        "rate": rate, "required": totals.get("required"), "routed": totals.get("routed"),
        "unroutedNets": totals.get("unroutedNets"),
        "targets": [{"net": n.get("net"), "pads": n.get("pads"), "required": n.get("required"),
                     "routed": n.get("routed"), "rate": n.get("rate")} for n in targets],
        "reasons": reasons,
        "dataSource": "offline-parse (scripts/pcb_route_rate.js ← drc.pcbGeometry)",
        "tier": "offline-parse",
    }}}


def evaluate_p6(drc_before: dict[str, Any] | None, drc_after: dict[str, Any] | None,
                netlist_before: dict[str, Any] | None, netlist_after: dict[str, Any] | None) -> dict[str, Any]:
    """P6：布线后 DRC 违规数不增、焊盘级网表成员级 diff=0（digest 相等）。"""
    nb = (netlist_before or {}).get("digest")
    na = (netlist_after or {}).get("digest")
    tb = int((drc_before or {}).get("total") or 0)
    ta = int((drc_after or {}).get("total") or 0)
    cb = (drc_before or {}).get("counts") or {}
    ca = (drc_after or {}).get("counts") or {}
    delta = {}
    for code in sorted(set(cb) | set(ca)):
        d = int(ca.get(code, 0)) - int(cb.get(code, 0))
        if d:
            delta[code] = d

    levels_b = (drc_before or {}).get("levels") or {}
    levels_a = (drc_after or {}).get("levels") or {}
    blocking: dict[str, int] = {}
    warn_only: dict[str, int] = {}
    for code, d in delta.items():
        if d <= 0:
            continue
        lvl = str(levels_a.get(code) or levels_b.get(code) or "error").lower()
        if lvl == "error" or code in BLOCK_WARN_CODES:
            blocking[code] = d
        else:
            warn_only[code] = d

    reasons: list[str] = []
    if not (isinstance(nb, str) and isinstance(na, str) and nb and nb == na):
        reasons.append("焊盘级网表 digest 不一致（before != after）")
    # 总数只记录、不单独作为门禁：warn 类增长不拦，error 类增长由 blocking 逐码拦截
    for code, d in sorted(blocking.items()):
        reasons.append("DRC 阻断类 %s 增加 %d 条（不允许用 D004 等降幅抵消）" % (code, d))

    return {"P6": {"passed": not reasons, "detail": {
        "criterion": "焊盘级网表 digest 相等（成员级 diff=0）且 离线 DRC 各 error 码不得新增（warn 默认只记录；before/after 同一 routed 规则集口径）",
        "netlistDigestBefore": nb, "netlistDigestAfter": na,
        "netlistEqual": bool(isinstance(nb, str) and nb == na),
        "drcTotalBefore": tb, "drcTotalAfter": ta,
        "drcDelta": delta,
        "blockingDelta": blocking,
        "warnDelta": warn_only,
        "drcLevelsAfter": levels_a,
        "drcBeforeCodes": cb, "drcAfterCodes": ca,
        "reasons": reasons,
        "tier": "offline-parse",
    }}}


def evaluate_p7(fp_before: dict[str, Any] | None, fp_after: dict[str, Any] | None,
                rollback_record: dict[str, Any] | None) -> dict[str, Any]:
    """P7：失败后 .epcb2 回到 before 指纹（回滚有效）。

    判据：performed 且 rollback_ok 且 语义指纹相等；
    字节级恢复路径（method=="byte-level restore"）额外要求 file_sha256 相等。
    """
    rec = rollback_record or {}
    performed = bool(rec.get("performed"))
    ok = bool(rec.get("rollback_ok"))
    method = rec.get("method")
    sb = (fp_before or {}).get("semantic_sha256")
    sa = (fp_after or {}).get("semantic_sha256")
    fb = (fp_before or {}).get("file_sha256")
    fa = (fp_after or {}).get("file_sha256")

    reasons: list[str] = []
    if not performed:
        reasons.append("未执行回滚（not exercised）")
    if performed and not ok:
        reasons.append("rollback_ok=False")
    if not (sb and sa and sb == sa):
        reasons.append("语义指纹不一致（回滚后 != before）")
    if performed and method == "byte-level restore" and not (fb and fa and fb == fa):
        reasons.append("字节 sha256 不一致（字节级恢复路径要求相等）")

    return {"P7": {"passed": performed and ok and sb == sa
                   and (method != "byte-level restore" or (fb and fa and fb == fa)),
                   "detail": {
                       "criterion": "回滚已执行且 rollback_ok 且 语义指纹==before（字节级路径另要求 file sha256==before）",
                       "performed": performed, "rollbackOk": ok, "method": method,
                       "semanticBefore": sb, "semanticAfter": sa,
                       "fileShaBefore": fb, "fileShaAfter": fa,
                       "reasons": reasons,
                       "tier": "offline-parse",
                   }}}


def evaluate_p10(dfm_before: dict[str, Any] | None, dfm_after: dict[str, Any] | None) -> dict[str, Any]:
    """P10（DFM 硬门）：before/after 25 项结构化 DFM，违规数不增；板材/板厚由代码配置写入证据。"""
    b = _dfm_stats(dfm_before)
    a = _dfm_stats(dfm_after)
    cfg_b = (dfm_before or {}).get("config") or {}
    cfg_a = (dfm_after or {}).get("config") or {}

    reasons: list[str] = []
    for tag, cfg in (("before", cfg_b), ("after", cfg_a)):
        if not cfg.get("material") or cfg.get("thickness_mm") in (None, "") or not cfg.get("smtStandard"):
            reasons.append("%s DFM config 缺 material/thickness_mm/smtStandard" % tag)
    if a["violations"] > b["violations"]:
        reasons.append("DFM 违规数增加：%d → %d" % (b["violations"], a["violations"]))
    if a["error"] > b["error"]:
        reasons.append("DFM error 项增加：%d → %d" % (b["error"], a["error"]))
    if a["warning"] > b["warning"]:
        reasons.append("DFM warning 项增加：%d → %d" % (b["warning"], a["warning"]))

    return {"P10": {"passed": not reasons, "detail": {
        "criterion": "25 项结构化 DFM（18 PCB + 7 SMT）；violations_count 总和与 warning/error 项数不增；config 齐备",
        "before": b, "after": a,
        "configBefore": cfg_b, "configAfter": cfg_a,
        "reasons": reasons,
        "tier": "offline-parse",
    }}}


def negative_control() -> dict[str, Any]:
    """护栏负对照：故意错配必须被拦下（否则判据恒真不可信）。纯合成，不读文件。"""
    cases: list[dict[str, Any]] = []

    def add(cid: str, criterion: str, res: dict[str, Any], note: str,
            *, expected_block: bool = True) -> None:
        node = res[criterion]
        blocked = node.get("passed") is False
        cases.append({
            "id": cid, "criterion": criterion,
            "blocked": blocked,
            "expectedBlock": expected_block,
            "asExpected": blocked == expected_block,
            "reasons": (node.get("detail") or {}).get("reasons"),
            "note": note,
        })

    rr_rate0 = {"totals": {"required": 7, "routed": 0, "rate": 0, "unroutedNets": ["ADC_IN"]},
                "nets": [{"net": "ADC_IN", "present": True, "required": 2, "routed": 0, "rate": 0}]}
    rr_ok = {"totals": {"required": 7, "routed": 7, "rate": 1.0, "unroutedNets": []},
             "nets": [{"net": "ADC_IN", "present": True, "required": 2, "routed": 2, "rate": 1.0}]}
    add("NC_P5_rate0", "P5", evaluate_p5(rr_rate0, {"state": "completed", "partial": False}),
        "placement-only 板 rate=0（无布线）")
    add("NC_P5_partial", "P5", evaluate_p5(rr_ok, {"state": "completed", "partial": True}),
        "job 自述 partial=true（几何不可信）")
    add("NC_P5_failed", "P5", evaluate_p5(rr_ok, {"state": "failed", "partial": False}),
        "job state=failed")

    dig_a = "a" * 64
    dig_b = "b" * 64
    add("NC_P6_netlist_changed", "P6",
        evaluate_p6({"total": 0, "counts": {}}, {"total": 0, "counts": {}},
                    {"digest": dig_a}, {"digest": dig_b}),
        "某焊盘网名被改 → 网表 digest 不一致")
    add("NC_P6_drc_increase", "P6",
        evaluate_p6({"total": 1, "counts": {"D001": 1}, "levels": {"D001": "error"}},
                    {"total": 4, "counts": {"D001": 4}, "levels": {"D001": "error"}},
                    {"digest": dig_a}, {"digest": dig_a}),
        "DRC 违规数从 1 增到 4")
    add("NC_P6_masked_increase", "P6",
        evaluate_p6({"total": 14, "counts": {"D004": 13}, "levels": {"D004": "error"}},
                    {"total": 10, "counts": {"D004": 9, "D001": 1},
                     "levels": {"D004": "error", "D001": "error"}},
                    {"digest": dig_a}, {"digest": dig_a}),
        "D004 降 4 掩盖新增 D001 error（总数净降仍必须拦）")
    add("NC_P6_warn_not_blocking", "P6",
        evaluate_p6({"total": 1, "counts": {"D006": 1}, "levels": {"D006": "warn"}},
                    {"total": 2, "counts": {"D006": 1, "D012": 1},
                     "levels": {"D006": "warn", "D012": "warn"}},
                    {"digest": dig_a}, {"digest": dig_a}),
        "仅 warn 类新增（D012 折角）→ 默认只记录不拦", expected_block=False)

    fp_b = {"semantic_sha256": "x" * 64, "file_sha256": "y" * 64}
    fp_a = {"semantic_sha256": "z" * 64, "file_sha256": "w" * 64}
    add("NC_P7_not_rolled_back", "P7",
        evaluate_p7(fp_b, fp_a, {"performed": True, "rollback_ok": True, "method": "byte-level restore"}),
        "用未回滚的 after 指纹冒充")
    add("NC_P7_not_exercised", "P7",
        evaluate_p7(fp_b, fp_b, {"performed": False, "rollback_ok": False}),
        "未执行回滚")

    cfg = {"material": "FR4", "thickness_mm": 1.6, "smtStandard": "economy"}
    dfm_b = {"config": cfg, "summary": {"total": 25, "success": 25, "warning": 0, "error": 0, "skip": 0},
             "items": [{"violations_count": 0}]}
    dfm_a = {"config": cfg, "summary": {"total": 25, "success": 24, "warning": 0, "error": 1, "skip": 0},
             "items": [{"violations_count": 2}]}
    add("NC_P10_violation_increase", "P10", evaluate_p10(dfm_b, dfm_a),
        "DFM violations_count 0 → 2")

    return {
        "schema": "pcb-negative-control/1",
        "cases": cases,
        "allBlocked": bool(cases) and all(c["blocked"] for c in cases if c.get("expectedBlock", True)),
        "allAsExpected": bool(cases) and all(c["asExpected"] for c in cases),
    }


# ---------------------------------------------------------------------------
# EDA 调用封装（每次一个 invoke；复用 scripts/pcb_autoroute_invoke.js）
# ---------------------------------------------------------------------------

def _invoke(bridge: Any, session: str, action: str, *, log_name: str,
            timeout_ms: int = 180000, **args: Any) -> dict[str, Any]:
    payload = {"action": action}
    payload.update(args)
    return bridge.invoke(session, INVOKE_JS, args=payload, timeout_ms=timeout_ms, log_name=log_name)


def _close(bridge: Any, session: str) -> None:
    if bridge is None or not session:
        return
    try:
        bridge.close_session(session)
    except Exception:  # noqa: BLE001 - 收尾尽力，不掩盖主流程错误
        pass


def open_and_group(bridge: Any, session: str, *, name: str = "M4_ROUTE", log_prefix: str = "m4") -> dict[str, Any]:
    r = _invoke(bridge, session, "begin", log_name="%s_begin.json" % log_prefix, name=name, timeout_ms=120000)
    opened = r.get("open") if isinstance(r.get("open"), dict) else {}
    grp = r.get("group") if isinstance(r.get("group"), dict) else {}
    return {
        "activated": bool(opened.get("activated")),
        "tabId": opened.get("tabId"),
        "pcbName": opened.get("pcbName"),
        "groupId": grp.get("groupId"),
        "groupError": r.get("groupError"),
        "open": opened,
    }


def start_job(bridge: Any, session: str, props: dict[str, Any], *, log_prefix: str = "m4") -> dict[str, Any]:
    r = _invoke(bridge, session, "start", log_name="%s_start.json" % log_prefix, props=props, timeout_ms=180000)
    st = r.get("start") if isinstance(r.get("start"), dict) else {}
    job = st.get("job") if isinstance(st.get("job"), dict) else None
    return {
        "threw": bool(st.get("threw")),
        "jobId": (job or {}).get("jobId") if job else None,
        "error": st.get("error"),
    }


def poll_job(bridge: Any, session: str, job_id: str, *, timeout_ms: int = 600_000,
             interval_ms: int = 3000, log_prefix: str = "m4") -> dict[str, Any]:
    t0 = time.time()
    polls: list[dict[str, Any]] = []
    last: dict[str, Any] | None = None
    timed_out = False
    n = 0
    while True:
        n += 1
        r = _invoke(bridge, session, "status", log_name="%s_status_%02d.json" % (log_prefix, n),
                    jobId=job_id, timeout_ms=60000)
        st = r.get("status") if isinstance(r.get("status"), dict) else None
        last = st
        polls.append({
            "t_ms": int((time.time() - t0) * 1000),
            "state": st.get("state") if st else None,
            "progress": st.get("progress") if st else None,
            "partial": st.get("partial") if st else None,
            "found": r.get("found"),
        })
        if st and st.get("state") in TERMINAL_STATES:
            break
        if (time.time() - t0) * 1000 >= timeout_ms:
            timed_out = True
            break
        time.sleep(interval_ms / 1000.0)

    log_summary = None
    try:
        rf = _invoke(bridge, session, "status", log_name="%s_status_log.json" % log_prefix,
                     jobId=job_id, withLog=True, timeout_ms=60000)
        log_summary = rf.get("logSummary")
        if isinstance(rf.get("status"), dict):
            last = rf.get("status")
    except Exception as exc:  # noqa: BLE001 - 日志只是佐证，失败不致命
        log_summary = {"error": str(exc)[:200]}

    last_d = last if isinstance(last, dict) else {}
    return {
        "jobId": job_id,
        "polls": polls,
        "lastStatus": last,
        "state": last_d.get("state"),
        "partial": last_d.get("partial"),
        "error": last_d.get("error"),
        "timedOut": timed_out,
        "logSummary": log_summary,
    }


def cancel_job(bridge: Any, session: str, job_id: str, *, log_prefix: str = "m4") -> dict[str, Any]:
    r = _invoke(bridge, session, "cancel", log_name="%s_cancel.json" % log_prefix, jobId=job_id, timeout_ms=60000)
    c = r.get("cancel") if isinstance(r.get("cancel"), dict) else {}
    return {"ok": c.get("ok"), "error": r.get("cancelError")}


def commit_group(bridge: Any, session: str, group_id: str, *, log_prefix: str = "m4") -> dict[str, Any]:
    r = _invoke(bridge, session, "commit", log_name="%s_commit.json" % log_prefix, groupId=group_id, timeout_ms=60000)
    c = r.get("commit") if isinstance(r.get("commit"), dict) else {}
    return {"ok": bool(c.get("ok")), "error": r.get("commitError")}


def rollback_command_group(bridge: Any, session: str, group_id: str, *, log_prefix: str = "m4") -> dict[str, Any]:
    """命令组回滚（**辅助记录**：S1 实测会残线，不作 P7 唯一依据）。"""
    r = _invoke(bridge, session, "rollback", log_name="%s_rollback.json" % log_prefix,
                groupId=group_id, timeout_ms=60000)
    rb = r.get("rollback") if isinstance(r.get("rollback"), dict) else {}
    return {"ok": rb.get("ok"), "error": r.get("rollbackError"), "threw": rb.get("threw")}


def save_doc(bridge: Any, session: str, *, log_prefix: str = "m4") -> dict[str, Any]:
    r = _invoke(bridge, session, "save", log_name="%s_save.json" % log_prefix, timeout_ms=60000)
    s = r.get("save") if isinstance(r.get("save"), dict) else {}
    return {"ok": bool(s.get("ok")), "error": r.get("saveError")}


def readback(bridge: Any, session: str, *, log_prefix: str = "m4") -> dict[str, Any]:
    r = _invoke(bridge, session, "readback", log_name="%s_readback.json" % log_prefix, timeout_ms=120000)
    return {"counts": r.get("counts") or {}, "open": r.get("open")}


# ---------------------------------------------------------------------------
# 落盘核验 / 字节级恢复
# ---------------------------------------------------------------------------

def verify_disk(pcb_path: str | Path, before_fp: dict[str, Any], *, online_lines: int | None = None,
                stable_rounds: int = 3, poll_interval_ms: int = 500, timeout_ms: int = 30000) -> dict[str, Any]:
    """磁盘落盘核验：连续 stable_rounds 次读到同一指纹 → stable；tracks 增加 → persisted。

    注意（S1 实测）：在线 readback 计数与离线 tracks 可能不一致（日志 33 vs 在线 30 未查明），
    故 online_lines 只写入 crossCheck 供复核，**不作硬门**。
    """
    path = Path(pcb_path)
    t0 = time.time()
    reads: list[dict[str, Any]] = []
    stable = False
    last_key: tuple[str, int, int] | None = None
    same = 0
    while True:
        try:
            data = path.read_bytes()
            st = path.stat()
        except OSError as exc:
            reads.append({"t_ms": int((time.time() - t0) * 1000), "error": str(exc)[:200]})
        else:
            sha = hashlib.sha256(data).hexdigest()
            key = (sha, st.st_size, int(st.st_mtime_ns))
            reads.append({"t_ms": int((time.time() - t0) * 1000), "sha256": sha,
                          "size": st.st_size, "mtime_ns": int(st.st_mtime_ns)})
            same = same + 1 if key == last_key else 1
            last_key = key
            if same >= stable_rounds:
                stable = True
                break
        if (time.time() - t0) * 1000 >= timeout_ms:
            break
        time.sleep(poll_interval_ms / 1000.0)

    after = semantic_fingerprint(path)
    b_counts = before_fp.get("counts") or {}
    a_counts = after.get("counts") or {}
    b_tracks = int(b_counts.get("tracks") or 0)
    a_tracks = int(a_counts.get("tracks") or 0)
    persisted = bool(stable and a_tracks > b_tracks)
    changed = bool(after.get("file_sha256") != before_fp.get("file_sha256"))
    cross = None
    if online_lines is not None:
        cross = {"onlineLines": online_lines, "offlineTracks": a_tracks,
                 "equal": online_lines == a_tracks}

    return {
        "schema": "pcb-disk-persistence/1",
        "before": {"file_sha256": before_fp.get("file_sha256"), "size": before_fp.get("size"), "tracks": b_tracks},
        "after": {"file_sha256": after.get("file_sha256"), "size": after.get("size"), "tracks": a_tracks},
        "stableReads": reads,
        "stable": stable,
        "changed": changed,
        "persisted": persisted,
        "crossCheck": cross,
    }


def eda_readback_verify(bridge: Any, project_path: str | Path, *,
                        expect_tracks: int | None = None,
                        timeout_ms: int = 90000) -> dict[str, Any]:
    """D1（可选旁证，不影响 P7 硬门）：字节级恢复后另开 EDA 无头会话读回，确认恢复后的工程能
    重新打开、且在线走线/过孔计数回到 before（只读，不改盘）。

    返回 `{schema, attempted, ok, skipped, error, counts, expectTracks}`；
    任何异常 → `skipped=True` 并记 error，不抛给调用方。
    """
    res: dict[str, Any] = {
        "schema": "pcb-eda-readback/1", "generatedAt": _now(),
        "attempted": False, "ok": False, "skipped": False,
        "error": None, "counts": None, "expectTracks": expect_tracks,
    }
    if bridge is None:
        res["skipped"] = True
        res["error"] = "bridge=None（离线/无会话）"
        return res
    res["attempted"] = True
    session = None
    try:
        session = bridge.open_project(project_path)
        r = _invoke(bridge, session, "readback", log_name="m4_rollback_readback.json",
                    timeout_ms=timeout_ms)
        counts = r.get("counts") if isinstance(r, dict) else None
        res["counts"] = counts if isinstance(counts, dict) else None
        lines = (counts or {}).get("lines") if isinstance(counts, dict) else None
        # ok = 能打开 + 读回成功 + （给了 expectTracks 时）走线数与 before 一致
        if isinstance(lines, int):
            if expect_tracks is None:
                res["ok"] = True
            else:
                res["ok"] = (lines == int(expect_tracks))
        else:
            res["error"] = "readback 未返回 counts.lines"
    except Exception as exc:  # noqa: BLE001
        res["error"] = str(exc)[:400]
    finally:
        if session is not None:
            try:
                _close(bridge, session)
            except Exception:  # noqa: BLE001
                pass
    return res


def restore_from_copy(pcb_path: str | Path, before_copy: str | Path) -> dict[str, Any]:
    """字节级恢复（回滚主路径）：把 before 副本覆盖回工作副本，返回 sha 对比。

    前置：调用方已关闭会话（S1：会话打开时覆盖可能被回写）。
    """
    src = Path(before_copy)
    dst = Path(pcb_path)
    before_sha = sha256_file(src)
    shutil.copyfile(src, dst)
    restored_sha = sha256_file(dst)
    return {
        "before_copy_sha256": before_sha,
        "restored_sha256": restored_sha,
        "sha_equal": before_sha == restored_sha,
        "size": dst.stat().st_size,
    }


# ---------------------------------------------------------------------------
# 证据清单 / 报告收尾
# ---------------------------------------------------------------------------

def _write_snapshot_gz(src: Path, dst_gz: Path) -> Path:
    """把板快照压成 .gz 写进证据目录（总计划 §4.4：大文件 .gz；不写/不留未压缩副本）。"""
    import gzip

    dst_gz.parent.mkdir(parents=True, exist_ok=True)
    with Path(src).open("rb") as fi, gzip.open(dst_gz, "wb") as fo:
        shutil.copyfileobj(fi, fo)
    return dst_gz


def _write_manifest(ev: Path) -> Path:
    files = {}
    for p in sorted(ev.iterdir()):
        if not p.is_file() or p.name == "MANIFEST.sha256.json":
            continue
        files[p.name] = {"sha256": sha256_file(p), "size": p.stat().st_size}
    return _write_json(ev / "MANIFEST.sha256.json",
                       {"schema": "pcb-manifest/1", "generatedAt": _now(), "files": files})


def _finalize(ev: Path, verdict: str, states: list[dict[str, Any]], evals: dict[str, Any], *,
              t_start: float, targets: list[str], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "schema": "pcb-run-report/1",
        "runId": ev.name,
        "generatedAt": _now(),
        "verdict": verdict,
        "keyNets": targets,
        "P5": evals.get("P5"),
        "P6": evals.get("P6"),
        "P7": evals.get("P7"),
        "P10": evals.get("P10"),
        "states": states,
        "timingMs": int((time.time() - t_start) * 1000),
    }
    if extra:
        report.update(extra)
    _write_json(ev / "pcb_run_report.json", report)
    _write_manifest(ev)
    return report


def _p7_not_exercised() -> dict[str, Any]:
    return {"P7": {"passed": None, "detail": {
        "status": "not_exercised",
        "reason": "本次运行未进入回滚分支（成功路径）；P7 由失败/强制回滚运行取证",
        "tier": "offline-parse",
    }}}


# ---------------------------------------------------------------------------
# 入口：一次完整运行
# ---------------------------------------------------------------------------

def run_pcb_route(bridge: Any, board_dir: str | Path, constraints: dict[str, Any] | None = None, *,
                  evidence_dir: str | Path, key_nets: list[str] | None = None,
                  timeout_ms: int = 600_000, poll_interval_ms: int = 3000,
                  dry_run: bool = False, rules_path: str | Path | None = None,
                  force_rollback: bool = False, board_id: str | None = None) -> dict[str, Any]:
    """M4 一次完整运行：离线 before → EDA 布线 → 落盘核验 → 离线 after → 判 P5/P6/P10 → 回滚/提交。

    返回 `pcb_run_report.json` 的内容（同时写 evidence_dir）。
    verdict ∈ {"COMMIT", "ROLLBACK", "ABORTED", "DRY_RUN"}。
    """
    t_start = time.time()
    rd = Path(rules_path) if rules_path else INA_RULES
    ev = Path(evidence_dir)
    ev.mkdir(parents=True, exist_ok=True)
    pcb_path = find_pcb(board_dir)
    targets = [str(n) for n in (key_nets or KEY_NETS_DEFAULT)]
    states: list[dict[str, Any]] = []

    def mark(name: str, ok: bool, **detail: Any) -> None:
        e: dict[str, Any] = {"state": name, "ok": bool(ok), "t_ms": int((time.time() - t_start) * 1000)}
        e.update(detail)
        states.append(e)

    # 1) LOAD：语义指纹 + before 副本（临时目录，供回滚用）+ 证据目录的 before.epcb2.gz
    import tempfile

    before_fp = semantic_fingerprint(pcb_path)
    tmp_dir = Path(tempfile.mkdtemp(prefix="pcb-m4-"))

    def _drop_tmp() -> None:
        """每次运行用完即删 before 副本临时目录（评审 A3：此前从不清理）。"""
        shutil.rmtree(tmp_dir, ignore_errors=True)

    before_copy = tmp_dir / "before.epcb2"
    shutil.copyfile(pcb_path, before_copy)
    _write_snapshot_gz(pcb_path, ev / "before.epcb2.gz")
    mark("LOAD", True, pcb=pcb_path.name, tracks=(before_fp.get("counts") or {}).get("tracks"))

    # 2) PROPS：constraints=None → 按 key_nets 构造最小 props；否则走 translate
    board = load_board_summary(pcb_path, board_id=board_id, rules_path=rd)
    if constraints is None:
        props = props_from_key_nets(board, targets)
        translation: dict[str, Any] = {
            "schema": "pcb-translation/1", "source": "key_nets", "boardId": board.get("board_id"),
            "props": props,
            "warnings": ["constraints=None：按 key_nets 构造最小 props（未走 LLM/翻译链）"],
        }
    else:
        tr = pcb_translate.translate(constraints, board)
        props = tr["props"]
        translation = {
            "schema": "pcb-translation/1", "source": "constraints", "boardId": board.get("board_id"),
            "props": props,
            "warnings": tr.get("warnings") or [], "skipped": tr.get("skipped") or [],
            "counts": tr.get("counts") or {},
        }
    _write_json(ev / "props.json", props)
    _write_json(ev / "translation.json", translation)
    mark("PROPS", True,
         classes=len((props.get("engineConfig") or {}).get("classes") or []),
         skipNets=len((props.get("engineConfig") or {}).get("skipNets") or []))

    if dry_run:
        _drop_tmp()
        mark("CLEANUP", True)
        report = _finalize(ev, "DRY_RUN", states,
                           {"P5": None, "P6": None, "P7": None, "P10": None},
                           t_start=t_start, targets=targets,
                           extra={"dryRun": True, "props": props})
        return report

    # 3) BEFORE（离线）
    before_netlist = pad_netlist(pcb_path)
    before_rate = route_rate(pcb_path, targets)
    before_review = pv.run_review(pcb_path, rd, out=ev / "review_before.json")
    # P6 同口径比较：0 走线的 before 板也按 routed 规则集评（含 D004/D006），与 after 可比
    before_drc_full = run_drc_full(pcb_path, rd, placed_only=False)
    before_drc = drc_summary_from_full(before_drc_full)
    before_dfm = pv.run_dfm(pcb_path, out=ev / "dfm_before.json")
    _write_json(ev / "netlist_before.json", before_netlist)
    _write_json(ev / "route_rate_before.json", before_rate)
    _write_json(ev / "drc_before.json", before_drc)
    _write_json(ev / "drc_before_full.json", before_drc_full)
    mark("BEFORE", True, drcTotal=before_drc.get("total"),
         dfmViolations=_dfm_stats(before_dfm)["violations"])

    # --- EDA 流程 ---
    session: str | None = None
    group_id: str | None = None
    committed = False
    job_id: str | None = None
    sj: dict[str, Any] | None = None
    pj: dict[str, Any] | None = None
    geometry_discarded = False
    failed_reason: str | None = None
    cg_aux: dict[str, Any] | None = None
    disk: dict[str, Any] | None = None
    evals: dict[str, Any] = {"P5": None, "P6": None, "P7": None, "P10": None}

    try:
        session = bridge.open_project(find_project(board_dir))
        og = open_and_group(bridge, session, name="M4_ROUTE", log_prefix="m4")
        if not og.get("activated"):
            mark("OPEN", False, reason="not_activated")
            _drop_tmp()
            mark("CLEANUP", True)
            return _finalize(ev, "ABORTED", states, evals, t_start=t_start, targets=targets,
                             extra={"reason": "not_activated", "props": props})
        group_id = og.get("groupId")
        mark("OPEN", True, tabId=og.get("tabId"))
        mark("GROUP", bool(group_id), groupId=group_id, error=og.get("groupError"))

        sj = start_job(bridge, session, props, log_prefix="m4")
        job_id = sj.get("jobId")
        if sj.get("threw") or not job_id:
            mark("START", False, error=sj.get("error"))
            failed_reason = "start_failed"
        else:
            mark("START", True, jobId=job_id)
            pj = poll_job(bridge, session, job_id, timeout_ms=timeout_ms,
                          interval_ms=poll_interval_ms, log_prefix="m4")
            mark("POLL", not pj.get("timedOut"), jobState=pj.get("state"),
                 partial=pj.get("partial"), polls=len(pj.get("polls") or []),
                 timedOut=pj.get("timedOut"))
            _write_json(ev / "job_log.json", {
                "schema": "pcb-job-log/1", "jobId": job_id,
                "polls": pj.get("polls") or [], "logSummary": pj.get("logSummary"),
                "lastStatus": pj.get("lastStatus"), "timedOut": pj.get("timedOut"),
            })
            if pj.get("timedOut"):
                cj = cancel_job(bridge, session, job_id, log_prefix="m4")
                geometry_discarded = True
                mark("CANCEL", bool(cj.get("ok")), jobId=job_id)
                failed_reason = "timeout_cancelled"
            elif pj.get("state") != "completed":
                failed_reason = "job_state:%s" % pj.get("state")
            elif pj.get("partial") is True:
                failed_reason = "partial_true"
            else:
                if group_id:
                    cg = commit_group(bridge, session, group_id, log_prefix="m4")
                    committed = bool(cg.get("ok"))
                    mark("COMMIT", committed, groupId=group_id, error=cg.get("error"))
                    if not committed:
                        failed_reason = "commit_failed"
                else:
                    mark("COMMIT", False, reason="no_group")
                    failed_reason = "no_group"

        _write_json(ev / "route_result.json", {
            "schema": "pcb-route-result/1", "props": props, "groupId": group_id,
            "jobId": job_id,
            "start": {"threw": bool(sj.get("threw")), "error": sj.get("error")},
            "state": pj.get("state") if pj else None,
            "partial": pj.get("partial") if pj else None,
            "timedOut": pj.get("timedOut") if pj else None,
            "geometryDiscarded": geometry_discarded,
            "committed": committed,
        })

        # SAVE + VERIFY_DISK（仅在尚未失败时）
        if failed_reason is None:
            sv = save_doc(bridge, session, log_prefix="m4")
            mark("SAVE", bool(sv.get("ok")), error=sv.get("error"))
            if not sv.get("ok"):
                failed_reason = "save_failed"
            else:
                rb = readback(bridge, session, log_prefix="m4")
                online_lines = (rb.get("counts") or {}).get("lines")
                _close(bridge, session)
                session = None
                disk = verify_disk(pcb_path, before_fp, online_lines=online_lines)
                _write_json(ev / "disk_persistence.json", disk)
                mark("VERIFY_DISK", bool(disk.get("persisted")), stable=disk.get("stable"),
                     persisted=disk.get("persisted"))
                if not disk.get("persisted"):
                    failed_reason = "not_persisted"

        # REVIEW（离线 after）+ EVAL（仅在尚未失败时）
        if failed_reason is None:
            after_rate = route_rate(pcb_path, targets)
            after_netlist = pad_netlist(pcb_path)
            after_review = pv.run_review(pcb_path, rd, out=ev / "review_after.json")
            after_drc_full = run_drc_full(pcb_path, rd)
            after_drc = drc_summary_from_full(after_drc_full)
            after_dfm = pv.run_dfm(pcb_path, out=ev / "dfm_after.json")
            # 布线后板快照（回滚前留档：P6 争议需能复核几何；直接写 .gz）
            _write_snapshot_gz(pcb_path, ev / "after.epcb2.gz")
            _write_json(ev / "netlist_after.json", after_netlist)
            _write_json(ev / "route_rate_after.json", after_rate)
            _write_json(ev / "drc_after.json", after_drc)
            _write_json(ev / "drc_after_full.json", after_drc_full)
            mark("REVIEW", True, rate=(after_rate.get("totals") or {}).get("rate"),
                 drcTotal=after_drc.get("total"),
                 tracks=(after_netlist.get("semantic_sha256") is not None))

            job_final = {"state": pj.get("state") if pj else None,
                         "partial": pj.get("partial") if pj else None,
                         "jobId": job_id}
            evals.update(evaluate_p5(after_rate, job_final))
            evals.update(evaluate_p6(before_drc, after_drc, before_netlist, after_netlist))
            evals.update(evaluate_p10(before_dfm, after_dfm))
            mark("EVAL", True, P5=evals["P5"]["passed"], P6=evals["P6"]["passed"],
                 P10=evals["P10"]["passed"])
            if not (evals["P5"]["passed"] and evals["P6"]["passed"] and evals["P10"]["passed"]):
                failed_reason = "guard_failed"

        # 失败 / 强制回滚：命令组回滚仅在会话仍打开且未提交时可用（辅助记录）。
        # SAVE/VERIFY_DISK 已在此前关闭会话，故本路径 cg_aux 恒 None；
        # 主路径字节级恢复本就要求会话已关，属预期，不影响 P7。
        if failed_reason is not None or force_rollback:
            if session is not None and group_id and not committed:
                cg_aux = rollback_command_group(bridge, session, group_id, log_prefix="m4")
    finally:
        if session is not None:
            _close(bridge, session)
            session = None

    # --- DECIDE ---
    if failed_reason is None and not force_rollback:
        # 成功路径：COMMIT；P7 未触发
        _write_json(ev / "rollback.json", {
            "schema": "pcb-rollback/1", "generatedAt": _now(), "performed": False,
            "note": "成功路径未触发回滚；P7 由强制回滚运行（force_rollback=True）取证",
        })
        evals.update(_p7_not_exercised())
        mark("EVIDENCE", True)
        _drop_tmp()
        mark("CLEANUP", True)
        return _finalize(ev, "COMMIT", states, evals, t_start=t_start, targets=targets,
                         extra={"props": props, "diskPersistence": disk})

    # 回滚（主路径 = 字节级恢复：会话已关）
    if evals.get("P5") is None:
        # 失败发生在 EVAL 之前（start 抛错 / 超时 / partial / commit / save）：用 before 布通率 + 作业终态补判 P5
        evals["P5"] = evaluate_p5(before_rate, {
            "state": (pj or {}).get("state"),
            "partial": (pj or {}).get("partial"),
        })["P5"]
    trigger = failed_reason if failed_reason is not None else "forced"
    rr = restore_from_copy(pcb_path, before_copy)
    fp_after = semantic_fingerprint(pcb_path)
    rec: dict[str, Any] = {
        "schema": "pcb-rollback/1",
        "generatedAt": _now(),
        "performed": True,
        "trigger": trigger,
        "forced": bool(force_rollback and failed_reason is None),
        "method": "byte-level restore",
        "commandGroup": cg_aux,
        "restore": rr,
        "before_sha256": before_fp.get("file_sha256"),
        "restored_sha256": fp_after.get("file_sha256"),
        "semantic_before": before_fp.get("semantic_sha256"),
        "semantic_after": fp_after.get("semantic_sha256"),
        "sha_equal": before_fp.get("file_sha256") == fp_after.get("file_sha256"),
        "semantic_equal": before_fp.get("semantic_sha256") == fp_after.get("semantic_sha256"),
    }
    rec["rollback_ok"] = bool(rec["sha_equal"] and rec["semantic_equal"])
    evals.update(evaluate_p7(before_fp, fp_after, rec))
    # D1 可选旁证：恢复后另开会话读回（失败记 skipped，不改变 P7 结论）
    try:
        project_path = find_project(board_dir)
        rb_verify = eda_readback_verify(
            bridge, project_path,
            expect_tracks=(before_fp.get("counts") or {}).get("tracks"))
    except Exception as exc:  # noqa: BLE001
        rb_verify = {"schema": "pcb-eda-readback/1", "attempted": False, "ok": False,
                     "skipped": True, "error": str(exc)[:300], "counts": None}
    _write_json(ev / "eda_readback.json", rb_verify)
    rec["edaReadback"] = {"ok": bool(rb_verify.get("ok")),
                          "skipped": bool(rb_verify.get("skipped")),
                          "attempted": bool(rb_verify.get("attempted")),
                          "counts": rb_verify.get("counts")}
    _write_json(ev / "rollback.json", rec)
    mark("ROLLBACK", bool(rec["rollback_ok"]), trigger=trigger, forced=rec["forced"])
    mark("EVIDENCE", True)
    _drop_tmp()
    mark("CLEANUP", True)
    return _finalize(ev, "ROLLBACK", states, evals, t_start=t_start, targets=targets,
                     extra={"props": props, "reason": failed_reason,
                            "forcedRollback": rec["forced"], "diskPersistence": disk})
