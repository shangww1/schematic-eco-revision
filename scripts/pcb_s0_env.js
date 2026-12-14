'use strict';
/**
 * S0 探针 1 前半 + 3（渲染侧，无 require）：打开并激活 PCB 文档，检查文档级 API 可用性，
 * 并读 getDfmAvailability() 取证。
 *
 * 判定：ready && activated && layersCount>0 → 文档级 API 可用；
 *       dfm 只存档（静态已证不可用，此探针仅取证）。
 *
 * args: { requireActive?: boolean }  （默认 true）
 * 返回 { opened, pcb, layersTotal, signalLayers, netsCount, dfm, ... }
 */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitProjectReady() {
  try {
    if (eda.dmt_Project && eda.dmt_Project.waitForReady) {
      await eda.dmt_Project.waitForReady();
    }
  } catch (e) { /* 旧构建可能没有，轮询兜底 */ }
}

function errOf(e) {
  return { threw: true, name: (e && e.name) || 'Error', message: String((e && e.message) || e).slice(0, 300), code: e && e.code };
}

const out = { probe: 'S0-1a+3', generatedAt: new Date().toISOString() };

// ---- 1) 列出 PCB 文档 ----
await waitProjectReady();
let pcbs = null;
for (let i = 0; i < 20 && !(Array.isArray(pcbs) && pcbs.length); i++) {
  try { pcbs = await eda.dmt_Pcb.getAllPcbsInfo(); } catch (e) { pcbs = null; }
  if (!(Array.isArray(pcbs) && pcbs.length)) await sleep(500);
}
out.pcbs = (Array.isArray(pcbs) ? pcbs : []).map((p) => ({ uuid: p.uuid, name: p.name, parentBoardName: p.parentBoardName }));
if (!Array.isArray(pcbs) || !pcbs.length) {
  out.opened = false;
  out.error = 'no pcb info (project not loaded?)';
  return out;
}
const target = pcbs[0];

// ---- 2) 打开 + 就绪 + 激活 ----
out.tabId = null;
try { out.tabId = await eda.dmt_EditorControl.openDocument(target.uuid); } catch (e) { out.openError = errOf(e); }
out.ready = false;
if (out.tabId) {
  try { out.ready = await eda.dmt_EditorControl.waitForDocumentReady(out.tabId, 45000); } catch (e) { out.readyError = errOf(e); }
}
out.activated = false;
if (out.tabId && out.ready) {
  try { out.activated = await eda.dmt_EditorControl.activateDocument(out.tabId); } catch (e) { out.activateError = errOf(e); }
}
out.opened = !!(out.tabId && out.ready && out.activated);

// ---- 3) 文档级 API 存活检查 ----
try {
  const layers = await eda.pcb_Layer.getAllLayers();
  const arr = Array.isArray(layers) ? layers : [];
  out.layersTotal = arr.length;
  out.signalLayers = arr
    .filter((l) => l && l.type === 'SIGNAL' && l.layerStatus === 1)
    .map((l) => ({ id: l.id, name: l.name, type: l.type, layerStatus: l.layerStatus }));
} catch (e) { out.layersError = errOf(e); }

try {
  const nets = await eda.pcb_Net.getAllNetsName();
  out.netsCount = Array.isArray(nets) ? nets.length : null;
  out.netsSample = Array.isArray(nets) ? nets.slice(0, 8) : null;
} catch (e) { out.netsError = errOf(e); }

try {
  const ids = await eda.pcb_PrimitiveLine.getAllPrimitiveId();
  out.lineCount = Array.isArray(ids) ? ids.length : null;
} catch (e) { out.lineCountError = errOf(e); }

// ---- 4) DFM 可用性（探针 3，仅存档） ----
try {
  out.dfm = await eda.pcb_Dfm.getDfmAvailability();
} catch (e) {
  out.dfm = { threw: true, error: errOf(e) };
}

return out;
