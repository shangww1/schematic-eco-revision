'use strict';
/**
 * probe_batch_search.js — 探测新版本 EDA 是否支持 batchSearchDevices。
 *
 * 背景：官方文档说 batchSearchDevices「适合 AI 自动选型」，但标注 ADD since EDA v4.1.103。
 * 本地实测版本 4.1.128，故需先实测再决定用哪条搜库路径。
 *
 * 用法：
 *   node probe_batch_search.js --cli <lceda-pro.exe> --out <report.json>
 *
 * 输出字段：
 *   available        batchSearchDevices 是否为函数
 *   callOk           调用是否成功
 *   groups           返回分组数
 *   total            首个搜索词的命中总数
 *   deviceKeys       候选对象上有哪些字段（判断是否需 get() 补详情）
 *   hasGet            lib_Device.get 是否可用（supplierId 必须靠它补）
 *   priceFields      候选/详情里是否出现价格、库存等新字段
 *   reason           不可用时的原因
 */
const fs = require('fs');
const path = require('path');
const CLI = require('./lib/cli');

function parseArgs(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i += 1) {
    const k = argv[i].replace(/^--/, '');
    const v = argv[i + 1];
    if (v !== undefined && !v.startsWith('--')) { out[k] = v; i += 1; }
  }
  return out;
}

function main() {
  const a = parseArgs(process.argv);
  const bin = a.cli || process.env.LCEDA_PRO_EXE;
  const outPath = a.out || 'batch_probe.json';
  if (!bin) {
    process.stderr.write('usage: node probe_batch_search.js --cli <bin> --out <report.json>\n');
    return 2;
  }

  const info = CLI.requireCli({ cli: bin });
  const session = CLI.openProject(info.bin, null);
  let report;
  try {
    const code = `
const report = {
  available: false, callOk: false, groups: 0, total: null,
  deviceKeys: [], hasGet: false, priceFields: [], reason: null
};
const api = eda.lib_Device && eda.lib_Device.batchSearchDevices;
if (typeof api !== 'function') {
  report.reason = 'API_MISSING';
  return report;
}
report.available = true;
report.hasGet = typeof eda.lib_Device.get === 'function';

// 用两个真实存在的器件做探测：一个温湿度传感器、一个阻容
const queries = [
  { wd: 'SHTC3', limit: 3 },
  { wd: '0603 10k resistor', limit: 3 }
];
let groups = null;
try {
  groups = await api.call(eda.lib_Device, { queries });
} catch (e) {
  report.reason = 'THROWS';
  report.errorCode = (e && e.code) || null;
  report.errorMessage = String((e && e.message) || e).slice(0, 300);
  return report;
}
report.callOk = true;
report.groups = Array.isArray(groups) ? groups.length : 0;
if (!report.groups) { report.reason = 'EMPTY_GROUPS'; return report; }

const g0 = groups[0] || {};
report.total = (g0.total === undefined ? null : g0.total);
const d0 = (g0.devices && g0.devices[0]) || null;
if (d0) {
  report.deviceKeys = Object.keys(d0);
  // attributes 是独立器件属性包，键名与后端一致（Value / Package / Supplier Part …）
  report.attributeKeys = (d0.attributes && Object.keys(d0.attributes)) || [];
  report.supplierPartFromAttributes =
    (d0.attributes && d0.attributes['Supplier Part']) || null;
}

// supplierId 亦可从 get() 的 property 里取；顺带看新版本是否带价格/库存字段
if (d0 && report.hasGet && d0.uuid) {
  try {
    const det = await eda.lib_Device.get(d0.uuid);
    const full = (det && det.value) || det || {};
    report.detailKeys = Object.keys(full);
    const prop = full.property || {};
    report.detailPropertyKeys = Object.keys(prop);
    report.supplierIdFromProperty = prop.supplierId || null;
    report.supplierPartFromProperty =
      (prop.otherProperty && prop.otherProperty['Supplier Part']) || null;
    report.supplierPart = report.supplierPartFromAttributes
      || report.supplierIdFromProperty || report.supplierPartFromProperty || null;
    const blob = JSON.stringify(full).toLowerCase();
    for (const kw of ['price', 'stock', 'popular', 'priceunit', 'inventory']) {
      if (blob.indexOf(kw) >= 0) report.priceFields.push(kw);
    }
  } catch (e) {
    report.detailError = String((e && e.message) || e).slice(0, 200);
  }
}
return report;
`;
    report = CLI.invoke(info.bin, session, code, { timeout: 90000 });
  } finally {
    CLI.closeSession(info.bin, session);
  }

  const dir = path.dirname(outPath);
  if (dir && dir !== '.') fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(outPath, JSON.stringify(report, null, 2) + '\n', 'utf8');
  process.stdout.write(JSON.stringify(report, null, 2) + '\n');

  // 判定：可用且能补详情 → 0；否则 3（便于脚本分支）
  const ok = report && report.available && report.callOk
    && report.groups > 0 && report.hasGet;
  return ok ? 0 : 3;
}

if (require.main === module) {
  process.exitCode = main();
}

module.exports = { main };
