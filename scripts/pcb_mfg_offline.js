'use strict';
/**
 * M5 制造证据：离线几何事实 CLI（只读，不碰 EDA）。
 *
 * 用法：
 *   node scripts/pcb_mfg_offline.js --pcb <path.epcb2> [--out <json>]
 *
 * 输出（L1–L4 校验用）：
 *   { schema:'pcb-mfg-offline/1', pcb, pcbSha256, generatedAt,
 *     counts:{pads,tracks,vias},
 *     vias:[{net,x,y,width,hole}],        // 过孔（hole 单位 mil；L3 逐孔径比对）
 *     thtPads:[{ref,num,net,hole}],        // 通孔焊盘（layer===12 且 pad.hole>0；hole 单位 mil）
 *     padsByLayer:{'1':n,'2':n,'12':n},
 *     smdByLayer:{'1':n,'2':n},            // 该层表贴焊盘数（hole===null 的焊盘）
 *     tier:'offline-parse' }
 *
 * 只读；不改 .epcb2。
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const drc = require('./lib/drc');

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : dflt;
}

const pcbPath = arg('pcb');
const outPath = arg('out', '');
if (!pcbPath) {
  console.error('usage: node scripts/pcb_mfg_offline.js --pcb <path.epcb2> [--out <json>]');
  process.exit(2);
}

const g = drc.pcbGeometry(pcbPath);
const r2 = (v) => (typeof v === 'number' ? Math.round(v * 100) / 100 : v);

const vias = (g.vias || []).map((v) => ({
  net: v.net || '', x: r2(v.x), y: r2(v.y), width: v.width, hole: v.hole
}));
const thtPads = (g.pads || [])
  .filter((p) => typeof p.hole === 'number' && p.hole > 0 && p.layer === 12)
  .map((p) => ({ ref: p.ref, num: p.num, net: p.net || '', hole: p.hole }));

const padsByLayer = {};
const smdByLayer = { '1': 0, '2': 0 };
for (const p of g.pads || []) {
  const k = String(p.layer);
  padsByLayer[k] = (padsByLayer[k] || 0) + 1;
  if (p.hole === null || p.hole === undefined) {
    if (k === '1' || k === '2') smdByLayer[k] = (smdByLayer[k] || 0) + 1;
  }
}

const result = {
  schema: 'pcb-mfg-offline/1',
  pcb: path.basename(pcbPath),
  pcbSha256: crypto.createHash('sha256').update(fs.readFileSync(pcbPath)).digest('hex'),
  generatedAt: new Date().toISOString(),
  counts: { pads: (g.pads || []).length, tracks: (g.tracks || []).length, vias: (g.vias || []).length },
  vias,
  thtPads,
  padsByLayer,
  smdByLayer,
  tier: 'offline-parse'
};

const text = JSON.stringify(result, null, 2) + '\n';
if (outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, text, 'utf8');
}
process.stdout.write(text);
