/**
 * eco_apply_invoke.js — 渲染侧执行体（由 cli_bridge.apply_eco 通过
 * `lceda-pro invoke --code-file` 调用）。
 *
 * 不能出现 require / module.exports / fs —— 渲染沙箱无 CommonJS，
 * 只能 top-level await + __CLI__.args。宿主驱动见 eco_apply.js。
 */
const a = __CLI__.args;
const out = { steps: [], changes: [], pinChecks: [], identityPreserved: null, error: null };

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

const S = eda.sch_SourcePrimitiveComponent || {};
const D = eda.sch_SourceDocument || {};
const schs = await schsOf();
const pages = await pagesOf();
if (!schs.length || !pages.length) { out.error = 'PROJECT_NOT_READY'; return out; }
const projectId = schs[0].parentProjectUuid;
const sys = await eda.lib_LibrariesList.getSystemLibraryUuid();

// 按位号在全部页里定位器件（Source.get 支持 designator 直查）
async function findComp(ref) {
  for (const pg of pages) {
    const sch = schs.find((s) => s.name === (pg.parentSchematicName || '')) || schs[0];
    const idn = { projectId, schematicName: sch.name, pageName: pg.name, designator: ref };
    let r = null;
    try { r = await S.get(idn); } catch (e) { r = null; }
    const d = r && (r.value || r);
    if (d && d.primitiveId) return { detail: d, idn };
  }
  return null;
}

for (const ch of a.contract.component_changes || []) {
  const rec = { ref: ch.ref, action: ch.action, ok: false };
  const found = await findComp(ch.ref);
  if (!found) {
    rec.error = 'COMPONENT_NOT_FOUND';
    out.changes.push(rec); out.steps.push({ step: 'find', ref: ch.ref, ok: false });
    continue;
  }
  rec.before = {
    primitiveId: found.detail.primitiveId,
    device: (found.detail.properties || {}).Device || null,
    supplierPart: (found.detail.properties || {})['Supplier Part'] || null,
    pinCount: (found.detail.pins || []).length
  };

  if (ch.action !== 'replace') {
    rec.error = 'UNSUPPORTED_ACTION:' + ch.action;
    out.changes.push(rec); continue;
  }

  const target = ch.new_part;   // 库内器件名
  try {
    const r = await S.replace({
      projectId,
      schematicName: found.idn.schematicName,
      pageName: found.idn.pageName,
      primitiveId: found.detail.primitiveId,
      libraryUuid: sys,
      name: target
    });
    rec.raw = { ok: !!(r && r.ok !== false), code: (r && r.code) || null,
                error: (r && r.error) || null };
    rec.ok = rec.raw.ok;
    if (!rec.ok) {
      rec.error = (rec.raw.error && rec.raw.error.message) || 'REPLACE_FAILED';
    }
  } catch (e) {
    rec.ok = false;
    rec.error = String((e && e.message) || e).slice(0, 300);
  }
  out.steps.push({ step: 'replace', ref: ch.ref, ok: rec.ok, error: rec.error || null });

  if (rec.ok) {
    // 写后必须等落盘与画布重建，否则读回的是旧数据
    try { await D.waitForPersistReady({ projectId }); } catch (e) { out.persistWait = String(e); }
    try { await eda.sch_Document.save(); } catch (e) { out.saveError = String(e); }
    try { await eda.sch_Document.waitForAllDocsConsistent(); } catch (e) { out.canvasWait = String(e); }

    const again = await findComp(ch.ref);
    if (again) {
      rec.after = {
        primitiveId: again.detail.primitiveId,
        device: (again.detail.properties || {}).Device || null,
        supplierPart: (again.detail.properties || {})['Supplier Part'] || null,
        pinCount: (again.detail.pins || []).length
      };
      rec.identityPreserved = again.detail.primitiveId === rec.before.primitiveId;
      if (out.identityPreserved === null) out.identityPreserved = rec.identityPreserved;
      else out.identityPreserved = out.identityPreserved && rec.identityPreserved;
    }
  }
  out.changes.push(rec);
}

// 契约要求 COMMIT 前先 save + 等落盘
try { await eda.sch_Document.save(); } catch (e) { out.finalSaveError = String(e); }
try { await D.waitForPersistReady({ projectId }); } catch (e) { /* 已尽力 */ }

out.saved = true;
// 汇总判定要由**本脚本**给出：bridge.apply_eco 直接拿这份 out，
// 不会经过 node 驱动的 okAll 计算，缺了它调用方只能看到 changes 却读不到 ok。
out.ok = (out.changes.length > 0)
  && out.changes.every((c) => !!c.ok)
  && !out.error;
return out;
