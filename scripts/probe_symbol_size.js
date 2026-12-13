'use strict';
/**
 * probe_symbol_size.js — 批量读候选器件的符号外框尺寸与引脚号集合。
 *
 * 为什么需要：`sch_SourcePrimitiveComponent.replace` 的容差是
 *   ① 引脚号集合完全一致  ② 符号外框宽/高偏差 ≤5%
 * 不先量出候选的尺寸，就只能盲试（每次 replace 失败都白跑一轮）。
 * 这个探针只用 lib_Symbol.getGeometry，纯读，不改工程。
 *
 * 用法：
 *   node probe_symbol_size.js --cli <bin> --names "BMI270,QMI8658C" --out size.json
 */
const fs = require('fs');
const path = require('path');
const CLI = require('./lib/cli');

const SCRIPT = `
const a = __CLI__.args;
const sys = await eda.lib_LibrariesList.getSystemLibraryUuid();
for (let i = 0; i < 30; i += 1) {
  let libs = null;
  try { libs = await eda.lib_LibrariesList.getAllLibrariesList(); } catch (e) { libs = null; }
  if (Array.isArray(libs) && libs.length) break;
  await new Promise((r) => setTimeout(r, 400));
}
const notReady = (e) => String((e && e.code) || '') + ' ' + String((e && e.message) || e)
  + ' ' + String(e);
async function ready(fn) {
  let last = null;
  for (let i = 0; i < 8; i += 1) {
    try { return await fn(); } catch (e) {
      last = e;
      const s = notReady(e);
      if (s.indexOf('DOCUMENT_NOT_READY') < 0 && s.indexOf('尚未初始化') < 0) throw e;
      await new Promise((r) => setTimeout(r, 400 + i * 400));
    }
  }
  throw last;
}

const out = { items: [] };
for (const spec of (a.names || '').split(',').filter(Boolean)) {
  // 允许 "name" 或 "name=LCSC" 两种写法：给料号时走 getByLcscIds 精确查，
  // 绕开 batchSearchDevices（该接口在会话异常时会抛 result.lists，且离线不可用）
  const parts = spec.split('=');
  const name = parts[0];
  const lcsc = parts[1] || null;
  const row = { name: name, lcsc: lcsc, ok: false, error: null };
  try {
    let hit = null;
    if (lcsc && typeof eda.lib_Device.getByLcscIds === 'function') {
      const got = await ready(() => eda.lib_Device.getByLcscIds([lcsc], sys, false)) || [];
      hit = got[0] || null;
    }
    if (!hit && typeof eda.lib_Device.search === 'function') {
      hit = (await ready(() => eda.lib_Device.search(name, sys, undefined, undefined, 5, 1)) || [])[0] || null;
    }
    if (!hit) { row.error = 'NOT_FOUND'; out.items.push(row); continue; }
    row.title = hit.displayTitle || hit.title || hit.name;
    row.uuid = hit.uuid;
    const symUuid = (hit.symbol && hit.symbol.uuid) || hit.symbolUuid;
    if (!symUuid) { row.error = 'NO_SYMBOL'; out.items.push(row); continue; }
    const geo = await ready(() => eda.lib_Symbol.getGeometry(symUuid, sys));
    const pins = (geo && geo.pins) || [];
    const box = geo ? { body: geo.bodyBBox || null, full: geo.fullBBox || null } : null;
    row.pinCount = pins.length;
    row.pinNumbers = pins.map((p) => String(p.pinNumber)).sort(
      (x, y) => (Number(x) || 0) - (Number(y) || 0));
    row.pinNames = pins.map((p) => ({ n: String(p.pinNumber), name: p.pinName, dir: p.direction }));
    row.bbox = box;
    row.ok = true;
  } catch (e) {
    row.error = String((e && e.message) || e).slice(0, 200);
  }
  out.items.push(row);
}
return out;
`;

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
  if (!bin || !a.names || !a.out) {
    process.stderr.write('usage: node probe_symbol_size.js --cli <bin> --names "A,B" --out <json>\n');
    return 2;
  }
  const info = CLI.requireCli({ cli: bin });
  const session = CLI.openProject(info.bin, null);
  let report;
  try {
    report = CLI.invoke(info.bin, session, SCRIPT, {
      timeout: 240000, args: { names: a.names },
    });
  } finally {
    CLI.closeSession(info.bin, session);
  }
  const dir = path.dirname(a.out);
  if (dir && dir !== '.') fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(a.out, JSON.stringify(report, null, 2) + '\n', 'utf8');
  for (const it of (report && report.items) || []) {
    process.stdout.write('%s | pins=%s | bbox=%s | %s\n'.replace('%s', it.name)
      .replace('%s', it.pinCount === undefined ? '?' : it.pinCount)
      .replace('%s', JSON.stringify(it.bbox))
      .replace('%s', it.error || 'ok'));
  }
  return 0;
}

if (require.main === module) {
  process.exitCode = main();
}

module.exports = { main };
