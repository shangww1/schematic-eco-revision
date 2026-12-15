'use strict';
/**
 * M1 阈值标定（离线，只读 PCB2.epcb2）：先量后定。
 *
 * 输出 -> evidence/pcb/M1/threshold_calibration.json
 *   - R1: 各 high_dit 网的走线长度 / 凸包面积（mil²）
 *   - R2: 436 个 via 到最近 GND/AGND 铜多边形的距离分布
 *   - R3: pairs 距离（取自 rules 的 measured_mil）统计
 *   - R5: DEFAULTS 阈值 vs 嘉立创 4 层 1oz 阈值（3.54 mil）下 D001/D002 计数对比
 */
const fs = require('fs');
const path = require('path');
const drc = require('./lib/drc');
const pr = require('./lib/pcb_review');

const ROOT = path.resolve(__dirname, '..');
const PCB = path.join(ROOT, '.work', 'probe-persist', 'pcb', 'PCB2.epcb2');
const RULES = path.join(ROOT, 'rules', 'pcb-rules.json');
const OUT = path.join(ROOT, 'evidence', 'pcb', 'M1', 'threshold_calibration.json');

const rulesDoc = JSON.parse(fs.readFileSync(RULES, 'utf8'));
const geo = pr.loadGeometry(PCB);
const rv = rulesDoc.rules;

function pct(sorted, p) {
  if (!sorted.length) return null;
  const i = Math.min(sorted.length - 1, Math.floor(p * (sorted.length - 1)));
  return Math.round(sorted[i] * 10) / 10;
}

// ---- R1 ----
const r1nets = [];
for (const net of (rv.R1.high_dit || [])) {
  const ts = geo.tracks.filter((t) => t.net === net);
  if (!ts.length) { r1nets.push({ net, present: false }); continue; }
  const pts = [];
  let len = 0;
  for (const t of ts) { pts.push({ x: t.x1, y: t.y1 }, { x: t.x2, y: t.y2 }); len += Math.hypot(t.x2 - t.x1, t.y2 - t.y1); }
  const area = pr.polygonArea(pr.convexHull(pts));
  r1nets.push({ net, present: true, segs: ts.length, length_mil: Math.round(len * 10) / 10, hull_area_mil2: Math.round(area * 10) / 10 });
}
const areas = r1nets.filter((x) => x.present).map((x) => x.hull_area_mil2).sort((a, b) => a - b);
const r1 = {
  threshold_mil2: rv.R1.max_loop_area_mil2,
  nets: r1nets,
  stats: { n: areas.length, min: pct(areas, 0), p50: pct(areas, 0.5), p90: pct(areas, 0.9), max: pct(areas, 1) },
  over_threshold: r1nets.filter((x) => x.present && x.hull_area_mil2 > rv.R1.max_loop_area_mil2).map((x) => x.net),
  method: '走线端点凸包 shoelace 面积（mil²）；只判 rules 声明的 high_dit 网'
};

// ---- R2 ----
const ground = new Set(rv.R2.ground_nets || ['GND']);
const gp = geo.polygons.filter((p) => ground.has(p.net) && pr.isCopperLayer(p.layer));
const dists = [];
for (const v of geo.vias) {
  let m = Infinity;
  for (const p of gp) {
    const b = p.bbox;
    if (v.x < b.x1 - 2000 || v.x > b.x2 + 2000 || v.y < b.y1 - 2000 || v.y > b.y2 + 2000) continue;
    const d = pr.pointToPolygonDistance(v.x, v.y, p.points);
    if (d < m) m = d;
    if (m === 0) break;
  }
  dists.push(m);
}
const ds = dists.slice().sort((a, b) => a - b);
const radius = Number(rv.R2.coverage_radius_mil);
const r2 = {
  radius_mil: radius,
  vias_total: geo.vias.length,
  ground_polygons: gp.length,
  distance_stats: { min: pct(ds, 0), p50: pct(ds, 0.5), p90: pct(ds, 0.9), p99: pct(ds, 0.99), max: pct(ds, 1) },
  covered_within_radius: ds.filter((d) => d <= radius).length,
  uncovered: ds.filter((d) => d > radius).length
};

// ---- R3 ----
const pairs = rv.R3.pairs || [];
const pd = pairs.map((p) => p.measured_mil).filter((x) => typeof x === 'number').sort((a, b) => a - b);
const r3 = {
  max_distance_mil: rv.R3.max_distance_mil,
  pairs_total: pairs.length,
  distance_stats: { min: pct(pd, 0), p50: pct(pd, 0.5), p90: pct(pd, 0.9), max: pct(pd, 1) },
  pass: pd.filter((d) => d <= rv.R3.max_distance_mil).length,
  fail: pd.filter((d) => d > rv.R3.max_distance_mil).length,
  fail_examples: pairs.filter((p) => p.measured_mil > rv.R3.max_distance_mil).slice(0, 6)
    .map((p) => `${p.cap}->${p.target}(${p.net})@${p.measured_mil}`)
};

// ---- R5 ----
function drcCounts(rules) {
  const res = drc.runDrc(PCB, rules ? { rules } : {});
  const c = {};
  for (const f of res.findings) c[f.code] = (c[f.code] || 0) + 1;
  return { counts: c, errors: res.errors, warnings: res.warnings };
}
const r5 = {
  jlc_clearance_mil: rv.R5.clearance_mil,
  jlc_min_track_mil: rv.R5.min_track_mil,
  jlc_source: 'rules/jlc-dfm-standards.json: FR4 4 层 1oz -> 0.09mm = 3.543 mil',
  drc_defaults: { clearance_mil: drc.DEFAULTS.clearance, min_track_mil: drc.DEFAULTS.minTrack, ...drcCounts(null) },
  jlc_threshold: drcCounts({ clearance: rv.R5.clearance_mil, minTrack: rv.R5.min_track_mil })
};

const out = {
  schema: 'pcb-m1-calibration/1',
  generatedAt: new Date().toISOString(),
  pcb: 'PCB2.epcb2',
  note: '先量后定：以下为 PCB2.epcb2 上实测分布与阈值选择依据；阈值已写入 rules/pcb-rules.json',
  R1: r1, R2: r2, R3: r3, R5: r5
};

fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, JSON.stringify(out, null, 2) + '\n', 'utf8');
process.stdout.write(JSON.stringify({ written: OUT, R1: r1.stats, R2: r2.distance_stats, R3: { pass: r3.pass, fail: r3.fail }, R5: r5.jlc_threshold.counts }, null, 1) + '\n');
