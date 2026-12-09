'use strict';
// POSITIVE change: move one real component by (dx,dy). Layout-only; netlist members must not change.
// get(id)/modify(id) only work when the component's page is ACTIVE.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const a = __CLI__.args || {};
if (!a.ref) throw new Error('args.ref required');
const dx = Number(a.dx || 0);
const dy = Number(a.dy || 0);

try { if (eda.dmt_Project && eda.dmt_Project.waitForReady) await eda.dmt_Project.waitForReady(); } catch (e) {}
let pages = null;
for (let i = 0; i < 40 && !(Array.isArray(pages) && pages.length); i++) {
  try { pages = await eda.dmt_Schematic.getAllSchematicPagesInfo(); } catch (e) { pages = null; }
  if (!(Array.isArray(pages) && pages.length)) await sleep(750);
}
if (!Array.isArray(pages) || !pages.length) throw new Error('schematic pages unavailable');

let target = null;
let pageName = null;
for (const p of pages) {
  const tab = await eda.dmt_EditorControl.openDocument(p.uuid);
  const ready = await eda.dmt_EditorControl.waitForDocumentReady(tab, 60000);
  if (!ready) throw new Error('document not ready: ' + p.name);
  await sleep(400);
  const local = await eda.sch_PrimitiveComponent.getAll();
  const hit = (Array.isArray(local) ? local : []).find((c) => {
    try {
      return c && String(c.getState_ComponentType()) === 'part'
        && String(c.getState_Designator()) === String(a.ref);
    } catch (e) { return false; }
  });
  if (hit) { target = hit; pageName = p.name; break; }
}
if (!target) throw new Error('target component not found on any active page: ' + a.ref);

const id = target.getState_PrimitiveId();
const before = { x: target.getState_X(), y: target.getState_Y() };
await eda.sch_PrimitiveComponent.modify(id, { x: before.x + dx, y: before.y + dy });
const afterObj = await eda.sch_PrimitiveComponent.get(id);
if (!afterObj) throw new Error('get() after modify returned nothing');
const after = { x: afterObj.getState_X(), y: afterObj.getState_Y() };
if (after.x !== before.x + dx || after.y !== before.y + dy) {
  throw new Error('layout modify did not take effect: ' + JSON.stringify({ before, after, dx, dy }));
}
return { ref: a.ref, id, page: pageName, before, after, dx, dy };
