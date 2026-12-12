'use strict';
/**
 * gen_apply.js — 把 gen/1 契约展开成 placeInstances 的 placement 并落盘。
 *
 * 核心原则：
 * - 坐标**全部由代码分配**（固定网格），模型给的坐标一律忽略。
 * - attach[] 接已有网络：wire.net=已有网名，**不加 flag**（阶段一已实测可行）。
 * - newNets[] 接新网络：G17 已验证的 flag + wire 同批做法。
 * - ncPlan[] 原样透传给 placeInstances 的 MARK_NC。
 * - 元件/flag/wire 必须同批放置，否则导线悬空不进网表。
 *
 * 用法：
 *   node gen_apply.js --cli <bin> --project <dir> --contract <gen.json> \
 *        --resolved <resolve_result.json> --out <placement.json> [--dry-run] [--x 2800] [--y 2000]
 */
const fs = require('fs');
const path = require('path');

const LIB = require('./lib/cli-lib');
const GEOM = require('./lib/geom');

function parseArgs(argv) {
  const out = {
    x: 2800, y: 2000, page: 'DEVICE',
    wireLength: 90, gridStep: 260, dryRun: false,
    timeout: 600000
  };
  for (let i = 2; i < argv.length; i += 1) {
    const k = argv[i];
    const v = argv[i + 1];
    if (!k || !k.startsWith('--')) continue;
    const key = k.slice(2);
    if (key === 'dry-run') {
      out.dryRun = true;
      continue;
    }
    if (['out', 'cli', 'project', 'contract', 'resolved', 'page'].indexOf(key) >= 0) {
      out[key] = v;
      i += 1;
    } else if (['x', 'y', 'wireLength', 'gridStep', 'timeout'].indexOf(key) >= 0) {
      out[key] = Number(v);
      i += 1;
    }
  }
  return out;
}

function pinsOf(resolved) {
  if (!resolved) return [];
  // resolve_devices.js 把 pins 放顶层；cli-lib.resolveDevices 放在 symbol 下。
  for (const holder of [resolved.pins, resolved.symbol && resolved.symbol.pins]) {
    if (!holder) continue;
    if (Array.isArray(holder)) return holder;
    if (typeof holder === 'object') return Object.values(holder);
  }
  return [];
}

function pinNum(p) {
  if (p.pinNumber !== undefined && p.pinNumber !== null) return String(p.pinNumber);
  if (p.num !== undefined && p.num !== null) return String(p.num);
  return '';
}

function tipOf(pin, x, y, rotation) {
  if (!pin || typeof pin.x !== 'number' || typeof pin.y !== 'number') return null;
  try {
    return GEOM.pinTip(pin, x, y, rotation || 0);
  } catch (e) {
    return { x: x + pin.x, y: y + pin.y };
  }
}

function main() {
  const a = parseArgs(process.argv);
  const contract = JSON.parse(fs.readFileSync(a.contract, 'utf8'));
  const resolvedList = JSON.parse(fs.readFileSync(a.resolved, 'utf8'));
  // 搜库探针的 key 是请求别名（TEMP_3），契约的 key 是 LCSC/supplierId；
  // 两者都要能查到，否则多器件契约会静默丢器件。
  const resolvedByKey = {};
  const list = Array.isArray(resolvedList)
    ? resolvedList
    : (resolvedList.devices || resolvedList.candidates || []);
  for (const d of list) {
    if (d.key) resolvedByKey[d.key] = d;
    if (d.lcsc) resolvedByKey[d.lcsc] = d;
    if (d.supplierId) resolvedByKey[d.supplierId] = d;
  }

  const devices = contract.devices || [];
  const report = {
    schema: 'gen-apply/1',
    mode: a.dryRun ? 'dry-run' : 'apply',
    contractSchema: contract.schema,
    page: a.page,
    origin: { x: a.x, y: a.y },
    sch: [], flagPlan: [], wirePlan: [], ncPlan: [],
    pinTips: {},
    warnings: [],
    ok: false
  };

  // 1) 代码分配坐标（模型给的 placement / x / y 完全忽略）
  const refs = [];
  for (const d of devices) {
    const ref = String(d.designator || '');
    const key = String(d.key || '');
    const resolved = resolvedByKey[key] || resolvedByKey[d.lcsc || ''];
    if (!resolved || resolved.error) {
      report.warnings.push('device not resolved: ' + key);
      continue;
    }
    const pins = pinsOf(resolved);
    const idx = refs.length;
    const x = a.x + a.gridStep * idx;
    const y = a.y;
    const item = {
      deviceName: resolved.name,
      name: resolved.name,
      uuid: resolved.uuid,
      libraryUuid: resolved.libraryUuid,
      designator: ref,
      pageName: a.page,
      x, y, rotation: 0
    };
    report.sch.push(item);
    refs.push({ ref, key, pins, x, y, resolved });
    report.pinTips[ref] = pins.map((p) => ({
      pinNumber: pinNum(p), pinName: p.pinName !== undefined ? String(p.pinName) : (p.name || ''),
      side: p.side || null,
      tip: tipOf(p, x, y, 0)
    }));
  }

  const findRef = (ref) => refs.find((r) => r.ref === String(ref));
  const attachOf = (ref, pin) => {
    const r = findRef(ref);
    if (!r) return null;
    const p = r.pins.find((x) => pinNum(x) === String(pin));
    if (!p) return null;
    const tip = tipOf(p, r.x, r.y, 0);
    if (!tip) return null;
    return { tip, pageName: a.page };
  };

  // 2) attach[] → 已有网导线（阶段一实证：wire-only 可并入）
  //    真实踩坑：多根线都朝同一方向拉会互相交叉，把不同网络物理短接
  //    （实测 IMU_3V3 的 10 端全被并进 GND）。因此按 pin.side 向外发散。
  const sideCount = { left: 0, right: 0, top: 0, bottom: 0 };
  let wireSeq = 0;
  for (const at of (contract.attach || [])) {
    const anchor = attachOf(at.ref, at.pin);
    if (!anchor) {
      report.warnings.push('attach pin not found: ' + at.ref + '.' + at.pin);
      continue;
    }
    const net = String(at.net);
    const r = findRef(at.ref);
    const pin = r && r.pins.find((p) => pinNum(p) === String(at.pin));
    const side = (pin && pin.side) ? String(pin.side) : 'right';
    const key = sideCount[side] === undefined ? 'right' : side;
    const idx = sideCount[key];
    sideCount[key] += 1;
    const dir = (key === 'left') ? -1 : 1;
    // 客户端硬约束：导线必须水平或垂直（WIRE_GEOMETRY_INVALID）。
    // 保持 endY == tip.y 走纯水平线，靠不同长度错开终点，避免交叉短接。
    const endX = anchor.tip.x + dir * (a.wireLength + idx * 40);
    const endY = anchor.tip.y;
    report.wirePlan.push({
      pageName: a.page, net,
      chains: [[anchor.tip.x, anchor.tip.y, endX, endY]],
      hideLabel: true,
      source: 'attach', side: key
    });
    wireSeq += 1;
  }

  // 3) newNets[] → 新网 flag + wire（G17 已验证）
  for (const nn of (contract.newNets || [])) {
    const net = String(nn.name);
    const anchors = [];
    for (const m of (nn.members || [])) {
      const anchor = attachOf(m.ref, m.pin);
      if (anchor) anchors.push(anchor);
    }
    if (anchors.length === 0) {
      report.warnings.push('newNet has no valid member: ' + net);
      continue;
    }
    // 锚点取第一个成员 tip，其余成员接到同一锚点
    const hub = anchors[0].tip;
    for (const an of anchors) {
      report.wirePlan.push({
        pageName: a.page, net,
        chains: [[an.tip.x, an.tip.y, hub.x + a.wireLength, hub.y]],
        hideLabel: true,
        source: 'newNet'
      });
    }
    report.flagPlan.push({
      pageName: a.page, type: 'Power', net,
      x: hub.x + a.wireLength, y: hub.y, rotation: 0
    });
  }

  // 4) ncPlan[] 原样透传
  report.ncPlan = (contract.ncPlan || []).map((n) => ({
    designator: String(n.designator),
    pins: (n.pins || []).map(String),
    pageName: a.page
  }));

  const placement = {
    schematicName: a.page,
    sch: report.sch,
    flagPlan: report.flagPlan,
    wirePlan: report.wirePlan,
    ncPlan: report.ncPlan,
    autoLayout: false
  };
  report.placement = placement;
  report.ok = report.sch.length === devices.length && report.warnings.length === 0;

  if (!a.dryRun && report.ok) {
    const res = LIB.placeInstances(a.project, placement, { cli: a.cli, timeout: a.timeout });
    report.applyResult = {
      symbols: res.symbols, flags: res.flags, wires: res.wires,
      nc: res.nc, batches: res.batches, imported: res.imported
    };
  }

  fs.mkdirSync(path.dirname(a.out), { recursive: true });
  const text = JSON.stringify(report, null, 2) + '\n';
  fs.writeFileSync(a.out, text);
  process.stdout.write(text);
  return report.ok ? 0 : 1;
}

try {
  process.exit(main());
} catch (e) {
  process.stderr.write(String((e && e.stack) || e) + '\n');
  process.exit(2);
}
