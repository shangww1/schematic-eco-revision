'use strict';
/**
 * S0 探针 4（离线，node 宿主）：drc.js 的 pcbGeometry 能否解析 FILL / POURED 记录字段。
 *
 * 背景（PCB 设计计划 §2.3.1）：
 * - R2「回流连续性」需要下层 GND 铜的多边形覆盖，不能只有 {net, layer}。
 * - `scripts/lib/drc.js` 的 `pcbGeometry()` 目前把 POUR 收成 {net, layer}，
 *   对 FILL / POURED 没有处理；`geom.js` 也没有面积原语。
 * - 本探针只做读数：① pcbGeometry 实际给了什么；② 原始记录里能不能自己取到坐标。
 *
 * 用法：
 *   node scripts/pcb_s0_geometry.js [--pcb <path>] [--out <json>]
 * 不依赖 EDA；只读 PCB2.epcb2。
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : dflt;
}

const ROOT = path.resolve(__dirname, '..');
const pcbPath = arg('pcb', path.join(ROOT, '.work', 'probe-persist', 'pcb', 'PCB2.epcb2'));
const outPath = arg('out', '');

const E = require('./lib/eprj3');
const drc = require('./lib/drc');

function sha256File(p) {
  return crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');
}

function flattenNumbers(arr, out) {
  if (Array.isArray(arr)) {
    for (const v of arr) flattenNumbers(v, out);
  } else if (typeof arr === 'number' && Number.isFinite(arr)) {
    out.push(arr);
  }
}

function countPathArray(pathArr) {
  const nums = [];
  const cmds = [];
  if (Array.isArray(pathArr)) {
    for (const seg of pathArr) {
      if (Array.isArray(seg)) {
        flattenNumbers(seg, nums);
        for (const v of seg) if (typeof v === 'string') cmds.push(v);
      }
    }
  }
  const byCmd = {};
  for (const c of cmds) byCmd[c] = (byCmd[c] || 0) + 1;
  return { numericTokens: nums.length, approxPoints: Math.floor(nums.length / 2), commands: byCmd };
}

// ---- 1) pcbGeometry 实际输出 ------------------------------------------------
const geo = drc.pcbGeometry(pcbPath);
const counts = {
  pads: geo.pads.length,
  tracks: geo.tracks.length,
  vias: geo.vias.length,
  pours: geo.pours.length,
  strings: geo.strings.length,
  outline: !!geo.outline,
};
const pourKeySet = new Set();
for (const p of geo.pours) for (const k of Object.keys(p)) pourKeySet.add(k);
const poursHasGeometry = geo.pours.some((p) => Array.isArray(p.points) || Array.isArray(p.path) || p.x !== undefined);

// 顺带记一个影响 M1 的观察：pcbGeometry 的 outline 只认 polyType==='BOARD_OUTLINE'，
// 真实母本可能不是这种写法 → outline 为 null。这里实际找一次板框层。
let outlineLayerId = null;
let outlinePolyCount = 0;
if (!geo.outline) {
  for (const line of E.readLines(pcbPath)) {
    const r = E.parseRecord(line);
    if (!r) continue;
    if (r.type === 'LAYER' && r.body) {
      const nm = String(r.body.layerName || '');
      if (r.body.layerType === 'OUTLINE' && /board/i.test(nm)) {
        try { outlineLayerId = JSON.parse(r.id)[1]; } catch (e) { /* ignore */ }
      }
    }
  }
  if (outlineLayerId !== null) {
    for (const line of E.readLines(pcbPath)) {
      const r = E.parseRecord(line);
      if (r && r.type === 'POLY' && r.body && r.body.layerId === outlineLayerId) outlinePolyCount += 1;
    }
  }
}

// ---- 2) 原始记录扫描 --------------------------------------------------------
const lines = E.readLines(pcbPath);
const recType = {};
let fillTotal = 0, fillCopper = 0, fillNonCopper = 0, fillNetNamed = 0;
let fillNumericTokens = 0, fillApproxPoints = 0;
let pourTotal = 0, pourLayerCount = 0, pourNetCount = 0, pourNumericTokens = 0, pourApproxPoints = 0;
let pouredTotal = 0, pouredWithFill = 0, pouredNumericTokens = 0, pouredApproxPoints = 0;
const pourIds = new Set();
const pouredIds = [];
const pourSamples = [];
const pouredSamples = [];
// 层 id 约定（DFM 扩展源码注释）：1=Top, 2=Bottom, 15..44=Inner, 361..391=Dielectric
function isCopperLayer(id) {
  return id === 1 || id === 2 || (id >= 15 && id <= 44);
}

for (const line of lines) {
  const r = E.parseRecord(line);
  if (!r) continue;
  recType[r.type] = (recType[r.type] || 0) + 1;
  if (r.type === 'FILL') {
    fillTotal += 1;
    const b = r.body || {};
    if (typeof b.layerId === 'number' && isCopperLayer(b.layerId)) fillCopper += 1; else fillNonCopper += 1;
    if (b.netName) fillNetNamed += 1;
    const cnt = countPathArray(b.path);
    fillNumericTokens += cnt.numericTokens;
    fillApproxPoints += cnt.approxPoints;
  } else if (r.type === 'POUR') {
    pourTotal += 1;
    const b = r.body || {};
    if (b.layerId !== undefined) pourLayerCount += 1;
    if (b.netName) pourNetCount += 1;
    if (r.id) pourIds.add(r.id);
    const cnt = countPathArray(b.path);
    pourNumericTokens += cnt.numericTokens;
    pourApproxPoints += cnt.approxPoints;
    if (pourSamples.length < 2) {
      pourSamples.push({ id: r.id, netName: b.netName, layerId: b.layerId, keys: Object.keys(b).sort() });
    }
  } else if (r.type === 'POURED') {
    pouredTotal += 1;
    const b = r.body || {};
    if (r.id) pouredIds.push(String(r.id));
    if (Array.isArray(b.pourFill) && b.pourFill.length) {
      pouredWithFill += 1;
      for (const pf of b.pourFill) {
        const cnt = countPathArray(pf.path);
        pouredNumericTokens += cnt.numericTokens;
        pouredApproxPoints += cnt.approxPoints;
      }
    }
    if (pouredSamples.length < 1) {
      pouredSamples.push({ id: r.id, keys: Object.keys(b).sort(), pourFillLen: Array.isArray(b.pourFill) ? b.pourFill.length : 0 });
    }
  }
}

// POURED 与 POUR 的关联：POURED 的 id 形如 ["POURED","<pourId>"]
function pouredKey(idStr) {
  try {
    const a = JSON.parse(idStr);
    return Array.isArray(a) && a[1] ? String(a[1]) : String(idStr);
  } catch (e) {
    return String(idStr);
  }
}
let matched = 0; const unmatched = [];
for (const id of pouredIds) {
  const k = pouredKey(id);
  if (pourIds.has(k)) matched += 1; else unmatched.push(k);
}

const result = {
  probe: 'S0-4',
  name: 'pcbGeometry 能否解析 FILL / POURED',
  generatedAt: new Date().toISOString(),
  pcb: path.basename(pcbPath),
  sha256: sha256File(pcbPath),
  recordTypes: recType,
  pcbGeometry: {
    counts,
    poursKeys: Array.from(pourKeySet).sort(),
    poursHasGeometry,
    poursSample: geo.pours.slice(0, 3),
    outlineLayerId,
    outlinePolyCount,
    outlineNote: geo.outline ? null : 'outline=null：drc.js 只认 polyType===BOARD_OUTLINE；本板板框在 layerId=' + outlineLayerId + ' 的 POLY 记录中（polyType=NORMAL），M1 需按板框层识别',
  },
  rawRecords: {
    FILL: { total: fillTotal, nonCopperLike: fillNonCopper, copperLike: fillCopper, withNetName: fillNetNamed,
      numericTokens: fillNumericTokens, approxPoints: fillApproxPoints },
    POUR: { total: pourTotal, withLayerId: pourLayerCount, withNetName: pourNetCount,
      numericTokens: pourNumericTokens, approxPoints: pourApproxPoints, samples: pourSamples },
    POURED: { total: pouredTotal, withPourFill: pouredWithFill,
      numericTokens: pouredNumericTokens, approxPoints: pouredApproxPoints,
      hasLayerId: false, hasNetName: false,
      matchedPour: matched, unmatchedPour: unmatched.length, samples: pouredSamples },
  },
  finding: {
    drcPcbGeometryGivesPolygon: poursHasGeometry,
    drcPcbGeometryPoursSampleKeys: Array.from(pourKeySet).sort(),
    selfWrittenParserCanExtract: (pourApproxPoints > 0 || pouredApproxPoints > 0 || fillApproxPoints > 0),
    note: 'drc.js 的 pcbGeometry 只收 POUR 的 {net, layer}；FILL/POURED 未处理，且 geom.js 无面积原语。原始记录里 POUR/POURED/FILL 的 path / pourFill[].path 均带数值坐标，可自写解析；POURED 本身无 layerId/netName，需通过 id 关联 POUR（或另找映射）。',
  },
};

const text = JSON.stringify(result, null, 2) + '\n';
if (outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, text, 'utf8');
}
process.stdout.write(text);
