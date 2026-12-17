# -*- coding: utf-8 -*-
"""M5 制造数据校验（P8 四级一致性 L1–L4）：纯 Python 离线解析，不复调 EDA 判据。

设计口径（M5 计划 Phase C + 评审决策 B）：
- **L1 网表一致性**：在线 `getNetlist()` 的 (位号, 引脚, 网络) 集合 == 离线 `.epcb2` 焊盘网表
  （`scripts/pcb_pad_netlist.js` 的 items）；网表 / BOM / PnP 三方位号集合一致。
- **L2 Gerber 层**：Gerber zip 内文件 ↔ `getAllLayers()` 启用层映射一一对应（期望层齐备、
  无额外层）；每个文件头 `G04 Layer: <name>` 与扩展名映射一致；必需层不得为空。
  注：本机 EDA Pro 4.1.128 导出的 Gerber **不含 `%TF.FileFunction`** 标记，层识别用
  「文件头 G04 Layer + 扩展名」双查（两者互相校验）。
- **L3 钻孔一致性**：Excellon 钻孔文件 PTH 孔数 == EDA 过孔数 + 离线 THT 焊盘孔数
  （按孔径 mm 3 位小数逐档、按孔数两重比对）；PnP 的 THT 引脚数仅作**旁证**（决策 B：
  第三源标 `auxiliary_skip`，不作硬门）。
- **L4 BOM / PnP**：BOM 位号集合 == PnP 位号集合 == 网表位号集合；BOM `Quantity` 合计 ==
  PnP 行数；PnP 坐标可解析；同一位号的封装名在 BOM / PnP / 网表三方一致。

所有函数返回普通 dict（可直接落 JSON）；`evaluate_all` 汇总为 `manufacture_consistency.json`
（schema `pcb-mfg-consistency/1`）；`negative_control()` 用合成破坏样本验证每条规则「非恒真」。
"""
from __future__ import annotations

import csv
import io
import json
import re
import time
import zipfile
from collections import Counter
from typing import Any

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# 扩展名 → EDA 层 id（JLC/Protel 风格扩展名）
GERBER_EXT_TO_LAYER = {
    ".gtl": 1, ".gbl": 2, ".gto": 3, ".gbo": 4, ".gts": 5, ".gbs": 6,
    ".gtp": 7, ".gbp": 8, ".gta": 9, ".gba": 10, ".gko": 11, ".gm1": 11,
    ".gdd": 56,
}
# 文件头 G04 Layer: <name> → 层 id（与 getAllLayers().name 对应）
HEADER_LAYER_TO_ID = {
    "TopLayer": 1, "BottomLayer": 2, "TopSilkscreenLayer": 3,
    "BottomSilkscreenLayer": 4, "TopSolderMaskLayer": 5, "BottomSolderMaskLayer": 6,
    "TopPasteMaskLayer": 7, "BottomPasteMaskLayer": 8,
    "BoardOutlineLayer": 11, "DrillDrawingLayer": 56,
}
GERBER_PROD_LAYERS = (1, 2, 3, 4, 5, 6, 7, 8, 11)  # 会产出 Gerber 的启用层（9/10 装配层不出）
OPTIONAL_LAYERS = (56,)  # 钻孔图（GDD）可选，出现时须非空
COPPER_LAYERS = (1, 2)
OUTLINE_LAYER = 11
PASTE_TOP, PASTE_BOTTOM = 7, 8
ENABLED_LAYER_STATUS = 1

MIL_TO_MM = 0.0254
DEFAULT_CONFIG = {"material": "FR4", "thickness_mm": 1.6, "layerCount": 2}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _clean(v: Any) -> str:
    if v is None:
        return ""
    return str(v).strip().strip('"')


def _to_float_mm(v: Any) -> float | None:
    """解析 "15.748mm" / "0" 这类数值（PnP 坐标与旋转角）。"""
    if v is None:
        return None
    s = _clean(v)
    if not s:
        return None
    if s.lower().endswith("mm"):
        s = s[:-2]
    try:
        return float(s)
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# 解析器：Gerber zip / Excellon / BOM / PnP / 在线网表 / 离线焊盘网表
# ---------------------------------------------------------------------------

_RE_LAYER_HDR = re.compile(r"G04\s+Layer:\s*([A-Za-z0-9_]+)\*")
_RE_D01 = re.compile(r"D01\*")
_RE_D03 = re.compile(r"D03\*")
_RE_COPPER_AREAS = re.compile(r"Copper Areas:\s*(\d+)")


def parse_gerber_zip(data: bytes) -> dict[str, Any]:
    """解析 EDA 导出的 gerber zip（含 .DRL）→ 层文件清单 + 钻孔解析结果。"""
    zf = zipfile.ZipFile(io.BytesIO(data))
    gerbers: list[dict[str, Any]] = []
    drills: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for name in zf.namelist():
        if name.endswith("/"):
            continue
        info = zf.getinfo(name)
        low = name.lower()
        ext = "." + low.rsplit(".", 1)[-1] if "." in low else ""
        raw = zf.read(name)
        if ext in (".drl", ".xln", ".exc", ".drill"):
            text = raw.decode("utf-8", "replace")
            d = parse_excellon(text)
            d["name"] = name
            d["bytes"] = info.file_size
            drills.append(d)
        elif ext in GERBER_EXT_TO_LAYER:
            text = raw.decode("utf-8", "replace")
            m = _RE_LAYER_HDR.search(text)
            hdr_name = m.group(1) if m else None
            d03 = len(_RE_D03.findall(text))
            d01 = len(_RE_D01.findall(text))
            ca = _RE_COPPER_AREAS.search(text)
            gerbers.append({
                "name": name,
                "ext": ext,
                "layerId": GERBER_EXT_TO_LAYER[ext],
                "headerLayer": hdr_name,
                "headerLayerId": HEADER_LAYER_TO_ID.get(hdr_name) if hdr_name else None,
                "bytes": info.file_size,
                "draws": d01,
                "flashes": d03,
                "hasContent": bool(d01 or d03),
                "hasEnd": "M02*" in text,
                "copperAreas": int(ca.group(1)) if ca else None,
            })
        else:
            others.append({"name": name, "bytes": info.file_size})
    return {
        "schema": "pcb-gerber-zip/1",
        "archiveEntries": len(zf.namelist()),
        "gerbers": gerbers,
        "drills": drills,
        "others": others,
    }


_RE_TOOL_DEF = re.compile(r"^T(\d+)C([0-9.]+)$")
_RE_TOOL_SEL = re.compile(r"^T(\d+)$")
_RE_XY = re.compile(r"^X(-?[0-9.]+)Y(-?[0-9.]+)")


def parse_excellon(text: str) -> dict[str, Any]:
    """极简 Excellon 解析：头注释（PLATED/层名）+ 刀具表 + 孔坐标/计数。"""
    plated: bool | None = None
    layer: str | None = None
    tools: dict[str, float] = {}
    tool_counts: dict[str, int] = {}
    holes: list[dict[str, Any]] = []
    current: str | None = None
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith(";TYPE="):
            v = s.split("=", 1)[1].strip().upper()
            plated = "NON" not in v
            continue
        if s.startswith(";Layer:"):
            layer = s.split(":", 1)[1].strip()
            continue
        if s.startswith(";"):
            continue
        m = _RE_TOOL_DEF.match(s)
        if m:
            tools["T" + m.group(1)] = float(m.group(2))
            continue
        m = _RE_TOOL_SEL.match(s)
        if m:
            current = "T" + m.group(1)
            continue
        m = _RE_XY.match(s)
        if m and current:
            holes.append({"tool": current, "x": float(m.group(1)), "y": float(m.group(2))})
            tool_counts[current] = tool_counts.get(current, 0) + 1
            continue
        # G05 / G90 / M48 / M30 / % 等忽略
    by_diam: dict[str, int] = {}
    for t, cnt in tool_counts.items():
        key = "%.3f" % round(float(tools.get(t, 0.0)), 3)
        by_diam[key] = by_diam.get(key, 0) + cnt
    hole_list = [{"x": h["x"], "y": h["y"],
                  "dMm": round(float(tools.get(h["tool"], 0.0)), 3)} for h in holes]
    return {
        "plated": plated,
        "layer": layer,
        "tools": tools,
        "toolCounts": dict(tool_counts),
        "holeCount": len(holes),
        "byDiameterMm": by_diam,
        "holes": holes,
        "holeList": hole_list,
    }


def parse_bom_csv(text: str) -> dict[str, Any]:
    """EasyEDA 导出的 BOM（TSV：No. Quantity Comment Designator Footprint ...）。"""
    rows = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
    items: list[dict[str, Any]] = []
    refs: list[str] = []
    qty_sum = 0
    fp_by_ref: dict[str, str] = {}
    for r in rows:
        des = [x.strip() for x in str(r.get("Designator") or "").split(",") if x.strip()]
        try:
            qty = int(str(r.get("Quantity") or "0").strip())
        except Exception:  # noqa: BLE001
            qty = 0
        fp = _clean(r.get("Footprint"))
        qty_sum += qty
        for d in des:
            refs.append(d)
            fp_by_ref[d] = fp
        items.append({"no": _clean(r.get("No.")), "quantity": qty, "designators": des,
                      "comment": _clean(r.get("Comment")), "footprint": fp})
    dups = sorted(k for k, c in Counter(refs).items() if c > 1)
    return {
        "schema": "pcb-bom/1",
        "rowCount": len(items),
        "refCount": len(refs),
        "refs": sorted(refs),
        "uniqueRefs": sorted(set(refs)),
        "duplicateRefs": dups,
        "qtySum": qty_sum,
        "rowsWithQtyMismatch": [it for it in items if it["quantity"] != len(it["designators"])],
        "footprintByRef": fp_by_ref,
        "items": items,
    }


def parse_pnp_csv(text: str) -> dict[str, Any]:
    """EasyEDA 导出的 Pick&Place（TSV，字段带双引号：Designator ... Mid X/Y ... SMD ...）。"""
    rows = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
    items: list[dict[str, Any]] = []
    refs: list[str] = []
    smd_yes = smd_no = smd_no_pins = 0
    layer_counts: dict[str, int] = {}
    all_coords = True
    fp_by_ref: dict[str, str] = {}
    for r in rows:
        ref = _clean(r.get("Designator"))
        if not ref:
            continue
        smd = _clean(r.get("SMD"))
        layer = _clean(r.get("Layer"))
        try:
            pins_n = int(_clean(r.get("Pins")) or "0")
        except Exception:  # noqa: BLE001
            pins_n = 0
        mx = _to_float_mm(r.get("Mid X"))
        my = _to_float_mm(r.get("Mid Y"))
        if mx is None or my is None:
            all_coords = False
        fp = _clean(r.get("Footprint")) or _clean(r.get("Device"))
        refs.append(ref)
        layer_counts[layer] = layer_counts.get(layer, 0) + 1
        if smd.upper() == "YES":
            smd_yes += 1
        elif smd.upper() == "NO":
            smd_no += 1
            smd_no_pins += pins_n
        fp_by_ref[ref] = fp
        items.append({"ref": ref, "footprint": fp, "layer": layer, "smd": smd, "pins": pins_n,
                      "midXmm": mx, "midYmm": my,
                      "rotationDeg": _to_float_mm(r.get("Rotation"))})
    dups = sorted(k for k, c in Counter(refs).items() if c > 1)
    return {
        "schema": "pcb-pnp/1",
        "rowCount": len(items),
        "refs": sorted(refs),
        "uniqueRefs": sorted(set(refs)),
        "duplicateRefs": dups,
        "smdYes": smd_yes,
        "smdNo": smd_no,
        "smdNoPinsSum": smd_no_pins,
        "layerCounts": layer_counts,
        "allCoordsParse": all_coords,
        "footprintByRef": fp_by_ref,
        "items": items,
    }


def parse_online_netlist(text_or_doc: str | dict[str, Any]) -> dict[str, Any]:
    """在线 pcb_Net.getNetlist()（EasyEDA Pro netlist 2.0.0 JSON 字符串）→ 摘要。"""
    doc: dict[str, Any]
    if isinstance(text_or_doc, str):
        doc = json.loads(text_or_doc)
    else:
        doc = text_or_doc or {}
    comps = doc.get("components") or {}
    pin_set: set[tuple[str, str, str]] = set()
    refs: list[str] = []
    fp_by_ref: dict[str, str] = {}
    for _cid, c in comps.items():
        if not isinstance(c, dict):
            continue
        props = c.get("props") or {}
        ref = str(props.get("Designator") or "").strip()
        if not ref:
            continue
        refs.append(ref)
        fp_by_ref[ref] = str(props.get("FootprintName") or props.get("Name") or "").strip()
        pinmap = c.get("pinInfoMap") or {}
        if isinstance(pinmap, dict):
            for pn, info in pinmap.items():
                info = info or {}
                num = str(info.get("number") if info.get("number") is not None else pn)
                pin_set.add((ref, num, str(info.get("net") or "")))
        elif isinstance(pinmap, list):
            for info in pinmap:
                info = info or {}
                pin_set.add((ref, str(info.get("number")), str(info.get("net") or "")))
    pins = sorted(pin_set)
    nets = sorted({n for _, _, n in pins if n})
    return {
        "schema": "pcb-online-netlist/1",
        "version": doc.get("version"),
        "componentCount": len(refs),
        "refs": sorted(refs),
        "pinCount": len(pins),
        "pins": [list(x) for x in pins],
        "netCount": len(nets),
        "nets": nets,
        "unconnectedPins": sum(1 for _, _, n in pins if not n),
        "footprintByRef": fp_by_ref,
    }


def offline_pins(pad_netlist_doc: dict[str, Any]) -> set[tuple[str, str, str]]:
    """离线 `pcb_pad_netlist.js` 的 items → (ref, num, net) 集合。"""
    out: set[tuple[str, str, str]] = set()
    for it in (pad_netlist_doc.get("items") or []):
        out.add((str(it.get("ref", "")), str(it.get("num", "")), str(it.get("net") or "")))
    return out


# ---------------------------------------------------------------------------
# L1–L4
# ---------------------------------------------------------------------------

def evaluate_l1(online_nl: dict[str, Any], offline_nl: dict[str, Any],
                bom: dict[str, Any], pnp: dict[str, Any]) -> dict[str, Any]:
    online = {tuple(x) for x in (online_nl.get("pins") or [])}
    offline = offline_pins(offline_nl)
    only_online = sorted(online - offline)
    only_offline = sorted(offline - online)
    pins_equal = not only_online and not only_offline
    pad_count = (offline_nl.get("counts") or {}).get("pads")
    counts_ok = pad_count is None or online_nl.get("pinCount") == pad_count

    refs_nl = set(online_nl.get("refs") or [])
    refs_bom = set(bom.get("uniqueRefs") or [])
    refs_pnp = set(pnp.get("refs") or [])
    refs_ok = refs_nl == refs_bom == refs_pnp

    reasons: list[str] = []
    if not pins_equal:
        reasons.append("在线网表与离线焊盘网表的 (位号,引脚,网络) 集合不一致：仅在线 %d 项 / 仅离线 %d 项"
                       % (len(only_online), len(only_offline)))
    if not counts_ok:
        reasons.append("引脚数不一致：在线 %s vs 离线焊盘 %s" % (online_nl.get("pinCount"), pad_count))
    if not refs_ok:
        reasons.append("位号集合不一致：网表 %d / BOM %d / PnP %d"
                       % (len(refs_nl), len(refs_bom), len(refs_pnp)))

    return {"L1": {"passed": bool(pins_equal and counts_ok and refs_ok), "detail": {
        "criterion": "在线 getNetlist() 的 (位号,引脚,网络) 集合 == 离线焊盘网表；网表/BOM/PnP 位号集合一致",
        "onlinePins": len(online), "offlinePins": len(offline),
        "pinsEqual": pins_equal,
        "onlyOnline": [list(x) for x in only_online[:10]],
        "onlyOffline": [list(x) for x in only_offline[:10]],
        "countsConsistent": counts_ok,
        "refsEqual": refs_ok,
        "refCounts": {"online": len(refs_nl), "bom": len(refs_bom), "pnp": len(refs_pnp)},
        "netCount": online_nl.get("netCount"),
        "offlineDigest": offline_nl.get("digest"),
        "reasons": reasons,
        "tier": "offline-parse+eda-export",
    }}}


def _enabled_layers(layers_doc: Any) -> set[int]:
    layers = layers_doc.get("layers") if isinstance(layers_doc, dict) else layers_doc
    out: set[int] = set()
    for l in layers or []:
        if not isinstance(l, dict):
            continue
        try:
            lid = int(l.get("id"))
            st = int(l.get("layerStatus"))
        except Exception:  # noqa: BLE001
            continue
        if st == ENABLED_LAYER_STATUS:
            out.add(lid)
    return out


def evaluate_l2(gerber: dict[str, Any], layers_doc: Any, offline_facts: dict[str, Any]) -> dict[str, Any]:
    layers = layers_doc.get("layers") if isinstance(layers_doc, dict) else layers_doc
    enabled = _enabled_layers(layers or [])
    gerbers = gerber.get("gerbers") or []
    present: dict[int, list[dict[str, Any]]] = {}
    for f in gerbers:
        try:
            lid = int(f.get("layerId"))
        except Exception:  # noqa: BLE001
            continue
        present.setdefault(lid, []).append(f)
    present_ids = set(present)

    facts = offline_facts or {}
    pads_by_layer = facts.get("padsByLayer") or {}
    smd_by_layer = facts.get("smdByLayer") or {}
    n_l1 = int(pads_by_layer.get("1", 0) or 0)
    n_l2 = int(pads_by_layer.get("2", 0) or 0)
    n_l12 = int(pads_by_layer.get("12", 0) or 0)
    has_top = (n_l1 + n_l12) > 0          # 顶层有铜（含 THT）
    has_bottom = (n_l2 + n_l12) > 0       # 底层有铜（含 THT）
    has_top_smd = bool(smd_by_layer.get("1") or 0)
    has_bottom_smd = bool(smd_by_layer.get("2") or 0)
    # 丝印内容按“该面有元件”判：表贴按面算；THT 元件按顶层算（通孔焊盘 layer=12 不代表有底层元件）
    has_top_comp = has_top_smd or n_l12 > 0
    has_bottom_comp = has_bottom_smd

    expected: set[int] = set()
    for lid in GERBER_PROD_LAYERS:
        if lid not in enabled:
            continue
        if lid == PASTE_TOP and not has_top_smd:
            continue
        if lid == PASTE_BOTTOM and not has_bottom_smd:
            continue
        expected.add(lid)

    missing = sorted(expected - present_ids)
    extra = sorted(present_ids - expected - set(OPTIONAL_LAYERS))

    def needs_content(lid: int) -> bool:
        if lid in (1, 2, OUTLINE_LAYER):
            return True
        if lid == 3:
            return has_top_comp
        if lid == 4:
            return has_bottom_comp
        if lid == 5:
            return has_top
        if lid == 6:
            return has_bottom
        if lid == 7:
            return has_top_smd
        if lid == 8:
            return has_bottom_smd
        if lid == 56:
            return True
        return False

    empty = []
    header_mismatch = []
    for lid in sorted(present_ids):
        for f in present[lid]:
            if needs_content(lid) and not f.get("hasContent"):
                empty.append(f.get("name") or str(lid))
            if f.get("headerLayerId") != lid:
                header_mismatch.append({"file": f.get("name"), "layerId": lid,
                                        "headerLayer": f.get("headerLayer"),
                                        "headerLayerId": f.get("headerLayerId")})
    outline_ok = any(int(f.get("draws") or 0) >= 3 for f in present.get(OUTLINE_LAYER, []))

    reasons: list[str] = []
    if missing:
        reasons.append("缺少期望的 Gerber 层：%s" % missing)
    if extra:
        reasons.append("出现非期望的 Gerber 层：%s" % extra)
    if empty:
        reasons.append("必需层为空：%s" % empty)
    if header_mismatch:
        reasons.append("G04 Layer 头与扩展名不一致：%s" % [m["file"] for m in header_mismatch])
    if not outline_ok:
        reasons.append("板框层(GKO)缺失或线段不足")

    return {"L2": {"passed": not reasons, "detail": {
        "criterion": "Gerber 文件层集合 ↔ 启用层一一对应；G04 Layer 头与扩展名一致；必需层非空"
                     "（本机导出无 %TF.FileFunction，用 G04 Layer 头+扩展名校验）",
        "enabledLayerIds": sorted(enabled),
        "expectedLayers": sorted(expected),
        "presentLayers": sorted(present_ids),
        "missing": missing, "extra": extra, "empty": empty,
        "headerMismatch": header_mismatch,
        "outlineOk": outline_ok,
        "boardFacts": {"hasTopPads": has_top, "hasBottomPads": has_bottom,
                       "hasTopSmd": has_top_smd, "hasBottomSmd": has_bottom_smd,
                       "hasTopComponents": has_top_comp, "hasBottomComponents": has_bottom_comp},
        "files": [{"name": f.get("name"), "layerId": f.get("layerId"),
                   "bytes": f.get("bytes"), "draws": f.get("draws"),
                   "flashes": f.get("flashes"), "hasContent": f.get("hasContent")}
                  for f in gerbers],
        "reasons": reasons,
        "tier": "offline-parse+eda-export",
    }}}


def evaluate_l3(gerber: dict[str, Any], offline_facts: dict[str, Any],
                pnp: dict[str, Any], *, online_vias_count: int | None = None) -> dict[str, Any]:
    facts = offline_facts or {}
    vias = facts.get("vias") or []
    tht = facts.get("thtPads") or []
    via_holes = [float(v.get("hole")) for v in vias if isinstance(v, dict) and v.get("hole")]
    tht_holes = [float(p.get("hole")) for p in tht if isinstance(p, dict) and p.get("hole")]
    via_count_online = int(online_vias_count) if online_vias_count is not None else len(via_holes)
    expected_total = via_count_online + len(tht_holes)
    online_vias_equal = online_vias_count is None or int(online_vias_count) == len(via_holes)

    drills = [d for d in (gerber.get("drills") or []) if isinstance(d, dict)]
    plated = [d for d in drills if d.get("plated") is not False]
    nonplated = [d for d in drills if d.get("plated") is False]

    # 跨多个 .drl 去重：EDA 布线后会把同一批过孔同时放进
    # Drill_PTH_Through.DRL（过孔+THT）与 Drill_PTH_Through_Via.DRL（仅过孔）→
    # 直接求和会重复计数；按 (x, y, 孔径 mm) 去重后再统计（M5 实测 17 vs naive 26）。
    all_plated_holes: list[tuple[float, float, float]] = []
    for d in plated:
        for h in (d.get("holeList") or []):
            if not isinstance(h, dict):
                continue
            try:
                all_plated_holes.append((round(float(h.get("x")), 3),
                                         round(float(h.get("y")), 3),
                                         round(float(h.get("dMm")), 3)))
            except Exception:  # noqa: BLE001
                continue
    unique_holes = sorted(set(all_plated_holes))
    raw_plated_count = len(all_plated_holes)
    duplicates_removed = raw_plated_count - len(unique_holes)
    drill_plated = len(unique_holes)
    drill_nonplated = sum(int(d.get("holeCount") or 0) for d in nonplated)

    exp_by: Counter = Counter()
    for h in via_holes + tht_holes:
        exp_by[round(h * MIL_TO_MM, 3)] += 1
    act_by: Counter = Counter(d for _, _, d in unique_holes)
    exp_cmp = {"%.3f" % k: int(v) for k, v in sorted(exp_by.items())}
    act_cmp = {"%.3f" % k: int(v) for k, v in sorted(act_by.items())}
    diameter_equal = exp_cmp == act_cmp
    count_equal = drill_plated == expected_total

    # 决策 B：PnP 的 THT 引脚数只作旁证（第三源），不作硬门
    pnp_tht_pins = int(pnp.get("smdNoPinsSum") or 0) if isinstance(pnp, dict) else 0
    aux_consistent = (via_count_online + pnp_tht_pins) == drill_plated

    reasons: list[str] = []
    if not drills:
        reasons.append("Gerber zip 中没有钻孔文件（*.drl）")
    if not online_vias_equal:
        reasons.append("在线过孔数与离线过孔数不一致：在线 %s vs 离线 %d"
                       % (online_vias_count, len(via_holes)))
    if not count_equal:
        reasons.append("钻孔数不一致：Excellon PTH %d vs 期望 %d（过孔 %d + THT 焊盘 %d）"
                       % (drill_plated, expected_total, via_count_online, len(tht_holes)))
    if not diameter_equal:
        reasons.append("钻孔孔径分布不一致：期望 %s vs 实测 %s" % (exp_cmp, act_cmp))

    return {"L3": {"passed": bool(drills and count_equal and diameter_equal and online_vias_equal),
        "detail": {
        "criterion": "Excellon PTH 孔数（跨 .drl 按 (x,y,孔径) 去重后）== EDA 过孔数 + 离线 THT 焊盘孔数，"
                     "且逐孔径(mm)比对一致；PnP THT 引脚数仅旁证（决策 B）",
        "edaVias": via_count_online,
        "rawPlatedHoles": raw_plated_count,
        "duplicatesRemoved": duplicates_removed,
        "offlineViasCount": len(via_holes),
        "onlineViasCount": online_vias_count,
        "onlineViasEqual": online_vias_equal,
        "offlineThtPads": len(tht_holes),
        "expectedHoles": expected_total,
        "drillPlatedHoles": drill_plated,
        "drillNonPlatedHoles": drill_nonplated,
        "countEqual": count_equal,
        "expectedByDiameterMm": exp_cmp,
        "actualByDiameterMm": act_cmp,
        "diameterEqual": diameter_equal,
        "pnpAux": {"thtPins": pnp_tht_pins, "consistent": aux_consistent,
                   "tier": "auxiliary_skip"},
        "drillFiles": [{"name": d.get("name"), "plated": d.get("plated"),
                        "layer": d.get("layer"), "holes": d.get("holeCount"),
                        "bytes": d.get("bytes")} for d in drills],
        "reasons": reasons,
        "tier": "offline-parse+eda-export",
    }}}


def evaluate_l4(bom: dict[str, Any], pnp: dict[str, Any],
                online_nl: dict[str, Any]) -> dict[str, Any]:
    bom_refs = set(bom.get("uniqueRefs") or [])
    pnp_refs = set(pnp.get("refs") or [])
    nl_refs = set(online_nl.get("refs") or [])
    refs_equal = bom_refs == pnp_refs == nl_refs

    bom_qty = int(bom.get("qtySum") or 0)
    pnp_rows = int(pnp.get("rowCount") or 0)
    qty_ok = bom_qty == pnp_rows == len(pnp_refs) == len(bom_refs)
    dup_free = not (bom.get("duplicateRefs") or pnp.get("duplicateRefs"))
    coords_ok = bool(pnp.get("allCoordsParse"))
    row_qty_ok = not bom.get("rowsWithQtyMismatch")

    # 同一位号的封装名三方一致（BOM / PnP / 在线网表）
    fp_bom = bom.get("footprintByRef") or {}
    fp_pnp = pnp.get("footprintByRef") or {}
    fp_nl = online_nl.get("footprintByRef") or {}
    fp_mismatch = []
    for ref in sorted(pnp_refs | bom_refs | nl_refs):
        vals = {"bom": fp_bom.get(ref), "pnp": fp_pnp.get(ref), "online": fp_nl.get(ref)}
        non_null = [v for v in vals.values() if v]
        if len(set(non_null)) > 1:
            fp_mismatch.append(dict(ref=ref, **vals))
    fp_ok = not fp_mismatch

    reasons: list[str] = []
    if not refs_equal:
        reasons.append("BOM/PnP/网表 位号集合不一致（BOM %d / PnP %d / 网表 %d）"
                       % (len(bom_refs), len(pnp_refs), len(nl_refs)))
    if not qty_ok:
        reasons.append("数量不一致：BOM Quantity 合计 %d vs PnP 行数 %d vs 位号数 %d/%d"
                       % (bom_qty, pnp_rows, len(bom_refs), len(pnp_refs)))
    if not dup_free:
        reasons.append("位号重复：BOM %s / PnP %s"
                       % (bom.get("duplicateRefs"), pnp.get("duplicateRefs")))
    if not coords_ok:
        reasons.append("PnP 存在无法解析的坐标")
    if not row_qty_ok:
        reasons.append("BOM 行内 Quantity 与 Designator 个数不一致：%d 行"
                       % len(bom.get("rowsWithQtyMismatch") or []))
    if not fp_ok:
        reasons.append("封装名三方不一致：%s" % [m.get("ref") for m in fp_mismatch[:8]])

    return {"L4": {"passed": not reasons, "detail": {
        "criterion": "BOM/PnP/网表位号集合相等；BOM Quantity 合计 == PnP 行数；坐标可解析；"
                     "同一位号封装名三方一致",
        "bomRows": bom.get("rowCount"), "bomQtySum": bom_qty,
        "pnpRows": pnp_rows, "pnpSmdYes": pnp.get("smdYes"), "pnpSmdNo": pnp.get("smdNo"),
        "pnpLayers": pnp.get("layerCounts"),
        "refsEqual": refs_equal, "qtyEqual": qty_ok, "duplicateFree": dup_free,
        "coordsParse": coords_ok, "rowQtyOk": row_qty_ok, "footprintConsistent": fp_ok,
        "footprintMismatch": fp_mismatch[:10],
        "reasons": reasons,
        "tier": "offline-parse+eda-export",
    }}}


def evaluate_all(*, gerber: dict[str, Any], layers: Any, online_netlist: dict[str, Any],
                 offline_pad_netlist: dict[str, Any], bom: dict[str, Any], pnp: dict[str, Any],
                 offline_facts: dict[str, Any], board: dict[str, Any] | None = None,
                 config: dict[str, Any] | None = None,
                 sources: dict[str, Any] | None = None,
                 online_vias_count: int | None = None) -> dict[str, Any]:
    """汇总 L1–L4 → manufacture_consistency.json 的 data 部分。"""
    checks: dict[str, Any] = {}
    checks.update(evaluate_l1(online_netlist, offline_pad_netlist, bom, pnp))
    checks.update(evaluate_l2(gerber, layers, offline_facts))
    checks.update(evaluate_l3(gerber, offline_facts, pnp, online_vias_count=online_vias_count))
    checks.update(evaluate_l4(bom, pnp, online_netlist))

    failed = [k for k, v in checks.items() if not v.get("passed")]
    reasons = []
    for k in sorted(failed):
        reasons.extend(checks[k]["detail"].get("reasons") or [])
    cfg = dict(DEFAULT_CONFIG)
    if config:
        cfg.update(config)
    return {
        "schema": "pcb-mfg-consistency/1",
        "generatedAt": _now(),
        "tier": "offline-parse+eda-export",
        "config": cfg,
        "board": board or {},
        "checks": checks,
        "verdict": "PASS" if not failed else "FAIL",
        "summary": {"passed": 4 - len(failed), "total": 4, "failed": sorted(failed),
                    "reasons": reasons},
        "sources": sources or {},
    }


# ---------------------------------------------------------------------------
# 负对照：每种破坏必须被对应规则拦住（非恒真）
# ---------------------------------------------------------------------------

def _valid_fixture() -> dict[str, Any]:
    """最小合法夹具（1 块两层小板：R1/R2 两个表贴焊盘 + 2 个过孔，无 THT）。"""
    online = {
        "refs": ["R1", "R2"], "pinCount": 4,
        "pins": [["R1", "1", "N1"], ["R1", "2", "N2"], ["R2", "1", "N1"], ["R2", "2", "GND"]],
        "footprintByRef": {"R1": "R0603", "R2": "R0603"},
    }
    offline = {
        "counts": {"pads": 4},
        "digest": "0" * 64,
        "items": [{"ref": "R1", "num": "1", "net": "N1"}, {"ref": "R1", "num": "2", "net": "N2"},
                  {"ref": "R2", "num": "1", "net": "N1"}, {"ref": "R2", "num": "2", "net": "GND"}],
    }
    bom = {
        "uniqueRefs": ["R1", "R2"], "refs": ["R1", "R2"], "qtySum": 2, "rowCount": 1,
        "duplicateRefs": [], "rowsWithQtyMismatch": [],
        "footprintByRef": {"R1": "R0603", "R2": "R0603"},
    }
    pnp = {
        "refs": ["R1", "R2"], "uniqueRefs": ["R1", "R2"], "rowCount": 2, "duplicateRefs": [],
        "smdYes": 2, "smdNo": 0, "smdNoPinsSum": 0, "layerCounts": {"T": 2},
        "allCoordsParse": True, "footprintByRef": {"R1": "R0603", "R2": "R0603"},
    }
    layers = {
        "layers": [{"id": i, "name": "L%d" % i, "layerStatus": 1}
                   for i in (1, 2, 3, 4, 5, 6, 7, 11)]
    }
    gerbers = [
        {"name": "g.gtl", "layerId": 1, "headerLayer": "TopLayer", "headerLayerId": 1,
         "bytes": 100, "draws": 1, "flashes": 2, "hasContent": True},
        {"name": "g.gbl", "layerId": 2, "headerLayer": "BottomLayer", "headerLayerId": 2,
         "bytes": 100, "draws": 1, "flashes": 2, "hasContent": True},
        {"name": "s.gto", "layerId": 3, "headerLayer": "TopSilkscreenLayer", "headerLayerId": 3,
         "bytes": 100, "draws": 4, "flashes": 0, "hasContent": True},
        {"name": "s.gbo", "layerId": 4, "headerLayer": "BottomSilkscreenLayer", "headerLayerId": 4,
         "bytes": 100, "draws": 0, "flashes": 0, "hasContent": False},
        {"name": "m.gts", "layerId": 5, "headerLayer": "TopSolderMaskLayer", "headerLayerId": 5,
         "bytes": 100, "draws": 0, "flashes": 2, "hasContent": True},
        {"name": "m.gbs", "layerId": 6, "headerLayer": "BottomSolderMaskLayer", "headerLayerId": 6,
         "bytes": 100, "draws": 0, "flashes": 2, "hasContent": True},
        {"name": "p.gtp", "layerId": 7, "headerLayer": "TopPasteMaskLayer", "headerLayerId": 7,
         "bytes": 100, "draws": 0, "flashes": 2, "hasContent": True},
        {"name": "o.gko", "layerId": 11, "headerLayer": "BoardOutlineLayer", "headerLayerId": 11,
         "bytes": 100, "draws": 4, "flashes": 0, "hasContent": True},
    ]
    gerber = {"gerbers": gerbers, "drills": [
        {"name": "Drill_PTH.DRL", "plated": True, "holeCount": 2,
         "byDiameterMm": {"0.300": 2},
         "holeList": [{"x": 1.0, "y": 1.0, "dMm": 0.3}, {"x": 2.0, "y": 2.0, "dMm": 0.3}]}
    ]}
    facts = {
        "counts": {"pads": 2, "tracks": 0, "vias": 2},
        "vias": [{"net": "N1", "hole": 11.811}, {"net": "N2", "hole": 11.811}],
        "thtPads": [],
        "padsByLayer": {"1": 2}, "smdByLayer": {"1": 2, "2": 0},
    }
    return {"online": online, "offline": offline, "bom": bom, "pnp": pnp,
            "layers": layers, "gerber": gerber, "facts": facts}


def _run_fixture(fx: dict[str, Any]) -> dict[str, Any]:
    return evaluate_all(
        gerber=fx["gerber"], layers=fx["layers"], online_netlist=fx["online"],
        offline_pad_netlist=fx["offline"], bom=fx["bom"], pnp=fx["pnp"],
        offline_facts=fx["facts"])


def negative_control() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    def add(cid: str, criterion: str, res: dict[str, Any], note: str) -> None:
        node = (res.get("checks") or {}).get(criterion) or {}
        cases.append({"id": cid, "criterion": criterion, "blocked": node.get("passed") is False,
                      "reasons": (node.get("detail") or {}).get("reasons"), "note": note})

    # 基线：合法夹具必须 PASS（先证明规则不是恒假）
    base = _run_fixture(_valid_fixture())
    cases.append({"id": "NC_BASE_valid_fixture", "criterion": "baseline", "blocked": False,
                  "expectedBlock": False,
                  "blocked_criteria": [k for k, v in base["checks"].items() if not v.get("passed")],
                  "note": "合法夹具应全过（verdict=%s）" % base["verdict"]})

    # L1：丢一个在线引脚
    fx = _valid_fixture(); fx["online"]["pins"] = [p for p in fx["online"]["pins"] if p != ["R2", "1", "N1"]]
    add("NC_L1_pin_missing", "L1", _run_fixture(fx), "在线网表少一个引脚")

    # L1：改一个引脚的网络
    fx = _valid_fixture()
    fx["online"]["pins"] = [["R1", "1", "WRONG"] if p == ["R1", "1", "N1"] else p for p in fx["online"]["pins"]]
    add("NC_L1_pin_net_mismatch", "L1", _run_fixture(fx), "在线网表某引脚网络与离线不同")

    # L2：缺层 GTL
    fx = _valid_fixture(); fx["gerber"]["gerbers"] = [g for g in fx["gerber"]["gerbers"] if g["layerId"] != 1]
    add("NC_L2_missing_layer", "L2", _run_fixture(fx), "缺顶层铜 Gerber")

    # L2：必需层为空
    fx = _valid_fixture()
    for g in fx["gerber"]["gerbers"]:
        if g["layerId"] == 1:
            g["hasContent"] = False
    add("NC_L2_empty_required_layer", "L2", _run_fixture(fx), "顶层铜 Gerber 无图元")

    # L2：文件头层名与扩展名不一致
    fx = _valid_fixture()
    for g in fx["gerber"]["gerbers"]:
        if g["layerId"] == 1:
            g["headerLayer"] = "BottomLayer"; g["headerLayerId"] = 2
    add("NC_L2_header_mismatch", "L2", _run_fixture(fx), "GTL 头写成 BottomLayer")

    # L2：多出未期望层（层被禁用却出 Gerber）
    fx = _valid_fixture()
    fx["gerber"]["gerbers"].append({"name": "x.gtp", "layerId": 8, "headerLayer": "BottomPasteMaskLayer",
                                    "headerLayerId": 8, "bytes": 50, "draws": 0, "flashes": 1,
                                    "hasContent": True})
    add("NC_L2_extra_layer", "L2", _run_fixture(fx), "底部无表贴却出底层钢网层")

    # L3：钻孔少一个
    fx = _valid_fixture()
    fx["gerber"]["drills"][0]["holeList"] = fx["gerber"]["drills"][0]["holeList"][:1]
    add("NC_L3_hole_count_mismatch", "L3", _run_fixture(fx), "Excellon 孔数少于过孔数")

    # L3：孔径不一致（个数相同）
    fx = _valid_fixture()
    fx["gerber"]["drills"][0]["byDiameterMm"] = {"0.400": 2}
    for h in fx["gerber"]["drills"][0]["holeList"]:
        h["dMm"] = 0.4
    add("NC_L3_diameter_mismatch", "L3", _run_fixture(fx), "钻孔孔径与过孔孔径不符")

    # L4：BOM 少位号
    fx = _valid_fixture(); fx["bom"]["uniqueRefs"] = ["R1"]; fx["bom"]["qtySum"] = 1; fx["bom"]["rowCount"] = 1
    add("NC_L4_bom_missing_ref", "L4", _run_fixture(fx), "BOM 缺 R2")

    # L4：数量不一致
    fx = _valid_fixture(); fx["bom"]["qtySum"] = 3
    add("NC_L4_qty_mismatch", "L4", _run_fixture(fx), "BOM Quantity 合计与 PnP 行数不一致")

    # L4：封装名不一致
    fx = _valid_fixture(); fx["pnp"]["footprintByRef"] = {"R1": "R0603", "R2": "SOT-23"}
    add("NC_L4_footprint_mismatch", "L4", _run_fixture(fx), "PnP 封装名与 BOM 不一致")

    # L4：坐标解析失败
    fx = _valid_fixture(); fx["pnp"]["allCoordsParse"] = False
    add("NC_L4_bad_coords", "L4", _run_fixture(fx), "PnP 坐标不可解析")

    return {
        "schema": "pcb-mfg-negative-control/1",
        "generatedAt": _now(),
        "cases": cases,
        "allBlocked": all(c["blocked"] is True for c in cases if c["criterion"] != "baseline"),
        "allAsExpected": all(c["blocked"] is True for c in cases if c["criterion"] != "baseline")
                         and base["verdict"] == "PASS",
        "baselineVerdict": base["verdict"],
    }
