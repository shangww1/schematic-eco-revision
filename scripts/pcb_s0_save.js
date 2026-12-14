'use strict';
/**
 * S0 探针 5（渲染侧，无 require）：save() 落盘语义。
 *
 * 两组动作：
 *   action=save          : 仅调用 eda.pcb_Document.save()，返回布尔值（无改动）
 *   action=mutate        : beginCommandGroup → pcb_PrimitiveLine.create 一条短线 → commitCommandGroup
 *   action=mutate_open   : 不 commit（留着命令组），用于观察未提交状态是否落盘
 *   action=undo          : undoLastCommandGroup()
 *   action=rollback      : 用 args.groupId 回滚指定命令组
 *   action=add_then_rollback : 一个 invoke 内建组/加线/回滚（用于证明可逆）
 *
 * 磁盘 sha 由 Python 侧反复读盘比对 —— save() 返回 true 不等于落盘，这是计划已定的口径。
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
const action = String(args.action || 'save');
const out = { probeAction: action, generatedAt: new Date().toISOString() };

// ---- 确保 PCB 打开激活 ----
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
  try { info.tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid); } catch (e) { info.openError = errOf(e); return info; }
  try { info.ready = await eda.dmt_EditorControl.waitForDocumentReady(info.tabId, 45000); } catch (e) { info.readyError = errOf(e); }
  if (info.ready) {
    try { info.activated = await eda.dmt_EditorControl.activateDocument(info.tabId); } catch (e) { info.activateError = errOf(e); }
  }
  return info;
}

const opened = await ensurePcbOpen();
out.open = opened;
if (!opened.activated) {
  out.status = opened.pcbCount === 0 ? 'no_pcb' : 'not_activated';
  return out;
}

async function countLines() {
  try {
    const ids = await eda.pcb_PrimitiveLine.getAllPrimitiveId();
    return Array.isArray(ids) ? ids.length : null;
  } catch (e) { return { error: errOf(e) }; }
}

out.linesBefore = await countLines();

if (action === 'save') {
  try { out.saveResult = await eda.pcb_Document.save(); } catch (e) { out.saveError = errOf(e); }
  return out;
}

if (action === 'mutate') {
  // 画一条极短走线，制造一次真实写入（返回命令组 id 与新建线信息）
  const net = args.net ? String(args.net) : 'S0_PROBE_NET';
  const layer = Number.isFinite(Number(args.layer)) ? Number(args.layer) : 1;
  const x0 = Number.isFinite(Number(args.x0)) ? Number(args.x0) : 100;
  const y0 = Number.isFinite(Number(args.y0)) ? Number(args.y0) : 100;
  const len = Number.isFinite(Number(args.len)) ? Number(args.len) : 200;
  const width = Number.isFinite(Number(args.width)) ? Number(args.width) : 6;
  try {
    out.group = await eda.pcb_Document.beginCommandGroup('S0_PROBE_MUTATE');
    out.line = await eda.pcb_PrimitiveLine.create(net, layer, x0, y0, x0 + len, y0, width, false);
    out.lineId = out.line && out.line.getState_PrimitiveId ? out.line.getState_PrimitiveId() : null;
    if (args.commit !== false && out.group && out.group.groupId) {
      out.commitResult = await eda.pcb_Document.commitCommandGroup(out.group.groupId);
    }
  } catch (e) {
    out.mutateError = errOf(e);
  }
  out.linesAfter = await countLines();
  return out;
}

if (action === 'rollback') {
  try {
    out.rollbackResult = await eda.pcb_Document.rollbackCommandGroup(String(args.groupId));
  } catch (e) { out.rollbackError = errOf(e); }
  out.linesAfter = await countLines();
  return out;
}

if (action === 'undo') {
  try { out.undoResult = await eda.pcb_Document.undoLastCommandGroup(); } catch (e) { out.undoError = errOf(e); }
  out.linesAfter = await countLines();
  return out;
}

// action 未知：不抛，返回说明（便于排错）
out.note = 'unknown action: ' + action;
return out;
