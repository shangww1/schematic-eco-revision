'use strict';
/**
 * M1 负对照（P2）：故意造违规，规则必须检出；检不出 = 规则恒真 = 不可信。
 *
 * 方式：
 *   R1/R2/R3/R5 —— 在 PCB2.epcb2 的**副本**上做最小文本改动（母本只读，副本写 .work/runs/pcb-m1-neg/）
 *   R4           —— PCB2 无 shunt/sense 组 → 用合成几何验证明/暗两态（规则函数纯函数）
 *
 * 输出 -> evidence/pcb/M1/negative_control.json
 *   { schema, cases: [{rule, mutation, expected, detected, status, violations_count, ...}], all_detected }
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const pr = require('./lib/pcb_review');

const ROOT = path.resolve(__dirname, '..');
const PCB = path.join(ROOT, '.work', 'probe-persist', 'pcb', 'PCB2.epcb2');
const RULES = path.join(ROOT, 'rules', 'pcb-rules.json');
const RUN_DIR = path.join(ROOT, '.work', 'runs', 'pcb-m1-neg');
const OUT = path.join(ROOT, 'evidence', 'pcb', 'M1', 'negative_control.json');

const rulesDoc = JSON.parse(fs.readFileSync(RULES, 'utf8'));
const baseLines = fs.readFileSync(PCB, 'utf8').split(/\r?\n/);

function splitLine(line) {
  const k = line.indexOf('||');
  if (k < 0) return null;
  let head; let body;
  try { head = JSON.parse(line.slice(0, k)); } catch (e) { return null; }
  const bodyTxt = line.slice(k + 2).replace(/\|+\s*$/, '');
  try { body = bodyTxt.trim() ? JSON.parse(bodyTxt) : {}; } catch (e) { return null; }
  return { head, body };
}
function joinLine(head, body) {
  return JSON.stringify(head) + '||' + JSON.stringify(body) + '|';
}
function sha256(buf) {
  return crypto.createHash('sha256').update(buf).digest('hex');
}

/** 写一个按规则改过的副本，返回它的路径 */
function writeVariant(name, mutate) {
  const lines = baseLines.slice();
  mutate(lines);
  const dir = path.join(RUN_DIR, name);
  fs.mkdirSync(dir, { recursive: true });
  const p = path.join(dir, 'PCB2.epcb2');
  fs.writeFileSync(p, lines.join('\n'), 'utf8');
  return p;
}

const cases = [];

// ---------------------------------------------------------------- R1 环路面积
{
  const variant = writeVariant('r1_stretch_usb0dp', (lines) => {
    for (let i = 0; i < lines.length; i += 1) {
      const p = splitLine(lines[i]);
      if (p && p.head.type === 'LINE' && p.body.netName === 'USB0_DP') {
        p.body.endX = Number(p.body.startX) + 2500;
        lines[i] = joinLine(p.head, p.body);
        break;
      }
    }
  });
  const r = pr.review(variant, rulesDoc).rules.R1;
  const hit = (r.violations || []).some((v) => v.net === 'USB0_DP');
  cases.push({
    rule: 'R1', mutation: '把 USB0_DP 的一条走线 endX 拉到 startX+2500（拉大环路）',
    expected: 'fail with USB0_DP violation', detected: r.status === 'fail' && hit,
    status: r.status, violations_count: r.violations_count,
    sample: (r.violations || []).slice(0, 3)
  });
}

// ---------------------------------------------------------------- R2 回流连续性
{
  // 先找一个远离 GND 铜的点（网格搜索）
  const base = pr.loadGeometry(PCB);
  const ground = new Set(rulesDoc.rules.R2.ground_nets || ['GND']);
  const gp = base.polygons.filter((p) => ground.has(p.net) && pr.isCopperLayer(p.layer));
  const o = base.outline;
  let spot = null;
  for (let x = Math.max(o.x1, 40); x <= o.x2 - 40 && !spot; x += 40) {
    for (let y = Math.max(o.y1, 40); y <= o.y2 - 40; y += 40) {
      let d = Infinity;
      for (const p of gp) {
        const b = p.bbox;
        if (x < b.x1 - 500 || x > b.x2 + 500 || y < b.y1 - 500 || y > b.y2 + 500) continue;
        const dd = pr.pointToPolygonDistance(x, y, p.points);
        if (dd < d) d = dd;
        if (d === 0) break;
      }
      if (d > 200) { spot = { x, y, d: Math.round(d) }; break; }
    }
  }
  if (!spot) {
    cases.push({ rule: 'R2', mutation: '未找到远离 GND 铜的空白点（无法构造）', expected: 'fail', detected: false, status: 'error' });
  } else {
    const variant = writeVariant('r2_via_outside_ground', (lines) => {
      for (let i = 0; i < lines.length; i += 1) {
        const p = splitLine(lines[i]);
        if (p && p.head.type === 'VIA') {
          p.body.centerX = spot.x;
          p.body.centerY = spot.y;
          lines[i] = joinLine(p.head, p.body);
          break;
        }
      }
    });
    const r = pr.review(variant, rulesDoc).rules.R2;
    cases.push({
      rule: 'R2', mutation: `把一个 via 挪到远离 GND 铜的空白点 (${spot.x},${spot.y})，距 GND 铜 ${spot.d} mil`,
      expected: 'fail with via violation', detected: r.status === 'fail' && r.violations_count >= 1,
      status: r.status, violations_count: r.violations_count,
      sample: (r.violations || []).slice(0, 3)
    });
  }
}

// ---------------------------------------------------------------- R3 去耦距离
{
  // 找 C17 的 COMPONENT：ATTR(key=Designator, value=C17).parentId -> COMPONENT.id
  let compId = null;
  for (const ln of baseLines) {
    const p = splitLine(ln);
    if (p && p.head.type === 'ATTR' && p.body && p.body.key === 'Designator' && p.body.value === 'C17' && p.body.parentId) {
      compId = p.body.parentId;
      break;
    }
  }
  if (!compId) {
    cases.push({ rule: 'R3', mutation: '未找到 C17 的 Designator 属性（无法构造）', expected: 'fail', detected: false, status: 'error' });
  } else {
    const variant = writeVariant('r3_move_c17', (lines) => {
      for (let i = 0; i < lines.length; i += 1) {
        const p = splitLine(lines[i]);
        if (p && p.head.type === 'COMPONENT' && p.head.id === compId) {
          p.body.x = Number(p.body.x) + 1500;
          lines[i] = joinLine(p.head, p.body);
          break;
        }
      }
    });
    const r = pr.review(variant, rulesDoc).rules.R3;
    const hit = (r.violations || []).some((v) => v.cap === 'C17');
    cases.push({
      rule: 'R3', mutation: '把 C17 的 COMPONENT.x 右移 1500（拉大去耦距离）',
      expected: 'fail with C17 violation', detected: r.status === 'fail' && hit,
      status: r.status, violations_count: r.violations_count,
      sample: (r.violations || []).filter((v) => v.cap === 'C17').slice(0, 2)
    });
  }
}

// ---------------------------------------------------------------- R4 开尔文接法（合成几何）
{
  const mkGeo = (senseNet) => ({
    pads: [
      { ref: 'R_SH', num: '1', net: 'VIN', x: 0, y: 0, w: 40, h: 30, layer: 1, hole: null },
      { ref: 'R_SH', num: '2', net: 'VOUT', x: 100, y: 0, w: 40, h: 30, layer: 1, hole: null },
      { ref: 'U1', num: '1', net: senseNet, x: 500, y: 0, w: 20, h: 20, layer: 1, hole: null },
      { ref: 'U1', num: '2', net: 'VSENSE', x: 600, y: 0, w: 20, h: 20, layer: 1, hole: null }
    ],
    tracks: [], vias: [], strings: [], outline: { x1: -100, y1: -100, x2: 1000, y2: 1000 },
    polygons: [], unmatchedPoured: [], parseErrors: 0
  });
  const cfgFail = { enabled: true, groups: [{ shunt: 'R_SH', sense: 'U1', sense_pin: '1', current_net: 'VIN' }] };
  const cfgPass = { enabled: true, groups: [{ shunt: 'R_SH', sense: 'U1', sense_pin: '2', current_net: 'VIN' }] };
  const rFail = pr.ruleR4(mkGeo('VIN'), cfgFail);   // sense 引脚与电流路径同网 → 应 fail
  const rPass = pr.ruleR4(mkGeo('VSENSE'), cfgFail); // sense 引脚在独立网络 → 应 pass
  const rPass2 = pr.ruleR4(mkGeo('VIN'), cfgPass);   // 换一个独立网络引脚 → 应 pass
  cases.push({
    rule: 'R4', mutation: '合成几何：sense 引脚 net === 电流路径 net（焊盘处短接）',
    expected: 'fail', detected: rFail.status === 'fail' && rFail.violations_count === 1,
    status: rFail.status, violations_count: rFail.violations_count, sample: rFail.violations
  });
  cases.push({
    rule: 'R4', mutation: '合成几何：sense 引脚在独立网络（正常开尔文）', expected: 'pass',
    detected: rPass.status === 'pass' && rPass2.status === 'pass', status: rPass.status,
    violations_count: rPass.violations_count
  });
}

// ---------------------------------------------------------------- R5 线宽/间距
{
  const variant = writeVariant('r5_thin_track', (lines) => {
    for (let i = 0; i < lines.length; i += 1) {
      const p = splitLine(lines[i]);
      if (p && p.head.type === 'LINE' && p.body && Number(p.body.width) >= 4) {
        p.body.width = 1;
        lines[i] = joinLine(p.head, p.body);
        break;
      }
    }
  });
  const r = pr.review(variant, rulesDoc).rules.R5;
  cases.push({
    rule: 'R5', mutation: '把一条走线 width 改成 1 mil（< 3.54 mil 嘉立创 1oz 多层阈值）',
    expected: 'fail with D002', detected: r.status === 'fail' && (r.counts || {}).D002 >= 1 && r.counts.D002 > (rulesDoc.rules.R5._baselineD002 || 0),
    status: r.status, violations_count: r.violations_count, counts: r.counts
  });
}

const out = {
  schema: 'pcb-negative-control/1',
  generatedAt: new Date().toISOString(),
  pcb: 'PCB2.epcb2',
  pcbSha256: sha256(fs.readFileSync(PCB)),
  note: '每条规则造一处违规，必须被检出；detected=false 表示规则恒真/失效',
  cases,
  all_detected: cases.every((c) => c.detected === true)
};

fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, JSON.stringify(out, null, 2) + '\n', 'utf8');
process.stdout.write(JSON.stringify({ written: OUT, all_detected: out.all_detected, cases: cases.map((c) => ({ rule: c.rule, detected: c.detected, status: c.status, violations: c.violations_count })) }, null, 1) + '\n');
