'use strict';
/**
 * M1 在线交叉校验（渲染侧执行体，无 require）。
 *
 * 用途：EDA 在线时用 `eda.pcb_*` 读同一块板，产出与离线 `pcbGeometry` 同口径的计数，
 * 与离线审查结果比对（offline vs online）。**差异只记录、不判失败**，以离线为准
 * （S0 探针 4 已说明两者数据来源不同：离线读 .epcb2，在线读编辑器内部对象）。
 *
 * 返回：
 *   { open:{...}, online:{lines, vias, pads, strings, layers, copperLayers, nets}, errors:[] }
 */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function errOf(e) {
  return { threw: true, name: (e && e.name) || 'Error', message: String((e && e.message) || e).slice(0, 300), code: e && e.code };
}

async function ensurePcbOpen() {
  const info = { pcbCount: 0, pcbName: null, tabId: null, ready: false, activated: false };
  try { if (eda.dmt_Project && eda.dmt_Project.waitForReady) await eda.dmt_Project.waitForReady(); } catch (e) { /* ignore */ }
  let pcbs = null;
  for (let i = 0; i < 20 && !(Array.isArray(pcbs) && pcbs.length); i++) {
    try { pcbs = await eda.dmt_Pcb.getAllPcbsInfo(); } catch (e) { pcbs = null; }
    if (!(Array.isArray(pcbs) && pcbs.length)) await sleep(500);
  }
  info.pcbCount = Array.isArray(pcbs) ? pcbs.length : 0;
  if (!info.pcbCount) return info;
  info.pcbName = pcbs[0].name;
  try { info.tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid); } catch (e) { info.openError = errOf(e); return info; }
  try { info.ready = await eda.dmt_EditorControl.waitForDocumentReady(info.tabId, 45000); } catch (e) { info.readyError = errOf(e); }
  if (info.ready) {
    try { info.activated = await eda.dmt_EditorControl.activateDocument(info.tabId); } catch (e) { info.activateError = errOf(e); }
  }
  return info;
}

const out = { probe: 'M1-cross-check', generatedAt: new Date().toISOString(), errors: [], online: {} };
out.open = await ensurePcbOpen();
if (!out.open.activated) {
  out.note = out.open.pcbCount === 0 ? 'no pcb document' : 'pcb not activated';
  return out;
}

async function count(name, fn) {
  try {
    const arr = await fn();
    out.online[name] = Array.isArray(arr) ? arr.length : (arr === undefined ? null : arr);
  } catch (e) {
    out.online[name] = null;
    out.errors.push({ name, ...errOf(e) });
  }
}

await count('lines', () => eda.pcb_PrimitiveLine.getAll());
await count('vias', () => eda.pcb_PrimitiveVia.getAll());
await count('pads', () => eda.pcb_PrimitivePad.getAll());
await count('strings', () => eda.pcb_PrimitiveString.getAll());
await count('nets', () => eda.pcb_Net.getAllNetsName());
await count('copperLayers', () => eda.pcb_Layer.getTheNumberOfCopperLayers());
try {
  const layers = await eda.pcb_Layer.getAllLayers();
  const arr = Array.isArray(layers) ? layers : [];
  out.online.layers_total = arr.length;
  out.online.signal_layers = arr.filter((l) => l && l.type === 'SIGNAL' && l.layerStatus === 1).map((l) => l.id);
} catch (e) {
  out.errors.push({ name: 'layers', ...errOf(e) });
}

return out;
