'use strict';
/**
 * pcb_route_rate.js — 布通率度量（纯函数 + 离线加载），M4/S2。
 *
 * 口径（P5）：
 *   对每个目标网 n：
 *     p_n = 该网焊盘数
 *     c_n = 把该网的 pad / track / via 按「铜皮几何接触」并查集合并后，
 *           含至少一个焊盘的连通分量数
 *     required_n = p_n - 1        （把 p_n 个焊盘连成一棵树所需的最少连接数）
 *     routed_n   = p_n - c_n      （已实际建立的连接数）
 *     rate_n     = routed_n / required_n
 *   总布通率 = Σ routed_n / Σ required_n（只统计 p_n >= 2 的网）
 *
 * 「铜皮几何接触」判据（只在同网内合并）：
 *   - pad–track : 线段与焊盘矩形相交，且同层（through-hole 焊盘视为全层）
 *   - track–track: 同层，线段相交（含共端点）或端点间距 <= tol
 *   - via–pad   : 过孔中心落在焊盘矩形内（外扩 tol）
 *   - via–track : 过孔中心到线路段距离 <= (via.width + track.width)/2 + tol
 *   - via–via   : 中心距 <= (w1 + w2)/2 + tol
 *   过孔视为全层（连通上下层）。
 *
 * 层约定：`drc.pcbGeometry` 里 through-hole 焊盘 layer === 12（MULTI），
 * 也兼容 `hole != null` 的写法。铜多边形（FILL/POUR/POURED）**不参与**连通性判断
 * （pcbGeometry 只给 pours 的 {net, layer}，无多边形顶点），因此存在铺铜的板
 * （如母本 PCB2）rate 会偏低 —— 本度量在 INA199 板（无铺铜）上是精确口径。
 *
 * 数据源是**离线解析磁盘 .epcb2**（drc.pcbGeometry），不使用布线作业自述的
 * progress / partial —— 避免自证。
 *
 * 纯函数 computeRouteRate(geo, opts) 不读文件，供单测喂合成几何做正/负对照。
 */
const drc = require('./drc');
const geom = require('./geom');

const DEFAULT_TOL_MIL = 0.51;
const MULTI_LAYER = 12;

class UnionFind {
  constructor(n) { this.parent = Array.from({ length: n }, (_, i) => i); }
  find(i) {
    while (this.parent[i] !== i) { this.parent[i] = this.parent[this.parent[i]]; i = this.parent[i]; }
    return i;
  }
  union(a, b) {
    const ra = this.find(a); const rb = this.find(b);
    if (ra !== rb) this.parent[rb] = ra;
  }
}

function padRect(pad, tol) {
  const hw = (pad.w || 0) / 2; const hh = (pad.h || 0) / 2;
  return geom.expand(geom.rect(pad.x - hw, pad.y - hh, pad.x + hw, pad.y + hh), tol);
}

function padIsThrough(pad) {
  return pad.layer === MULTI_LAYER || (pad.hole !== null && pad.hole !== undefined);
}

/**
 * @param {object} geo  drc.pcbGeometry 的输出 {pads, tracks, vias, ...}
 * @param {object} [opts] { nets?: string[], tolMil?: number }
 * @returns {{toleranceMil:number,targetNets:string[],nets:object[],totals:object}}
 */
function computeRouteRate(geo, opts) {
  const o = opts || {};
  const tol = typeof o.tolMil === 'number' ? o.tolMil : DEFAULT_TOL_MIL;
  const pads = geo.pads || [];
  const tracks = geo.tracks || [];
  const vias = geo.vias || [];

  const allNets = new Set();
  for (const p of pads) if (p.net) allNets.add(String(p.net));
  const targetNets = (o.nets && o.nets.length ? o.nets.map(String) : Array.from(allNets)).sort();

  const netRows = [];
  let totalRequired = 0;
  let totalRouted = 0;
  const unroutedNets = [];

  for (const net of targetNets) {
    const nPads = pads.filter((p) => String(p.net) === net);
    const nTracks = tracks.filter((t) => String(t.net) === net);
    const nVias = vias.filter((v) => String(v.net) === net);

    const P = nPads.length; const T = nTracks.length; const V = nVias.length;
    const uf = new UnionFind(P + T + V);
    const padIdx = (i) => i;
    const trkIdx = (i) => P + i;
    const viaIdx = (i) => P + T + i;

    // pad–track
    for (let i = 0; i < T; i++) {
      const t = nTracks[i];
      for (let j = 0; j < P; j++) {
        const pad = nPads[j];
        if (!padIsThrough(pad) && t.layer !== pad.layer) continue;
        if (geom.segIntersectsRect(t, padRect(pad, tol))) uf.union(trkIdx(i), padIdx(j));
      }
    }
    // track–track（同层）
    for (let i = 0; i < T; i++) {
      const a = nTracks[i];
      for (let j = i + 1; j < T; j++) {
        const b = nTracks[j];
        if (a.layer !== b.layer) continue;
        if (geom.segsIntersect(a, b, true)) { uf.union(trkIdx(i), trkIdx(j)); continue; }
        const endsA = [[a.x1, a.y1], [a.x2, a.y2]];
        const endsB = [[b.x1, b.y1], [b.x2, b.y2]];
        let near = false;
        for (const ea of endsA) {
          for (const eb of endsB) {
            if (Math.hypot(ea[0] - eb[0], ea[1] - eb[1]) <= tol) { near = true; break; }
          }
          if (near) break;
        }
        if (near) uf.union(trkIdx(i), trkIdx(j));
      }
    }
    // via–pad / via–track / via–via
    for (let i = 0; i < V; i++) {
      const v = nVias[i];
      const vc = { x: v.x, y: v.y };
      for (let j = 0; j < P; j++) {
        if (geom.rectContains(padRect(nPads[j], tol), vc)) uf.union(viaIdx(i), padIdx(j));
      }
      for (let j = 0; j < T; j++) {
        const t = nTracks[j];
        const reach = ((v.width || 0) + (t.width || 0)) / 2 + tol;
        if (geom.pointSegDist(vc, t) <= reach) uf.union(viaIdx(i), trkIdx(j));
      }
      for (let j = i + 1; j < V; j++) {
        const w = nVias[j];
        const reach = ((v.width || 0) + (w.width || 0)) / 2 + tol;
        if (Math.hypot(v.x - w.x, v.y - w.y) <= reach) uf.union(viaIdx(i), viaIdx(j));
      }
    }

    // 只数含焊盘的连通分量
    const roots = new Set();
    for (let j = 0; j < P; j++) roots.add(uf.find(padIdx(j)));
    const components = roots.size;
    const required = P >= 2 ? P - 1 : 0;
    const routed = P >= 2 ? P - components : 0;
    const rate = required > 0 ? routed / required : null;

    if (required > 0) {
      totalRequired += required;
      totalRouted += routed;
      if (routed < required) unroutedNets.push(net);
    }

    netRows.push({
      net,
      present: P > 0,
      pads: P,
      tracks: T,
      vias: V,
      components,
      required,
      routed,
      rate: rate === null ? null : Math.round(rate * 10000) / 10000,
      fullyRouted: required > 0 ? routed >= required : null
    });
  }

  return {
    toleranceMil: tol,
    targetNets,
    nets: netRows,
    totals: {
      required: totalRequired,
      routed: totalRouted,
      rate: totalRequired > 0 ? Math.round((totalRouted / totalRequired) * 10000) / 10000 : null,
      unroutedNets
    }
  };
}

/** 离线加载 .epcb2 并计算布通率。 */
function routeRate(pcbPath, opts) {
  const geo = drc.pcbGeometry(pcbPath);
  const r = computeRouteRate(geo, opts);
  r.counts = {
    pads: (geo.pads || []).length,
    tracks: (geo.tracks || []).length,
    vias: (geo.vias || []).length
  };
  return r;
}

module.exports = { DEFAULT_TOL_MIL, MULTI_LAYER, computeRouteRate, routeRate };
