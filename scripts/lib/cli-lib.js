'use strict';
/**
 * cli-lib.js — system-library geometry and instance placement through the CLI.
 *
 * 2.x rule: a library part is never downloaded as source text and spliced into
 * the project. The client owns the official symbol/footprint documents:
 *   - geometry for layout comes from lib_Symbol.getGeometry /
 *     lib_Footprint.getGeometry (structured, one call per part, made for
 *     external layout tools);
 *   - the INSTANCES are placed by the client itself:
 *       schematic  -> sch_SourcePrimitiveComponent.add
 *       PCB        -> pcb_Document.importChanges(schUuid, true): the client's
 *                     own "schematic → PCB" update creates every footprint and
 *                     links every pad net; the planned positions are then
 *                     applied with pcb_PrimitiveComponent.modify.
 *
 * The import is the same operation as the client's "导入更新" command, so the
 * resulting PCB netlist is complete by construction — no netlist comparison is
 * needed afterwards.
 *
 * Placement uses two headless sessions: one places the symbols (and saves), a
 * second reopens the project for the PCB import — the client only exposes
 * freshly placed primitives to its netlist engine after a reload. The DRC check
 * runs in its own session.
 */
const CLI = require('./cli');
const fs = require('fs');
const path = require('path');

const GEOMETRY_HELPER = `
async function try2(fn) {
  let last;
  for (let i = 0; i < 3; i += 1) {
    try { return await fn(); } catch (e) { last = e; await new Promise((r) => setTimeout(r, 800)); }
  }
  throw last;
}
`;

// Shared readiness helpers: waitReady, pagesOf (schematic pages), pcbsOf (PCB
// documents). Every snippet that touches the editor waits for the project to
// load and polls the document tree until it is populated.
const READY_HELPER = `
async function waitReady() {
  try { await eda.dmt_Project.waitForReady(); } catch (e) { /* older builds */ }
}
async function pagesOf() {
  await waitReady();
  let p = await eda.dmt_Schematic.getAllSchematicPagesInfo();
  for (let i = 0; i < 40 && (!Array.isArray(p) || !p.length); i += 1) { await new Promise((r) => setTimeout(r, 750)); p = await eda.dmt_Schematic.getAllSchematicPagesInfo(); }
  return p;
}
async function schsOf() {
  await waitReady();
  let s = await eda.dmt_Schematic.getAllSchematicsInfo();
  for (let i = 0; i < 40 && (!Array.isArray(s) || !s.length); i += 1) { await new Promise((r) => setTimeout(r, 750)); s = await eda.dmt_Schematic.getAllSchematicsInfo(); }
  return s;
}
async function pcbsOf() {
  await waitReady();
  let p = await eda.dmt_Pcb.getAllPcbsInfo();
  for (let i = 0; i < 40 && (!Array.isArray(p) || !p.length); i += 1) { await new Promise((r) => setTimeout(r, 750)); p = await eda.dmt_Pcb.getAllPcbsInfo(); }
  return p;
}
`;

/** Resolve device geometry for a batch of library references.
 *  requests: [{ key, name?, lcsc? }] -> [{key, name, uuid, libraryUuid,
 *  designator, symbol:{bbox,pins}, footprint:{bbox,pads}}]
 *
 *  双路检索（EDA 4.1.103+）：
 *    - 带 lcsc 的请求 → getByLcscIds 一次批量精确查（保证 supplierId == 料号）
 *    - 只有关键字的请求 → batchSearchDevices 模糊搜（官方推荐的 AI 选型路径）
 *  两条路都失败才回退旧的 searchByProperties / search。
 *  返回仍是数组（3 个调用方按数组消费），检索元信息挂在非枚举属性 __meta 上。 */
function resolveDevices(requests, opts) {
  const info = CLI.requireCli(opts);
  const session = CLI.openProject(info.bin, null);
  try {
    const code = `
${GEOMETRY_HELPER}
const sys = await eda.lib_LibrariesList.getSystemLibraryUuid();

// 就绪闸门。真实踩到过：冷启动时一次性 await getAllLibrariesList() 会先返回空，
// 紧接着的搜库抛 DOCUMENT_NOT_READY（「库列表尚未初始化完成」），表现为首轮关键字
// 搜空 → 静默退回器件池兜底，契约里 selectionMode 变成 fallback 而无人察觉。
// 故：先轮询库列表非空，再给所有库调用套一层「仅对未就绪错误」的退避重试。
for (let i = 0; i < 30; i += 1) {
  let libs = null;
  try { libs = await eda.lib_LibrariesList.getAllLibrariesList(); } catch (e) { libs = null; }
  if (Array.isArray(libs) && libs.length) break;
  await new Promise((r) => setTimeout(r, 400));
}
const notReady = (e) => {
  const s = String((e && e.code ? e.code : '') + ' '
    + (e && e.message ? e.message : e) + ' ' + String(e));
  return s.indexOf('DOCUMENT_NOT_READY') >= 0 || s.indexOf('尚未初始化') >= 0;
};
async function readyCall(fn) {
  let last = null;
  for (let i = 0; i < 8; i += 1) {
    try { return await fn(); } catch (e) {
      last = e;
      if (!notReady(e)) throw e;
      await new Promise((r) => setTimeout(r, 400 + i * 400));
    }
  }
  throw last;
}
const reqs = __CLI__.args.reqs;

// 归一化：去空白/下划线/连字符并转小写，用于 wd 与属性键的宽松比对
const norm = (s) => String(s === null || s === undefined ? '' : s)
  .trim().toLowerCase().replace(/[\\s_-]/g, '');
// 泛词：描述品类或封装，不构成型号标识，命中也不算匹配
const GENERIC = new Set(['i2c', 'i2s', 'spi', 'uart', 'usb', 'rs232', 'rs485',
  'rs422', 'sot23', 'sot223', 'sot89', 'to252', 'to263', 'qfn', 'dfn', 'sop',
  'msop', 'tssop', 'sensor', 'temperature', 'humidity', 'pressure', 'adc', 'imu',
  'motion', 'resistor', 'capacitor', 'inductor', 'diode', 'led', 'mcu', 'ldo',
  'regulator', 'with', 'for', 'and', 'the', 'smd', 'basic', 'extended', 'rohs']);
function tokens(s) {
  const out = new Set();
  const re = /[A-Za-z][A-Za-z0-9]*/g;
  let m;
  while ((m = re.exec(String(s === null || s === undefined ? '' : s)))) {
    const n = norm(m[0]);
    // 型号特征：≥3 字符、既有字母又有数字、非泛词（如 SHTC3 / SHT30 / ADS1115）
    if (n.length >= 3 && /[0-9]/.test(n) && /[a-z]/.test(n) && !GENERIC.has(n)) out.add(n);
  }
  return out;
}
function pickAttr(attrs, names) {
  if (!attrs || typeof attrs !== 'object') return undefined;
  for (const n of names) {
    const v = attrs[n];
    if (v !== undefined && v !== null && v !== '') return v;
  }
  const lowered = {};
  for (const k of Object.keys(attrs)) lowered[norm(k)] = attrs[k];
  for (const n of names) {
    const v = lowered[norm(n)];
    if (v !== undefined && v !== null && v !== '' && v !== false && v !== 0) return v;
  }
  return undefined;
}
function asId(v) {
  if (v === undefined || v === null || v === '' || v === 0 || v === false) return null;
  const s = String(v).trim();
  return s || null;
}
function supplierOf(c) {
  // batch 走 attributes['Supplier Part']；search/getByLcscIds 走 otherProperty
  return asId(pickAttr(c.attrs, ['Supplier Part', 'SupplierPart', 'LCSC', 'lcsc', 'Supplier ID']))
    || asId(c.supplierId);
}
function fromBatchItem(d) {
  const attrs = d.attributes || {};
  return {
    uuid: d.uuid || null,
    name: d.displayTitle || d.title || asId(attrs['LCSC Part Name']) || null,
    attrs: attrs,
    supplierId: null,
    symbolUuid: (d.symbol && d.symbol.uuid) || null,
    footprintUuid: (d.footprint && d.footprint.uuid) || null,
    symbolName: (d.symbol && (d.symbol.displayTitle || d.symbol.title)) || null,
    footprintName: (d.footprint && (d.footprint.displayTitle || d.footprint.title)) || null,
    designatorHint: null,
    score: 0
  };
}
function fromSearchItem(d) {
  const op = d.otherProperty || {};
  // 料号优先从 otherProperty['Supplier Part'] 取：getByLcscIds 顶层 supplierId 实测为 null
  const supId = asId(pickAttr(op, ['Supplier Part', 'SupplierPart'])) || asId(d.supplierId);
  return {
    uuid: d.uuid || null,
    name: d.name || asId(op['LCSC Part Name']) || null,
    attrs: op,
    supplierId: supId,
    symbolUuid: (d.symbol && d.symbol.uuid) || d.symbolUuid || null,
    footprintUuid: (d.footprint && d.footprint.uuid) || d.footprintUuid || null,
    symbolName: d.symbolName || (d.symbol && d.symbol.name) || null,
    footprintName: d.footprintName || (d.footprint && d.footprint.name) || null,
    designatorHint: asId(op['Designator']),
    score: 0
  };
}
function scoreCandidate(req, c) {
  const wantTokens = tokens(req.name);
  const titleText = [c.name, c.attrs && c.attrs['LCSC Part Name'],
    c.attrs && c.attrs['Manufacturer Part'], c.attrs && c.attrs['Supplier Footprint']]
    .filter(Boolean).join(' ');
  const candTokens = tokens(titleText);
  const candNorm = norm(titleText);
  let s = 0;
  for (const t of wantTokens) {
    if (candTokens.has(t)) s += 10;
    else if (t.length >= 4 && candNorm.indexOf(t) >= 0) s += 3;
  }
  if (req.lcsc && c.supplierId && String(c.supplierId) === String(req.lcsc)) s += 100;
  return s;
}
const perReq = {};
for (const r of reqs) perReq[String(r.key)] = [];
const push = (key, cand) => { if (perReq[String(key)]) perReq[String(key)].push(cand); };

let batchUsed = 0;
let batchError = null;

// 路一：料号精确，一次批量（不依赖库列表就绪，冷启动可用）
const lcscReqs = reqs.filter((r) => r.lcsc);
if (lcscReqs.length && typeof eda.lib_Device.getByLcscIds === 'function') {
  try {
    const items = await eda.lib_Device.getByLcscIds(
      lcscReqs.map((r) => String(r.lcsc)), sys, false);
    const byLcsc = {};
    for (const it of (items || [])) {
      const c = fromSearchItem(it);
      if (c.supplierId) byLcsc[String(c.supplierId)] = c;
    }
    for (const r of lcscReqs) {
      const hit = byLcsc[String(r.lcsc)];
      if (hit) push(r.key, hit);
    }
  } catch (e) {
    batchError = 'getByLcscIds: ' + String((e && e.message) || e).slice(0, 160);
  }
}

// 路二：关键字模糊，批量搜（queries 上限 100，分批）
// 关键：不要把整句 want 直接丢给商城。实测「SHTC3 I2C temperature humidity sensor」
// 命中 301 条、前 5 条全是 DHT11/DHT22 之类同品类器件，真正的 SHTC3 排不进来；
// 而用抽出的型号 token「SHTC3」查，命中 6 条且第 1 条就是 C9900176667。
// 故查询词优先用型号 token 拼接，无型号时才退回整句。
function buildQuery(r) {
  const raw = String(r.name || '').trim();
  const toks = Array.from(tokens(raw));
  if (toks.length) return toks.slice(0, 3).join(' ');
  return raw.slice(0, 256);
}
const kwReqs = reqs.filter((r) => !r.lcsc && r.name);
if (kwReqs.length && typeof eda.lib_Device.batchSearchDevices === 'function') {
  const queries = kwReqs.map((r) => ({ wd: buildQuery(r).slice(0, 256), limit: 10 }));
  const byWd = {};
  for (let i = 0; i < queries.length; i += 100) {
    try {
      const groups = await readyCall(() => eda.lib_Device.batchSearchDevices(
        { queries: queries.slice(i, i + 100) }));
      batchUsed += 1;
      for (const g of (groups || [])) {
        const k = norm(g.wd);
        // 无命中的词不出现在返回数组里，必须按 wd 回填，不能按下标
        if (!byWd[k]) byWd[k] = g.devices || [];
      }
    } catch (e) {
      batchError = 'batchSearchDevices: ' + String((e && e.message) || e).slice(0, 160);
      break;
    }
  }
  for (const r of kwReqs) {
    for (const d of (byWd[norm(buildQuery(r))] || [])) push(r.key, fromBatchItem(d));
  }
}

// 两路都空的请求，回退旧的单请求搜索路径。
// 注意这里同样要用 buildQuery（型号 token）而不是整句 want：整句「SHTC3 I2C
// temperature humidity sensor」实测命中 301 条、首条是 DHT11，会顶掉正确型号。
let fallbackCount = 0;
for (const r of reqs) {
  if ((perReq[String(r.key)] || []).length) continue;
  fallbackCount += 1;
  let items = [];
  if (r.lcsc) {
    items = await try2(() => eda.lib_Device.searchByProperties(
      { supplierId: r.lcsc }, sys, undefined, undefined, 5, 1)) || [];
  }
  if ((!items || !items.length) && r.name) {
    items = await try2(() => eda.lib_Device.search(
      buildQuery(r).slice(0, 256), sys, undefined, undefined, 10, 1)) || [];
  }
  for (const it of (items || [])) push(r.key, fromSearchItem(it));
}

const out = [];
for (const r of reqs) {
  const cands = perReq[String(r.key)] || [];
  if (!cands.length) {
    out.push({ key: r.key, error: 'not found', name: r.name || r.lcsc });
    continue;
  }
  for (const c of cands) c.score = scoreCandidate(r, c);
  // 稳定排序：分数优先，同分保持后端得分序
  const ranked = cands
    .map((c, idx) => ({ c: c, idx: idx }))
    .sort((a, b) => (b.c.score - a.c.score) || (a.idx - b.idx))
    .map((x) => x.c);
  const best = ranked[0];
  if (!best.symbolUuid) {
    out.push({ key: r.key, error: 'no symbol', name: best.name || r.name });
    continue;
  }
  const sym = await try2(() => readyCall(() => eda.lib_Symbol.getGeometry(best.symbolUuid, sys)));
  const fp = best.footprintUuid
    ? await try2(() => readyCall(() => eda.lib_Footprint.getGeometry(best.footprintUuid, sys)))
    : null;
  out.push({
    key: r.key,
    name: best.name,
    uuid: best.uuid,
    libraryUuid: sys,
    designator: best.designatorHint
      || asId(pickAttr(best.attrs, ['Designator'])) || 'U?',
    supplierId: supplierOf(best),
    symbolName: best.symbolName,
    footprintName: best.footprintName,
    symbol: sym,
    footprint: fp,
    candidateCount: cands.length,
    candidateScore: best.score
  });
}
return { results: out, meta: {
  searchMode: batchError ? (batchUsed ? 'mixed' : 'search-fallback')
    : (batchUsed ? 'batch+lcsc' : 'lcsc-only'),
  batchUsed: batchUsed,
  lcscRequests: lcscReqs.length,
  keywordRequests: kwReqs.length,
  fallbackRequests: fallbackCount,
  fallbackReason: batchError
} };
`;
    const raw = CLI.invoke(info.bin, session, code, { args: { reqs: requests }, timeout: Number((opts && opts.timeout) || 180000) });
    // 兼容既有 3 个调用方：它们都按数组消费，故仍返回数组，meta 走非枚举属性
    if (Array.isArray(raw)) return raw;
    const list = (raw && raw.results) || [];
    const meta = (raw && raw.meta) || {};
    try {
      Object.defineProperty(list, '__meta', { value: meta, enumerable: false });
    } catch (e) {
      list.__meta = meta;
    }
    return list;
  } finally {
    CLI.closeSession(info.bin, session);
  }
}

/** Split a plan into invocations small enough for a Windows command line
 *  (`--args` travels as an argument; large boards exceed ~32 KB). */
function chunkBySize(items, budget) {
  const out = [];
  let cur = [];
  let len = 2;
  for (const it of items || []) {
    const s = JSON.stringify(it).length;
    if (cur.length && len + s > budget) { out.push(cur); cur = []; len = 2; }
    cur.push(it);
    len += s + 1;
  }
  if (cur.length) out.push(cur);
  return out;
}

// A record whose body is empty carries no data, except NET: the file format
// keeps one empty NET record as a placeholder.
const SHELL_TYPES = new Set(['COMPONENT', 'ATTR', 'PAD_NET', 'RULE_SELECTOR']);

/** Drop the empty COMPONENT / ATTR / PAD_NET / RULE_SELECTOR records the
 *  client leaves behind when it deletes footprints on a schematic → PCB
 *  import (4.1.94). They are invisible in the editor but the netlist reader
 *  still counts their pads, so a stale PAD_NET turns into phantom pins.
 *  Returns the number of records removed. */
function stripEmptyShells(projectDir) {
  let removed = 0;
  const visit = (dir) => {
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch (e) { return; }
    for (const ent of entries) {
      const file = path.join(dir, ent.name);
      if (ent.isDirectory()) { visit(file); continue; }
      if (!/\.epcb2$/i.test(ent.name)) continue;
      const raw = fs.readFileSync(file, 'utf8');
      const lines = raw.split(/\r?\n/);
      const kept = [];
      for (const line of lines) {
        const sep = line.indexOf('||');
        if (sep > 0) {
          let head = null;
          try { head = JSON.parse(line.slice(0, sep)); } catch (e) { /* not a record head */ }
          const body = line.slice(sep + 2);
          if (head && SHELL_TYPES.has(head.type) && /^(\{\})?\|*$/.test(body)) {
            removed += 1;
            continue;
          }
        }
        kept.push(line);
      }
      if (kept.length !== lines.length) {
        fs.writeFileSync(file, kept.join('\n'), 'utf8');
      }
    }
  };
  visit(projectDir);
  return removed;
}

/** Rewrite the BOARD_OUTLINE rectangle in the project's main PCB document.
 *  Used after the client's auto layout when its arrangement needs more room
 *  than the planned outline (the engine may park a part just outside the
 *  board, which the DRC's edge rule rejects). Returns the number of files
 *  changed. */
function resizeBoardOutline(projectDir, rect) {
  let changed = 0;
  const visit = (dir) => {
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch (e) { return; }
    for (const ent of entries) {
      const file = path.join(dir, ent.name);
      if (ent.isDirectory()) { visit(file); continue; }
      if (!/\.epcb2$/i.test(ent.name)) continue;
      const raw = fs.readFileSync(file, 'utf8');
      const lines = raw.split(/\r?\n/);
      let hit = false;
      for (let i = 0; i < lines.length; i += 1) {
        const line = lines[i];
        const sep = line.indexOf('||');
        if (sep <= 0) continue;
        let head;
        try { head = JSON.parse(line.slice(0, sep)); } catch (e) { continue; }
        if (!head || head.type !== 'POLY') continue;
        let body;
        try { body = JSON.parse(line.slice(sep + 2).replace(/\|+$/, '')); } catch (e) { continue; }
        if (!body || body.polyType !== 'BOARD_OUTLINE') continue;
        body.path = ['R', rect.x, rect.y + rect.h, rect.w, rect.h, 0, 0];
        lines[i] = line.slice(0, sep + 2) + JSON.stringify(body) + '|';
        hit = true;
      }
      if (hit) {
        fs.writeFileSync(file, lines.join('\n'), 'utf8');
        changed += 1;
      }
    }
  };
  visit(projectDir);
  return changed;
}

/** Place library instances in an EXISTING project (already on disk).
 *  - symbols: sch_SourcePrimitiveComponent.add, per size-bounded batch;
 *  - PCB: importChanges(force) once, then planned positions per batch. */
function placeInstances(projectDir, placement, opts) {
  const info = CLI.requireCli(opts);
  const results = {
    symbols: [],
    flags: [],
    wires: [],
    footprints: [],
    imported: false,
    importError: null,
    schematicParts: 0,
    removed: 0,
    missing: [],
    moved: 0,
    shellsRemoved: 0,
    batches: 0,
    layout: null,
    locks: null,
    attrs: [],
    nc: { marked: [], failed: [] }
  };
  const timeout = Number((opts && opts.timeout) || 600000);
  // Designator/name rows go through the source API (updateAttribute): the
  // positions are computed by the offline engine but applied by the client, so
  // they also cover symbols the client placed itself.
  const applyAttrs = (session) => {
    for (const chunk of chunkBySize(placement.attrPlan || [], 9000)) {
      const at = CLI.invoke(info.bin, session, UPDATE_ATTRS, {
        args: { plan: { schematicName: placement.schematicName, attrs: chunk } },
        timeout
      });
      results.attrs.push(...((at && at.attrs) || []));
      results.batches += 1;
    }
  };
  // No-connect markers are client-managed state (not expressible in the source
  // records), so they are applied through sch_PrimitivePin.modify after the
  // symbols exist.
  const applyNc = (session) => {
    if (!(placement.ncPlan || []).length) return;
    try {
      const nc = CLI.invoke(info.bin, session, MARK_NC, {
        args: { plan: { items: placement.ncPlan } },
        timeout
      });
      results.nc.marked.push(...((nc && nc.marked) || []));
      results.nc.failed.push(...((nc && nc.failed) || []));
      results.batches += 1;
    } catch (e) {
      results.nc.failed.push({ ref: '*', error: String(e && e.message || e) });
    }
  };

  // Phase 1 — place the official symbols and draw the wiring through the
  // source API, then save. The client only exposes these source edits to its
  // netlist engine after the project is (re)loaded, so the PCB import gets a
  // fresh session in phase 2.
  if ((placement.sch || []).length || (placement.flagPlan || []).length
    || (placement.wirePlan || []).length) {
    const session = CLI.openProject(info.bin, projectDir);
    try {
      for (const chunk of chunkBySize(placement.sch || [], 9000)) {
        const res = CLI.invoke(info.bin, session, PLACE_SYMBOLS, {
          args: { plan: { sch: chunk } },
          timeout
        });
        results.symbols.push(...((res && res.symbols) || []));
        results.batches += 1;
      }
      // flags and ports first: they name the nets the wires connect to
      for (const chunk of chunkBySize(placement.flagPlan || [], 9000)) {
        const fl = CLI.invoke(info.bin, session, ADD_FLAGS, {
          args: { plan: { schematicName: placement.schematicName, flags: chunk } },
          timeout
        });
        results.flags.push(...((fl && fl.flags) || []));
        results.batches += 1;
      }
      for (const chunk of chunkBySize(placement.wirePlan || [], 9000)) {
        const wr = CLI.invoke(info.bin, session, DRAW_WIRES, {
          args: { plan: { schematicName: placement.schematicName, wires: chunk } },
          timeout
        });
        results.wires.push(...((wr && wr.wires) || []));
        results.batches += 1;
      }
      // no PCB pass will reopen the project: apply the rows here
      if (!(placement.pcbPlan || []).length) { applyAttrs(session); applyNc(session); }
    } finally {
      CLI.closeSession(info.bin, session);
    }
  }

  // Phase 2 — let the client build the PCB from the schematic and apply the
  // planned positions.
  if ((placement.pcbPlan || []).length) {
    const session = CLI.openProject(info.bin, projectDir);
    try {
      if ((placement.pcbPlan || []).length) {
        const imp = CLI.invoke(info.bin, session, IMPORT_PCB, {
        args: {
          plan: {
            schematicName: placement.schematicName,
            designators: placement.pcbPlan.map((p) => p.designator),
            expectedParts: placement.pcbPlan.length
          }
        },
        timeout
      });
      results.imported = !!(imp && imp.imported);
      results.importError = (imp && imp.importError) || null;
      results.schematicParts = (imp && imp.schematicParts) || 0;
      results.removed = (imp && imp.removed) || 0;
      results.missing = (imp && imp.missing) || [];
      results.batches += 1;

      for (const chunk of chunkBySize(placement.pcbPlan, 9000)) {
        const mv = CLI.invoke(info.bin, session, MOVE_FOOTPRINTS, {
          args: { moves: chunk },
          timeout
        });
        results.moved += (mv && mv.moved) || 0;
        results.footprints.push(...((mv && mv.footprints) || []));
        results.batches += 1;
      }
      // Client auto layout: the board outline exists and every footprint is
      // imported, so hand the board to the client's own layout engine (the
      // same command as the UI's "auto layout"). The planned positions above
      // stay as the fallback when the engine is missing or fails.
      if (placement.autoLayout) {
        // Explicit pcb.place parts are locked so the EDA auto layout keeps
        // them; --move-locked unlocks everything first (the user allowed it).
        if ((placement.lockRefs || []).length || placement.moveLocked) {
          try {
            results.locks = CLI.invoke(info.bin, session, SET_LOCKS, {
              args: { plan: { lock: placement.lockRefs || [], unlock: !!placement.moveLocked } },
              timeout
            });
          } catch (e) {
            results.locks = { locked: [], unlocked: 0, error: String(e && e.message || e) };
          }
          results.batches += 1;
        }
        try {
          results.layout = CLI.invoke(info.bin, session, AUTO_LAYOUT, { timeout });
        } catch (e) {
          results.layout = { ok: false, error: String(e && e.message || e) };
        }
        results.batches += 1;
      }
      // fresh session: every component (authored + client-placed) is loaded,
      // so the source API can address each one by designator
      applyAttrs(session);
      applyNc(session);
      }
    } finally {
      CLI.closeSession(info.bin, session);
    }
    // Safety net for the fallback path above (a pre-existing board whose
    // footprints had to be deleted): the client leaves empty shells behind.
    results.shellsRemoved = stripEmptyShells(projectDir);
  }
  return results;
}

const DRAW_WIRES = `
${READY_HELPER}
const plan = __CLI__.args.plan;
const schs = await schsOf();
const projectId = schs[0].parentProjectUuid;
const sch = schs.find((x) => x.name === plan.schematicName) || schs[0];
const out = { wires: [] };
for (const w of plan.wires || []) {
  for (const pts of w.chains || []) {
    const line = [];
    for (let i = 0; i + 1 < pts.length; i += 2) line.push([pts[i], pts[i + 1]]);
    if (line.length < 2) continue;
    try {
      const opts = { projectId, schematicName: sch.name, pageName: w.pageName, line };
      if (w.net) opts.net = w.net;
      const r = await eda.sch_SourcePrimitiveWire.add(opts);
      const wid = r && r.value && r.value.primitiveId;
      out.wires.push({ net: w.net, ok: !!(r && r.ok !== false), id: wid });
      if (!r || r.ok === false) out.wires[out.wires.length - 1].error = r && r.error;
      // A wire landing on a same-net port would repeat the port's own printed
      // name. The client's add() always turns the label on, so flip its
      // visibility attribute back off; the NET value stays, keeping the
      // netlister link intact.
      if (w.net && w.hideLabel && wid) {
        try {
          const attrs = await eda.sch_PrimitiveAttribute.getAll(wid);
          for (const a of attrs || []) {
            const key = typeof a.getState_Key === 'function' ? a.getState_Key() : a.key;
            const val = typeof a.getState_Value === 'function' ? a.getState_Value() : a.value;
            if (key !== 'Name' && key !== 'NET' && val !== w.net) continue;
            const aid = a.primitiveId || a.id;
            if (aid) await eda.sch_PrimitiveAttribute.modify(aid, { valueVisible: false });
          }
        } catch (e) {
          // label stays visible — the net itself is correct
        }
      }
    } catch (e) {
      out.wires.push({ net: w.net, ok: false, error: String(e && e.message || e) });
    }
  }
}
await eda.sch_Document.save().catch(() => {});
return out;
`;

const ADD_FLAGS = `
${READY_HELPER}
const plan = __CLI__.args.plan;
const schs = await schsOf();
const projectId = schs[0].parentProjectUuid;
const sch = schs.find((x) => x.name === plan.schematicName) || schs[0];
const out = { flags: [] };
for (const f of plan.flags || []) {
  try {
    const r = await eda.sch_SourcePrimitiveComponent.addNetFlag({
      projectId,
      schematicName: sch.name,
      pageName: f.pageName,
      type: f.type || 'Power',
      net: f.net,
      x: f.x,
      y: f.y,
      rotation: f.rotation || 0
    });
    out.flags.push({ net: f.net, ok: !!(r && r.ok !== false), id: r && r.value && r.value.primitiveId });
    if (!r || r.ok === false) out.flags[out.flags.length - 1].error = r && r.error;
  } catch (e) {
    out.flags.push({ net: f.net, ok: false, error: String(e && e.message || e) });
  }
}
await eda.sch_Document.save().catch(() => {});
return out;
`;

const PLACE_SYMBOLS = `
${READY_HELPER}
const plan = __CLI__.args.plan;
const out = { symbols: [] };
const pages = await pagesOf();
const schs = await schsOf();
const projectId = schs[0].parentProjectUuid;
const sys = await eda.lib_LibrariesList.getSystemLibraryUuid();
for (const s of plan.sch || []) {
  const page = pages.find((p) => p.name === s.pageName) || pages.find((p) => (p.parentSchematicUuid || '') === s.schematicUuid) || pages[0];
  const sch = schs.find((x) => x.name === s.schematicName) || schs[0];
  try {
    const r = await eda.sch_SourcePrimitiveComponent.add({
      projectId,
      schematicName: sch.name,
      pageName: page.name,
      libraryUuid: s.libraryUuid || sys,
      name: s.deviceName,
      x: s.x, y: s.y,
      designator: s.designator,
      rotation: s.rotation || 0
    });
    out.symbols.push({ ref: s.designator, ok: !!(r && r.ok !== false), id: r && r.primitiveId });
    if (!r || r.ok === false) out.symbols[out.symbols.length - 1].error = r && r.error;
  } catch (e) {
    out.symbols.push({ ref: s.designator, ok: false, error: String(e && e.message || e) });
  }
}
// the import reads the schematic source: persist the symbols first
await eda.sch_Document.save().catch(() => {});
return out;
`;

const IMPORT_PCB = `
${READY_HELPER}
const plan = __CLI__.args.plan;
const out = { imported: false, removed: 0, schematicParts: 0 };

// The import reads what the client has loaded, so make sure every schematic
// page is open and its netlist sees all components before asking for the
// update (freshly placed library symbols become visible asynchronously).
const pages = await pagesOf();
for (const p of pages) {
  await eda.dmt_EditorControl.openDocument(p.uuid);
  await new Promise((r) => setTimeout(r, 400));
}
if (pages.length) await eda.dmt_EditorControl.openDocument(pages[pages.length - 1].uuid);
await new Promise((r) => setTimeout(r, 900));
for (let i = 0; i < 20; i += 1) {
  try {
    const f = await eda.sch_ManufactureData.getNetlistFile('sch', 'JLCEDA');
    if (f) {
      const raw = JSON.parse(await f.text());
      const refs = new Set(Object.values(raw.components || {}).map((c) => c.props && c.props.Designator).filter(Boolean));
      out.schematicParts = refs.size;
      if (refs.size >= (plan.expectedParts || 0)) break;
    }
  } catch (e) { /* retry */ }
  await new Promise((r) => setTimeout(r, 700));
}

const pcbs = await pcbsOf();
await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
await new Promise((r) => setTimeout(r, 1500));
// Drop the skill's own footprint instances first: the import then takes its
// clean "create from schematic" path. (Updating the pre-placed instances in
// place leaves a few multi-part footprints out on 4.1.94.) PCB-only parts that
// are not in the schematic keep their instances.
const planned = new Set((plan.designators || []).map(String));
const comps = await eda.pcb_PrimitiveComponent.getAll();
const stale = comps
  .filter((c) => {
    const ref = c.getState_Designator ? c.getState_Designator() : null;
    return ref && planned.has(String(ref));
  })
  .map((c) => (c.getState_PrimitiveId ? c.getState_PrimitiveId() : null))
  .filter(Boolean);
if (stale.length) {
  await eda.pcb_PrimitiveComponent.delete(stale);
  out.removed = stale.length;
}
await eda.pcb_Document.save();
await new Promise((r) => setTimeout(r, 800));
const schs = await schsOf();
const sch = schs.find((x) => x.name === plan.schematicName) || schs[0];
try {
  out.imported = await eda.pcb_Document.importChanges(sch.uuid, true);
} catch (e) {
  out.importError = String(e && e.message || e);
}
await new Promise((r) => setTimeout(r, 1200));
// The import commits asynchronously inside the client: poll until every
// planned designator is visible (or give up after 20 s and report).
const pollMissing = async (ms) => {
  const deadline = Date.now() + ms;
  out.missing = [];
  for (;;) {
    const all = await eda.pcb_PrimitiveComponent.getAll();
    const have = new Set(all.map((c) => (c.getState_Designator ? String(c.getState_Designator()) : '')).filter(Boolean));
    out.missing = (plan.designators || []).filter((d) => !have.has(String(d)));
    if (!out.missing.length || Date.now() > deadline) break;
    await new Promise((r) => setTimeout(r, 600));
  }
};
await pollMissing(20000);
// importChanges takes the SCHEMATIC uuid (the page uuid is not the API
// contract). A true return with zero footprints created is a client API
// bug, not a wrong-uuid symptom: surface it as such instead of retrying with
// a page uuid, which would hide the defect.
out.created = (plan.designators || []).length - out.missing.length;
if (out.imported && (plan.designators || []).length && out.created === 0) {
  // Measured: a schematic with no footprint-bearing component (only power
  // flags / symbol-only parts) imports "successfully" with nothing to place.
  // Nothing else about the schematic UUID or the API is wrong.
  out.importEmpty = 'importChanges returned true but created 0 footprints — no footprint-bearing component in the schematic netlist (or the import was skipped)';
}
await eda.pcb_Document.save();
return out;
`;

const MOVE_FOOTPRINTS = `
${READY_HELPER}
const pcbs = await pcbsOf();
await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
await new Promise((r) => setTimeout(r, 800));
const comps = await eda.pcb_PrimitiveComponent.getAll();
const byRef = new Map();
for (const c of comps) {
  const ref = c.getState_Designator ? c.getState_Designator() : null;
  if (ref) byRef.set(String(ref), c);
}
const out = { moved: 0, footprints: [] };
for (const p of __CLI__.args.moves || []) {
  const c = byRef.get(String(p.designator));
  const id = c && c.getState_PrimitiveId ? c.getState_PrimitiveId() : null;
  if (!id) {
    out.footprints.push({ ref: p.designator, ok: false, error: 'not in the PCB after import' });
    continue;
  }
  try {
    await eda.pcb_PrimitiveComponent.modify(id, { x: p.x, y: p.y, rotation: p.rotation || 0 });
    out.moved += 1;
    out.footprints.push({ ref: p.designator, ok: true, id });
  } catch (e) {
    out.footprints.push({ ref: p.designator, ok: false, error: String(e && e.message || e) });
  }
}
await eda.pcb_Document.save();
return out;
`;

/** Set the client's no-connect marker on the design's NC pins.
 *  Document-scoped API: the page must be opened (rendered) first, then
 *  sch_PrimitiveComponent.getAllPinsByPrimitiveId + sch_PrimitivePin.modify
 *  with noConnected:true. The state is client-managed — it is not written into
 *  the sheet source records, so offline builds keep the NC stub+label. */
const MARK_NC = `
${READY_HELPER}
const plan = __CLI__.args.plan;
const pages = await pagesOf();
const out = { marked: [], failed: [] };
if (!plan.items || !plan.items.length) return out;
if (!eda.sch_PrimitivePin || typeof eda.sch_PrimitivePin.modify !== 'function') {
  out.failed.push({ ref: '*', error: 'sch_PrimitivePin.modify is unavailable in this client build' });
  return out;
}
const byPage = new Map();
for (const it of plan.items) {
  const k = it.pageName || (pages[0] && pages[0].name) || 'P1';
  if (!byPage.has(k)) byPage.set(k, []);
  byPage.get(k).push(it);
}
for (const [pageName, items] of byPage) {
  const page = pages.find((p) => p.name === pageName) || pages[0];
  if (!page) {
    for (const it of items) out.failed.push({ ref: it.designator, error: 'page not found' });
    continue;
  }
  await eda.dmt_EditorControl.openDocument(page.uuid);
  await new Promise((r) => setTimeout(r, 1200));
  let comps = [];
  for (let i = 0; i < 20 && !comps.length; i += 1) {
    try { comps = await eda.sch_PrimitiveComponent.getAll(); } catch (e) { comps = []; }
    if (!comps.length) await new Promise((r) => setTimeout(r, 500));
  }
  for (const it of items) {
    let comp = null;
    for (const c of comps) {
      const d = c.getState_Designator ? String(c.getState_Designator()) : '';
      if (!d) continue;
      if (d === it.designator || d.indexOf(it.designator + '.') === 0
        || new RegExp('^' + it.designator + '[A-Z]$').test(d)) { comp = c; break; }
    }
    const id = comp && (comp.getState_PrimitiveId ? comp.getState_PrimitiveId() : comp.primitiveId);
    if (!id) {
      out.failed.push({ ref: it.designator, error: 'component not found on ' + page.name });
      continue;
    }
    let pins = [];
    try { pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(id); } catch (e) { pins = []; }
    for (const num of it.pins || []) {
      const pin = (pins || []).find((p) => String(p.pinNumber) === String(num));
      if (!pin || !pin.primitiveId) {
        out.failed.push({ ref: it.designator, pin: String(num), error: 'pin not found' });
        continue;
      }
      try {
        await eda.sch_PrimitivePin.modify(pin.primitiveId, { noConnected: true });
        out.marked.push({ ref: it.designator, pin: String(num) });
      } catch (e) {
        out.failed.push({ ref: it.designator, pin: String(num), error: String(e && e.message || e) });
      }
    }
  }
}
await eda.sch_Document.save().catch(() => {});
return out;
`;

/** Place the designator/name rows through the source API.
 *  `updateAttribute` addresses an attribute by (component id, key); the
 *  component is looked up by designator on the named page. Coordinates are the
 *  sheet coordinates the offline engine computed — identical to the values in
 *  the authored ATTR records, so a client build and an offline build agree. */
const UPDATE_ATTRS = `
${READY_HELPER}
const plan = __CLI__.args.plan;
const schs = await schsOf();
const projectId = schs[0].parentProjectUuid;
const sch = schs.find((x) => x.name === plan.schematicName) || schs[0];
const out = { attrs: [] };
for (const a of plan.attrs || []) {
  const rec = { ref: a.designator, key: a.key, ok: false };
  try {
    const g = await eda.sch_SourcePrimitiveComponent.get({
      projectId, schematicName: sch.name, pageName: a.pageName, designator: a.designator
    });
    const detail = g && g.ok !== false ? (g.value || g) : null;
    const id = detail && (detail.primitiveId || detail.id);
    if (!id) {
      rec.error = (g && g.error && g.error.message) || 'component not found';
      out.attrs.push(rec);
      continue;
    }
    const r = await eda.sch_SourcePrimitiveComponent.updateAttribute({
      projectId, schematicName: sch.name, pageName: a.pageName,
      primitiveId: id, key: a.key, x: a.x, y: a.y, rotation: 0, valueVisible: true
    });
    rec.ok = !!(r && r.ok !== false);
    if (!rec.ok) rec.error = (r && r.error && r.error.message) || 'updateAttribute failed';
  } catch (e) {
    rec.error = String(e && e.message || e);
  }
  out.attrs.push(rec);
}
await eda.sch_Document.save().catch(() => {});
return out;
`;

/** Lock / unlock PCB components before the client auto layout.
 *  The engine respects `primitiveLock`, so explicit pcb.place parts keep their
 *  coordinates; `unlock` (--move-locked) clears every lock and lets the engine
 *  move everything. */
const SET_LOCKS = `
${READY_HELPER}
const plan = __CLI__.args.plan;
const pcbs = await pcbsOf();
if (!pcbs.length) return { locked: [], unlocked: 0, error: 'no PCB in this project' };
await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
await new Promise((r) => setTimeout(r, 1000));
const comps = await eda.pcb_PrimitiveComponent.getAll();
const want = new Set((plan.lock || []).map(String));
const out = { locked: [], unlocked: 0, missing: [] };
for (const c of comps) {
  const d = c.getState_Designator ? String(c.getState_Designator()) : '';
  const id = c.getState_PrimitiveId ? c.getState_PrimitiveId() : null;
  if (!d || !id) continue;
  if (plan.unlock) {
    try { await eda.pcb_PrimitiveComponent.modify(id, { primitiveLock: false }); out.unlocked += 1; } catch (e) { /* keep going */ }
  } else if (want.has(d)) {
    try { await eda.pcb_PrimitiveComponent.modify(id, { primitiveLock: true }); out.locked.push(d); } catch (e) { out.missing.push(d); }
  }
}
await eda.pcb_Document.save();
return out;
`;

/** Run the client's PCB auto layout on an imported board.
 *  The footprint positions from the offline placer are the fallback: if the
 *  engine is unavailable or reports a failure the board keeps them. */
const AUTO_LAYOUT = `
${READY_HELPER}
const pcbs = await pcbsOf();
if (!pcbs.length) return { ok: false, error: 'no PCB in this project' };
await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
await new Promise((r) => setTimeout(r, 1200));
const out = {
  pcb: pcbs[0].name, ok: false, started: false, durationMs: null,
  successComponents: null, totalComponents: null, failed: null,
  error: null, saved: false
};
const engine = eda.pcb_Document && eda.pcb_Document.autoLayout;
if (typeof engine !== 'function') {
  out.error = 'pcb_Document.autoLayout is not available in this client build';
  return out;
}
try {
  const r = await engine.call(eda.pcb_Document);
  out.started = true;
  if (r && typeof r === 'object') {
    out.ok = r.success !== false;
    if (!out.ok) out.error = 'auto layout reported failure';
    if (typeof r.duration === 'number') out.durationMs = r.duration;
    if (typeof r.successComponentsCount === 'number') out.successComponents = r.successComponentsCount;
    if (typeof r.totalComponentsCount === 'number') out.totalComponents = r.totalComponentsCount;
    if (Array.isArray(r.failedComponents)) out.failed = r.failedComponents.length;
  } else {
    out.ok = !!r;
  }
} catch (e) {
  out.error = String(e && e.message || e);
}
// the engine commits asynchronously; give it a moment before persisting
await new Promise((r) => setTimeout(r, 2000));
// read the arranged positions: the build grows the board outline when the
// engine's layout needs more room than the planned outline
try {
  const comps = await eda.pcb_PrimitiveComponent.getAll();
  out.components = comps.map((c) => ({
    designator: c.getState_Designator ? c.getState_Designator() : null,
    x: c.getState_X ? c.getState_X() : null,
    y: c.getState_Y ? c.getState_Y() : null,
    rotation: c.getState_Rotation ? c.getState_Rotation() : 0
  })).filter((c) => c.designator && typeof c.x === 'number' && typeof c.y === 'number');
} catch (e) { out.components = []; }
try { await eda.pcb_Document.save(); out.saved = true; } catch (e) { /* save error is not fatal */ }
return out;
`;

/** Run the client's schematic DRC on an existing project.
 *  Returns {passed, counts, violations} — violations keep rule / net / the
 *  primitives (designator, pin name, sheet) needed for a fix. */
function schDrc(projectDir, opts) {
  const info = CLI.requireCli(opts);
  const session = CLI.openProject(info.bin, projectDir);
  try {
    return CLI.invoke(info.bin, session, SCH_DRC, {
      timeout: Number((opts && opts.timeout) || 180000)
    });
  } finally {
    CLI.closeSession(info.bin, session);
  }
}

const SCH_DRC = `
${READY_HELPER}
const pages = await pagesOf();
for (const p of pages) {
  await eda.dmt_EditorControl.openDocument(p.uuid);
  await new Promise((r) => setTimeout(r, 300));
}
if (pages.length) await eda.dmt_EditorControl.openDocument(pages[pages.length - 1].uuid);
await new Promise((r) => setTimeout(r, 900));
let raw;
try {
  raw = await eda.sch_Drc.check(true, false, true);
} catch (e) {
  return { error: String(e && e.message || e) };
}
const arr = Array.isArray(raw) ? raw : [];
const counts = { fatalError: 0, error: 0, warn: 0 };
const violations = [];
for (const v of arr) {
  if (typeof v === 'string') {
    counts.error += 1;
    violations.push({ type: 'error', rule: null, net: null, message: v, primitives: [] });
    continue;
  }
  const type = v.type || 'error';
  counts[type] = (counts[type] || 0) + 1;
  violations.push({
    type,
    rule: v.rule || null,
    net: v.net || null,
    primitives: (v.primitives || []).map((p) => ({
      name: p.name || null,
      designator: p.designator || null,
      sheet: p.sheet || null,
      id: p.primitiveId || null
    }))
  });
}
return { passed: counts.fatalError === 0 && counts.error === 0, counts, violations };
`;

module.exports = { resolveDevices, placeInstances, schDrc, stripEmptyShells, resizeBoardOutline };

