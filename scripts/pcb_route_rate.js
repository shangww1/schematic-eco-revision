'use strict';
/**
 * 布通率 CLI（离线，M4/S2，P5 取证用）。
 *
 * 用法：
 *   node scripts/pcb_route_rate.js --pcb <path.epcb2> [--nets a,b,c] [--tol 0.51] [--out <json>]
 *
 * 输出（stdout 与 --out 同）：
 *   { schema:'pcb-route-rate/1', pcb, pcbSha256, generatedAt, toleranceMil,
 *     targetNets, nets:[{net,present,pads,tracks,vias,components,required,routed,rate,fullyRouted}],
 *     totals:{required,routed,rate,unroutedNets}, counts:{pads,tracks,vias},
 *     method, tier:'offline-parse' }
 *
 * 只读；不改动 .epcb2；复用 scripts/lib/drc.pcbGeometry 与 scripts/lib/pcb_route_rate 纯函数。
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const drc = require('./lib/drc');
const routeRateLib = require('./lib/pcb_route_rate');

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : dflt;
}

const pcbPath = arg('pcb');
const outPath = arg('out', '');
const netsArg = arg('nets', '');
const tolArg = arg('tol', '');

if (!pcbPath) {
  console.error('usage: node scripts/pcb_route_rate.js --pcb <path.epcb2> [--nets a,b,c] [--tol 0.51] [--out <json>]');
  process.exit(2);
}

const opts = {};
if (netsArg) {
  opts.nets = netsArg.split(',').map((s) => s.trim()).filter(Boolean);
}
if (tolArg !== '') {
  const t = Number(tolArg);
  if (!Number.isFinite(t) || t < 0) {
    console.error('--tol must be a non-negative number');
    process.exit(2);
  }
  opts.tolMil = t;
}

const geo = drc.pcbGeometry(pcbPath);
const rr = routeRateLib.computeRouteRate(geo, opts);

const result = {
  schema: 'pcb-route-rate/1',
  pcb: path.basename(pcbPath),
  pcbSha256: crypto.createHash('sha256').update(fs.readFileSync(pcbPath)).digest('hex'),
  generatedAt: new Date().toISOString(),
  toleranceMil: rr.toleranceMil,
  targetNets: rr.targetNets,
  nets: rr.nets,
  totals: rr.totals,
  counts: {
    pads: (geo.pads || []).length,
    tracks: (geo.tracks || []).length,
    vias: (geo.vias || []).length
  },
  method: 'connectivity union-find over pad/track/via copper contact (same net); copper pours (FILL/POUR/POURED) not counted',
  tier: 'offline-parse'
};

const text = JSON.stringify(result, null, 2) + '\n';
if (outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, text, 'utf8');
}
process.stdout.write(text);
