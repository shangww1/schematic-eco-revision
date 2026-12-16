'use strict';
/**
 * 焊盘级网表 + 语义指纹 CLI（离线，M4/S2，P6/P7 取证用）。
 *
 * 用法：
 *   node scripts/pcb_pad_netlist.js --pcb <path.epcb2> [--out <json>]
 *
 * 输出（stdout 与 --out 同）：
 *   { schema:'pcb-pad-netlist/1', pcb, pcbSha256, generatedAt,
 *     counts:{pads,nets,tracks,vias}, nets:{<net>:<padCount>},
 *     digest:'<sha256 of sorted (ref,num,net,layer) items>',
 *     items:[{ref,num,net,layer}, ...],
 *     semantic:{schema:'pcb-semantic-fp/1', sha256, counts, parts},
 *     tier:'offline-parse' }
 *
 * 只读；不改动 .epcb2。
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const drc = require('./lib/drc');
const netlistLib = require('./lib/pcb_pad_netlist');

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : dflt;
}

const pcbPath = arg('pcb');
const outPath = arg('out', '');

if (!pcbPath) {
  console.error('usage: node scripts/pcb_pad_netlist.js --pcb <path.epcb2> [--out <json>]');
  process.exit(2);
}

const geo = drc.pcbGeometry(pcbPath);
const nl = netlistLib.computePadNetlist(geo);
const fp = netlistLib.semanticFingerprint(geo);

const result = {
  schema: 'pcb-pad-netlist/1',
  pcb: path.basename(pcbPath),
  pcbSha256: crypto.createHash('sha256').update(fs.readFileSync(pcbPath)).digest('hex'),
  generatedAt: new Date().toISOString(),
  counts: {
    pads: nl.pads,
    nets: Object.keys(nl.nets).length,
    tracks: (geo.tracks || []).length,
    vias: (geo.vias || []).length
  },
  nets: nl.nets,
  digest: nl.digest,
  items: nl.items,
  semantic: fp,
  tier: 'offline-parse'
};

const text = JSON.stringify(result, null, 2) + '\n';
if (outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, text, 'utf8');
}
process.stdout.write(text);
