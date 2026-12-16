'use strict';
/**
 * 全量 DRC 明细 CLI（离线，M4 / P6 取证用）。
 *
 * 用法：
 *   node scripts/pcb_drc_full.js --pcb <path.epcb2> --rules <pcb-rules.json>
 *        [--mode auto|routed|placed-only] [--out <json>]
 *
 * --mode（M4 P6 同口径比较用）：
 *   auto（默认）      : 沿用 drc.runDrc 默认——0 走线的板自动 placed-only（跳过 D004/D006）
 *   routed            : 强制按「有铜」规则集评估（0 走线的 before 板也评 D004/D006 → 与 after 可比）
 *   placed-only       : 强制 placed-only
 *
 * 输出（stdout 与 --out 同）：
 *   { schema:'pcb-drc-full/1', pcb, pcbSha256, generatedAt,
 *     rules:{clearance, minTrack},
 *     drc:{ mode, skipped, counts, errors, warnings, score, findings:[{code,level,msg,net?,at?,fix?,...}] },
 *     tier:'offline-parse' }
 *
 * 与 pcb_review.js 的 R5 同源（drc.runDrc + rules 的 R5.clearance_mil / min_track_mil），
 * 差别只是输出**全部** code 的 findings（R5 只保留 D001/D002 的 20 条样本）。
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
const rulesPath = arg('rules', '');
const outPath = arg('out', '');
const mode = arg('mode', 'auto');

if (!pcbPath) {
  console.error('usage: node scripts/pcb_drc_full.js --pcb <path.epcb2> --rules <pcb-rules.json> [--out <json>]');
  process.exit(2);
}

let clearance = drc.DEFAULTS.clearance;
let minTrack = drc.DEFAULTS.minTrack;
if (rulesPath) {
  try {
    const doc = JSON.parse(fs.readFileSync(rulesPath, 'utf8'));
    const r5 = doc && doc.rules && doc.rules.R5;
    if (r5) {
      if (r5.clearance_mil !== undefined) clearance = Number(r5.clearance_mil);
      if (r5.min_track_mil !== undefined) minTrack = Number(r5.min_track_mil);
    }
  } catch (e) { /* 保持默认 */ }
}

const opts = { rules: { clearance, minTrack } };
if (mode === 'routed') opts.placedOnly = false;
else if (mode === 'placed-only') opts.placedOnly = true;
else if (mode !== 'auto') {
  console.error('--mode must be auto | routed | placed-only');
  process.exit(2);
}
const res = drc.runDrc(pcbPath, opts);
const result = {
  schema: 'pcb-drc-full/1',
  pcb: path.basename(pcbPath),
  pcbSha256: crypto.createHash('sha256').update(fs.readFileSync(pcbPath)).digest('hex'),
  generatedAt: new Date().toISOString(),
  rules: { clearance, minTrack },
  drc: {
    mode: res.mode,
    skipped: res.skipped,
    counts: res.counts,
    errors: res.errors,
    warnings: res.warnings,
    score: res.score,
    findings: res.findings
  },
  tier: 'offline-parse'
};

const text = JSON.stringify(result, null, 2) + '\n';
if (outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, text, 'utf8');
}
process.stdout.write(text);
