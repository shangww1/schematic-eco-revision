'use strict';
/**
 * 板况摘要 CLI（离线，M2 约束链输入）。
 *
 * 用法：
 *   node scripts/pcb_board_summary.js --pcb <path.epcb2> [--rules rules/pcb-rules.json]
 *        [--board-id pcb2] [--out <json>]
 *
 * 输出（stdout 与 --out 同）：
 *   { schema:'pcb-board-summary/1', generatedAt, board_id, pcb, pcbSha256,
 *     layers:[{id,name,type}], nets:[...], refs:[...], counts:{...}, min_trace_width_mil }
 *
 * 只读，不改 .epcb2。数据全部来自离线解析（drc.pcbGeometry + LAYER/COMPONENT 记录）。
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const E = require('./lib/eprj3');
const drc = require('./lib/drc');

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : dflt;
}

const pcbPath = arg('pcb');
const rulesPath = arg('rules', '');
const boardIdArg = arg('board-id', '');
const outPath = arg('out', '');

if (!pcbPath) {
  console.error('usage: node scripts/pcb_board_summary.js --pcb <path.epcb2> [--rules <pcb-rules.json>] [--board-id <id>] [--out <json>]');
  process.exit(2);
}

const COPPER_TYPES = new Set(['TOP', 'BOTTOM', 'SIGNAL']);

const lines = E.readLines(pcbPath);
const docs = drc.docSplit(lines);
const main = docs.find((d) => d.docType === 'PCB') || docs[docs.length - 1] || { records: [] };

// 铜层：LAYER 记录 use=true 且 layerType ∈ {TOP,BOTTOM,SIGNAL}
const layers = [];
let componentCount = 0;
const designatorByParent = new Map();
for (const r of main.records) {
  if (r.type === 'ATTR' && r.body && r.body.key === 'Designator' && r.body.parentId) {
    designatorByParent.set(r.body.parentId, String(r.body.value || ''));
  }
}
const componentRefs = new Set();
for (const r of main.records) {
  if (r.type === 'LAYER' && r.body && r.body.use === true && COPPER_TYPES.has(r.body.layerType)) {
    let id;
    try { const a = JSON.parse(String(r.id)); id = Array.isArray(a) ? Number(a[1]) : Number(a); } catch (e) { continue; }
    if (!Number.isFinite(id)) continue;
    layers.push({ id, name: String(r.body.layerName || ''), type: String(r.body.layerType) });
  } else if (r.type === 'COMPONENT') {
    componentCount += 1;
    // 位号全集：含 0 焊盘的元件（如 LCD1），否则 refs 会少于 components
    const ref = designatorByParent.get(r.id);
    if (ref) componentRefs.add(ref);
  }
}
layers.sort((a, b) => a.id - b.id);

const geo = drc.pcbGeometry(pcbPath);
const netSet = new Set();
for (const p of geo.pads) if (p.net) netSet.add(String(p.net));
for (const t of geo.tracks) if (t.net) netSet.add(String(t.net));
for (const v of geo.vias) if (v.net) netSet.add(String(v.net));
// 离线收集 netType（网络类）与 differentialName（差分对名，通常为空）。
// 注意：NET 记录 id 里的网名（["NET","<name>"]）含 220 个，其中 44 个无任何焊盘/走线几何
// （如 USB_DM/GPIO* 等残留声明）；在线 pcb_Net.getAllNetsName() 与几何网名一致 = 176。
// 为与在线口径一致，nets 只取几何网名（焊盘/走线/过孔），不把 NET 记录声明名并入。
const netClassMap = {};
const diffPairSet = new Set();
const declaredNetNames = new Set();
for (const r of main.records) {
  if (r.type === 'NET' && r.body) {
    let n = r.body.name || r.body.netName || r.body.net;
    if (!n) {
      try {
        const a = JSON.parse(String(r.id));
        if (Array.isArray(a) && a.length > 1) n = a[1];
      } catch (e) { /* ignore */ }
    }
    if (n) declaredNetNames.add(String(n));
    const t = r.body.netType;
    if (n && t) {
      const key = String(t);
      if (!netClassMap[key]) netClassMap[key] = new Set();
      netClassMap[key].add(String(n));
    }
    if (r.body.differentialName) diffPairSet.add(String(r.body.differentialName));
  }
}
const netClasses = Object.keys(netClassMap).sort().map((name) => ({
  name, nets: Array.from(netClassMap[name]).sort(),
}));
const diffPairs = Array.from(diffPairSet).sort();
const refSet = new Set();
for (const p of geo.pads) if (p.ref) refSet.add(String(p.ref));
for (const r of componentRefs) refSet.add(r); // 组件位号全集（含 0 焊盘元件）

let minTrace = 3.54;
if (rulesPath) {
  try {
    const rulesDoc = JSON.parse(fs.readFileSync(rulesPath, 'utf8'));
    const r5 = rulesDoc && rulesDoc.rules && rulesDoc.rules.R5;
    if (r5) {
      const v = Number(r5.min_track_mil !== undefined ? r5.min_track_mil : r5.clearance_mil);
      if (Number.isFinite(v) && v > 0) minTrace = v;
    }
  } catch (e) { /* 保持默认 */ }
}

let boardId = boardIdArg;
if (!boardId) {
  boardId = path.basename(pcbPath).replace(/\.[^.]+$/, '').toLowerCase().replace(/[^a-z0-9_-]/g, '-');
}

const sha = crypto.createHash('sha256').update(fs.readFileSync(pcbPath)).digest('hex');

const out = {
  schema: 'pcb-board-summary/1',
  generatedAt: new Date().toISOString(),
  board_id: boardId,
  pcb: path.basename(pcbPath),
  pcbSha256: sha,
  layers,
  nets: Array.from(netSet).sort(),
  refs: Array.from(refSet).sort(),
  net_classes: netClasses,
  diff_pairs: diffPairs,
  counts: {
    components: componentCount,
    pads: geo.pads.length,
    tracks: geo.tracks.length,
    vias: geo.vias.length,
    strings: geo.strings.length,
    nets: netSet.size,
    refs: refSet.size,
    declared_nets: declaredNetNames.size,
  },
  min_trace_width_mil: minTrace,
};

const text = JSON.stringify(out, null, 2) + '\n';
if (outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, text, 'utf8');
}
process.stdout.write(text);
