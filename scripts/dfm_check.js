'use strict';
/**
 * PCB DFM CLI（离线，M1 移植版）。
 *
 * 用法：
 *   node scripts/dfm_check.js --pcb <path.epcb2> --standards rules/jlc-dfm-standards.json \
 *        [--material FR4] [--thickness 1.6] [--smt-standard economy] [--out <json>]
 *
 * 输出：{schema:'pcb-dfm/1', pcb, pcbSha256, config, summary, items[25]}
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const dfm = require('./lib/dfm_check');

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : dflt;
}

const pcbPath = arg('pcb');
const stdPath = arg('standards');
const outPath = arg('out', '');
const material = arg('material', 'FR4');
const thickness = Number(arg('thickness', '1.6'));
const smtStandard = arg('smt-standard', 'economy');

if (!pcbPath || !stdPath) {
  console.error('usage: node scripts/dfm_check.js --pcb <path> --standards <path> [--material FR4 --thickness 1.6 --smt-standard economy --out <json>]');
  process.exit(2);
}

const standardsDoc = JSON.parse(fs.readFileSync(stdPath, 'utf8'));
const result = dfm.check(pcbPath, standardsDoc, { material, thicknessMm: thickness, smtStandard });
result.pcbSha256 = crypto.createHash('sha256').update(fs.readFileSync(pcbPath)).digest('hex');
result.standardsSource = ((standardsDoc.source && standardsDoc.source.url) || '') + ' @' + ((standardsDoc.source && standardsDoc.source.commit) || '');
result.tier = 'offline-parse';

const text = JSON.stringify(result, null, 2) + '\n';
if (outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, text, 'utf8');
}
process.stdout.write(text);
