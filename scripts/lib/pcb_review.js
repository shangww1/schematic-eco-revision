'use strict';
/**
 * PCB 审查器（离线，M1）：R1–R5 五条语义规则 + 几何工具。
 *
 * 复用的既有能力：
 *   - `scripts/lib/drc.js` 的 `pcbGeometry`（pads/tracks/vias/strings/outline）
 *   - `scripts/lib/drc.js` 的 `pcbCopperPolygons`（FILL/POUR/POURED 多边形；S0 探针 4 的硬结论）
 *   - `drc.runDrc` 的 D001/D002（R5 线宽/间距）
 *
 * 必须自写（geom.js 没有的原语）：
 *   - shoelace 面积 `polygonArea`
 *   - 点在多边形内 `pointInPolygon` / 点到多边形的距离 `pointToPolygonDistance`
 *   - 凸包 `convexHull`（R1 环路面积）
 *
 * 规则定义见 `rules/pcb-rules.json`（逐条阈值 + 来源 + tier）。
 */
const path = require('path');
const drc = require('./drc');

// 铜层 id：1=Top，2=Bottom，15..44=Inner（DFM 扩展源码注释口径）
function isCopperLayer(id) {
  return id === 1 || id === 2 || (id >= 15 && id <= 44);
}

function round1(x) {
  return Math.round(x * 10) / 10;
}

function bboxOfPoints(pts) {
  let x1 = Infinity; let y1 = Infinity; let x2 = -Infinity; let y2 = -Infinity;
  for (const p of pts) {
    if (p.x < x1) x1 = p.x;
    if (p.y < y1) y1 = p.y;
    if (p.x > x2) x2 = p.x;
    if (p.y > y2) y2 = p.y;
  }
  return { x1, y1, x2, y2 };
}

/** shoelace 面积（平方单位同输入坐标：mil²） */
function polygonArea(points) {
  if (!Array.isArray(points) || points.length < 3) return 0;
  let a = 0;
  for (let i = 0; i < points.length; i += 1) {
    const p = points[i];
    const q = points[(i + 1) % points.length];
    a += p.x * q.y - q.x * p.y;
  }
  return Math.abs(a) / 2;
}

/** 射线法：点是否在多边形内（边界视为内） */
function pointInPolygon(x, y, pts) {
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i, i += 1) {
    const xi = pts[i].x; const yi = pts[i].y;
    const xj = pts[j].x; const yj = pts[j].y;
    if (((yi > y) !== (yj > y)) && (x < (xj - xi) * (y - yi) / (yj - yi) + xi)) inside = !inside;
  }
  return inside;
}

function pointSegDist(px, py, ax, ay, bx, by) {
  const dx = bx - ax; const dy = by - ay;
  const L2 = dx * dx + dy * dy;
  let t = L2 ? ((px - ax) * dx + (py - ay) * dy) / L2 : 0;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

/** 点到多边形的距离：内部 0，否则到边界的最近距离 */
function pointToPolygonDistance(x, y, pts) {
  if (pointInPolygon(x, y, pts)) return 0;
  let m = Infinity;
  for (let i = 0; i < pts.length; i += 1) {
    const a = pts[i]; const b = pts[(i + 1) % pts.length];
    const d = pointSegDist(x, y, a.x, a.y, b.x, b.y);
    if (d < m) m = d;
  }
  return m;
}

/** Andrew monotone chain 凸包（返回逆时针点列） */
function convexHull(points) {
  const pts = points.slice().sort((a, b) => (a.x - b.x) || (a.y - b.y));
  if (pts.length <= 2) return pts;
  const cross = (o, a, b) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower = [];
  for (const p of pts) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) lower.pop();
    lower.push(p);
  }
  const upper = [];
  for (let i = pts.length - 1; i >= 0; i -= 1) {
    const p = pts[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) upper.pop();
    upper.push(p);
  }
  lower.pop(); upper.pop();
  return lower.concat(upper);
}

/**
 * 载入几何 + 铜多边形（供 R1–R5 使用）。
 * 返回值只含纯数据，便于单测直接构造。
 */
function loadGeometry(pcbPath) {
  const g = drc.pcbGeometry(pcbPath);
  const cp = drc.pcbCopperPolygons(pcbPath);
  const polygons = cp.polygons.map((p) => Object.assign({}, p, {
    bbox: bboxOfPoints(p.points),
    area_mil2: round1(polygonArea(p.points))
  }));
  return {
    pads: g.pads,
    tracks: g.tracks,
    vias: g.vias,
    strings: g.strings,
    outline: g.outline,
    polygons,
    unmatchedPoured: cp.unmatchedPoured,
    parseErrors: cp.parseErrors
  };
}

function _skip(id, name, reason, extra) {
  return Object.assign({ id, name, status: 'skip', reason, violations: [] }, extra || {});
}

function _result(id, name, status, violations, extra) {
  return Object.assign({ id, name, status, violations_count: violations.length, violations }, extra || {});
}

/* ---------------------------------------------------------------- R1 环路面积 */

function ruleR1(geo, cfg) {
  const id = 'R1'; const name = '环路面积';
  if (!cfg || cfg.enabled === false) return _skip(id, name, 'disabled');
  const high = Array.isArray(cfg.high_dit) ? cfg.high_dit : [];
  const ground = new Set(cfg.ground_nets || ['GND']);
  const hasGround = geo.polygons.some((p) => ground.has(p.net) && isCopperLayer(p.layer));
  if (!hasGround) return _skip(id, name, '无地铜（GND/AGND 多边形缺失）→ 不判环路');
  if (!high.length) return _skip(id, name, 'rules 未声明 high_dit 网');

  const thr = Number(cfg.max_loop_area_mil2);
  const perNet = [];
  const violations = [];
  for (const net of high) {
    const ts = geo.tracks.filter((t) => t.net === net);
    if (!ts.length) { perNet.push({ net, present: false }); continue; }
    const pts = [];
    let len = 0;
    for (const t of ts) {
      pts.push({ x: t.x1, y: t.y1 }, { x: t.x2, y: t.y2 });
      len += Math.hypot(t.x2 - t.x1, t.y2 - t.y1);
    }
    const hull = convexHull(pts);
    const area = round1(polygonArea(hull));
    const rec = { net, present: true, segs: ts.length, length_mil: round1(len), hull_area_mil2: area, pass: area <= thr };
    perNet.push(rec);
    if (area > thr) violations.push({ net, area_mil2: area, threshold_mil2: thr });
  }
  return _result(id, name, violations.length ? 'fail' : 'pass', violations, {
    threshold_mil2: thr,
    high_dit: high,
    per_net: perNet,
    measurement: '走线端点凸包 shoelace 面积（mil²）'
  });
}

/* ---------------------------------------------------------------- R2 回流连续性 */

function ruleR2(geo, cfg) {
  const id = 'R2'; const name = '回流连续性';
  if (!cfg || cfg.enabled === false) return _skip(id, name, 'disabled');
  const ground = new Set(cfg.ground_nets || ['GND']);
  const radius = Number(cfg.coverage_radius_mil || 0);
  const gp = geo.polygons.filter((p) => ground.has(p.net) && isCopperLayer(p.layer));
  if (!gp.length) return _skip(id, name, '无地铜多边形（FILL/POUR/POURED 解析不到）→ 不判');
  if (!geo.vias.length) return _skip(id, name, '无换层点（via）');

  let covered = 0;
  const violations = [];
  for (const v of geo.vias) {
    let d = Infinity;
    for (const p of gp) {
      const b = p.bbox;
      if (v.x < b.x1 - radius || v.x > b.x2 + radius || v.y < b.y1 - radius || v.y > b.y2 + radius) continue;
      const dd = pointToPolygonDistance(v.x, v.y, p.points);
      if (dd < d) d = dd;
      if (d === 0) break;
    }
    if (d <= radius) covered += 1;
    else violations.push({ x: round1(v.x), y: round1(v.y), net: v.net || '', distance_mil: d === Infinity ? null : round1(d) });
  }
  return _result(id, name, violations.length ? 'fail' : 'pass', violations, {
    radius_mil: radius,
    vias_total: geo.vias.length,
    vias_covered: covered,
    ground_polygons: gp.length
  });
}

/* ---------------------------------------------------------------- R3 去耦距离 */

function ruleR3(geo, cfg) {
  const id = 'R3'; const name = '去耦距离';
  if (!cfg || cfg.enabled === false) return _skip(id, name, 'disabled');
  const pairs = Array.isArray(cfg.pairs) ? cfg.pairs : [];
  if (!pairs.length) return _skip(id, name, 'rules 未声明显式配对（pairs 为空）');
  const maxD = Number(cfg.max_distance_mil);

  const byRef = {};
  for (const p of geo.pads) { (byRef[p.ref] = byRef[p.ref] || []).push(p); }

  const violations = [];
  let checked = 0;
  for (const pr of pairs) {
    const capPads = byRef[pr.cap] || [];
    const tgtPads = byRef[pr.target] || [];
    if (!capPads.length || !tgtPads.length) continue;
    // 只比同一 net 的焊盘（pr.net 可选；缺省取电容上非地焊盘）
    const cPads = pr.net ? capPads.filter((p) => p.net === pr.net) : capPads.filter((p) => !/^(GND|AGND)$/.test(p.net));
    const tPads = pr.net ? tgtPads.filter((p) => p.net === pr.net) : tgtPads;
    if (!cPads.length || !tPads.length) continue;
    checked += 1;
    let best = Infinity;
    for (const a of cPads) for (const b of tPads) {
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      if (d < best) best = d;
    }
    if (best > maxD) {
      violations.push({ cap: pr.cap, target: pr.target, net: pr.net || '', distance_mil: round1(best), max_distance_mil: maxD });
    }
  }
  return _result(id, name, violations.length ? 'fail' : 'pass', violations, {
    max_distance_mil: maxD,
    pairs_declared: pairs.length,
    pairs_checked: checked
  });
}

/* ---------------------------------------------------------------- R4 开尔文接法 */

function ruleR4(geo, cfg) {
  const id = 'R4'; const name = '开尔文接法';
  if (!cfg || cfg.enabled === false) return _skip(id, name, 'disabled');
  const groups = Array.isArray(cfg.groups) ? cfg.groups : [];
  if (!groups.length) return _skip(id, name, '无 shunt/sense/current 声明组（三方齐备才判）');

  const byRef = {};
  for (const p of geo.pads) { (byRef[p.ref] = byRef[p.ref] || []).push(p); }
  const violations = [];
  let checked = 0;
  for (const g of groups) {
    const shuntPads = (byRef[g.shunt] || []).filter((p) => p.net === g.current_net);
    const sensePads = byRef[g.sense] || [];
    if (!shuntPads.length || !sensePads.length) continue;
    checked += 1;
    // 简化拓扑判定：sense 引脚与电流路径落在同一 net → 在焊盘处短接（非开尔文）
    const sensePad = g.sense_pin ? sensePads.find((p) => p.num === String(g.sense_pin)) : sensePads[0];
    if (!sensePad) continue;
    if (sensePad.net === g.current_net) {
      violations.push({
        shunt: g.shunt, sense: g.sense, sense_pin: sensePad.num,
        current_net: g.current_net,
        reason: 'sense 引脚与电流路径同网（在焊盘处短接），非独立采样路径'
      });
    }
  }
  return _result(id, name, violations.length ? 'fail' : 'pass', violations, {
    groups_declared: groups.length,
    groups_checked: checked
  });
}

/* ---------------------------------------------------------------- R5 线宽/间距 */

function ruleR5(pcbPath, geo, cfg) {
  const id = 'R5'; const name = '线宽/间距';
  if (!cfg || cfg.enabled === false) return _skip(id, name, 'disabled');
  const clearance = Number(cfg.clearance_mil);
  const minTrack = Number(cfg.min_track_mil);
  const res = drc.runDrc(pcbPath, { rules: { clearance, minTrack } });
  const hits = res.findings.filter((f) => f.code === 'D001' || f.code === 'D002');
  const counts = { D001: 0, D002: 0 };
  for (const f of hits) counts[f.code] += 1;
  // 只留样本，避免证据爆炸（真实板 D001 可达数千条）
  const sample = hits.slice(0, 20).map((f) => ({ code: f.code, net: f.net || '', at: f.at || null, msg: String(f.msg || '').slice(0, 160) }));
  return {
    id, name, status: hits.length ? 'fail' : 'pass',
    violations_count: hits.length,
    violations: sample,
    counts,
    thresholds: { clearance_mil: clearance, min_track_mil: minTrack },
    drc_all_codes: (() => {
      const c = {};
      for (const f of res.findings) c[f.code] = (c[f.code] || 0) + 1;
      return c;
    })()
  };
}

/* ---------------------------------------------------------------- 汇总 */

/**
 * 审阅：跑 R1–R5。
 * @param {string} pcbPath .epcb2 路径
 * @param {object} rulesDoc rules/pcb-rules.json 内容
 * @returns {object} {schema, rules:{R1..R5}, summary}
 */
function review(pcbPath, rulesDoc) {
  const rules = (rulesDoc && rulesDoc.rules) || {};
  const geo = loadGeometry(pcbPath);
  const out = {};
  out.R1 = ruleR1(geo, rules.R1);
  out.R2 = ruleR2(geo, rules.R2);
  out.R3 = ruleR3(geo, rules.R3);
  out.R4 = ruleR4(geo, rules.R4);
  out.R5 = ruleR5(pcbPath, geo, rules.R5);

  const summary = { pass: 0, fail: 0, skip: 0 };
  for (const k of Object.keys(out)) summary[out[k].status] = (summary[out[k].status] || 0) + 1;

  return {
    schema: 'pcb-review/1',
    pcb: path.basename(pcbPath),
    generatedAt: new Date().toISOString(),
    rules: out,
    summary
  };
}

module.exports = {
  isCopperLayer,
  bboxOfPoints,
  polygonArea,
  pointInPolygon,
  pointToPolygonDistance,
  convexHull,
  loadGeometry,
  review,
  ruleR1,
  ruleR2,
  ruleR3,
  ruleR4,
  ruleR5
};
