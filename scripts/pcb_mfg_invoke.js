'use strict';
/**
 * M5 制造数据导出（渲染侧执行体，无 require，直接 --code-file）。
 *
 * action（__CLI__.args.action）：
 *   gerber  : getGerberFile(...other) → {meta, base64}（zip，含 3 个 drill DRL）
 *   bom     : getBomFile(name, 'csv') → {meta, text}
 *   pnp     : getPickAndPlaceFile(name, 'csv') → {meta, text}
 *   vias    : pcb_PrimitiveVia.getAll() 计数
 *   layers  : pcb_Layer.getAllLayers()（含 layerStatus）
 *   netlist : pcb_Net.getNetlist()（作为 L1 在线旁证；可能很大，只回摘要 + digest）
 *
 * 文件读取：File.text() / File.arrayBuffer() 按 API 返回；base64 用 btoa 分块拼。
 * 只读不写盘；Python 侧把 base64/text 落盘到 evidence/pcb/M5/。
 */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function errOf(e) {
  return {
    threw: true,
    name: (e && e.name) || 'Error',
    message: String((e && e.message) || e).slice(0, 400),
    code: e && e.code,
  };
}

async function ensurePcbOpen() {
  const info = { pcbCount: 0, tabId: null, ready: false, activated: false };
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

async function fileToBase64(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let s = '';
  const CH = 0x8000;
  for (let i = 0; i < bytes.length; i += CH) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
  }
  return btoa(s);
}

const args = (__CLI__ && __CLI__.args) || {};
const action = String(args.action || 'vias');
const out = { action: action, generatedAt: new Date().toISOString() };

out.open = await ensurePcbOpen();
if (!out.open.activated) {
  out.status = out.open.pcbCount === 0 ? 'no_pcb' : 'not_activated';
  return out;
}

if (action === 'gerber') {
  const other = {
    metallicDrillingInformation: true,
    nonMetallicDrillingInformation: true,
    drillTable: true,
    flyingProbeTestingFile: false,
  };
  try {
    const file = await eda.pcb_ManufactureData.getGerberFile(
      String(args.name || 'M5_GERBER'), false, undefined, undefined, other);
    out.meta = {
      name: file && file.name || null,
      size: file && typeof file.size === 'number' ? file.size : null,
      type: file && file.type || null,
    };
    out.base64 = await fileToBase64(file);
    out.ok = true;
  } catch (e) { out.exportError = errOf(e); out.ok = false; }
  return out;
}

if (action === 'bom') {
  try {
    const file = await eda.pcb_ManufactureData.getBomFile(String(args.name || 'M5_BOM'), 'csv');
    out.meta = { name: file && file.name || null, size: file && file.size || null, type: file && file.type || null };
    out.text = file ? await file.text() : null;
    out.ok = !!file;
  } catch (e) { out.exportError = errOf(e); out.ok = false; }
  return out;
}

if (action === 'pnp') {
  try {
    const file = await eda.pcb_ManufactureData.getPickAndPlaceFile(String(args.name || 'M5_PNP'), 'csv');
    out.meta = { name: file && file.name || null, size: file && file.size || null, type: file && file.type || null };
    out.text = file ? await file.text() : null;
    out.ok = !!file;
  } catch (e) { out.exportError = errOf(e); out.ok = false; }
  return out;
}

if (action === 'vias') {
  try {
    const arr = await eda.pcb_PrimitiveVia.getAll();
    out.count = Array.isArray(arr) ? arr.length : null;
    out.sample = (Array.isArray(arr) ? arr : []).slice(0, 3).map((v) => ({
      net: v && v.getState_Net ? v.getState_Net() : null,
      x: v && v.getState_X ? v.getState_X() : null,
      y: v && v.getState_Y ? v.getState_Y() : null,
      diameter: v && v.getState_Diameter ? v.getState_Diameter() : null,
    }));
    out.ok = true;
  } catch (e) { out.error = errOf(e); out.ok = false; }
  return out;
}

if (action === 'layers') {
  try {
    const arr = await eda.pcb_Layer.getAllLayers();
    out.layers = (Array.isArray(arr) ? arr : []).map((l) => ({
      id: l && l.id, name: l && l.name, type: l && l.type, layerStatus: l && l.layerStatus,
    }));
    out.ok = true;
  } catch (e) { out.error = errOf(e); out.ok = false; }
  return out;
}

if (action === 'netlist') {
  try {
    // 实测：pcb_Net.getNetlist() 返回的是 JSON 字符串（EasyEDA Pro netlist 2.0.0），不是对象。
    // 结构：{version, projectId, components:{<id>:{props:{Designator,...}, pinInfoMap:{<num>:{number,net}}}}, ...}
    const nl = await eda.pcb_Net.getNetlist();
    const text = typeof nl === 'string' ? nl : JSON.stringify(nl);
    out.text = text;
    out.length = text.length;
    out.ok = true;
  } catch (e) { out.error = errOf(e); out.ok = false; }
  return out;
}

out.note = 'unknown action: ' + action;
return out;
