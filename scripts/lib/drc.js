'use strict';
/**
 * drc.js — PCB design rule check.
 *
 * Reads the finished .epcb2 (not the plan), so it judges what is actually in
 * the file: copper spacing, track width, board-edge clearance, unrouted nets
 * and pour presence. Everything is AABB geometry — good enough for the boards
 * this skill produces, and it never depends on the router's own bookkeeping.
 *
 * Codes:
 *   D001 copper-to-copper spacing below clearance (different nets)
 *   D002 track width below the minimum
 *   D003 copper too close to the board edge
 *   D004 net with 2+ pads is not fully connected by copper
 *   D005 board outline missing / degenerate
 *   D006 no copper pour on a ground net (warning)
 *   D007 pad with no net (warning)
 *   D008 via drill/size out of range
 *   D009 drill below the manufacturing minimum (DFM)
 *   D010 annular ring below the minimum (DFM, warning)
 *   D011 silkscreen text overlapping a copper pad (DFM, warning)
 *   D012 same-net track segments meeting at an acute angle (DFM, warning)
 */

const fs = require('fs');
const E = require('./eprj3');
const G = require('./geom');
const P = require('./parts');

const RULES = {
  D001: { level: 'error', weight: 12, text: 'copper-to-copper spacing' },
  D002: { level: 'error', weight: 8, text: 'track narrower than the minimum' },
  D003: { level: 'error', weight: 8, text: 'copper too close to the board edge' },
  D004: { level: 'error', weight: 12, text: 'net not fully routed' },
  D005: { level: 'error', weight: 10, text: 'board outline missing or degenerate' },
  D006: { level: 'warn', weight: 4, text: 'no ground pour' },
  D007: { level: 'warn', weight: 2, text: 'pad without a net' },
  D008: { level: 'warn', weight: 2, text: 'via geometry out of range' },
  D009: { level: 'error', weight: 6, text: 'drill below the manufacturing minimum' },
  D010: { level: 'warn', weight: 3, text: 'annular ring below the minimum' },
  D011: { level: 'warn', weight: 2, text: 'silkscreen text overlaps a pad' },
  D012: { level: 'warn', weight: 2, text: 'track bends at an acute angle' }
};

// minDrill: JLC basic process 最小钻径 0.30 mm = 11.811 mil（用 11.81，不能四舍五入到 12 mil，
// 否则 0.30 mm 标准过孔会被误判——M4 实测 2 个 0.3 mm 过孔 hole=11.811 被旧的 12 mil 误报）；
// minRing 4 mil ≈ 0.10 mm, deliberately below the ~0.15 mm most fabs ask for so the rule warns only on
// clear violations; minAngle 45 keeps a 45° corner/chamfer legal.
const DEFAULTS = { clearance: 10, minTrack: 8, edge: 12, viaMin: 16, viaMax: 60, minDrill: 11.81, minRing: 4, minAngle: 45 };
// 折角检查忽略短于此长度（mil）的“微段”：路由器在焊盘边留下的数值尾巴（如 0.35 mil），
// 其方向不可靠，会算出 44.84° 这类假折角（M4 实测）
const MIN_BEND_ARM_MIL = 1;

function docSplit(lines) {
  const docs = [];
  let cur = null;
  for (const l of lines) {
    if (E.isDocHeadLine(l)) {
      const r = E.parseRecord(l);
      cur = { docType: r && r.body && r.body.docType, uuid: r && r.body && r.body.uuid, records: [] };
      docs.push(cur);
    } else if (cur) {
      const r = E.parseRecord(l);
      if (r) cur.records.push(r);
    }
  }
  return docs;
}

/**
 * 把 .epcb2 的 `path` 数组解析成多边形点列（离线几何；数组形态见 PCB2.epcb2 实测）。
 *
 * 支持三种记录形态：
 *   - 标准子路径 `[x, y, "L", x, y, ..., "ARC", <angle>, x, y, ...]`（ARC 只取端点，弧线近似为弦）
 *   - `["CIRCLE", cx, cy, r]`（圆填充 → 24 边近似）
 *   - `["R", x, yTop, w, h]`（矩形）
 * 返回多边形数组（每个子路径一个环）；解析失败返回空数组，不抛。
 */
function parsePathPolys(path) {
  if (!Array.isArray(path) || !path.length) return [];
  if (typeof path[0] === 'string') {
    if (path[0] === 'CIRCLE') {
      const cx = Number(path[1]); const cy = Number(path[2]); const r = Number(path[3]);
      if (![cx, cy, r].every(Number.isFinite)) return [];
      const pts = [];
      const n = 24;
      for (let i = 0; i < n; i += 1) {
        const a = (Math.PI * 2 * i) / n;
        pts.push({ x: cx + r * Math.cos(a), y: cy + r * Math.sin(a) });
      }
      return [pts];
    }
    if (path[0] === 'R') {
      const x = Number(path[1]); const yTop = Number(path[2]); const w = Number(path[3]); const h = Number(path[4]);
      if (![x, yTop, w, h].every(Number.isFinite)) return [];
      return [[{ x, y: yTop }, { x: x + w, y: yTop }, { x: x + w, y: yTop - h }, { x, y: yTop - h }]];
    }
    return [];
  }
  const rings = [];
  for (const sub of path) {
    if (Array.isArray(sub) && typeof sub[0] === 'string') {
      rings.push(...parsePathPolys(sub));
      continue;
    }
    if (!Array.isArray(sub)) continue;
    const pts = [];
    for (let i = 0; i < sub.length;) {
      if (typeof sub[i] === 'string') {
        if (sub[i] === 'ARC') {
          // "ARC", <angle>, x, y → 取端点
          const x = Number(sub[i + 2]); const y = Number(sub[i + 3]);
          if (Number.isFinite(x) && Number.isFinite(y)) pts.push({ x, y });
          i += 4;
        } else {
          i += 1; // "L" 等：命令本身不产生点
        }
      } else {
        const x = Number(sub[i]); const y = Number(sub[i + 1]);
        if (Number.isFinite(x) && Number.isFinite(y)) pts.push({ x, y });
        i += 2;
      }
    }
    if (pts.length >= 3) rings.push(pts);
  }
  return rings;
}

/**
 * 铜多边形：FILL / POUR / POURED 的 `path` / `pourFill[].path` → 多边形。
 *
 * 为什么必须自写（S0 探针 4）：`pcbGeometry().pours` 只有 `{net, layer}`，没有坐标；
 * R2 回流连续性需要点是否落在铜皮内 / 到铜皮边界的距离，因此单独导出。
 * POURED 本身没有 netName / layerId，要通过 id `["POURED","<pourId>"]` 关联 POUR；
 * 关联不上的（实测 23 中 8 个孤立）记入 unmatchedPoured，net 为空，不参与判定。
 */
function pcbCopperPolygons(file) {
  const lines = E.readLines(file);
  const docs = docSplit(lines);
  const main = docs.find((d) => d.docType === 'PCB') || docs[docs.length - 1] || { records: [] };
  const recs = main.records;
  const pourById = new Map();
  for (const r of recs) {
    if (r.type === 'POUR' && r.body) pourById.set(String(r.id), { net: r.body.netName || '', layer: r.body.layerId });
  }
  const polygons = [];
  const unmatchedPoured = [];
  let parseErrors = 0;
  const pushPoly = (kind, net, layer, points, id, extra) => {
    if (!points || points.length < 3) { parseErrors += 1; return; }
    polygons.push(Object.assign({ kind, net: net || '', layer: layer === undefined ? null : layer, points, id: String(id) }, extra || {}));
  };
  for (const r of recs) {
    if (r.type === 'POUR' && r.body) {
      for (const pts of parsePathPolys(r.body.path)) pushPoly('pour', r.body.netName, r.body.layerId, pts, r.id);
    } else if (r.type === 'FILL' && r.body) {
      for (const pts of parsePathPolys(r.body.path)) pushPoly('fill', r.body.netName, r.body.layerId, pts, r.id);
    } else if (r.type === 'POURED' && r.body) {
      const fill = Array.isArray(r.body.pourFill) ? r.body.pourFill : [];
      let pourKey = null;
      try {
        const a = JSON.parse(String(r.id));
        if (Array.isArray(a) && a[1]) pourKey = String(a[1]);
      } catch (e) { /* ignore malformed id */ }
      const meta = pourKey ? pourById.get(pourKey) : null;
      if (!meta) unmatchedPoured.push(String(r.id));
      for (const f of fill) {
        for (const pts of parsePathPolys(f && f.path)) {
          pushPoly('poured', meta ? meta.net : '', meta ? meta.layer : null, pts, r.id, { pourId: pourKey });
        }
      }
    }
  }
  return { polygons, unmatchedPoured, parseErrors };
}

/** Extract placed pads and copper from a PCB document. */
function pcbGeometry(file) {
  const lines = E.readLines(file);
  const docs = docSplit(lines);
  const main = docs.find((d) => d.docType === 'PCB') || docs[docs.length - 1]
    // empty/truncated PCB file → no records: D005 reports the missing outline
    || { docType: null, uuid: null, records: [] };
  const fpDocs = new Map();
  for (const d of docs) {
    if (d.docType === 'FOOTPRINT') fpDocs.set(d.uuid, d);
  }
  const recs = main.records;
  const refByComp = new Map();
  for (const r of recs) {
    if (r.type === 'ATTR' && r.body && r.body.key === 'Designator' && r.body.parentId) {
      refByComp.set(r.body.parentId, r.body.value);
    }
  }
  const netByPad = new Map();
  for (const r of recs) {
    if (r.type !== 'PAD_NET') continue;
    let parsed; try { parsed = JSON.parse(r.id); } catch { continue; }
    if (!Array.isArray(parsed) || parsed[0] !== 'PAD_NET') continue;
    netByPad.set(`${parsed[1]}|${parsed[2]}|${parsed[3]}`, r.body.padNet || '');
  }

  const pads = [];
  for (const r of recs) {
    if (r.type !== 'COMPONENT') continue;
    const b = r.body || {};
    const ref = refByComp.get(r.id) || r.id;
    const fpAttr = recs.find((a) => a.type === 'ATTR' && a.body && a.body.key === 'Footprint' && a.body.parentId === r.id);
    const fpDoc = fpAttr ? fpDocs.get(fpAttr.body.value) : null;
    if (!fpDoc) continue;
    // 元件在底层时，其表贴焊盘随元件翻到 Bottom；12=通孔全层。与 dfm_check.js 镜像口径一致。
    const compOnBottom = Number(b.layerId) === 2;
    for (const pr of fpDoc.records) {
      if (pr.type !== 'PAD') continue;
      const pb = pr.body;
      const d = pb.defaultPad || {};
      const off = G.rotate(pb.centerX, pb.centerY, b.angle || 0);
      const net = netByPad.get(`${r.id}|${pb.num}|${pr.id}`) || netByPad.get(`${r.id}|${pb.num}|${pb.elemId}`) || '';
      // drc 用轴对齐矩形(AABB)算间距：90°/270° 时焊盘宽高必须交换。
      // dfm_check.js 保留 rotRad 走多边形口径，两者不冲突。
      const rotDeg = (Number(b.angle) || 0) + (Number(pb.padAngle) || 0);
      const swapWH = Math.abs(rotDeg % 180) === 90;
      // epcb2 的焊盘孔存成对象 {"holeType":"ROUND","width":40,"height":40}（mil），
      // 旧实现只认 number → 通孔焊盘 hole 恒为 null（M5 核对钻孔数时暴露，2026-12-17 修）。
      const holeRaw = pb.hole;
      const holeWidth = holeRaw && typeof holeRaw === 'object'
        ? (Number(holeRaw.width) || 0)
        : (typeof holeRaw === 'number' ? holeRaw : 0);
      pads.push({
        ref,
        num: String(pb.num),
        net,
        x: G.round(b.x + off.x),
        y: G.round(b.y + off.y),
        w: swapWH ? (d.height || 20) : (d.width || 20),
        h: swapWH ? (d.width || 20) : (d.height || 20),
        hole: holeWidth > 0 ? holeWidth : null,
        layer: Number(pb.layerId) === 12 ? 12 : (compOnBottom ? 2 : 1)
      });
    }
  }

  const tracks = [];
  const vias = [];
  const pours = [];
  const strings = [];
  let outline = null;
  // 板框层：部分导出把板框存成 layerType=OUTLINE 的 POLY（polyType=NORMAL），
  // 而不是 polyType=BOARD_OUTLINE（S0 探针 4：PCB2.epcb2 的板框在 layer 11 的 14 条 POLY 中）。
  const outlineLayerIds = new Set();
  for (const r of recs) {
    if (r.type === 'LAYER' && r.body && r.body.layerType === 'OUTLINE' && /board/i.test(String(r.body.layerName || ''))) {
      try {
        const id = JSON.parse(String(r.id));
        if (Array.isArray(id) && id[1] !== undefined) outlineLayerIds.add(id[1]);
      } catch (e) { /* ignore malformed id */ }
    }
  }
  const mergeOutline = (bb) => {
    if (!bb) return;
    if (!outline) { outline = bb; return; }
    outline = {
      x1: Math.min(outline.x1, bb.x1), y1: Math.min(outline.y1, bb.y1),
      x2: Math.max(outline.x2, bb.x2), y2: Math.max(outline.y2, bb.y2)
    };
  };
  for (const r of recs) {
    if (r.type === 'LINE' && r.body) {
      tracks.push({
        net: r.body.netName || '',
        layer: r.body.layerId,
        x1: r.body.startX, y1: r.body.startY,
        x2: r.body.endX, y2: r.body.endY,
        width: r.body.width || 10
      });
    } else if (r.type === 'VIA' && r.body) {
      // The PCB format spells vias centerX/centerY/viaDiameter/holeDiameter;
      // accept x/y/width/hole too (older/plan shapes).
      vias.push({
        net: r.body.netName || '',
        x: r.body.centerX !== undefined ? r.body.centerX : r.body.x,
        y: r.body.centerY !== undefined ? r.body.centerY : r.body.y,
        width: r.body.viaDiameter !== undefined ? r.body.viaDiameter : (r.body.width || 24),
        hole: r.body.holeDiameter !== undefined ? r.body.holeDiameter : (r.body.hole || 12)
      });
    } else if (r.type === 'POUR' && r.body) {
      pours.push({ net: r.body.netName || '', layer: r.body.layerId });
    } else if (r.type === 'STRING' && r.body) {
      strings.push({
        text: String(r.body.text === undefined ? '' : r.body.text),
        x: r.body.x, y: r.body.y,
        layer: r.body.layerId,
        fontSize: r.body.fontSize || 60,
        angle: r.body.angle || 0,
        origin: r.body.origin || 'CENTER_MIDDLE'
      });
    } else if (r.type === 'POLY' && r.body
      && (r.body.polyType === 'BOARD_OUTLINE' || outlineLayerIds.has(r.body.layerId))) {
      const pts = P.pathToPoints(r.body.path);
      const bb = G.bboxOfPoints(pts);
      if (bb) mergeOutline(bb);
    }
  }
  return { pads, tracks, vias, pours, strings, outline };
}

function segRect(t) {
  const half = (t.width || 10) / 2;
  return G.rect(
    Math.min(t.x1, t.x2) - half, Math.min(t.y1, t.y2) - half,
    Math.max(t.x1, t.x2) + half, Math.max(t.y1, t.y2) + half
  );
}

function padRect(p) {
  return G.rect(p.x - p.w / 2, p.y - p.h / 2, p.x + p.w / 2, p.y + p.h / 2);
}

function rectGap(a, b) {
  const dx = Math.max(0, Math.max(a.x1 - b.x2, b.x1 - a.x2));
  const dy = Math.max(0, Math.max(a.y1 - b.y2, b.y1 - a.y2));
  return Math.hypot(dx, dy);
}

function ptRectDist(p, r) {
  const dx = Math.max(r.x1 - p.x, 0, p.x - r.x2);
  const dy = Math.max(r.y1 - p.y, 0, p.y - r.y2);
  return Math.hypot(dx, dy);
}

/** 线段（中心线）到轴对齐矩形的最短距离；相交 = 0。 */
function segRectDist(s, r) {
  if (G.segIntersectsRect(s, r)) return 0;
  let m = Math.min(ptRectDist({ x: s.x1, y: s.y1 }, r), ptRectDist({ x: s.x2, y: s.y2 }, r));
  for (const c of [{ x: r.x1, y: r.y1 }, { x: r.x2, y: r.y1 }, { x: r.x2, y: r.y2 }, { x: r.x1, y: r.y2 }]) {
    m = Math.min(m, G.pointSegDist(c, s));
  }
  return m;
}

/** 两线段（中心线）之间的最短距离；相交/共端点 = 0。 */
function segSegDist(a, b) {
  if (G.segsIntersect(a, b, true)) return 0;
  return Math.min(
    G.pointSegDist({ x: a.x1, y: a.y1 }, b), G.pointSegDist({ x: a.x2, y: a.y2 }, b),
    G.pointSegDist({ x: b.x1, y: b.y1 }, a), G.pointSegDist({ x: b.x2, y: b.y2 }, a)
  );
}

/**
 * D001 铜皮间距（精确几何，M4 修正）：
 * - pad–pad：矩形间距（不变）；
 * - track–track：线段间距 − 两线宽的一半（Minkowski 外扩，圆头近似）；
 * - track–pad ：线段到矩形距离 − 线宽的一半。
 * 旧实现用线段外接矩形（segRect）算 rect 间距，斜线（45°）外接矩形远大于真实铜皮 → 误报
 * （INA199 布线后 9 条 D001 全是 bbox 误报，精确间距 6.33–30.97 mil ≥ 3.94）。
 */
function copperGap(a, b) {
  // via 是圆形铜（center + radius）。用外接矩形会在 45° 方向高估 √2 倍半径，
  // 造成 track↔via 假阳性（M4 实测 2.7 mil 实为 ≥3.94）→ 必须按圆算。
  if (a.kind === 'via' && b.kind === 'via') {
    const d = Math.hypot(a.cx - b.cx, a.cy - b.cy);
    return Math.max(0, d - a.r - b.r);
  }
  if (a.kind === 'via' || b.kind === 'via') {
    const v = a.kind === 'via' ? a : b;
    const o = a.kind === 'via' ? b : a;
    if (o.kind === 'pad') {
      return Math.max(0, ptRectDist({ x: v.cx, y: v.cy }, o.rect) - v.r);
    }
    if (o.kind === 'track') {
      return Math.max(0, G.pointSegDist({ x: v.cx, y: v.cy }, o.seg) - v.r - o.half);
    }
  }
  if (a.kind === 'pad' && b.kind === 'pad') return rectGap(a.rect, b.rect);
  if (a.kind === 'track' && b.kind === 'track') {
    return Math.max(0, segSegDist(a.seg, b.seg) - a.half - b.half);
  }
  const t = a.kind === 'track' ? a : b;
  const p = a.kind === 'pad' ? a : b;
  return Math.max(0, segRectDist(t.seg, p.rect) - t.half);
}

function rectEdgeGap(r, board) {
  const gaps = [r.x1 - board.x1, board.x2 - r.x2, r.y1 - board.y1, board.y2 - r.y2];
  return Math.min(...gaps);
}

// Silk text has no stored bbox: the client renders it from the anchor, so the
// checker estimates one. A glyph cell of 0.6×0.7 em is roughly where Helvetica
// lands; the estimate only feeds a warning, so it errs slightly generous.
const GLYPH_W = 0.6;
const GLYPH_H = 0.7;

function stringRect(s) {
  if (typeof s.x !== 'number' || typeof s.y !== 'number' || !s.text) return null;
  const rows = s.text.split(/\r?\n/);
  const w = rows.reduce((n, r) => Math.max(n, r.length), 0) * s.fontSize * GLYPH_W;
  const h = rows.length * s.fontSize * GLYPH_H;
  const o = String(s.origin || 'CENTER_MIDDLE');
  const x0 = o.indexOf('LEFT') === 0 ? 0 : o.indexOf('RIGHT') === 0 ? -w : -w / 2;
  const y0 = o.indexOf('TOP') >= 0 ? -h : o.indexOf('MIDDLE') >= 0 ? -h / 2 : 0;
  const corners = [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]
    .map(([dx, dy]) => G.rotate(dx, dy, s.angle || 0));
  return G.bboxOfPoints(corners.map((c) => ({ x: c.x + s.x, y: c.y + s.y })));
}

/** Interior angle (deg) between two segments' far vectors at a shared vertex. */
function jointAngle(a, b) {
  const l1 = Math.hypot(a.vx, a.vy);
  const l2 = Math.hypot(b.vx, b.vy);
  if (l1 < 1e-9 || l2 < 1e-9) return null;
  const cos = Math.max(-1, Math.min(1, (a.vx * b.vx + a.vy * b.vy) / (l1 * l2)));
  return Math.acos(cos) * 180 / Math.PI;
}

/**
 * @param file  pcb document path
 * @param opts  {rules, pourNet, netWidths:{net:mil}, placedOnly}
 *
 * placedOnly — the board ships as a placement deliverable: D004 (net fully
 * routed) and D006 (ground pour exists) judge copper that was never promised,
 * so they are skipped. Pass false for a routed board; leave undefined and the
 * mode is read off the file itself (no tracks → nothing was routed).
 */
function runDrc(file, opts) {
  const given = (opts && opts.rules) || {};
  // Undefined overrides must not clobber the defaults.
  for (const k of Object.keys(given)) if (given[k] === undefined) delete given[k];
  const rules = Object.assign({}, DEFAULTS, given);
  const netWidths = (opts && opts.netWidths) || {};
  const pourNet = (opts && opts.pourNet) || 'GND';
  const findings = [];
  const add = (code, msg, extra) => findings.push(Object.assign({
    code, level: RULES[code].level, msg
  }, extra || {}));

  const geo = pcbGeometry(file);
  const placedOnly = opts && opts.placedOnly !== undefined
    ? !!opts.placedOnly
    : geo.tracks.length === 0;

  // D005 — outline
  if (!geo.outline) {
    add('D005', 'no BOARD_OUTLINE poly in the PCB document');
  } else if ((geo.outline.x2 - geo.outline.x1) < 100 || (geo.outline.y2 - geo.outline.y1) < 100) {
    add('D005', `board outline is degenerate (${geo.outline.x2 - geo.outline.x1}×${geo.outline.y2 - geo.outline.y1} mil)`);
  }
  const board = geo.outline || G.rect(0, 0, 4000, 3000);

  // D002 — track width. A net with a declared width satisfies its own contract
  // at that width, so the floor is the narrower of the two.
  for (const t of geo.tracks) {
    const floor = Math.min(rules.minTrack, netWidths[t.net] || Infinity);
    if ((t.width || 10) < floor) {
      add('D002', `track on net "${t.net}" is ${t.width} mil wide (min ${floor === rules.minTrack ? rules.minTrack : netWidths[t.net]})`, {
        net: t.net,
        fix: `raise pcb.rules.trackWidth (or the net's width in "nets") and re-run build.js --force`
      });
    }
  }

  // D001 — copper spacing. Copper on DIFFERENT layers never conflicts, except
  // through-hole pads (MULTI, layer 12) which exist on every layer.
  const copper = [];
  for (const t of geo.tracks) {
    copper.push({ net: t.net, rect: segRect(t), kind: 'track', layer: t.layer, seg: t, half: (t.width || 10) / 2 });
  }
  for (const p of geo.pads) {
    copper.push({ net: p.net, rect: padRect(p), kind: 'pad', ref: p.ref, num: p.num, layer: p.layer });
  }
  // M4 评审修订：过孔也是铜，必须参与 D001 间距 / D003 板边间距。
  // layer=12(MULTI) 使其对所有层生效（onSameLayer 已支持 12）。
  for (const v of geo.vias) {
    const r = (v.width || 20) / 2;
    copper.push({
      net: v.net, kind: 'via', layer: 12, r, cx: v.x, cy: v.y,
      rect: G.rect(v.x - r, v.y - r, v.x + r, v.y + r)
    });
  }
  const onSameLayer = (a, b) => a.layer === b.layer || a.layer === 12 || b.layer === 12;
  for (let i = 0; i < copper.length; i += 1) {
    for (let j = i + 1; j < copper.length; j += 1) {
      const a = copper[i]; const b = copper[j];
      if (!a.net || !b.net || a.net === b.net) continue;
      if (!onSameLayer(a, b)) continue;
      // pads of the SAME footprint are the package's own business — their
      // spacing comes from the datasheet land pattern, not a routing rule
      if (a.kind === 'pad' && b.kind === 'pad' && a.ref && a.ref === b.ref) continue;
      const gap = copperGap(a, b);
      if (gap < rules.clearance - 0.001) {
        const la = a.kind === 'pad' ? `pad ${a.ref}.${a.num}` : (a.kind === 'via' ? 'via' : 'track');
        const lb = b.kind === 'pad' ? `pad ${b.ref}.${b.num}` : (b.kind === 'via' ? 'via' : 'track');
        const mid = { x: (a.rect.x1 + a.rect.x2) / 2, y: (a.rect.y1 + a.rect.y2) / 2 };
        add('D001', `${la} (${a.net}) is ${gap.toFixed(1)} mil from ${lb} (${b.net}) at [${mid.x.toFixed(0)},${mid.y.toFixed(0)}] — min ${rules.clearance}`, {
          a: a.net, b: b.net, at: [Math.round(mid.x), Math.round(mid.y)],
          fix: a.kind === 'pad' && b.kind === 'pad' && a.ref === b.ref
            ? `fix the land pattern of ${a.ref} in parts[].footprint — its own pads must clear each other`
            : `space is tight: enlarge the board, move the parts with pcb.place, or lower pcb.rules.clearance for fine-pitch parts`
        });
      }
    }
  }

  // D003 — board edge clearance
  for (const c of copper) {
    const gap = rectEdgeGap(c.rect, board);
    if (gap < rules.edge - 0.001) {
      add('D003', `${c.kind}${c.ref ? ` ${c.ref}.${c.num}` : ''} is ${gap.toFixed(1)} mil from the board edge — min ${rules.edge}`, {
        net: c.net, at: [Math.round((c.rect.x1 + c.rect.x2) / 2), Math.round((c.rect.y1 + c.rect.y2) / 2)],
        fix: `grow board.width/height or raise pcb.rules.edgeClearance, then re-run build.js --force`
      });
    }
  }

  // D004 — net connectivity through copper
  const uf = new Map();
  const find = (k) => {
    if (!uf.has(k)) uf.set(k, k);
    let r = k;
    while (uf.get(r) !== r) r = uf.get(r);
    return r;
  };
  const union = (a, b) => { const ra = find(a); const rb = find(b); if (ra !== rb) uf.set(ra, rb); };
  const keyPoint = (x, y) => `${Math.round(x)},${Math.round(y)}`;
  for (const t of geo.tracks) {
    union(keyPoint(t.x1, t.y1), keyPoint(t.x2, t.y2));
    if (t.net) union(keyPoint(t.x1, t.y1), `net:${t.net}`);
  }
  for (const v of geo.vias) {
    union(keyPoint(v.x, v.y), `net:${v.net}`);
  }
  const byNet = new Map();
  for (const p of geo.pads) {
    if (!p.net) continue;
    byNet.set(p.net, (byNet.get(p.net) || 0) + 1);
    // a pad joins its net when a copper endpoint or via sits on it
    const onPad = [
      ...geo.tracks.filter((t) => t.net === p.net
        && (G.rectContains(padRect(p), { x: t.x1, y: t.y1 }) || G.rectContains(padRect(p), { x: t.x2, y: t.y2 }))),
      ...geo.vias.filter((v) => v.net === p.net && G.rectContains(padRect(p), { x: v.x, y: v.y }))
    ];
    if (onPad.length) union(keyPoint(p.x, p.y), `net:${p.net}`);
  }
  const pouredNets = new Set(geo.pours.map((p) => p.net).filter(Boolean));
  // D004 judges routing that was promised. A placement-only board promised
  // none — flagging every signal net would punish the deliverable for
  // following the strategy.
  if (!placedOnly) for (const [net, count] of byNet) {
    if (count < 2) continue;
    // a poured net is connected by the plane, not by tracks
    if (pouredNets.has(net)) continue;
    const pads = geo.pads.filter((p) => p.net === net);
    // M4 评审修订：真正用上面构造的并查集判连通，不再用局部 attached.filter 重复实现。
    // 「短路」的走线端点 / 过孔把焊盘中心接到 net 根，即可认定该焊盘已接铜。
    const netRoot = find(`net:${net}`);
    const attached = pads.filter((p) => find(keyPoint(p.x, p.y)) === netRoot);
    if (attached.length < count) {
      add('D004', `net "${net}" is not fully routed (${attached.length}/${count} pads have copper)`, {
        net,
        // Only fires on boards that DO have copper (imported or client-saved):
        // this skill never routes, so its own boards run in placed-only mode.
        fix: `finish this net's routing in the EasyEDA client (this skill does not route); if the copper was already there, a track endpoint may have moved — check pads that lost their trace`
      });
    }
  }

  // D006 — ground pour. Only judged on boards that HAVE copper (imported or
  // client-saved); a placed-only board from this skill never promises a plane.
  if (geo.pours.length && !geo.pours.some((p) => p.net === pourNet)) {
    add('D006', `a pour exists but none on net "${pourNet}"`, {
      fix: `the board has pours but none on "${pourNet}" — fix the pour's net in the client, or judge with --pour-net <net>`
    });
  } else if (!placedOnly && !geo.pours.length) {
    add('D006', 'no copper pour on the board (expected a ground plane)', {
      fix: `add the ground pour in the EasyEDA client (this skill never pours); or if this board is intentionally planeless, run drc with --placed-only`
    });
  }

  // D007 — pads without a net
  const orphan = geo.pads.filter((p) => !p.net);
  if (orphan.length) {
    add('D007', `${orphan.length} pad(s) have no net: ${orphan.slice(0, 6).map((p) => `${p.ref}.${p.num}`).join(' ')}`, {
      fix: `re-run build.js --force — PCB pad nets come from parts[].pins; a pad with no net means its pin mapping lost an entry`
    });
  }

  // D008 — via geometry
  for (const v of geo.vias) {
    if (v.width < rules.viaMin || v.width > rules.viaMax || v.hole >= v.width) {
      add('D008', `via at ${v.x},${v.y} has size ${v.width}/drill ${v.hole}`, {
        fix: `set pcb.rules.viaDiameter/viaDrill inside ${rules.viaMin}–${rules.viaMax} with drill < diameter`
      });
    }
  }

  // D009 — minimum drill (DFM). 0.3 mm ≈ 12 mil is the basic-process floor
  // for plated holes; smaller drills need a special fab capability.
  for (const v of geo.vias) {
    if (v.hole < rules.minDrill - 0.001) {
      add('D009', `via at ${v.x},${v.y} on net "${v.net}" has a ${v.hole} mil drill (min ${rules.minDrill})`, {
        net: v.net,
        fix: `raise pcb.rules.viaDrill to ${rules.minDrill} mil (0.3 mm) or more and re-run build.js --force`
      });
    }
  }
  for (const p of geo.pads) {
    if (p.hole && p.hole < rules.minDrill - 0.001) {
      add('D009', `pad ${p.ref}.${p.num} is drilled ${p.hole} mil (min ${rules.minDrill})`, {
        net: p.net, ref: p.ref,
        fix: `swap in a footprint whose through-hole pads drill ${rules.minDrill} mil (0.3 mm) or more — sub-12 mil drills are a paid upgrade at most fabs`
      });
    }
  }

  // D010 — minimum annular ring (DFM). ring = (outer − drill) / 2; a ring that
  // is too thin lets the drill break out of the copper pad during plating.
  for (const v of geo.vias) {
    const ring = (v.width - v.hole) / 2;
    if (ring < rules.minRing - 0.001) {
      add('D010', `via at ${v.x},${v.y} has a ${ring.toFixed(1)} mil annular ring (outer ${v.width}, drill ${v.hole}) — min ${rules.minRing}`, {
        net: v.net,
        fix: `enlarge pcb.rules.viaDiameter (or shrink viaDrill) so (diameter − drill)/2 reaches ${rules.minRing} mil, then re-run build.js --force`
      });
    }
  }
  for (const p of geo.pads) {
    if (!p.hole) continue;
    const ring = (Math.min(p.w, p.h) - p.hole) / 2;
    if (ring < rules.minRing - 0.001) {
      add('D010', `pad ${p.ref}.${p.num} has a ${ring.toFixed(1)} mil annular ring (copper ${Math.min(p.w, p.h)}, drill ${p.hole}) — min ${rules.minRing}`, {
        net: p.net, ref: p.ref,
        fix: `grow the pad in the footprint (generate-footprint.js pads num:x:y:w:h[:drill]) so the ring reaches ${rules.minRing} mil`
      });
    }
  }

  // D011 — silkscreen onto copper pads (DFM). Silk on a pad site prints over
  // solderable metal and bakes into the joint; keep text in the silk-safe gap.
  // Layer 3 (top silk) can only hit top/multi pads, layer 4 only bottom/multi.
  const silkToPad = { 3: [1, 12], 4: [2, 12] };
  for (const s of geo.strings) {
    const padLayers = silkToPad[s.layer];
    if (!padLayers) continue;
    const sr = stringRect(s);
    if (!sr) continue;
    const hit = geo.pads.find((p) => padLayers.indexOf(p.layer) >= 0 && G.rectsOverlap(sr, padRect(p)));
    if (hit) {
      const label = s.text.length > 20 ? `${s.text.slice(0, 20)}…` : s.text;
      add('D011', `silkscreen "${label}" at ${s.x},${s.y} (${s.layer === 3 ? 'top' : 'bottom'} silk) overlaps pad ${hit.ref}.${hit.num}`, {
        net: hit.net, ref: hit.ref,
        fix: `move the text (add-pcb-text.js --x/--y) into the silk-safe gap between pads — silk must not print on exposed copper`
      });
    }
  }

  // D012 — acute-angle track bends (DFM). Only same-net, same-copper-layer
  // segments that SHARE an endpoint count; a sharp bend leaves a wedge of thin
  // insulation and traps etchant. A 0° join is copper folded back on itself
  // (the router emits these next to pads) — that is an overlap, not a wedge,
  // so joins under 1° are left to the spacing rules.
  const joints = new Map();
  geo.tracks.forEach((t, ti) => {
    if (!t.net) return;
    if (t.layer !== 1 && t.layer !== 2) return; // copper layers only
    // 微段（< MIN_BEND_ARM_MIL，路由器在焊盘边的数值尾巴）不参与折角：方向不可靠
    if (Math.hypot(t.x2 - t.x1, t.y2 - t.y1) < MIN_BEND_ARM_MIL) return;
    const ends = [
      { vx: t.x2 - t.x1, vy: t.y2 - t.y1, x: t.x1, y: t.y1 },
      { vx: t.x1 - t.x2, vy: t.y1 - t.y2, x: t.x2, y: t.y2 }
    ];
    for (const e of ends) {
      const k = `${t.net}|${t.layer}|${G.round(e.x)},${G.round(e.y)}`;
      if (!joints.has(k)) joints.set(k, []);
      joints.get(k).push(Object.assign({ ti }, e));
    }
  });
  const seenPairs = new Set();
  for (const [k, arms] of joints) {
    if (arms.length < 2) continue;
    const [net, layer] = k.split('|');
    for (let i = 0; i < arms.length; i += 1) {
      for (let j = i + 1; j < arms.length; j += 1) {
        if (arms[i].ti === arms[j].ti) continue;
        const pk = arms[i].ti < arms[j].ti ? `${arms[i].ti}:${arms[j].ti}` : `${arms[j].ti}:${arms[i].ti}`;
        if (seenPairs.has(pk)) continue;
        const ang = jointAngle(arms[i], arms[j]);
        if (ang === null || ang < 1 || ang >= rules.minAngle - 0.001) continue;
        seenPairs.add(pk);
        add('D012', `net "${net}" bends ${ang.toFixed(0)}° at ${arms[i].x},${arms[i].y} on layer ${layer} — min ${rules.minAngle}°`, {
          net,
          fix: `reroute that corner as a 45° chamfer or an arc (two segments meeting at ≥ ${rules.minAngle}°) — giving the run more room with pcb.place and re-running build.js --force usually clears it`
        });
      }
    }
  }

  const score = Math.max(0, 100 - findings.reduce((n, f) => n + RULES[f.code].weight, 0));
  return {
    mode: placedOnly ? 'placed-only' : 'routed',
    skipped: placedOnly ? ['D004', 'D006'] : [],
    findings,
    errors: findings.filter((f) => f.level === 'error').length,
    warnings: findings.filter((f) => f.level === 'warn').length,
    score,
    counts: {
      pads: geo.pads.length,
      tracks: geo.tracks.length,
      vias: geo.vias.length,
      pours: geo.pours.length
    }
  };
}

module.exports = { RULES, DEFAULTS, runDrc, pcbGeometry, pcbCopperPolygons, parsePathPolys, docSplit, stringRect };
void fs;
