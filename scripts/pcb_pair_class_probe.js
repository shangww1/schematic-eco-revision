'use strict';
/**
 * pairClasses 小探针（M4 首次真跑前，渲染侧执行体：无 require，直接 --code-file）。
 *
 * 背景：S0 探针 6 只验证了 engineConfig 的 classes.width / skipNets；pairClasses 明确标「部分验证/未实测」。
 * M2 翻译层把约束 diff_pairs → engineConfig.pairClasses，M4 首次真跑前需要确认：
 *   ① 板上现有差分对是什么（getAllDifferentialPairs 的 name / positiveNet / negativeNet）；
 *   ② pairClasses 是否被 startAutoRouting 接受，是否生效（gap/width 是否可度量）；
 *   ③ pairClasses[].pairs 的匹配语义：按「差分名 / P 网络名」匹配；传对象型 layers 会在「匹配到」时抛错
 *      → 可用来判断某 pairs 值是否命中。
 *
 * action（__CLI__.args.action）：
 *   rules    : 只读；返回 diffPairs / netClasses / netRules 中 Differential Pair 条目 / 规则配置键
 *   route    : 打开激活后 startAutoRouting(args.props) → { start:{threw, job|error} }
 *   linesGeo : 读回指定网（args.nets）的走线几何 [{net,layer,width,x1,y1,x2,y2}]
 * 状态轮询/取消复用 scripts/pcb_s0_job.js 的 status / cancel。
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

const args = (__CLI__ && __CLI__.args) || {};
const action = String(args.action || 'rules');
const out = { probeAction: 'pairclass:' + action, generatedAt: new Date().toISOString() };

if (action === 'rules') {
  out.open = await ensurePcbOpen();
  if (!out.open.activated) { out.status = 'not_activated'; return out; }

  try {
    const raw = await eda.pcb_Drc.getAllDifferentialPairs();
    const list = Array.isArray(raw) ? raw : (raw && typeof raw === 'object' ? Object.values(raw) : []);
    out.diffPairsRawType = Array.isArray(raw) ? 'array' : (raw === null ? 'null' : typeof raw);
    out.diffPairs = list.map((p) => ({ name: p && p.name, positiveNet: p && p.positiveNet, negativeNet: p && p.negativeNet }));
    out.diffPairsCount = list.length;
  } catch (e) { out.diffPairsError = errOf(e); }

  try {
    const raw = await eda.pcb_Drc.getAllNetClasses();
    const list = Array.isArray(raw) ? raw : (raw && typeof raw === 'object' ? Object.values(raw) : []);
    out.netClasses = list.map((c) => ({ name: c && c.name, nets: c && c.nets }));
  } catch (e) { out.netClassesError = errOf(e); }

  try {
    const nr = await eda.pcb_Drc.getNetRules();
    const arr = Array.isArray(nr) ? nr : [];
    out.netRuleCount = arr.length;
    out.netRulesWithDP = arr.filter((r) => r && typeof r === 'object' && Object.prototype.hasOwnProperty.call(r, 'Differential Pair')).slice(0, 20);
  } catch (e) { out.netRulesError = errOf(e); }

  try {
    const cfg = await eda.pcb_Drc.getCurrentRuleConfiguration();
    const phys = cfg && cfg.config && cfg.config.Physics;
    out.hasDiffPairPhysics = !!(phys && phys['Differential Pair']);
    out.diffPairRuleNames = phys && phys['Differential Pair'] ? Object.keys(phys['Differential Pair']) : [];
  } catch (e) { out.ruleCfgError = errOf(e); }

  try {
    const nets = await eda.pcb_Net.getAllNetsName();
    out.netsCount = Array.isArray(nets) ? nets.length : null;
    out.nets = Array.isArray(nets) ? nets : null;
  } catch (e) { out.netsError = errOf(e); }

  return out;
}

if (action === 'route') {
  out.open = await ensurePcbOpen();
  if (!out.open.activated) { out.status = 'not_activated'; return out; }
  out.props = args.props || {};
  try {
    const job = await eda.pcb_Document.startAutoRouting(out.props);
    out.start = { threw: false, job };
  } catch (e) {
    out.start = { threw: true, error: errOf(e) };
  }
  return out;
}

if (action === 'linesGeo') {
  const want = Array.isArray(args.nets) ? new Set(args.nets.map(String)) : null;
  try {
    const all = await eda.pcb_PrimitiveLine.getAll();
    const arr = Array.isArray(all) ? all : [];
    const rows = [];
    for (const ln of arr) {
      let net = '';
      try { net = String(ln.getState_Net() || ''); } catch (e) { net = ''; }
      if (want && !want.has(net)) continue;
      let w = null; let layer = null;
      let x1 = null; let y1 = null; let x2 = null; let y2 = null;
      try { w = ln.getState_LineWidth(); } catch (e) { /* ignore */ }
      try { layer = ln.getState_Layer(); } catch (e) { /* ignore */ }
      try { x1 = ln.getState_StartX(); y1 = ln.getState_StartY(); } catch (e) { /* ignore */ }
      try { x2 = ln.getState_EndX(); y2 = ln.getState_EndY(); } catch (e) { /* ignore */ }
      if (layer === null) { try { layer = ln.layer !== undefined ? ln.layer : ln.layerId; } catch (e) { /* ignore */ } }
      rows.push({ net, layer, width: w, x1, y1, x2, y2 });
    }
    out.lineTotal = arr.length;
    out.rowCount = rows.length;
    out.rows = rows.slice(0, 500);
  } catch (e) { out.linesError = errOf(e); }
  return out;
}

out.error = 'unknown action: ' + action;
return out;
