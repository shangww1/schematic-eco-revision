'use strict';
// NEGATIVE CONTROL: change one real component designator, then change it back.
// get(id)/modify(id) only work when the component's page is ACTIVE, so:
// open all pages -> activate each page -> find target on active page -> modify.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const a = __CLI__.args || {};
if (!a.ref || !a.newRef) throw new Error('args.ref and args.newRef required');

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
const original = String(target.getState_Designator());
await eda.sch_PrimitiveComponent.modify(id, { designator: String(a.newRef) });
const check = await eda.sch_PrimitiveComponent.get(id);
if (!check || String(check.getState_Designator()) !== String(a.newRef)) {
  throw new Error('designator mutate did not take effect: ' + a.ref + ' -> ' + a.newRef);
}
return { id, page: pageName, original, mutated: String(a.newRef),
         note: 'call again with swapped args to revert' };
