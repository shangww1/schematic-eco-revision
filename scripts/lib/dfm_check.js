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
 * 本轮已移植：PCB 1,2,3,4,5,6,7,8,9,10,11,12,15,16；SMT 1,2,3,4
 * 本轮 SKIP：PCB 13,14,17,18；SMT 5,6,7（原因见 SKIPPED）
 */
const drc = require('./drc');
const E = require('./eprj3');
const G = require('./geom');

const MM_PER_MIL = 0.0254;
const mil2mm = (mil) => mil * MM_PER_MIL;
const mm2mil = (mm) => mm / MM_PER_MIL;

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
  const pads = [];
  for (const r of recs) {
    if (r.type !== 'COMPONENT') continue;
    const b = r.body || {};
    const ref = refByComp.get(r.id) || r.id;
    const fpAttr = recs.find((a) => a.type === 'ATTR' && a.body && a.body.key === 'Footprint' && a.body.parentId === r.id);
    const fpDoc = fpAttr ? fpDocs.get(fpAttr.body.value) : null;
    if (!fpDoc) continue;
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
      pads.push({
        ref, num: String(pb.num), net,
        x: G.round(b.x + off.x), y: G.round(b.y + off.y),
        w: d.width || 20, h: d.height || 20,
        hole, plated: pb.plated !== false, layer: pb.layerId || 1
      });
    }
  }

  const geo = drc.pcbGeometry(pcbPath);
  return {
    pads, tracks, vias, strings,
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

/* ---- 汇总（25 项，顺序固定） ---- */

const SKIPPED = [
  { number: 13, group: 'pcb', item: '最小线距', reason: 'M1 未移植：扩展实现为 O(N²) 线段精确间距 (~330 行)；离线等价需自写，留待后续' },
  { number: 14, group: 'pcb', item: '焊盘/过孔到线间距', reason: 'M1 未移植：扩展用矩形精确间距 + getConnectedPrimitives 连通推断 (~300 行)；离线等价需自写，留待后续' },
  { number: 17, group: 'pcb', item: 'BGA焊盘', reason: 'M1 未移植：需 BGA 元件识别 + BGA 焊盘到线间距，留待后续' },
  { number: 18, group: 'pcb', item: '丝印字符', reason: 'M1 未移植：需 ATTR 位号文本几何 + 丝印阈值，留待后续' },
  { number: 5, group: 'smt', item: '最小封装', reason: 'M1 未移植：需元件 footprint 名 → EIA 封装归一，留待后续' },
  { number: 6, group: 'smt', item: '最小IC引脚间距', reason: 'M1 未移植：需多引脚元件焊盘坐标聚合，留待后续' },
  { number: 7, group: 'smt', item: 'BGA球径间距', reason: 'M1 未移植：需 BGA 识别 + 焊盘坐标聚合，留待后续' }
];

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
  items.push(skipped(13, 'pcb', '最小线距', SKIPPED[0].reason));
  items.push(skipped(14, 'pcb', '焊盘/过孔到线间距', SKIPPED[1].reason));
  items.push(checkPluginPadRingWithCopper(data, std));
  items.push(checkPluginPadRingWithoutCopper(data));
  items.push(skipped(17, 'pcb', 'BGA焊盘', SKIPPED[2].reason));
  items.push(skipped(18, 'pcb', '丝印字符', SKIPPED[3].reason));

  items.push(checkSolderingSides(data, smtStd));
  items.push(checkSmtLayerCount(data, smtStd));
  items.push(checkSmtBoardThickness(ctx, smtStd));
  items.push(checkSmtBoardSize(data, smtStd));
  items.push(skipped(5, 'smt', '最小封装', SKIPPED[4].reason));
  items.push(skipped(6, 'smt', '最小IC引脚间距', SKIPPED[5].reason));
  items.push(skipped(7, 'smt', 'BGA球径间距', SKIPPED[6].reason));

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
  mil2mm, mm2mil
};
