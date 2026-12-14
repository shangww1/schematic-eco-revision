'use strict';
/**
 * S0 探针 1 后半 / 2 / 6 的渲染侧执行体（无 require，直接 --code-file）。
 *
 * action 由 __CLI__.args.action 分发：
 *   open    : 打开并激活 PCB 文档（幂等），返回 tabId / activated / layers
 *   start   : 打开激活后 startAutoRouting(args.props) → { jobId } 或抛错信息
 *   status  : getAutoJobStatus(args.jobId) + getAutoJobLog 摘要
 *   cancel  : cancelAutoJob(args.jobId)
 *   lines   : 读回 pcb_PrimitiveLine 的 (net, width) 统计（探针 6 用）
 *   probe1  : 激活后 startAutoRouting({optimization:2, engineConfig:{}}) → 立刻 cancel
 *   probe1_unactivated : 不 openDocument 直接 startAutoRouting（补充观察：是否 DOCUMENT_NOT_ACTIVE）
 *
 * 说明：每次 invoke 都是独立进程；文档是否在 session 内保持由探针 2 实测。
 * 为了稳妥，除 probe1_unactivated 外每个 action 都先确保文档打开并激活（幂等）。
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
  const info = { pcbCount: 0, pcbName: null, pcbUuid: null, tabId: null, ready: false, activated: false };
  try {
    if (eda.dmt_Project && eda.dmt_Project.waitForReady) await eda.dmt_Project.waitForReady();
  } catch (e) { /* ignore */ }
  let pcbs = null;
  for (let i = 0; i < 20 && !(Array.isArray(pcbs) && pcbs.length); i++) {
    try { pcbs = await eda.dmt_Pcb.getAllPcbsInfo(); } catch (e) { pcbs = null; }
    if (!(Array.isArray(pcbs) && pcbs.length)) await sleep(500);
  }
  info.pcbCount = Array.isArray(pcbs) ? pcbs.length : 0;
  if (!info.pcbCount) return info;
  const p = pcbs[0];
  info.pcbName = p.name;
  info.pcbUuid = p.uuid;

  // 若当前已有激活 tab 指向这块 PCB，则复用
  try {
    if (eda.dmt_EditorControl && eda.dmt_EditorControl.getActiveTabId) {
      /* optional API; ignore failure */
    }
  } catch (e) { /* ignore */ }

  try { info.tabId = await eda.dmt_EditorControl.openDocument(p.uuid); } catch (e) { info.openError = errOf(e); return info; }
  if (!info.tabId) return info;
  try { info.ready = await eda.dmt_EditorControl.waitForDocumentReady(info.tabId, 45000); } catch (e) { info.readyError = errOf(e); }
  if (info.ready) {
    try { info.activated = await eda.dmt_EditorControl.activateDocument(info.tabId); } catch (e) { info.activateError = errOf(e); }
  }
  return info;
}

async function startRouting(props) {
  try {
    const job = await eda.pcb_Document.startAutoRouting(props || {});
    return { threw: false, job };
  } catch (e) {
    return { threw: true, error: errOf(e) };
  }
}

const args = (__CLI__ && __CLI__.args) || {};
const action = String(args.action || 'open');
const out = { probeAction: action, generatedAt: new Date().toISOString() };

if (action === 'probe1_unactivated') {
  // 不 openDocument，直接调 startAutoRouting：记录是否抛 DOCUMENT_NOT_ACTIVE
  out.openDocCalled = false;
  out.start = await startRouting({ optimization: 2, engineConfig: {} });
  return out;
}

out.open = await ensurePcbOpen();
if (!out.open.activated) {
  out.status = out.open.pcbCount === 0 ? 'no_pcb' : 'not_activated';
  return out;
}

if (action === 'open') {
  try {
    const layers = await eda.pcb_Layer.getAllLayers();
    out.layers = (Array.isArray(layers) ? layers : [])
      .filter((l) => l && l.type === 'SIGNAL' && l.layerStatus === 1)
      .map((l) => ({ id: l.id, name: l.name }));
  } catch (e) { out.layersError = errOf(e); }
  return out;
}

if (action === 'probe1') {
  out.start = await startRouting({ optimization: 2, engineConfig: {} });
  if (!out.start.threw && out.start.job && out.start.job.jobId) {
    try { out.cancel = await eda.pcb_Document.cancelAutoJob(out.start.job.jobId); }
    catch (e) { out.cancelError = errOf(e); }
  }
  return out;
}

if (action === 'start') {
  out.props = args.props || {};
  out.start = await startRouting(args.props || {});
  return out;
}

if (action === 'status') {
  const jobId = args.jobId;
  if (!jobId) throw new Error('status requires jobId');
  try {
    out.status = await eda.pcb_Document.getAutoJobStatus(jobId);
    if (out.status === undefined) out.found = false; else out.found = true;
  } catch (e) { out.statusError = errOf(e); }
  if (args.withLog) {
    try {
      const snap = await eda.pcb_Document.getAutoJobLog(jobId);
      const logs = Array.isArray(snap && snap.logs) ? snap.logs : [];
      out.logSummary = {
        logCount: logs.length,
        tail: logs.slice(-5),
        progress: snap && snap.progress,
        hasResult: !!(snap && snap.result),
      };
    } catch (e) { out.logError = errOf(e); }
  }
  return out;
}

if (action === 'cancel') {
  try { out.cancel = await eda.pcb_Document.cancelAutoJob(args.jobId); } catch (e) { out.cancelError = errOf(e); }
  return out;
}

if (action === 'lines') {
  // 读回当前画布上的走线：(net, width) 统计
  try {
    const all = await eda.pcb_PrimitiveLine.getAll();
    const arr = Array.isArray(all) ? all : [];
    const byNet = {};
    const widthHist = {};
    for (const ln of arr) {
      let net = '';
      try { net = String(ln.getState_Net() || ''); } catch (e) { net = ''; }
      let w = null;
      try { w = ln.getState_LineWidth(); } catch (e) { w = null; }
      byNet[net] = byNet[net] || { count: 0, widths: {} };
      byNet[net].count += 1;
      byNet[net].widths[w] = (byNet[net].widths[w] || 0) + 1;
      widthHist[w] = (widthHist[w] || 0) + 1;
    }
    out.lineTotal = arr.length;
    out.widthHist = widthHist;
    out.byNet = byNet;
    out.netCount = Object.keys(byNet).length;
  } catch (e) { out.linesError = errOf(e); }
  return out;
}

return out;
