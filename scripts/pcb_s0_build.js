'use strict';
/**
 * S0 探针 7（渲染侧，无 require）：脚本能否造出可用的板（最小可行性）。
 *
 * 只验证链路是否成立，不生成完整 INA199 板（那是 M3 的事）：
 *   1) dmt_Project.createProject(...) 新建工程
 *   2) dmt_Board.createBoard() / dmt_Pcb.createPcb() 建板
 *   3) lib_Device.getByLcscIds(...) 搜 1 颗器件
 *   4) pcb_PrimitiveComponent.create(...) 放到板上
 *   5) save() + 读回校验
 *
 * 每一步都 try/catch 记录（成功/失败/抛错码），任何一步失败不中断，返回完整 steps。
 * args: { lcscId?: string（默认 C1525 100nF 0402）, x?: number, y?: number, projectName?: string }
 *
 * 注意：这个 action 只应在「裸编辑器」会话（open 不带 --path）里运行，
 * 否则会往真实工程里建新工程。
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

const args = (__CLI__ && __CLI__.args) || {};
const lcscId = String(args.lcscId || 'C1525');
const projName = String(args.projectName || 's0_build_probe');
const out = { probe: 'S0-7', generatedAt: new Date().toISOString(), steps: [], lcscId };

// 0) 确认当前没有已打开工程 —— 只在裸编辑器里才允许新建
try {
  const cur = await eda.dmt_Project.getCurrentProjectInfo();
  out.currentProject = cur ? { uuid: cur.uuid, name: cur.name } : null;
} catch (e) { out.currentProject = { error: errOf(e) }; }

// 1) createProject（本地 eprj3）
let projectUuid = null;
try {
  projectUuid = await eda.dmt_Project.createProject(projName, projName, undefined, undefined,
    'S0 PCB build probe (auto)', undefined, 'eprj3');
  out.steps.push({ step: 'createProject', ok: !!projectUuid, projectUuid: projectUuid || null });
} catch (e) {
  out.steps.push({ step: 'createProject', ok: false, error: errOf(e) });
}
if (!projectUuid) { out.ok = false; out.note = 'createProject failed'; return out; }

// 1b) 把新建工程设为当前工程（否则 createBoard 拿不到工程上下文，实测返回 null）
try {
  const opened = await eda.dmt_Project.openProject(projectUuid);
  out.steps.push({ step: 'openProject', ok: !!opened });
} catch (e) {
  out.steps.push({ step: 'openProject', ok: false, error: errOf(e) });
}
// 等待工程树就绪
try { if (eda.dmt_Project.waitForReady) await eda.dmt_Project.waitForReady(projectUuid, 30000); } catch (e) { /* ignore */ }
try {
  const cur = await eda.dmt_Project.getCurrentProjectInfo();
  out.currentProjectAfterOpen = cur ? { uuid: cur.uuid, name: cur.name } : null;
} catch (e) { out.currentProjectAfterOpen = { error: errOf(e) }; }

// 2) 建板：优先 dmt_Board.createBoard()，失败退 dmt_Pcb.createPcb(boardName)
let boardName = null;
try {
  boardName = await eda.dmt_Board.createBoard();
  out.steps.push({ step: 'createBoard', ok: !!boardName, boardName: boardName || null });
} catch (e) {
  out.steps.push({ step: 'createBoard', ok: false, error: errOf(e) });
}
if (!boardName) {
  try {
    const pcbUuid0 = await eda.dmt_Pcb.createPcb('S0_BOARD');
    out.steps.push({ step: 'createPcb', ok: !!pcbUuid0, pcbUuid: pcbUuid0 || null });
  } catch (e) {
    out.steps.push({ step: 'createPcb', ok: false, error: errOf(e) });
  }
}

// 3) 列出 PCB 并打开激活
let pcbs = null;
for (let i = 0; i < 20 && !(Array.isArray(pcbs) && pcbs.length); i++) {
  try { pcbs = await eda.dmt_Pcb.getAllPcbsInfo(); } catch (e) { pcbs = null; }
  if (!(Array.isArray(pcbs) && pcbs.length)) await sleep(500);
}
out.pcbs = Array.isArray(pcbs) ? pcbs.map((p) => ({ uuid: p.uuid, name: p.name })) : [];
if (!out.pcbs.length) { out.ok = false; out.note = 'no pcb after create'; return out; }

let tabId = null, ready = false, activated = false;
try { tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid); } catch (e) { out.steps.push({ step: 'openDocument', ok: false, error: errOf(e) }); }
if (tabId) {
  try { ready = await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000); } catch (e) { ready = false; }
  try { if (ready) activated = await eda.dmt_EditorControl.activateDocument(tabId); } catch (e) { activated = false; }
}
out.steps.push({ step: 'open+activate', ok: !!(ready && activated), tabId: tabId || null, ready, activated });
if (!(ready && activated)) { out.ok = false; out.note = 'pcb document not ready/activated'; return out; }

// 4) 搜 1 颗器件
let device = null;
try {
  device = await eda.lib_Device.getByLcscIds(lcscId, undefined, false);
  out.steps.push({
    step: 'lib_Device.getByLcscIds', ok: !!device,
    device: device ? {
      uuid: device.uuid || device.deviceUuid || null,
      name: device.name || device.displayTitle || null,
      libraryUuid: device.libraryUuid || null,
    } : null,
  });
} catch (e) {
  out.steps.push({ step: 'lib_Device.getByLcscIds', ok: false, error: errOf(e) });
}
if (!device) { out.ok = false; out.note = 'device lookup failed'; return out; }

// 5) 放置器件到 Top 层
let comp = null;
try {
  comp = await eda.pcb_PrimitiveComponent.create(device, 1, Number(args.x) || 3000, Number(args.y) || 3000, 0, false);
  out.steps.push({
    step: 'pcb_PrimitiveComponent.create', ok: !!comp,
    primitiveId: comp && comp.getState_PrimitiveId ? comp.getState_PrimitiveId() : null,
    designator: comp && comp.getState_Designator ? comp.getState_Designator() : null,
  });
} catch (e) {
  out.steps.push({ step: 'pcb_PrimitiveComponent.create', ok: false, error: errOf(e) });
}

// 6) 读回器件数 + save
try {
  const ids = await eda.pcb_PrimitiveComponent.getAllPrimitiveId();
  out.steps.push({ step: 'readback components', ok: Array.isArray(ids), count: Array.isArray(ids) ? ids.length : null });
} catch (e) {
  out.steps.push({ step: 'readback components', ok: false, error: errOf(e) });
}
try {
  const saved = await eda.pcb_Document.save();
  out.steps.push({ step: 'save', ok: !!saved, saveResult: saved });
} catch (e) {
  out.steps.push({ step: 'save', ok: false, error: errOf(e) });
}

out.ok = out.steps.every((s) => s.ok);
return out;
