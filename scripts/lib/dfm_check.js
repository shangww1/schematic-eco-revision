'use strict';
/**
 * PCB DFM 检查（离线，M1 移植版）— 阈值来自 `rules/jlc-dfm-standards.json`
 * （官方开源扩展 eext-jlc-order-dfm-checker v1.0.5 / commit a384a0f / Apache-2.0 的 standards.ts）。
 *
 * 说明（如实口径）：
 *   - 25 项（18 PCB + 7 SMT）**全部列出**；能离线判定的实现为 `success|warning|error`，
 *     不能判定的显式 `skip` + `reason`（见 SKIPPED 列表）。
 *   - 扩展是在线版（调 eda.pcb_Primitive* 取数）；这里用 `.epcb2` 离线解析得到等价数据，
 *     因此数值口径可能因数据来源差异而有出入，证据里标注 `tier: offline-parse`。
 *   - 板材 / 板厚 不由设计文件决定（扩展也手填）：由参数/配置传入并写入证据。
 *
 * 2026-12-15 M1 补丁：已移植全部 25 项（18 PCB + 7 SMT）；无 skip。
 *   PCB 13 最小线距 / 14 焊盘过孔到线间距 / 17 BGA 焊盘 / 18 丝印字符；
 *   SMT 5 最小封装 / 6 最小IC引脚间距 / 7 BGA球径间距。
 *   几何 helper（pointToLineSegmentDistance / segmentToSegmentDistance / padRectToSegClearanceMil 等）
 *   移植自同一开源扩展的 src/dfm/geometry.ts 与 src/index.ts（Apache-2.0，见 THIRD_PARTY.md）。
 */
const drc = require('./drc');
const E = require('./eprj3');
const G = require('./geom');

const MM_PER_MIL = 0.0254;
const mil2mm = (mil) => mil * MM_PER_MIL;
const mm2mil = (mm) => mm / MM_PER_MIL;

/* ---- 几何 helper（移植自官方扩展 src/dfm/geometry.ts + src/index.ts，Apache-2.0） ---- */

function pointToLineSegmentDistance(point, line) {
  const { x1, y1, x2, y2 } = line;
  const dx = x2 - x1; const dy = y2 - y1;
  const len2 = dx * dx + dy * dy;
  if (len2 === 0) return Math.hypot(point.x - x1, point.y - y1);
  let t = ((point.x - x1) * dx + (point.y - y1) * dy) / len2;
  if (t < 0) t = 0;
  else if (t > 1) t = 1;
  return Math.hypot(point.x - (x1 + t * dx), point.y - (y1 + t * dy));
}

function p2sOrient(ax, ay, bx, by, cx, cy) {
  return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
}
function p2sOnSeg(ax, ay, bx, by, cx, cy) {
  const e = 1e-9;
  return Math.min(ax, bx) - e <= cx && cx <= Math.max(ax, bx) + e
    && Math.min(ay, by) - e <= cy && cy <= Math.max(ay, by) + e;
}
function p2sSegsIntersect(ax, ay, bx, by, cx, cy, dx, dy) {
  const e = 1e-9;
  const d1 = p2sOrient(cx, cy, dx, dy, ax, ay);
  const d2 = p2sOrient(cx, cy, dx, dy, bx, by);
  const d3 = p2sOrient(ax, ay, bx, by, cx, cy);
  const d4 = p2sOrient(ax, ay, bx, by, dx, dy);
  if (((d1 > e && d2 < -e) || (d1 < -e && d2 > e)) && ((d3 > e && d4 < -e) || (d3 < -e && d4 > e))) return true;
  if (Math.abs(d1) <= e && p2sOnSeg(cx, cy, dx, dy, ax, ay)) return true;
  if (Math.abs(d2) <= e && p2sOnSeg(cx, cy, dx, dy, bx, by)) return true;
  if (Math.abs(d3) <= e && p2sOnSeg(ax, ay, bx, by, cx, cy)) return true;
  if (Math.abs(d4) <= e && p2sOnSeg(ax, ay, bx, by, dx, dy)) return true;
  return false;
}
function p2sPointToSeg(px, py, ax, ay, bx, by) {
  const dx = bx - ax; const dy = by - ay;
  const len2 = dx * dx + dy * dy;
  if (len2 < 1e-18) return Math.hypot(px - ax, py - ay);
  let tp = ((px - ax) * dx + (py - ay) * dy) / len2;
  tp = Math.max(0, Math.min(1, tp));
  return Math.hypot(px - (ax + tp * dx), py - (ay + tp * dy));
}
function segmentToSegmentDistance(ax, ay, bx, by, cx, cy, dx, dy) {
  if (p2sSegsIntersect(ax, ay, bx, by, cx, cy, dx, dy)) return 0;
  return Math.min(
    p2sPointToSeg(ax, ay, cx, cy, dx, dy),
    p2sPointToSeg(bx, by, cx, cy, dx, dy),
    p2sPointToSeg(cx, cy, ax, ay, bx, by),
    p2sPointToSeg(dx, dy, ax, ay, bx, by),
  );
}
function p2sPointToBox(x, y, a, b) {
  const dx = Math.max(Math.abs(x) - a, 0);
  const dy = Math.max(Math.abs(y) - b, 0);
  return Math.sqrt(dx * dx + dy * dy);
}
function segmentToBoxDistance(x1, y1, x2, y2, a, b) {
  let m = Math.min(p2sPointToBox(x1, y1, a, b), p2sPointToBox(x2, y2, a, b));
  m = Math.min(m, segmentToSegmentDistance(x1, y1, x2, y2, -a, -b, a, -b));
  m = Math.min(m, segmentToSegmentDistance(x1, y1, x2, y2, -a, b, a, b));
  m = Math.min(m, segmentToSegmentDistance(x1, y1, x2, y2, -a, -b, -a, b));
  m = Math.min(m, segmentToSegmentDistance(x1, y1, x2, y2, a, -b, a, b));
  return m;
}

/** 计算两条线段之间的距离（相交按 0；同官方 calculateLineSegmentDistance）。 */
function calculateLineSegmentDistance(seg1, seg2) {
  if (p2sSegsIntersect(seg1.x1, seg1.y1, seg1.x2, seg1.y2, seg2.x1, seg2.y1, seg2.x2, seg2.y2)) return 0;
  return Math.min(
    pointToLineSegmentDistance({ x: seg1.x1, y: seg1.y1 }, seg2),
    pointToLineSegmentDistance({ x: seg1.x2, y: seg1.y2 }, seg2),
    pointToLineSegmentDistance({ x: seg2.x1, y: seg2.y1 }, seg1),
    pointToLineSegmentDistance({ x: seg2.x2, y: seg2.y2 }, seg1),
  );
}

function padRectToSegClearanceMil(padX, padY, halfW, halfH, rotRad, seg, lineHalfWidth) {
  const c = Math.cos(rotRad); const sn = Math.sin(rotRad);
  const lx1 = (seg.x1 - padX) * c + (seg.y1 - padY) * sn;
  const ly1 = -(seg.x1 - padX) * sn + (seg.y1 - padY) * c;
  const lx2 = (seg.x2 - padX) * c + (seg.y2 - padY) * sn;
  const ly2 = -(seg.x2 - padX) * sn + (seg.y2 - padY) * c;
  return segmentToBoxDistance(lx1, ly1, lx2, ly2, halfW, halfH) - lineHalfWidth;
}

function padOvalToSegClearanceMil(padX, padY, halfW, halfH, rotRad, seg, lineHalfWidth) {
  const c = Math.cos(rotRad); const sn = Math.sin(rotRad);
  const lx1 = (seg.x1 - padX) * c + (seg.y1 - padY) * sn;
  const ly1 = -(seg.x1 - padX) * sn + (seg.y1 - padY) * c;
  const lx2 = (seg.x2 - padX) * c + (seg.y2 - padY) * sn;
  const ly2 = -(seg.x2 - padX) * sn + (seg.y2 - padY) * c;
  const halfLong = Math.max(halfW, halfH);
  const halfShort = Math.min(halfW, halfH);
  const r = halfShort;
  const axisHalf = halfLong - r;
  let dAxis;
  if (halfW >= halfH) dAxis = segmentToSegmentDistance(lx1, ly1, lx2, ly2, -axisHalf, 0, axisHalf, 0);
  else dAxis = segmentToSegmentDistance(lx1, ly1, lx2, ly2, 0, -axisHalf, 0, axisHalf);
  return dAxis - r - lineHalfWidth;
}

function pointInPolygon(pt, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const xi = poly[i].x; const yi = poly[i].y;
    const xj = poly[j].x; const yj = poly[j].y;
    if (((yi > pt.y) !== (yj > pt.y)) && (pt.x < ((xj - xi) * (pt.y - yi)) / (yj - yi) + xi)) inside = !inside;
  }
  return inside;
}

function normalizeEiaPackage(fpName, eiaList) {
  if (!fpName) return null;
  const s = String(fpName).toUpperCase().replace(/[^0-9A-Z]/g, '');
  const list = (eiaList || ['01005', '0201', '0402', '0603', '0805', '1206'])
    .slice().sort((a, b) => b.length - a.length);
  for (const pkg of list) {
    if (s.includes(pkg)) return pkg;
  }
  return null;
}

function isPackageSmaller(pkg1, pkg2, commonPackages) {
  const list = commonPackages || [];
  const i1 = list.indexOf(pkg1); const i2 = list.indexOf(pkg2);
  return i1 >= 0 && i2 >= 0 && i1 < i2;
}

function isCopperLayerId(id) {
  return id === 1 || id === 2 || (id >= 15 && id <= 44);
}

/* ---- standards.ts 的 resolve* 等价实现（逐条对齐原函数语义） ---- */

function copperMilToOz(thicknessMil) {
  if (!thicknessMil || thicknessMil <= 0 || Number.isNaN(thicknessMil)) return 0;
  const oz = thicknessMil / 1.378;
  return Math.round(oz * 2) / 2;
}

function resolveMaxSize(s, layerCount) {
  if (s.maxSizeByLayers && s.maxSizeByLayers.length > 0) {
    const applicable = s.maxSizeByLayers.filter((e) => layerCount >= e.minLayers);
    if (applicable.length > 0) {
      return applicable.slice().sort((a, b) => b.minLayers - a.minLayers)[0].max;
    }
    return s.maxSizeByLayers.slice().sort((a, b) => a.minLayers - b.minLayers)[0].max;
  }
  return s.maxSize;
}

function resolveViaSpec(s, layerCount) {
  if (s.viaSpecsByLayers && s.viaSpecsByLayers.length > 0) {
    const applicable = s.viaSpecsByLayers.filter((e) => layerCount >= e.minLayers);
    if (applicable.length > 0) {
      return applicable.slice().sort((a, b) => b.minLayers - a.minLayers)[0].spec;
    }
    return s.viaSpecsByLayers.slice().sort((a, b) => a.minLayers - b.minLayers)[0].spec;
  }
  return s.viaSpec;
}

function resolveSlotWithCopper(s, layerCount) {
  if (s.slotWithCopperByLayers && s.slotWithCopperByLayers.length > 0) {
    const applicable = s.slotWithCopperByLayers.filter((e) => layerCount >= e.minLayers);
    if (applicable.length > 0) {
      const hit = applicable.slice().sort((a, b) => b.minLayers - a.minLayers)[0];
      return { width: hit.width, length: hit.length };
    }
    const fallback = s.slotWithCopperByLayers.slice().sort((a, b) => a.minLayers - b.minLayers)[0];
    return { width: fallback.width, length: fallback.length };
  }
  return s.slotWithCopperMinSize;
}

function resolveMinTrace(s, copperOz, layerCount = 0) {
  if (s.traceSpecsByCopper && s.traceSpecsByCopper.length > 0) {
    const upward = s.traceSpecsByCopper
      .filter((e) => e.copperOz >= copperOz)
      .slice()
      .sort((a, b) => a.copperOz - b.copperOz);
    const tier = upward.length > 0 ? upward[0]
      : s.traceSpecsByCopper.slice().sort((a, b) => b.copperOz - a.copperOz)[0];
    const isMulti = layerCount >= 3;
    const width = isMulti && tier.multiLayerMinWidth != null ? tier.multiLayerMinWidth : tier.minWidth;
    const spacing = isMulti && tier.multiLayerMinSpacing != null ? tier.multiLayerMinSpacing : tier.minSpacing;
    return { width, spacing };
  }
  return { width: s.minTraceWidth ?? 0, spacing: s.minTraceSpacing ?? 0 };
}

function resolveOuterCopper(s, layerCount) {
  if (s.outerCopperThicknessByLayers && s.outerCopperThicknessByLayers.length > 0) {
    const applicable = s.outerCopperThicknessByLayers.filter((e) => layerCount >= e.minLayers);
    if (applicable.length > 0) {
      return applicable.slice().sort((a, b) => b.minLayers - a.minLayers)[0].values;
    }
  }
  return s.outerCopperThickness;
}

/* ---- 离线数据装载（.epcb2 -> 与在线 API 等价的字段集） ---- */

function parseLayerPhysFromRecs(recs) {
  const map = new Map();
  for (const r of recs) {
    if (r.type !== 'LAYER_PHYS' || !r.body) continue;
    let id;
    try {
      const a = JSON.parse(String(r.id));
      id = Number(Array.isArray(a) ? a[1] : a);
    } catch (e) { continue; }
    if (!Number.isFinite(id)) continue;
    map.set(id, { thicknessMil: Number(r.body.thickness) || 0, material: String(r.body.material ?? '') });
  }
  return map;
}

function loadDfmData(pcbPath) {
  const lines = E.readLines(pcbPath);
  const docs = drc.docSplit(lines);
  const main = docs.find((d) => d.docType === 'PCB') || docs[docs.length - 1] || { records: [] };
  const recs = main.records;

  // 设计铜层数：LAYER 记录 layerType ∈ {TOP, BOTTOM, SIGNAL} 且 use=true
  const designCopper = new Set();
  for (const r of recs) {
    if (r.type === 'LAYER' && r.body && r.body.use === true && ['TOP', 'BOTTOM', 'SIGNAL'].includes(r.body.layerType)) {
      try {
        const a = JSON.parse(String(r.id));
        if (Array.isArray(a) && typeof a[1] === 'number') designCopper.add(a[1]);
      } catch (e) { /* ignore */ }
    }
  }
  const layerCountDesign = designCopper.size;

  // 实际有走线/覆铜的铜层数：LINE / POLY / POUR / FILL 的 layerId
  const usedCopper = new Set();
  for (const r of recs) {
    if (!r.body) continue;
    if (!['LINE', 'POLY', 'POUR', 'FILL'].includes(r.type)) continue;
    if (typeof r.body.layerId === 'number' && isCopperLayerId(r.body.layerId)) usedCopper.add(r.body.layerId);
  }
  const layerCountActual = usedCopper.size;
  const layerCount = (layerCountActual > 0 && layerCountActual < layerCountDesign) ? layerCountActual : layerCountDesign;

  const layerPhys = parseLayerPhysFromRecs(recs);

  const tracks = [];
  const vias = [];
  const strings = [];
  for (const r of recs) {
    if (r.type === 'LINE' && r.body) {
      tracks.push({
        net: r.body.netName || '', layer: r.body.layerId,
        x1: r.body.startX, y1: r.body.startY, x2: r.body.endX, y2: r.body.endY,
        width: r.body.width || 10
      });
    } else if (r.type === 'VIA' && r.body) {
      vias.push({
        net: r.body.netName || '', x: r.body.centerX, y: r.body.centerY,
        diameter: r.body.viaDiameter, hole: r.body.holeDiameter,
        viaType: r.body.viaType || 'NORMAL', ruleName: r.body.ruleName || ''
      });
    } else if (r.type === 'STRING' && r.body) {
      strings.push({
        text: String(r.body.text === undefined ? '' : r.body.text),
        x: r.body.x, y: r.body.y, layer: r.body.layerId,
        fontSize: r.body.fontSize || 0, strokeWidth: r.body.strokeWidth || 0,
        angle: r.body.angle || 0, origin: r.body.origin || 'CENTER_MIDDLE'
      });
    }
  }

  // pads（带 hole 对象与 plated）：与 drc.pcbGeometry 同一套 COMPONENT→FOOTPRINT 展开
  const fpDocs = new Map();
  for (const d of docs) if (d.docType === 'FOOTPRINT') fpDocs.set(d.uuid, d);
  const refByComp = new Map();
  for (const r of recs) {
    if (r.type === 'ATTR' && r.body && r.body.key === 'Designator' && r.body.parentId) {
      refByComp.set(r.body.parentId, r.body.value);
    }
  }
  const netByPad = new Map();
  for (const r of recs) {
    if (r.type !== 'PAD_NET') continue;
    let parsed;
    try { parsed = JSON.parse(r.id); } catch (e) { continue; }
    if (!Array.isArray(parsed) || parsed[0] !== 'PAD_NET') continue;
    netByPad.set(`${parsed[1]}|${parsed[2]}|${parsed[3]}`, r.body.padNet || '');
  }
  // 封装名：FOOTPRINT 文档 META.name（如 C0402 / BGA-96 / QFN-80_...）
  const fpNameByUuid = new Map();
  for (const d of docs) {
    if (d.docType !== 'FOOTPRINT') continue;
    const meta = d.records.find((x) => x.type === 'META');
    const nm = meta && meta.body && (meta.body.name || meta.body.title);
    if (nm) fpNameByUuid.set(d.uuid, String(nm));
  }
  const pads = [];
  const components = [];
  for (const r of recs) {
    if (r.type !== 'COMPONENT') continue;
    const b = r.body || {};
    const ref = refByComp.get(r.id) || r.id;
    const fpAttr = recs.find((a) => a.type === 'ATTR' && a.body && a.body.key === 'Footprint' && a.body.parentId === r.id);
    const fpName = fpAttr ? (fpNameByUuid.get(fpAttr.body.value) || '') : '';
    const comp = {
      ref, footprint: fpName,
      x: Number(b.x) || 0, y: Number(b.y) || 0,
      layer: Number(b.layerId) || 1, angle: Number(b.angle) || 0, pads: []
    };
    components.push(comp);
    const fpDoc = fpAttr ? fpDocs.get(fpAttr.body.value) : null;
    if (!fpDoc) continue;
    const compOnBottom = Number(b.layerId) === 2;
    for (const pr of fpDoc.records) {
      if (pr.type !== 'PAD') continue;
      const pb = pr.body;
      const d = pb.defaultPad || {};
      const off = G.rotate(pb.centerX, pb.centerY, b.angle || 0);
      const net = netByPad.get(`${r.id}|${pb.num}|${pr.id}`) || netByPad.get(`${r.id}|${pb.num}|${pb.elemId}`) || '';
      const holeRaw = pb.hole;
      let hole = null;
      if (holeRaw && typeof holeRaw === 'object' && holeRaw.holeType) {
        hole = { type: String(holeRaw.holeType), width: Number(holeRaw.width) || 0, height: Number(holeRaw.height) || 0 };
      } else if (typeof holeRaw === 'number' && holeRaw > 0) {
        hole = { type: 'ROUND', width: holeRaw, height: holeRaw };
      }
      const padLayer = Number(pb.layerId) === 12 ? 12 : (compOnBottom ? 2 : 1);
      const rotDeg = (Number(b.angle) || 0) + (Number(pb.padAngle) || 0);
      const padObj = {
        ref, num: String(pb.num), net,
        x: G.round(b.x + off.x), y: G.round(b.y + off.y),
        w: d.width || 20, h: d.height || 20,
        hole, plated: pb.plated !== false, layer: padLayer,
        padType: String(d.padType || '').toUpperCase(),
        rotRad: rotDeg * Math.PI / 180
      };
      pads.push(padObj);
      comp.pads.push(padObj);
    }
  }

  // 器件位号文本（ATTR key=Designator，实测 244 条均带 x/y/fontSize/strokeWidth）
  const designatorTexts = [];
  for (const r of recs) {
    if (r.type === 'ATTR' && r.body && r.body.key === 'Designator') {
      const bb = r.body;
      designatorTexts.push({
        ref: String(bb.value || ''),
        text: String(bb.value || ''),
        x: Number(bb.x) || 0, y: Number(bb.y) || 0,
        layer: bb.layerId, fontSize: Number(bb.fontSize) || 0,
        strokeWidth: Number(bb.strokeWidth) || 0
      });
    }
  }

  const geo = drc.pcbGeometry(pcbPath);
  const copperPolys = drc.pcbCopperPolygons(pcbPath).polygons.map((p) => ({
    net: p.net || '', layer: p.layer, points: p.points || []
  }));
  return {
    pads, tracks, vias, strings, components, designatorTexts, copperPolys,
    layerPhys, layerCountDesign, layerCountActual, layerCount,
    outline: geo.outline
  };
}

/* ---- 结果包装 ---- */
function mk(number, group, item, actualValue, standardValue, result, extra) {
  return Object.assign({
    number, group, item, actualValue, standardValue, result,
    violations_count: 0, violations: []
  }, extra || {});
}
function withViolations(r, violations) {
  r.violations_count = violations.length;
  r.violations = violations.slice(0, 20);
  return r;
}
function skipped(number, group, item, reason) {
  return { number, group, item, result: 'skip', reason };
}

/* ---- PCB 1-18 ---- */

function checkMaterialType(std, ctx) {
  const material = ctx.material;
  const supported = ctx.standards.supportedMaterials || [];
  const ok = supported.includes(material);
  return mk(1, 'pcb', '板材类型', ok ? material : `${material}（不支持）`, supported.join(' / '), ok ? 'success' : 'error');
}

function checkLayerCount(data, std) {
  const lc = data.layerCount;
  const bad = lc < std.layerCount.min || lc > std.layerCount.max;
  return mk(2, 'pcb', '层数', `${lc}层`, `${std.layerCount.min}-${std.layerCount.max}层`, bad ? 'error' : 'success');
}

function checkBoardSize(data, std) {
  const o = data.outline;
  if (!o) return mk(3, 'pcb', '纵横尺寸', '未知', '-', 'warning');
  const w = mil2mm(o.x2 - o.x1); const h = mil2mm(o.y2 - o.y1);
  const max = resolveMaxSize(std, data.layerCount);
  const minW = std.minSize.width; const minL = std.minSize.length;
  const bad = w < minW || w > max.width || h < minL || h > max.length;
  return mk(3, 'pcb', '纵横尺寸', `${w.toFixed(2)}x${h.toFixed(2)}mm`, `${minW}x${minL} - ${max.width}x${max.length}mm`,
    bad ? 'error' : 'success');
}

function checkBoardThickness(std, ctx) {
  const thickness = ctx.thicknessMm;
  let outOfRange; let desc;
  if (std.thicknessValues && std.thicknessValues.length > 0) {
    outOfRange = !std.thicknessValues.some((v) => Math.abs(v - thickness) < 0.001);
    desc = std.thicknessDescription || std.thicknessValues.map((v) => `${v}mm`).join(' / ');
  } else {
    const { min, max } = std.thicknessRange;
    outOfRange = thickness < min || thickness > max;
    desc = `${min}-${max}mm`;
  }
  return mk(4, 'pcb', '板厚', `${thickness}mm`, desc, outOfRange ? 'error' : 'success');
}

function checkOuterCopper(data, std) {
  const entries = [];
  for (const id of [1, 2]) {
    const info = data.layerPhys.get(id);
    if (info && info.thicknessMil > 0) entries.push({ id, thicknessMil: info.thicknessMil });
  }
  if (!entries.length) return mk(5, 'pcb', '外层铜厚', '未设置铜厚信息', '-', 'warning');
  const ozValues = Array.from(new Set(entries.map((e) => copperMilToOz(e.thicknessMil)).filter((t) => t > 0)));
  const valid = resolveOuterCopper(std, data.layerCount);
  const bad = ozValues.some((v) => !valid.includes(v));
  return mk(5, 'pcb', '外层铜厚', ozValues.map((v) => `${v}oz`).join('/'),
    `（${valid.map((c) => `${c}oz`).join('，')}）`, bad ? 'error' : 'success');
}

function checkInnerCopper(data, std) {
  if (!std.innerCopperThickness) return mk(6, 'pcb', '内层铜厚', '无内层', '无内层', 'success');
  const entries = [];
  for (const [id, info] of data.layerPhys) {
    if (id >= 15 && id <= 44 && info.thicknessMil > 0) entries.push({ id, thicknessMil: info.thicknessMil });
  }
  if (!entries.length) return mk(6, 'pcb', '内层铜厚', '无内层', '无内层', 'success');
  const values = Array.from(new Set(entries.map((e) => copperMilToOz(e.thicknessMil))));
  const invalid = values.filter((c) => !std.innerCopperThickness.includes(c));
  return mk(6, 'pcb', '内层铜厚', values.map((c) => `${c}oz`).join(' / '),
    std.innerCopperThickness.map((c) => `${c}oz`).join(' / '), invalid.length ? 'warning' : 'success');
}

function checkViaType(data, std) {
  let through = 0; let blind = 0; let buried = 0;
  for (const v of data.vias) {
    // 离线等价：.epcb2 的 VIA.ruleName 为空 => 通孔；非空 => 盲埋孔规则（无法解析层对时按盲/埋计）
    if (!v.ruleName) { through += 1; continue; }
    if (/blind|盲/i.test(v.ruleName)) blind += 1; else buried += 1;
  }
  const supportsBlind = (std.viaTypes || []).includes('blind');
  const parts = [];
  if (through > 0) parts.push(`通孔 ${through}`);
  if (blind > 0) parts.push(`盲孔 ${blind}`);
  if (buried > 0) parts.push(`埋孔 ${buried}`);
  const actual = parts.length ? parts.join(' + ') : '无过孔';
  const bad = (blind > 0 || buried > 0) && !supportsBlind;
  return mk(7, 'pcb', '过孔类型', bad ? `${actual} (当前板材不支持盲埋孔)` : actual,
    supportsBlind ? '通孔/盲埋孔' : '仅通孔', bad ? 'error' : 'success');
}

function checkHoleDiameter(data, std) {
  const lc = data.layerCount;
  const viaSpec = resolveViaSpec(std, lc);
  let minDiameter = viaSpec && viaSpec.throughHole ? viaSpec.throughHole.min : 0.15;
  let maxDiameter = viaSpec && viaSpec.throughHole ? viaSpec.throughHole.max : 6.3;
  let supportsMicro = false;
  if (std.name === 'FR4' && lc >= 2 && lc <= 12 && (data.thicknessMm || 1.6) <= 1.0) {
    supportsMicro = true; minDiameter = 0.1;
  }
  const all = [];
  for (const v of data.vias) {
    if (!v.hole || v.hole <= 0) continue;
    all.push({ d: mil2mm(v.hole), x: v.x, y: v.y, type: '过孔' });
  }
  for (const p of data.pads) {
    if (!p.hole || p.hole.type !== 'ROUND' || p.hole.width <= 0) continue;
    all.push({ d: mil2mm(p.hole.width), x: p.x, y: p.y, type: '焊盘孔' });
  }
  const violations = [];
  for (const h of all) {
    if (h.d < minDiameter) violations.push({ x: h.x, y: h.y, reason: `${h.type}直径 ${h.d.toFixed(3)}mm 小于最小值 ${minDiameter}mm`, type: h.type });
    if (h.d > maxDiameter) violations.push({ x: h.x, y: h.y, reason: `${h.type}直径 ${h.d.toFixed(3)}mm 大于最大值 ${maxDiameter}mm`, type: h.type });
  }
  let actual = '无孔';
  if (all.length) {
    const ds = all.map((h) => h.d);
    actual = `${Math.min(...ds).toFixed(3)}-${Math.max(...ds).toFixed(3)}mm`;
  }
  let desc = `${minDiameter}-${maxDiameter}mm`;
  if (supportsMicro) desc += ' (支持0.1mm微孔，板厚≤1mm)';
  const r = mk(8, 'pcb', '钻孔直径', actual, desc, violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

function checkViaPadDiameter(data, std) {
  const viaSpec = resolveViaSpec(std, data.layerCount);
  const minDiameter = viaSpec ? (viaSpec.minPadOuter ?? 0) : 0;
  const all = [];
  const violations = [];
  for (const v of data.vias) {
    if (!v.diameter || v.diameter <= 0) continue;
    const d = mil2mm(v.diameter);
    all.push(d);
    if (d < minDiameter) violations.push({ x: v.x, y: v.y, reason: `过孔外径 ${d.toFixed(3)}mm 小于最小值 ${minDiameter}mm`, type: 'via' });
  }
  for (const p of data.pads) {
    const outer = Math.max(p.w, p.h) > 0 ? mil2mm(Math.max(p.w, p.h)) : 0;
    if (outer <= 0) continue;
    all.push(outer);
    if (outer < minDiameter) violations.push({ x: p.x, y: p.y, reason: `焊盘外径 ${outer.toFixed(3)}mm 小于最小值 ${minDiameter}mm`, type: 'pad' });
  }
  const actual = all.length ? `最小${Math.min(...all).toFixed(3)}mm` : '无过孔/焊盘';
  const r = mk(9, 'pcb', '过孔/焊盘外径', actual, `最小${minDiameter}mm`, violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

function checkSlotWithCopper(data, std) {
  const slotMin = resolveSlotWithCopper(std, data.layerCountDesign) || { width: 0, length: 0 };
  const minW = slotMin.width; const minL = slotMin.length;
  const violations = []; const sizes = []; let count = 0;
  for (const p of data.pads) {
    if (!p.hole || p.hole.type !== 'SLOT' || !p.plated) continue;
    count += 1;
    const a = mil2mm(p.hole.width); const b = mil2mm(p.hole.height);
    const slotWidth = Math.min(a, b); const slotLength = Math.max(a, b);
    sizes.push(`槽宽${slotWidth.toFixed(3)}/槽长${slotLength.toFixed(3)}mm`);
    if (slotWidth < minW) violations.push({ x: p.x, y: p.y, reason: `槽宽 ${slotWidth.toFixed(3)}mm 小于最小值 ${minW}mm`, type: 'pad' });
    if (slotLength < minL) violations.push({ x: p.x, y: p.y, reason: `槽长 ${slotLength.toFixed(3)}mm 小于最小值 ${minL}mm`, type: 'pad' });
  }
  const actual = count ? `${count}个(${sizes.join(', ')})` : '无槽孔';
  const r = mk(10, 'pcb', '有铜槽孔', actual, `最小槽宽${minW}mm, 槽长${minL}mm`, violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

function checkSlotWithoutCopper(data, std) {
  const minW = std.slotWithoutCopperMinWidth;
  const violations = []; const sizes = []; let count = 0;
  for (const p of data.pads) {
    if (!p.hole || p.hole.type !== 'SLOT' || p.plated) continue;
    count += 1;
    const a = mil2mm(p.hole.width); const b = mil2mm(p.hole.height);
    const slotWidth = Math.min(a, b); const slotLength = Math.max(a, b);
    sizes.push(`槽宽${slotWidth.toFixed(3)}/槽长${slotLength.toFixed(3)}mm`);
    if (slotWidth < minW) violations.push({ x: p.x, y: p.y, reason: `槽宽 ${slotWidth.toFixed(3)}mm 小于最小值 ${minW}mm`, type: 'pad' });
  }
  const actual = count ? `${count}个(${sizes.join(', ')})` : '无槽孔';
  const r = mk(11, 'pcb', '无铜槽孔', actual, `最小槽宽${minW}mm`, violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

function outerCopperOz(data) {
  const vals = [];
  for (const [id, info] of data.layerPhys) {
    if ((id === 1 || id === 2) && info.thicknessMil > 0) vals.push(copperMilToOz(info.thicknessMil));
  }
  return vals.length ? Math.max(...vals) : 2; // 扩展的 DEFAULT_COPPER_THICKNESS (oz) 兜底
}

function checkMinTraceWidth(data, std) {
  const copperOz = outerCopperOz(data);
  const minW = resolveMinTrace(std, copperOz, data.layerCount).width;
  const violations = [];
  const widths = [];
  for (const t of data.tracks) {
    const w = mil2mm(t.width || 0);
    if (w > 0) widths.push(w);
    if (w < minW && w > 0) violations.push({ x: t.x1, y: t.y1, reason: `线宽 ${w.toFixed(3)}mm 小于最小值 ${minW}mm`, type: 'line' });
  }
  const actual = widths.length ? `最小${Math.min(...widths).toFixed(3)}mm` : '无线段';
  const r = mk(12, 'pcb', '最小线宽', actual,
    `最小${minW}mm (${data.layerCount >= 3 ? '多层板' : '单双面板'})`, violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

function checkPluginPadRingWithCopper(data, std) {
  const isMulti = data.layerCount >= 3;
  const ideal = isMulti ? 0.20 : 0.25;
  const limit = isMulti ? 0.15 : 0.18;
  const violations = [];
  let minRing = Infinity; let count = 0;
  for (const p of data.pads) {
    if (!p.hole || !p.plated) continue;
    if (p.hole.width <= 0) continue;
    const outer = Math.max(p.w, p.h) > 0 ? mil2mm(Math.max(p.w, p.h)) : 0;
    const holeMm = p.hole.type === 'SLOT' ? mil2mm(Math.min(p.hole.width, p.hole.height)) : mil2mm(p.hole.width);
    if (outer <= 0 || holeMm <= 0) continue;
    const ring = (outer - holeMm) / 2;
    count += 1;
    if (ring < minRing) minRing = ring;
    if (ring < ideal) {
      violations.push({ x: p.x, y: p.y, reason: ring < limit ? `焊环 ${ring.toFixed(3)}mm 小于极限 ${limit}mm` : `焊环 ${ring.toFixed(3)}mm 小于建议 ${ideal}mm`, type: 'pad' });
    }
  }
  let actual; let result;
  if (count === 0) { actual = '无插件焊盘'; result = 'success'; }
  else {
    actual = `最小${minRing.toFixed(3)}mm`;
    result = minRing < limit ? 'error' : (minRing < ideal ? 'warning' : 'success');
  }
  const r = mk(15, 'pcb', '有铜插件焊盘焊环', actual, `建议≥${ideal} / 极限${limit}mm(${isMulti ? '多层板' : '双面板'})`, result);
  return withViolations(r, violations);
}

function checkPluginPadRingWithoutCopper(data) {
  const ideal = 0.45;
  const violations = [];
  let minRing = Infinity; let count = 0;
  for (const p of data.pads) {
    if (!p.hole || p.plated) continue;
    if (p.hole.width <= 0) continue;
    const outer = Math.max(p.w, p.h) > 0 ? mil2mm(Math.max(p.w, p.h)) : 0;
    const holeMm = p.hole.type === 'SLOT' ? mil2mm(Math.min(p.hole.width, p.hole.height)) : mil2mm(p.hole.width);
    if (outer <= 0 || holeMm <= 0) continue;
    const ring = (outer - holeMm) / 2;
    count += 1;
    if (ring < minRing) minRing = ring;
    if (ring < ideal) violations.push({ x: p.x, y: p.y, reason: `焊环 ${ring.toFixed(3)}mm 小于建议 ${ideal}mm`, type: 'pad' });
  }
  let actual; let result;
  if (count === 0) { actual = '无无铜插件焊盘'; result = 'success'; }
  else { actual = `最小${minRing.toFixed(3)}mm`; result = minRing < ideal ? 'error' : 'success'; }
  const r = mk(16, 'pcb', '无铜插件焊盘焊环', actual, `建议≥${ideal}mm`, result);
  return withViolations(r, violations);
}

/* ---- SMT 1-7 ---- */

function checkSolderingSides(data, smtStd) {
  let hasTop = false; let hasBot = false;
  for (const p of data.pads) {
    if (p.layer === 1) hasTop = true;
    else if (p.layer === 2) hasBot = true;
  }
  const dual = hasTop && hasBot;
  let actual;
  if (dual) actual = 'TOP + BOT（双面）';
  else if (hasTop) actual = 'TOP（单面）';
  else if (hasBot) actual = 'BOT（单面）';
  else actual = '无贴片焊盘';
  const supportDual = smtStd.solderingSides.includes('both');
  const bad = dual && !supportDual;
  if (bad) actual += '（超出标准：当前标准仅支持单面焊接）';
  return mk(1, 'smt', '焊接面', actual, supportDual ? '支持双面' : '仅支持单面', bad ? 'error' : 'success');
}

function checkSmtLayerCount(data, smtStd) {
  const lc = data.layerCountDesign;
  const actual = lc > 0 ? `${lc}层` : '未知';
  const bad = smtStd.layerCounts.length > 0 && !smtStd.layerCounts.includes(lc);
  const sv = smtStd.layerCounts.length > 0 ? `支持${smtStd.layerCounts.join('/')}层` : '支持无限制';
  return mk(2, 'smt', '层数', bad ? `${actual}（不符合当前标准）` : actual, sv, bad ? 'error' : 'success');
}

function checkSmtBoardThickness(ctx, smtStd) {
  const t = ctx.thicknessMm;
  const bad = t < smtStd.thicknessRange.min || t > smtStd.thicknessRange.max;
  return mk(3, 'smt', '板厚', bad ? `${t}mm（不符合当前标准）` : `${t}mm`,
    `${smtStd.thicknessRange.min}-${smtStd.thicknessRange.max}mm`, bad ? 'error' : 'success');
}

function checkSmtBoardSize(data, smtStd) {
  const o = data.outline;
  if (!o) return mk(4, 'smt', '纵横尺寸', '无法计算尺寸', '', 'warning');
  const w = mil2mm(o.x2 - o.x1); const h = mil2mm(o.y2 - o.y1);
  const sr = smtStd.sizeRange;
  const bad = w < sr.minWidth || w > sr.maxWidth || h < sr.minLength || h > sr.maxLength;
  return mk(4, 'smt', '纵横尺寸', `${w.toFixed(2)}x${h.toFixed(2)}mm`,
    `${sr.minWidth}x${sr.minLength} - ${sr.maxWidth}x${sr.maxLength}mm`, bad ? 'error' : 'success');
}

/* ---- PCB 13：最小线距（同层走线两两，边到边） ---- */
function checkMinTraceSpacing(data, std) {
  const copperOz = outerCopperOz(data);
  const minSpacing = resolveMinTrace(std, copperOz, data.layerCount).spacing;
  const minSpacingMil = mm2mil(minSpacing);
  const violations = [];
  let minActualSpacing = Infinity;

  const byLayer = new Map();
  for (const t of data.tracks) {
    if (!Number.isFinite(t.x1) || !Number.isFinite(t.y1) || !Number.isFinite(t.x2) || !Number.isFinite(t.y2)) continue;
    const list = byLayer.get(t.layer) || [];
    list.push(t);
    byLayer.set(t.layer, list);
  }
  for (const arr of byLayer.values()) {
    for (let i = 0; i < arr.length; i++) {
      const a = arr[i];
      const aw = Number(a.width) || 0;
      const ax1 = Math.min(a.x1, a.x2); const ax2 = Math.max(a.x1, a.x2);
      const ay1 = Math.min(a.y1, a.y2); const ay2 = Math.max(a.y1, a.y2);
      for (let j = i + 1; j < arr.length; j++) {
        const b = arr[j];
        if (a.net && b.net && a.net === b.net) continue; // 同网不判间距（同官方）
        const bw = Number(b.width) || 0;
        const margin = (aw + bw) / 2 + minSpacingMil;
        const bx1 = Math.min(b.x1, b.x2); const bx2 = Math.max(b.x1, b.x2);
        const by1 = Math.min(b.y1, b.y2); const by2 = Math.max(b.y1, b.y2);
        if (ax2 + margin < bx1 || bx2 + margin < ax1 || ay2 + margin < by1 || by2 + margin < ay1) continue;
        const seg1 = { x1: a.x1, y1: a.y1, x2: a.x2, y2: a.y2 };
        const seg2 = { x1: b.x1, y1: b.y1, x2: b.x2, y2: b.y2 };
        const centerDistMil = calculateLineSegmentDistance(seg1, seg2);
        const edgeSpacingMil = centerDistMil - (aw + bw) / 2;
        if (edgeSpacingMil > 0 && edgeSpacingMil < minActualSpacing) minActualSpacing = edgeSpacingMil;
        if (edgeSpacingMil > 0 && edgeSpacingMil < minSpacingMil) {
          const midX = (a.x1 + a.x2 + b.x1 + b.x2) / 4;
          const midY = (a.y1 + a.y2 + b.y1 + b.y2) / 4;
          violations.push({
            x: midX, y: midY,
            reason: `线对线距 ${mil2mm(edgeSpacingMil).toFixed(3)}mm 小于最小值 ${minSpacing}mm`,
            type: 'spacing'
          });
        }
      }
    }
  }
  const lineLineMm = minActualSpacing !== Infinity ? mil2mm(minActualSpacing).toFixed(3) : null;
  const actual = lineLineMm ? `线对线${lineLineMm}mm` : '符合要求';
  const r = mk(13, 'pcb', '最小线距', actual,
    `最小${minSpacing}mm (${data.layerCount >= 3 ? '多层板' : '单双面板'})`,
    violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

/* ---- PCB 14：焊盘/过孔到线间距 ---- */
function checkPadToLineSpacing(data, std) {
  const minSpacing = std.minPadToLineSpacing;
  const minSpacingMil = mm2mil(minSpacing);
  const violations = [];
  let minActualSpacing = Infinity;

  const lineCache = data.tracks.map((t) => ({
    net: t.net || '',
    layer: String(t.layer),
    widthMil: Number(t.width) || 0,
    seg: { x1: t.x1, y1: t.y1, x2: t.x2, y2: t.y2 },
    bbox: {
      minX: Math.min(t.x1, t.x2), maxX: Math.max(t.x1, t.x2),
      minY: Math.min(t.y1, t.y2), maxY: Math.max(t.y1, t.y2)
    }
  }));
  const viaCache = data.vias.map((v) => ({
    net: v.net || '',
    x: v.x, y: v.y,
    radiusMil: v.diameter > 0 ? v.diameter / 2 : 0
  }));
  const pourRegions = (data.copperPolys || [])
    .filter((p) => p.net && Array.isArray(p.points) && p.points.length >= 3)
    .map((p) => ({ net: p.net, layer: String(p.layer), pts: p.points }));

  const inRegion = (x, y, rg) => pointInPolygon({ x, y }, rg.pts);
  const hitsBox = (lc, x0, x1, y0, y1, margin) => !(
    lc.bbox.maxX + margin < x0 || lc.bbox.minX - margin > x1
    || lc.bbox.maxY + margin < y0 || lc.bbox.minY - margin > y1);

  // 焊盘
  for (const p of data.pads) {
    const padLayer = String(p.layer);
    const padIsMulti = Number(p.layer) === 12;
    if (!(p.w > 0 && p.h > 0)) continue;
    if (p.padType === 'POLYGON') continue; // 同扩展：多边形焊盘 padOuterMil=0 跳过
    const padX = p.x; const padY = p.y;
    const halfW = p.w / 2; const halfH = p.h / 2;
    const padIsRect = p.padType === 'RECT';
    const padRot = Number(p.rotRad) || 0;
    const padExtent = Math.hypot(halfW, halfH);
    const clrPadLine = (seg, lineHalfW) => padIsRect
      ? padRectToSegClearanceMil(padX, padY, halfW, halfH, padRot, seg, lineHalfW)
      : padOvalToSegClearanceMil(padX, padY, halfW, halfH, padRot, seg, lineHalfW);

    const sameLayerLines = padIsMulti ? lineCache : lineCache.filter((lc) => lc.layer === padLayer);
    const cand = [];
    for (const lc of sameLayerLines) {
      if (!hitsBox(lc, padX - padExtent, padX + padExtent, padY - padExtent, padY + padExtent,
        lc.widthMil / 2 + minSpacingMil)) continue;
      cand.push(lc);
    }
    const padNets = new Set();
    if (p.net) padNets.add(p.net);
    const clr = new Map();
    for (const lc of cand) {
      const c = clrPadLine(lc.seg, lc.widthMil / 2);
      clr.set(lc, c);
      if (c <= 0 && lc.net) padNets.add(lc.net); // 几何相接 → 同网络
    }
    for (const vc of viaCache) {
      if (vc.radiusMil <= 0) continue;
      if (Math.hypot(vc.x - padX, vc.y - padY) <= padExtent + vc.radiusMil && vc.net) padNets.add(vc.net);
    }
    for (const rg of pourRegions) {
      if (rg.layer === padLayer && inRegion(padX, padY, rg)) padNets.add(rg.net);
    }
    for (const lc of cand) {
      if (lc.net && padNets.has(lc.net)) continue;
      const edgeSpacingMil = clr.get(lc);
      if (edgeSpacingMil <= 0 && !(lc.net && padNets.size > 0)) continue;
      if (edgeSpacingMil < minActualSpacing) minActualSpacing = edgeSpacingMil;
      if (edgeSpacingMil < minSpacingMil) {
        violations.push({
          x: padX, y: padY,
          reason: `焊盘到线距 ${Math.max(0, mil2mm(edgeSpacingMil)).toFixed(3)}mm 小于最小值 ${minSpacing}mm`,
          type: 'pad-line'
        });
      }
    }
  }

  // 过孔（贯穿各层，不按层过滤）
  for (const vc of viaCache) {
    if (vc.radiusMil <= 0) continue;
    const cand = [];
    for (const lc of lineCache) {
      if (!hitsBox(lc, vc.x - vc.radiusMil, vc.x + vc.radiusMil, vc.y - vc.radiusMil, vc.y + vc.radiusMil,
        lc.widthMil / 2 + minSpacingMil)) continue;
      cand.push(lc);
    }
    const viaNets = new Set();
    if (vc.net) viaNets.add(vc.net);
    const dist = new Map();
    for (const lc of cand) {
      const d = pointToLineSegmentDistance({ x: vc.x, y: vc.y }, lc.seg);
      dist.set(lc, d);
      if (d <= vc.radiusMil + lc.widthMil / 2 && lc.net) viaNets.add(lc.net);
    }
    for (const rg of pourRegions) {
      if (inRegion(vc.x, vc.y, rg)) viaNets.add(rg.net);
    }
    for (const lc of cand) {
      if (lc.net && viaNets.has(lc.net)) continue;
      const edgeSpacingMil = dist.get(lc) - vc.radiusMil - lc.widthMil / 2;
      if (edgeSpacingMil <= 0 && !(lc.net && viaNets.size > 0)) continue;
      if (edgeSpacingMil < minActualSpacing) minActualSpacing = edgeSpacingMil;
      if (edgeSpacingMil < minSpacingMil) {
        violations.push({
          x: vc.x, y: vc.y,
          reason: `过孔到线距 ${Math.max(0, mil2mm(edgeSpacingMil)).toFixed(3)}mm 小于最小值 ${minSpacing}mm`,
          type: 'via-line'
        });
      }
    }
  }

  let actual;
  if (minActualSpacing !== Infinity) actual = `最小${Math.max(0, mil2mm(minActualSpacing)).toFixed(3)}mm`;
  else if (data.pads.length === 0 && data.vias.length === 0) actual = '无焊盘/过孔';
  else if (data.tracks.length === 0) actual = '无走线';
  else actual = '符合要求';
  const r = mk(14, 'pcb', '焊盘/过孔到线间距', actual, `最小${minSpacing}mm`,
    violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

/* ---- PCB 17：BGA 焊盘 ---- */
function checkBgaPad(data) {
  const isMultilayer = data.layerCount >= 3;
  const minDiameter = 0.2;
  const minPadToLine = isMultilayer ? 0.09 : 0.10;
  const minPadToLineMil = mm2mil(minPadToLine);
  const violations = [];
  let minDiameterMm = Infinity;
  let minSpacingToLineMm = Infinity;
  let bgaPadCount = 0;

  const bgaComps = (data.components || []).filter((c) => /BGA/i.test(c.footprint || ''));
  for (const comp of bgaComps) {
    for (const p of comp.pads || []) {
      if (!(p.w > 0 && p.h > 0)) continue;
      const mx = Math.max(p.w, p.h); const mn = Math.min(p.w, p.h);
      const outerMil = mx / mn > 2 ? mn : mx;
      const padRadiusMil = outerMil / 2;
      const diameterMm = mil2mm(outerMil);
      bgaPadCount += 1;
      if (diameterMm < minDiameterMm) minDiameterMm = diameterMm;
      if (diameterMm < minDiameter) {
        violations.push({ x: p.x, y: p.y, reason: `BGA焊盘直径 ${diameterMm.toFixed(3)}mm 小于 ${minDiameter}mm`, type: 'pad' });
      }
      for (const lc of data.tracks) {
        if (String(lc.layer) !== String(p.layer)) continue;
        const centerDistMil = pointToLineSegmentDistance({ x: p.x, y: p.y },
          { x1: lc.x1, y1: lc.y1, x2: lc.x2, y2: lc.y2 });
        const edgeSpacingMil = centerDistMil - padRadiusMil - (lc.width || 0) / 2;
        if (edgeSpacingMil <= 0) continue;
        const spacingMm = mil2mm(edgeSpacingMil);
        if (spacingMm < minSpacingToLineMm) minSpacingToLineMm = spacingMm;
        if (edgeSpacingMil < minPadToLineMil) {
          violations.push({ x: p.x, y: p.y,
            reason: `BGA焊盘到线 ${spacingMm.toFixed(3)}mm 小于 ${minPadToLine}mm`, type: 'pad' });
        }
      }
    }
  }

  let actual;
  if (bgaPadCount === 0) actual = bgaComps.length > 0 ? `识别${bgaComps.length}个BGA元件但无焊盘` : '无BGA焊盘';
  else actual = `最小直径${minDiameterMm.toFixed(3)}mm / 最小到线${minSpacingToLineMm === Infinity ? '∞' : `${minSpacingToLineMm.toFixed(3)}mm`}`;
  const r = mk(17, 'pcb', 'BGA焊盘', actual,
    `直径≥${minDiameter} / 到线≥${minPadToLine}mm(${isMultilayer ? '多层板' : '双面板'},仅限沉金工艺)`,
    bgaPadCount > 0 && violations.length > 0 ? 'error' : 'success');
  return withViolations(r, violations);
}

/* ---- PCB 18：丝印字符 ---- */
function checkString(data, standardsDoc) {
  const shared = (standardsDoc && standardsDoc.sharedDfmStandards) || {};
  const minHeight = shared.minStringHeight != null ? shared.minStringHeight : 0.8;
  const minWidth = shared.minStringWidth != null ? shared.minStringWidth : 0.15;
  const texts = [].concat(data.strings || [], data.designatorTexts || []);
  const violations = [];
  let minFontMm = Infinity;
  let minWidthMm = Infinity;
  let count = 0;
  for (const t of texts) {
    const fontSizeMil = Number(t.fontSize) || 0;
    const lineWidthMil = Number(t.strokeWidth) || 0;
    if (fontSizeMil <= 0) continue;
    count += 1;
    const fontMm = mil2mm(fontSizeMil);
    const widthMm = mil2mm(lineWidthMil);
    if (fontMm < minFontMm) minFontMm = fontMm;
    if (widthMm > 0 && widthMm < minWidthMm) minWidthMm = widthMm;
    if (fontMm < minHeight || (widthMm > 0 && widthMm < minWidth)) {
      violations.push({
        x: t.x || 0, y: t.y || 0, id: t.ref || '',
        reason: `字符 高度${fontMm.toFixed(3)}/粗细${widthMm.toFixed(3)}mm 小于 高度${minHeight}/粗细${minWidth}mm`,
        type: 'string'
      });
    }
  }
  let actual;
  if (count === 0) actual = '无丝印字符';
  else actual = `检查${count}个字符,最小高度${minFontMm.toFixed(3)}/粗细${minWidthMm.toFixed(3)}mm`;
  const r = mk(18, 'pcb', '丝印字符', actual, `高度≥${minHeight}mm, 粗细≥${minWidth}mm`,
    count > 0 && violations.length > 0 ? 'error' : 'success');
  return withViolations(r, violations);
}

/* ---- SMT 5：最小封装 ---- */
function checkSmtMinPackage(data, smtStd, standardsDoc) {
  const eiaList = (standardsDoc && standardsDoc.eiaPackageSizes) || ['01005', '0201', '0402', '0603', '0805', '1206'];
  const common = (standardsDoc && standardsDoc.commonPackages) || eiaList;
  const violations = [];
  let smallestPkg = null;
  for (const c of data.components || []) {
    const pkg = normalizeEiaPackage(c.footprint, eiaList);
    if (!pkg) continue;
    if (smallestPkg === null || isPackageSmaller(pkg, smallestPkg, common)) smallestPkg = pkg;
    if (isPackageSmaller(pkg, smtStd.minPackage, common)) {
      violations.push({
        x: c.x, y: c.y, id: c.ref,
        reason: `位号${c.ref} 封装 ${c.footprint}(${pkg}) 小于最小 ${smtStd.minPackage}`,
        type: 'component'
      });
    }
  }
  const actual = smallestPkg || '无贴片阻容封装';
  const r = mk(5, 'smt', '最小封装', actual, `最小${smtStd.minPackage}`,
    violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

/* ---- SMT 6：最小 IC 引脚间距（非 BGA，pad>=4） ---- */
function checkSmtIcPinPitch(data, smtStd) {
  const violations = [];
  let minPitchMm = Infinity;
  const outerLayersOf = (layer) => (String(layer) === '12' ? new Set(['1', '2']) : new Set([String(layer)]));
  const shareLayer = (a, b) => {
    const sa = outerLayersOf(a);
    for (const l of outerLayersOf(b)) if (sa.has(l)) return true;
    return false;
  };
  for (const c of data.components || []) {
    const pads = c.pads || [];
    if (pads.length < 4) continue;
    if (/BGA/i.test(c.footprint || '')) continue;
    let minMil = Infinity;
    for (let i = 0; i < pads.length; i++) {
      for (let j = i + 1; j < pads.length; j++) {
        if (!shareLayer(pads[i].layer, pads[j].layer)) continue;
        const d = Math.hypot(pads[i].x - pads[j].x, pads[i].y - pads[j].y);
        if (d > 0 && d < minMil) minMil = d;
      }
    }
    if (!Number.isFinite(minMil)) continue;
    const pitchMm = mil2mm(minMil);
    if (pitchMm < minPitchMm) minPitchMm = pitchMm;
    if (pitchMm < smtStd.icPinPitchMin) {
      violations.push({
        x: c.x, y: c.y, id: c.ref,
        reason: `位号${c.ref} IC引脚间距 ${pitchMm.toFixed(3)}mm 小于 ${smtStd.icPinPitchMin}mm`,
        type: 'component'
      });
    }
  }
  const actual = Number.isFinite(minPitchMm) ? `最小${minPitchMm.toFixed(3)}mm` : '无IC器件';
  const r = mk(6, 'smt', '最小IC引脚间距', actual, `最小${smtStd.icPinPitchMin}mm`,
    violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

/* ---- SMT 7：BGA 球径间距 ---- */
function checkSmtBgaPitch(data, smtStd) {
  const violations = [];
  let minPitchMm = Infinity;
  for (const c of data.components || []) {
    if (!/BGA/i.test(c.footprint || '')) continue;
    const pads = c.pads || [];
    if (pads.length < 2) continue;
    let minMil = Infinity;
    for (let i = 0; i < pads.length; i++) {
      for (let j = i + 1; j < pads.length; j++) {
        const d = Math.hypot(pads[i].x - pads[j].x, pads[i].y - pads[j].y);
        if (d > 0 && d < minMil) minMil = d;
      }
    }
    if (!Number.isFinite(minMil)) continue;
    const pitchMm = Math.round(mil2mm(minMil) * 100) / 100;
    if (pitchMm < minPitchMm) minPitchMm = pitchMm;
    if (pitchMm < smtStd.bgaPitchMin) {
      violations.push({
        x: c.x, y: c.y, id: c.ref,
        reason: `位号${c.ref} BGA球间距 ${pitchMm.toFixed(3)}mm 小于 ${smtStd.bgaPitchMin}mm`,
        type: 'component'
      });
    }
  }
  const actual = Number.isFinite(minPitchMm) ? `最小${minPitchMm.toFixed(3)}mm` : '无BGA器件';
  const r = mk(7, 'smt', 'BGA球径间距', actual, `最小${smtStd.bgaPitchMin}mm`,
    violations.length ? 'error' : 'success');
  return withViolations(r, violations);
}

/* ---- 汇总（25 项，顺序固定） ---- */

/**
 * 跑 DFM 检查。
 * @param {string} pcbPath
 * @param {object} standardsDoc rules/jlc-dfm-standards.json
 * @param {object} opts {material:'FR4', thicknessMm:1.6, smtStandard:'economy'}
 */
function check(pcbPath, standardsDoc, opts) {
  const o = opts || {};
  const material = o.material || 'FR4';
  const thicknessMm = o.thicknessMm === undefined ? 1.6 : Number(o.thicknessMm);
  const smtStandardKey = o.smtStandard || 'economy';
  const std = (standardsDoc.materials || {})[material];
  const smtStd = (standardsDoc.smtStandards || {})[smtStandardKey];
  if (!std) throw new Error('unsupported material: ' + material);
  if (!smtStd) throw new Error('unsupported smtStandard: ' + smtStandardKey);

  const data = loadDfmData(pcbPath);
  data.thicknessMm = thicknessMm;
  const ctx = { material, thicknessMm, standards: standardsDoc };
  const items = [];
  items.push(checkMaterialType(std, ctx));
  items.push(checkLayerCount(data, std));
  items.push(checkBoardSize(data, std));
  items.push(checkBoardThickness(std, ctx));
  items.push(checkOuterCopper(data, std));
  items.push(checkInnerCopper(data, std));
  items.push(checkViaType(data, std));
  items.push(checkHoleDiameter(data, std));
  items.push(checkViaPadDiameter(data, std));
  items.push(checkSlotWithCopper(data, std));
  items.push(checkSlotWithoutCopper(data, std));
  items.push(checkMinTraceWidth(data, std));
  items.push(checkMinTraceSpacing(data, std));
  items.push(checkPadToLineSpacing(data, std));
  items.push(checkPluginPadRingWithCopper(data, std));
  items.push(checkPluginPadRingWithoutCopper(data));
  items.push(checkBgaPad(data));
  items.push(checkString(data, standardsDoc));

  items.push(checkSolderingSides(data, smtStd));
  items.push(checkSmtLayerCount(data, smtStd));
  items.push(checkSmtBoardThickness(ctx, smtStd));
  items.push(checkSmtBoardSize(data, smtStd));
  items.push(checkSmtMinPackage(data, smtStd, standardsDoc));
  items.push(checkSmtIcPinPitch(data, smtStd));
  items.push(checkSmtBgaPitch(data, smtStd));

  const summary = { total: items.length, success: 0, warning: 0, error: 0, skip: 0 };
  for (const it of items) summary[it.result] = (summary[it.result] || 0) + 1;

  return {
    schema: 'pcb-dfm/1',
    generatedAt: new Date().toISOString(),
    pcb: require('path').basename(pcbPath),
    config: { material, thickness_mm: thicknessMm, smtStandard: smtStandardKey },
    summary,
    items
  };
}

module.exports = {
  loadDfmData,
  check,
  copperMilToOz,
  resolveMaxSize, resolveViaSpec, resolveSlotWithCopper, resolveMinTrace, resolveOuterCopper,
  mil2mm, mm2mil,
  // 供合成数据单测直接调用（不依赖母本是否含 BGA / 小封装）
  checkMinTraceSpacing,
  checkPadToLineSpacing,
  checkBgaPad,
  checkString,
  checkSmtMinPackage,
  checkSmtIcPinPitch,
  checkSmtBgaPitch,
  helpers: {
    pointToLineSegmentDistance, calculateLineSegmentDistance, segmentToBoxDistance,
    padRectToSegClearanceMil, padOvalToSegClearanceMil, normalizeEiaPackage, isPackageSmaller
  }
};
