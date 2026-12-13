'use strict';
/**
 * probe_eco_replace.js — 探测 Mode B(ECO) 依赖的三个 Source API 是否可用、边界在哪。
 *
 * 为什么要探：ECO 的核心是「把已有元件换成另一个器件，但保留位号 / Unique ID /
 * PCB 关联」。EDA 只提供 `sch_SourcePrimitiveComponent.replace` 做这件事，
 * 而它有**内部容差判定**——不通过直接返回 REPLACE_REJECTED 且零改动。
 * 不先探清边界，后面的契约编译与护栏都是空中楼阁。
 *
 * 同时探两个配套能力位：
 *   - sch_SourcePrimitiveWire.removePinWires（改接前必须能切断旧线）
 *   - lib_Symbol.getGeometry 是否真的返回 pins[].direction（G10 的电气属性来源）
 *
 * 用法（务必指向**母本副本**，绝不直接跑 pristine）：
 *   node probe_eco_replace.js --cli <bin> --project <dir> --ref R42 \
 *        --newName 0402WGF1002TCE --out out.json
 *   node probe_eco_replace.js ... --mode introspect      # 只读，不替换
 *
 * 退出码：0 = replace 成功；3 = replace 被拒/失败；2 = 参数或环境问题；
 *         4 = introspect 完成（未做替换）。
 */
const fs = require('fs');
const path = require('path');
const CLI = require('./lib/cli');

const READY = `
async function waitReady() {
  try { await eda.dmt_Project.waitForReady(); } catch (e) { /* older builds */ }
}
async function schsOf() {
  await waitReady();
  let s = await eda.dmt_Schematic.getAllSchematicsInfo();
  for (let i = 0; i < 40 && (!Array.isArray(s) || !s.length); i += 1) {
    await new Promise((r) => setTimeout(r, 750));
    s = await eda.dmt_Schematic.getAllSchematicsInfo();
  }
  return s;
}
async function pagesOf() {
  await waitReady();
  let p = await eda.dmt_Schematic.getAllSchematicPagesInfo();
  for (let i = 0; i < 40 && (!Array.isArray(p) || !p.length); i += 1) {
    await new Promise((r) => setTimeout(r, 750));
    p = await eda.dmt_Schematic.getAllSchematicPagesInfo();
  }
  return p;
}
`;

const SCRIPT = `
${READY}
const a = __CLI__.args;
const out = {
  capabilities: {}, target: null, pagesProbed: [], replace: null, after: null, error: null
};

const S = eda.sch_SourcePrimitiveComponent || {};
const W = eda.sch_SourcePrimitiveWire || {};
const D = eda.sch_SourceDocument || {};
out.capabilities = {
  component_get: typeof S.get === 'function',
  component_replace: typeof S.replace === 'function',
  component_remove: typeof S.remove === 'function',
  wire_removePinWires: typeof W.removePinWires === 'function',
  wire_add: typeof W.add === 'function',
  waitForPersistReady: typeof D.waitForPersistReady === 'function',
  waitForAllDocsConsistent: typeof eda.sch_Document?.waitForAllDocsConsistent === 'function'
};

const schs = await schsOf();
const pages = await pagesOf();
if (!schs.length || !pages.length) { out.error = 'PROJECT_NOT_READY'; return out; }
const projectId = schs[0].parentProjectUuid;
out.projectId = projectId;
out.schematicNames = schs.map((s) => s.name);

// 按位号在全部页里找目标：Source.get 支持 designator 直查，不需要先拿 primitiveId
let found = null;
for (const pg of pages) {
  const sch = schs.find((s) => s.name === (pg.parentSchematicName || '')) || schs[0];
  const idn = { projectId, schematicName: sch.name, pageName: pg.name, designator: a.ref };
  let r = null;
  try { r = await S.get(idn); } catch (e) { r = null; }
  const d = r && (r.value || r);
  out.pagesProbed.push({ page: pg.name, sch: sch.name, ok: !!(d && d.primitiveId) });
  if (d && d.primitiveId) { found = { detail: d, idn }; break; }
}
if (!found) { out.error = 'COMPONENT_NOT_FOUND:' + a.ref; return out; }

const det = found.detail;
out.target = {
  designator: det.designator,
  primitiveId: det.primitiveId,
  pageName: found.idn.pageName,
  schematicName: found.idn.schematicName,
  propKeys: Object.keys(det.properties || {}),
  device: (det.properties || {}).Device || null,
  supplierPart: (det.properties || {})['Supplier Part'] || null,
  pins: (det.pins || []).map((p) => ({
    pinId: p.pinId, pinNumber: p.pinNumber, pinName: p.pinName
  }))
};

if (a.mode !== 'replace') { out.mode = 'introspect'; return out; }

// ---- 真正执行 replace ----
const sys = await eda.lib_LibrariesList.getSystemLibraryUuid();
const opts = {
  projectId,
  schematicName: found.idn.schematicName,
  pageName: found.idn.pageName,
  primitiveId: det.primitiveId,
  libraryUuid: a.libraryUuid || sys,
  name: a.newName
};
try {
  const r = await S.replace(opts);
  out.replace = {
    requested: { name: a.newName, libraryUuid: opts.libraryUuid },
    ok: !!(r && r.ok !== false),
    code: (r && r.code) || null,
    error: (r && r.error) || null,
    value: (r && r.value) || null
  };
} catch (e) {
  out.replace = { ok: false, code: (e && e.code) || null,
                  error: String((e && e.message) || e).slice(0, 400) };
  return out;
}

if (out.replace.ok) {
  // 写入是异步落盘的：先等落盘与画布重建，再读回验证
  try { await D.waitForPersistReady({ projectId }); } catch (e) { out.persistWait = String(e); }
  try { await eda.sch_Document.save(); } catch (e) { /* 保存失败不掩盖结果 */ }
  try { await eda.sch_Document.waitForAllDocsConsistent(); } catch (e) { out.canvasWait = String(e); }
  let r2 = null;
  try { r2 = await S.get(found.idn); } catch (e) { r2 = null; }
  const d2 = r2 && (r2.value || r2);
  if (d2 && d2.primitiveId) {
    out.after = {
      primitiveId: d2.primitiveId,
      designator: d2.designator,
      device: (d2.properties || {}).Device || null,
      supplierPart: (d2.properties || {})['Supplier Part'] || null,
      pinCount: (d2.pins || []).length,
      pins: (d2.pins || []).map((p) => ({ pinNumber: p.pinNumber, pinName: p.pinName }))
    };
    out.identityPreserved = d2.primitiveId === det.primitiveId;
  }
}

// 顺带确认 getGeometry 是否返回 direction（G10 的电气属性来源）
try {
  const devUuid = out.after && out.after.device ? null : null;
  if (a.symbolUuid) {
    const g = await eda.lib_Symbol.getGeometry(a.symbolUuid, sys);
    const gp = (g && g.pins) || [];
    out.geometry = {
      pinCount: gp.length,
      sampleKeys: gp.length ? Object.keys(gp[0]) : [],
      sample: gp.length ? gp[0] : null
    };
  }
} catch (e) { out.geometryError = String(e).slice(0, 200); }

return out;
`;

function parseArgs(argv) {
  const out = { mode: 'introspect' };
  for (let i = 2; i < argv.length; i += 1) {
    const k = argv[i].replace(/^--/, '');
    const v = argv[i + 1];
    if (v !== undefined && !v.startsWith('--')) { out[k] = v; i += 1; } else { out[k] = true; }
  }
  return out;
}

function main() {
  const a = parseArgs(process.argv);
  const bin = a.cli || process.env.LCEDA_PRO_EXE;
  if (!bin || !a.project || !a.ref || !a.out) {
    process.stderr.write(
      'usage: node probe_eco_replace.js --cli <bin> --project <dir> --ref <designator>'
      + ' --newName <deviceName> [--libraryUuid <uuid>] [--mode introspect|replace] --out <json>\n');
    return 2;
  }

  const info = CLI.requireCli({ cli: bin });
  const session = CLI.openProject(info.bin, a.project);
  let report;
  try {
    report = CLI.invoke(info.bin, session, SCRIPT, {
      timeout: 300000,
      args: { mode: a.mode, ref: a.ref, newName: a.newName || null,
              libraryUuid: a.libraryUuid || null, symbolUuid: a.symbolUuid || null }
    });
  } finally {
    CLI.closeSession(info.bin, session);
  }

  const dir = path.dirname(a.out);
  if (dir && dir !== '.') fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(a.out, JSON.stringify(report, null, 2) + '\n', 'utf8');

  const summary = {
    mode: report && report.mode,
    caps: report && report.capabilities,
    target: report && report.target && {
      designator: report.target.designator,
      device: report.target.device,
      pins: report.target.pins && report.target.pins.length
    },
    replace: report && report.replace,
    after: report && report.after && { device: report.after.device,
                                       pins: report.after.pinCount },
    identityPreserved: report && report.identityPreserved,
    geometry: report && report.geometry && { pinCount: report.geometry.pinCount,
                                             keys: report.geometry.sampleKeys },
    error: report && report.error
  };
  process.stdout.write(JSON.stringify(summary, null, 2) + '\n');

  if (report && report.mode === 'introspect') return 4;
  return report && report.replace && report.replace.ok ? 0 : 3;
}

if (require.main === module) {
  process.exitCode = main();
}

module.exports = { main };
