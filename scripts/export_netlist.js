'use strict';
// invoke --code-file: export the REAL netlist from the currently opened project.
// Business failures throw so the CLI envelope returns ok:false (never silent PASS).

async function waitProjectReady() {
  try {
    if (eda.dmt_Project && eda.dmt_Project.waitForReady) {
      await eda.dmt_Project.waitForReady();
    }
  } catch (e) { /* older builds may not expose this; page polling below is enough */ }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

await waitProjectReady();

let pages = null;
for (let i = 0; i < 40 && !(Array.isArray(pages) && pages.length); i++) {
  try { pages = await eda.dmt_Schematic.getAllSchematicPagesInfo(); } catch (e) { pages = null; }
  if (!(Array.isArray(pages) && pages.length)) await sleep(750);
}
if (!Array.isArray(pages) || !pages.length) {
  throw new Error('schematic pages unavailable (project not loaded?)');
}

const opened = [];
for (const p of pages) {
  let tab = null;
  let ready = false;
  // 单次等待 + 一次重开：更长的重试会把整次 invoke 顶到 180s 预算之外
  // （实测 REQUEST_TIMEOUT）。真正的病根是泄漏会话占资源，已由 reap 处理。
  for (let attempt = 0; attempt < 2 && !ready; attempt++) {
    tab = null;
    try { tab = await eda.dmt_EditorControl.openDocument(p.uuid); } catch (e) { tab = null; }
    if (!tab) { await sleep(800); continue; }
    try { ready = await eda.dmt_EditorControl.waitForDocumentReady(tab, 45000); }
    catch (e) { ready = false; }
    if (!ready) await sleep(800);
  }
  if (!ready) throw new Error('document not ready after retries: ' + p.name);
  opened.push({ name: p.name, uuid: p.uuid, tab });
  await sleep(300);
}

const want = __CLI__.args && Number(__CLI__.args.requirePageCount);
if (want && pages.length !== want) {
  throw new Error('unexpected page count: ' + pages.length + ' (expected ' + want + ')');
}
// Ensure the last page is the active document when netlist is generated.
await eda.dmt_EditorControl.openDocument(pages[pages.length - 1].uuid);
await sleep(900);

let f = null;
for (let i = 0; i < 8 && !f; i++) {
  try { f = await eda.sch_ManufactureData.getNetlistFile('eco_probe', 'JLCEDA'); } catch (e) { f = null; }
  if (!f) await sleep(800);
}
if (!f) throw new Error('getNetlistFile returned nothing');

const text = await f.text();
let raw;
try { raw = JSON.parse(text); }
catch (e) { throw new Error('netlist is not JSON: ' + String(text).slice(0, 200)); }
if (!raw.components || !Object.keys(raw.components).length) {
  throw new Error('netlist has no components');
}
const refs = Object.values(raw.components)
  .map((c) => c && c.props && c.props.Designator)
  .filter(Boolean);
if (refs.length < 5) throw new Error('netlist has too few designators: ' + refs.length);

return {
  fileName: f.name,
  size: f.size,
  textLength: text.length,
  pages: opened.length,
  pageNames: opened.map((o) => o.name),
  netlist: raw
};
