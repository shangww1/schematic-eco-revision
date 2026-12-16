'use strict';
/**
 * pcb_pad_netlist.js — 焊盘级网表 + 语义指纹（纯函数 + 离线加载），M4/S2。
 *
 * 两个用途：
 *  1) P6 网表一致性：`computePadNetlist(geo)` → 排序后的 (ref, num, net, layer) 成员表
 *     与 sha256 digest；before/after 的 digest 相等 ⇔ 网表成员级 diff=0。
 *  2) P7 回滚判据：`semanticFingerprint(geo)` → 对板子**几何语义**（焊盘/走线/过孔/
 *     铺铜网/丝印/板框）做规范化排序后取 sha256。
 *
 * 为什么需要语义指纹而不是文件字节 sha256：S0 探针 5 实测 `save()` 无改动也会重写
 * 磁盘（sha 会变）；因此「回到 before 指纹」必须比较语义内容而非文件字节。
 * 语义指纹对以下变化不敏感：记录顺序、id 重排、数值浮点尾差（统一 round 4 位小数）；
 * 对以下变化敏感：增删改任一焊盘/走线/过孔/铺铜网/丝印/板框。
 *
 * 覆盖边界：只覆盖 drc.pcbGeometry 给出的几何（pads/tracks/vias/pours/strings/outline）；
 * FILL/POURED 多边形顶点不在 pcbGeometry 里（S0 探针 4），本指纹不覆盖其内部顶点。
 * INA199 板无铺铜，M4 范围内精确。
 */
const crypto = require('crypto');
const drc = require('./drc');

function sha(s) {
  return crypto.createHash('sha256').update(s).digest('hex');
}

function r4(v) {
  if (v === null || v === undefined) return null;
  const n = Number(v);
  if (!Number.isFinite(n)) return null;
  return Math.round(n * 1e4) / 1e4;
}

function sepJoin(arr) {
  return arr.map((x) => (x === null || x === undefined ? '' : String(x))).join('\u0001');
}

/** 焊盘级网表（成员级）：排序后的 [{ref,num,net,layer}] + sha256 digest。 */
function computePadNetlist(geo) {
  const pads = geo.pads || [];
  const items = pads.map((p) => ({
    ref: String(p.ref === undefined || p.ref === null ? '' : p.ref),
    num: String(p.num === undefined || p.num === null ? '' : p.num),
    net: String(p.net === undefined || p.net === null ? '' : p.net),
    layer: p.layer === undefined ? null : p.layer
  }));
  items.sort((a, b) => {
    const ka = sepJoin([a.ref, a.num, a.net, a.layer]);
    const kb = sepJoin([b.ref, b.num, b.net, b.layer]);
    return ka < kb ? -1 : (ka > kb ? 1 : 0);
  });

  const netCounts = {};
  for (const it of items) netCounts[it.net] = (netCounts[it.net] || 0) + 1;
  const sortedNets = Object.keys(netCounts).sort();
  const nets = {};
  for (const n of sortedNets) nets[n] = netCounts[n];

  return {
    pads: items.length,
    items,
    nets,
    digest: sha(JSON.stringify(items))
  };
}

/** 语义指纹：规范化排序后的几何内容 sha256 + 各部分摘要。 */
function semanticFingerprint(geo) {
  const pads = (geo.pads || []).map((p) => ({
    ref: String(p.ref === undefined || p.ref === null ? '' : p.ref),
    num: String(p.num === undefined || p.num === null ? '' : p.num),
    net: String(p.net === undefined || p.net === null ? '' : p.net),
    x: r4(p.x), y: r4(p.y), w: r4(p.w), h: r4(p.h),
    hole: r4(p.hole), layer: p.layer === undefined ? null : p.layer
  }));
  pads.sort((a, b) => {
    const ka = sepJoin([a.ref, a.num, a.net, a.layer, a.x, a.y, a.w, a.h, a.hole]);
    const kb = sepJoin([b.ref, b.num, b.net, b.layer, b.x, b.y, b.w, b.h, b.hole]);
    return ka < kb ? -1 : (ka > kb ? 1 : 0);
  });

  const tracks = (geo.tracks || []).map((t) => ({
    net: String(t.net === undefined || t.net === null ? '' : t.net),
    layer: t.layer === undefined ? null : t.layer,
    x1: r4(t.x1), y1: r4(t.y1), x2: r4(t.x2), y2: r4(t.y2), width: r4(t.width)
  }));
  tracks.sort((a, b) => {
    const ka = sepJoin([a.net, a.layer, a.x1, a.y1, a.x2, a.y2, a.width]);
    const kb = sepJoin([b.net, b.layer, b.x1, b.y1, b.x2, b.y2, b.width]);
    return ka < kb ? -1 : (ka > kb ? 1 : 0);
  });

  const vias = (geo.vias || []).map((v) => ({
    net: String(v.net === undefined || v.net === null ? '' : v.net),
    x: r4(v.x), y: r4(v.y), width: r4(v.width), hole: r4(v.hole)
  }));
  vias.sort((a, b) => {
    const ka = sepJoin([a.net, a.x, a.y, a.width, a.hole]);
    const kb = sepJoin([b.net, b.x, b.y, b.width, b.hole]);
    return ka < kb ? -1 : (ka > kb ? 1 : 0);
  });

  const pours = (geo.pours || []).map((p) => ({
    net: String(p.net === undefined || p.net === null ? '' : p.net),
    layer: p.layer === undefined ? null : p.layer
  }));
  pours.sort((a, b) => {
    const ka = sepJoin([a.net, a.layer]);
    const kb = sepJoin([b.net, b.layer]);
    return ka < kb ? -1 : (ka > kb ? 1 : 0);
  });

  const strings = (geo.strings || []).map((s) => ({
    text: String(s.text === undefined || s.text === null ? '' : s.text),
    x: r4(s.x), y: r4(s.y), layer: s.layer === undefined ? null : s.layer,
    fontSize: r4(s.fontSize), angle: r4(s.angle),
    origin: String(s.origin === undefined || s.origin === null ? '' : s.origin)
  }));
  strings.sort((a, b) => {
    const ka = sepJoin([a.text, a.layer, a.x, a.y, a.fontSize, a.angle, a.origin]);
    const kb = sepJoin([b.text, b.layer, b.x, b.y, b.fontSize, b.angle, b.origin]);
    return ka < kb ? -1 : (ka > kb ? 1 : 0);
  });

  const outline = geo.outline
    ? { x1: r4(geo.outline.x1), y1: r4(geo.outline.y1), x2: r4(geo.outline.x2), y2: r4(geo.outline.y2) }
    : null;

  const parts = {
    pads: sha(JSON.stringify(pads)),
    tracks: sha(JSON.stringify(tracks)),
    vias: sha(JSON.stringify(vias)),
    pours: sha(JSON.stringify(pours)),
    strings: sha(JSON.stringify(strings)),
    outline: outline ? sha(JSON.stringify(outline)) : null
  };
  const overall = sha(JSON.stringify({
    outline, pads, tracks, vias, pours, strings
  }));

  return {
    schema: 'pcb-semantic-fp/1',
    sha256: overall,
    counts: {
      pads: pads.length,
      tracks: tracks.length,
      vias: vias.length,
      pours: pours.length,
      strings: strings.length,
      outline: !!outline
    },
    parts
  };
}

function padNetlist(pcbPath) {
  return computePadNetlist(drc.pcbGeometry(pcbPath));
}

function semanticFp(pcbPath) {
  return semanticFingerprint(drc.pcbGeometry(pcbPath));
}

module.exports = {
  computePadNetlist, semanticFingerprint, padNetlist, semanticFp, r4
};
