'use strict';
/**
 * PCB 审查器 CLI（离线，M1）。
 *
 * 用法：
 *   node scripts/pcb_review.js --pcb <path.epcb2> --rules rules/pcb-rules.json [--out <json>]
 *
 * 输出（stdout 与 --out 同）：
 *   { schema, pcb, pcbSha256, generatedAt, rules: {R1..R5}, summary, geometry: {...} }
 * 只读，不改动 .epcb2；R5 复用的 drc.runDrc 也只读。
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const review = require('./lib/pcb_review');
const drc = require('./lib/drc');

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : dflt;
}

const pcbPath = arg('pcb');
const rulesPath = arg('rules');
const outPath = arg('out', '');

if (!pcbPath || !rulesPath) {
  console.error('usage: node scripts/pcb_review.js --pcb <path> --rules <path> [--out <json>]');
  process.exit(2);
}

const rulesDoc = JSON.parse(fs.readFileSync(rulesPath, 'utf8'));
const result = review.review(pcbPath, rulesDoc);

// 几何摘要（供证据/口播；计数口径沿用 drc.pcbGeometry）
const geo = drc.pcbGeometry(pcbPath);
const cp = drc.pcbCopperPolygons(pcbPath);
result.pcbSha256 = crypto.createHash('sha256').update(fs.readFileSync(pcbPath)).digest('hex');
result.geometry = {
  pads: geo.pads.length,
  tracks: geo.tracks.length,
  vias: geo.vias.length,
  strings: geo.strings.length,
  outline: geo.outline,
  copper_polygons: cp.polygons.length,
  unmatched_poured: cp.unmatchedPoured.length,
  parse_errors: cp.parseErrors
};
result.rulesPath = path.relative(path.join(__dirname, '..'), path.resolve(rulesPath)).replace(/\\/g, '/');

const text = JSON.stringify(result, null, 2) + '\n';
if (outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, text, 'utf8');
}
process.stdout.write(text);
