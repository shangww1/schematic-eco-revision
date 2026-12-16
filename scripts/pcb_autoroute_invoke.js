'use strict';
/**
 * M4 渲染侧执行体（无 require，直接 --code-file）。
 * 供 S1 回滚语义探针与 S3 编排器（src/pcb_orchestrator.py）使用。
 *
 * 设计：每个 invoke 只做一个原子动作，jobId / groupId 由 Python 侧持有（不跨 invoke 隐式传状态）。
 *
 * action（__CLI__.args.action）：
 *   begin    : open → waitForDocumentReady → activate → beginCommandGroup(name)
 *              返回 { open, group:{groupId} | groupError }
 *   start    : 激活后 startAutoRouting(props) → { open, start:{threw, job|error} }
 *   status   : getAutoJobStatus(jobId) → { open, found, status:{jobId,state,progress,error?,partial?} }
 *              args.withLog=true 时附 getAutoJobLog 摘要（logCount / progress / tail）
 *   cancel   : cancelAutoJob(jobId) → { cancel | cancelError }
 *   commit   : commitCommandGroup(groupId) → { commit | commitError }
 *   rollback : rollbackCommandGroup(groupId) → { rollback | rollbackError }
 *   undo     : undoLastCommandGroup() → { undo | undoError }
 *   save     : pcb_Document.save() → { save | saveError }
 *   readback : 只读回读 → { open, counts:{lines,vias,pads,nets}, byNet:{net:{count,widths}} }
 *   wrap     : **单 invoke 内**跑完整序列（S1 探针用：避免跨 invoke 重开文档干扰命令组语义）
 *              args.mode ∈ 'control' | 'rollback' | 'commitUndo'
 *              - control    : start → poll → readback
 *              - rollback   : begin → start → poll → readback → rollbackCommandGroup → readback
 *              - commitUndo : begin → start → poll → readback → commit → readback → undo → readback
 *              args.props / args.name / args.maxWaitMs（默认 120000）/ args.intervalMs（默认 1500）
 *              返回 { open, linesBefore, group?, start, polls, lastStatus, linesAfterRoute,
 *                     rollback?/commit?/undo?, linesAfterRollback?/linesAfterCommit?/linesAfterUndo?, logSummary? }
 *
 * 说明：除 wrap 外每个 action 都先 ensurePcbOpen（与 pcb_s0_job.js / pcb_pair_class_probe.js 同款，幂等）。
 * 作业终态：completed / failed / cancelled / canceled / error（与 S0 探针 2 一致）。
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
  try { info.tabId = await eda.dmt_EditorControl.openDocument(p.uuid); } catch (e) { info.openError = errOf(e); return info; }
  if (!info.tabId) return info;
  try { info.ready = await eda.dmt_EditorControl.waitForDocumentReady(info.tabId, 45000); } catch (e) { info.readyError = errOf(e); }
  if (info.ready) {
    try { info.activated = await eda.dmt_EditorControl.activateDocument(info.tabId); } catch (e) { info.activateError = errOf(e); }
  }
  return info;
}

async function readbackCounts() {
  const o = {};
  try {
    const ids = await eda.pcb_PrimitiveLine.getAllPrimitiveId();
    o.lines = Array.isArray(ids) ? ids.length : null;
  } catch (e) { o.linesError = errOf(e); }
  try {
    const ids = await eda.pcb_PrimitiveVia.getAllPrimitiveId();
    o.vias = Array.isArray(ids) ? ids.length : null;
  } catch (e) { o.viasError = errOf(e); }
  try {
    const ids = await eda.pcb_PrimitivePad.getAllPrimitiveId();
    o.pads = Array.isArray(ids) ? ids.length : null;
  } catch (e) { o.padsError = errOf(e); }
  try {
    const nets = await eda.pcb_Net.getAllNetsName();
    o.nets = Array.isArray(nets) ? nets.length : null;
  } catch (e) { o.netsError = errOf(e); }
  try {
    const all = await eda.pcb_PrimitiveLine.getAll();
    const arr = Array.isArray(all) ? all : [];
    const byNet = {};
    for (const ln of arr) {
      let net = '';
      let w = null;
      try { net = String(ln.getState_Net() || ''); } catch (e) { net = ''; }
      try { w = ln.getState_LineWidth(); } catch (e) { w = null; }
      if (!byNet[net]) byNet[net] = { count: 0, widths: {} };
      byNet[net].count += 1;
      byNet[net].widths[String(w)] = (byNet[net].widths[String(w)] || 0) + 1;
    }
    o.byNet = byNet;
  } catch (e) { o.byNetError = errOf(e); }
  return o;
}

const TERMINAL = ['completed', 'failed', 'cancelled', 'canceled', 'error'];

const args = (__CLI__ && __CLI__.args) || {};
const action = String(args.action || 'readback');
const out = { action: action, generatedAt: new Date().toISOString() };

// ---------------- wrap：单 invoke 完整序列（S1 回滚语义探针） ----------------
if (action === 'wrap') {
  const mode = String(args.mode || 'control');
  const props = args.props || {};
  const name = String(args.name || ('M4_WRAP_' + mode));
  const maxWaitMs = Number.isFinite(Number(args.maxWaitMs)) ? Number(args.maxWaitMs) : 120000;
  const intervalMs = Number.isFinite(Number(args.intervalMs)) ? Number(args.intervalMs) : 1500;
  out.mode = mode;
  out.open = await ensurePcbOpen();
  if (!out.open.activated) { out.status = out.open.pcbCount === 0 ? 'no_pcb' : 'not_activated'; return out; }
  out.linesBefore = await readbackCounts();

  let groupId = null;
  if (mode !== 'control') {
    try {
      out.group = await eda.pcb_Document.beginCommandGroup(name);
      groupId = out.group && out.group.groupId ? String(out.group.groupId) : null;
    } catch (e) { out.beginError = errOf(e); }
  }

  try {
    out.start = { threw: false, job: await eda.pcb_Document.startAutoRouting(props) };
  } catch (e) {
    out.start = { threw: true, error: errOf(e) };
  }
  const jobId = out.start && out.start.job && out.start.job.jobId ? String(out.start.job.jobId) : null;

  if (jobId) {
    const t0 = Date.now();
    const polls = [];
    while (Date.now() - t0 < maxWaitMs) {
      let st = null;
      try { st = await eda.pcb_Document.getAutoJobStatus(jobId); } catch (e) { st = null; }
      const state = st && st.state;
      const entry = { t: Math.round(Date.now() - t0), state: state };
      if (st && st.progress !== undefined) entry.progress = st.progress;
      if (st && st.partial !== undefined) entry.partial = st.partial;
      polls.push(entry);
      out.lastStatus = st === undefined ? null : st;
      if (state && TERMINAL.indexOf(state) >= 0) break;
      await sleep(intervalMs);
    }
    out.polls = polls;
    if (args.withLog) {
      try {
        const snap = await eda.pcb_Document.getAutoJobLog(jobId);
        const logs = Array.isArray(snap && snap.logs) ? snap.logs : [];
        out.logSummary = {
          logCount: logs.length,
          progress: snap && snap.progress,
          tail: logs.slice(-5).map((x) => ({ level: x && x.level, message: String((x && x.message) || '').slice(0, 240) })),
        };
      } catch (e) { out.logError = errOf(e); }
    }
    const finalState = out.lastStatus && out.lastStatus.state ? String(out.lastStatus.state) : null;
    if (finalState !== 'completed' && (!finalState || TERMINAL.indexOf(finalState) < 0)) {
      try { out.cancel = { ok: await eda.pcb_Document.cancelAutoJob(jobId) }; } catch (e) { out.cancelError = errOf(e); }
    }
  }

  out.linesAfterRoute = await readbackCounts();

  if (mode === 'rollback' && groupId) {
    try {
      out.rollback = { ok: await eda.pcb_Document.rollbackCommandGroup(groupId) };
    } catch (e) { out.rollback = { threw: true, error: errOf(e) }; }
    out.linesAfterRollback = await readbackCounts();
  }

  if (mode === 'commitUndo' && groupId) {
    try {
      out.commit = { ok: await eda.pcb_Document.commitCommandGroup(groupId) };
    } catch (e) { out.commit = { threw: true, error: errOf(e) }; }
    out.linesAfterCommit = await readbackCounts();
    try {
      out.undo = { ok: await eda.pcb_Document.undoLastCommandGroup() };
    } catch (e) { out.undo = { threw: true, error: errOf(e) }; }
    out.linesAfterUndo = await readbackCounts();
  }

  return out;
}

// ---------------- 原子动作：先确保文档打开激活 ----------------
out.open = await ensurePcbOpen();
if (!out.open.activated) {
  out.status = out.open.pcbCount === 0 ? 'no_pcb' : 'not_activated';
  return out;
}

if (action === 'begin') {
  try {
    out.group = await eda.pcb_Document.beginCommandGroup(String(args.name || 'M4_PROBE'));
  } catch (e) { out.groupError = errOf(e); }
  return out;
}

if (action === 'start') {
  out.props = args.props || {};
  try {
    out.start = { threw: false, job: await eda.pcb_Document.startAutoRouting(out.props) };
  } catch (e) {
    out.start = { threw: true, error: errOf(e) };
  }
  return out;
}

if (action === 'status') {
  const jobId = args.jobId;
  if (!jobId) throw new Error('status requires jobId');
  try {
    const st = await eda.pcb_Document.getAutoJobStatus(String(jobId));
    out.found = st !== undefined;
    out.status = st === undefined ? null : st;
  } catch (e) { out.statusError = errOf(e); }
  if (args.withLog) {
    try {
      const snap = await eda.pcb_Document.getAutoJobLog(String(jobId));
      const logs = Array.isArray(snap && snap.logs) ? snap.logs : [];
      out.logSummary = {
        logCount: logs.length,
        progress: snap && snap.progress,
        tail: logs.slice(-5).map((x) => ({ level: x && x.level, message: String((x && x.message) || '').slice(0, 240) })),
      };
    } catch (e) { out.logError = errOf(e); }
  }
  return out;
}

if (action === 'cancel') {
  try { out.cancel = { ok: await eda.pcb_Document.cancelAutoJob(String(args.jobId)) }; }
  catch (e) { out.cancelError = errOf(e); }
  return out;
}

if (action === 'commit') {
  try { out.commit = { ok: await eda.pcb_Document.commitCommandGroup(String(args.groupId)) }; }
  catch (e) { out.commitError = errOf(e); }
  return out;
}

if (action === 'rollback') {
  try { out.rollback = { ok: await eda.pcb_Document.rollbackCommandGroup(String(args.groupId)) }; }
  catch (e) { out.rollbackError = errOf(e); }
  return out;
}

if (action === 'undo') {
  try { out.undo = { ok: await eda.pcb_Document.undoLastCommandGroup() }; }
  catch (e) { out.undoError = errOf(e); }
  return out;
}

if (action === 'save') {
  try { out.save = { ok: await eda.pcb_Document.save() }; }
  catch (e) { out.saveError = errOf(e); }
  return out;
}

if (action === 'readback') {
  out.counts = await readbackCounts();
  return out;
}

out.note = 'unknown action: ' + action;
return out;
