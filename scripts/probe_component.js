'use strict';
/**
 * probe_component.js — invoke --code-file：按位号从**工程实测**读器件真实引脚。
 *
 * 为什么必须走工程实测而不是搜库：ECO 要换的老器件是工程里已经放着的那一颗，
 * 它的引脚名/引脚号只以工程为准。实测踩到过——LLM 把 part 写成「100nF 0402」
 * 这类描述，搜库会解析成另一颗电容（C9900014948）而非母本里的 CL05B104KO5NNNC，
 * 拿它算引脚映射等于「用错器件的引脚」。
 *
 * 注意：本文件由 `lceda-pro invoke --code-file` 在渲染侧执行，
 * 不能出现 require / module.exports / fs，只能 top-level await + __CLI__.args。
 * 入参：{ ref: 'C47' }，出参：{ found, ref, pins[], properties{}, ... }
 */

async function waitReady() {
  try {
    if (eda.dmt_Project && eda.dmt_Project.waitForReady) {
      await eda.dmt_Project.waitForReady();
    }
  } catch (e) { /* older builds */ }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function pagesOf() {
  await waitReady();
  let p = null;
  for (let i = 0; i < 40; i += 1) {
    try { p = await eda.dmt_Schematic.getAllSchematicPagesInfo(); } catch (e) { p = null; }
    if (Array.isArray(p) && p.length) return p;
    await sleep(750);
  }
  return null;
}

async function schsOf() {
  let s = null;
  for (let i = 0; i < 40; i += 1) {
    try { s = await eda.dmt_Schematic.getAllSchematicsInfo(); } catch (e) { s = null; }
    if (Array.isArray(s) && s.length) return s;
    await sleep(750);
  }
  return null;
}

const a = __CLI__.args || {};
const ref = String(a.ref || '');
const out = {
  schema: 'probe-component/1',
  found: false,
  ref: ref,
  pagesProbed: [],
  pins: [],
  properties: {},
  error: null
};
if (!ref) { out.error = 'NO_REF'; return out; }

const S = eda.sch_SourcePrimitiveComponent || {};
if (typeof S.get !== 'function') { out.error = 'SOURCE_GET_UNAVAILABLE'; return out; }

const pages = await pagesOf();
const schs = await schsOf();
if (!pages || !schs) { out.error = 'PROJECT_NOT_READY'; return out; }
const projectId = schs[0].parentProjectUuid;
out.projectId = projectId;

for (const pg of pages) {
  const sch = schs.find((s) => s.name === (pg.parentSchematicName || '')) || schs[0];
  const idn = {
    projectId: projectId,
    schematicName: sch.name,
    pageName: pg.name,
    designator: ref
  };
  let r = null;
  try { r = await S.get(idn); } catch (e) { r = null; }
  const d = r && (r.value || r);
  const hit = !!(d && d.primitiveId);
  out.pagesProbed.push({ page: pg.name, schematicName: sch.name, hit: hit });
  if (!hit) continue;

  out.found = true;
  out.pageName = idn.pageName;
  out.schematicName = idn.schematicName;
  out.primitiveId = d.primitiveId;
  out.designator = d.designator || ref;
  out.properties = d.properties || {};
  out.device = (d.properties || {}).Device || null;
  out.supplierPart = (d.properties || {})['Supplier Part'] || null;
  out.pins = (d.pins || []).map((p) => ({
    pinId: p.pinId,
    pinNumber: String(p.pinNumber),
    pinName: String(p.pinName === undefined || p.pinName === null ? '' : p.pinName),
    direction: p.direction === undefined || p.direction === null ? null : String(p.direction)
  }));
  return out;
}

out.error = 'COMPONENT_NOT_FOUND';
return out;
