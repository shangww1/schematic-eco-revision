'use strict';
/**
 * Q6 在线 DFM 可用性探测（渲染侧，无 require）。
 *
 * 背景：评审指出离线 25 项 DFM 是「移植阈值自算」（tier=offline-parse），没有官方扩展在线对照。
 * 官方 pro-api 有 `PCB_Dfm`（getDfmAvailability / getDfmRules / checkDfm），但文档明确：
 *   「DFM 仅在**私有化构建**可用」；`getDfmAvailability()` 所有构建均可调用（不抛错），
 *   非私有化构建返回 { available:false, reason:'NOT_PRIVATE' }。
 *
 * 本脚本做两件事（只读，不改板）：
 *   1) 调 `eda.pcb_Dfm.getDfmAvailability()` → 记录 available / reason / buildType；
 *   2) 若 available=true → 调 `getDfmRules()` 与 `checkDfm()` 返回规则数与问题列表（截断）；
 *      若不可用 → 记录原样，**不伪造**任何对照结果。
 *
 * 返回 {schema:'pcb-online-dfm-probe/1', open, ok, availability, rules?, check?}
 */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function errOf(e) {
  return { threw: true, name: (e && e.name) || 'Error', message: String((e && e.message) || e).slice(0, 400), code: e && e.code };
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

const out = { schema: 'pcb-online-dfm-probe/1', generatedAt: new Date().toISOString(), ok: false };
out.open = await ensurePcbOpen();
if (!out.open.activated) {
  out.status = out.open.pcbCount === 0 ? 'no_pcb' : 'not_activated';
  return out;
}

const dfm = eda.pcb_Dfm;
if (!dfm || typeof dfm.getDfmAvailability !== 'function') {
  out.status = 'no_dfm_api';
  out.error = 'eda.pcb_Dfm.getDfmAvailability 不存在（当前客户端版本无此接口）';
  return out;
}

try {
  const avail = await dfm.getDfmAvailability();
  out.availability = avail || null;
} catch (e) {
  out.availabilityError = errOf(e);
  out.status = 'availability_threw';
  return out;
}

const available = !!(out.availability && out.availability.available === true);
if (!available) {
  out.status = 'unavailable';
  out.reason = (out.availability && out.availability.reason) || null;
  out.buildType = (out.availability && out.availability.buildType) || null;
  out.ok = true; // 探测成功（结论是不可用），不是错误
  return out;
}

// 可用：取规则集 + 跑一次检查（结果可能很大，只保留汇总 + 前 50 条）
try {
  const rules = await dfm.getDfmRules();
  const arr = Array.isArray(rules) ? rules : [];
  out.rules = { count: arr.length, names: arr.slice(0, 60).map((r) => ({ category: r.category, name: r.name, ruleType: r.ruleType })) };
} catch (e) {
  out.rulesError = errOf(e);
}
try {
  const res = await dfm.checkDfm({});
  const issues = (res && Array.isArray(res.issues)) ? res.issues : [];
  out.check = {
    issueCount: issues.length,
    failedItems: res && res.failedItems,
    warnings: res && res.warnings,
    sample: issues.slice(0, 50).map((i) => ({ ruleName: i.ruleName, errorType: i.errorType, subtype: i.subtype, layerIds: i.layerIds, position: i.position }))
  };
  out.ok = true;
  out.status = 'checked';
} catch (e) {
  out.checkError = errOf(e);
  out.status = 'check_threw';
}
return out;
