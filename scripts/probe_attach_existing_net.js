'use strict';
/**
 * probe_attach_existing_net.js — 阶段一探针：验证「新元件能否并入已有网络」。
 *
 * 背景：G17 只证明「新建网 = flag + wire」可行；接入已有网从未实测。
 * `wire.net` 会写 NET 属性，但网名合并与物理连通是两套机制——
 * 本探针用两个互斥变体把这个未知量测出来：
 *
 *   --mode wire-only       放元件 + 一根 net=已有网的导线，不加 flag
 *   --mode wire-with-flag  同上 + 同网名 flag 置于导线末端
 *
 * 每个变体必须在独立干净副本上跑（原理图元件不可删除）。
 * 输出落 --out，判定以 Python 侧 readback 网表为准，不信 step.ok
 * （cli-lib.js 里 ok = !!(r && r.ok !== false)，undefined 也算成功）。
 */
const fs = require('fs');
const path = require('path');

const CLI = require('./lib/cli');
const LIB = require('./lib/cli-lib');
const GEOM = require('./lib/geom');

function parseArgs(argv) {
  const out = {
    page: 'DEVICE',
    mode: 'wire-only',
    x: 2800,
    y: 2000,
    rotate: 0,
    wireLength: 90,
    lcsc: 'C25804',
    name: '0603 10k',
    designator: 'RPROBE2',
    net: 'IMU_SCL',
    pin: '1',
  };
  for (let i = 2; i < argv.length; i += 1) {
    const k = argv[i];
    const v = argv[i + 1];
    if (!k || !k.startsWith('--')) continue;
    const key = k.slice(2);
    if (['out', 'cli', 'project', 'page', 'mode', 'lcsc', 'name',
         'designator', 'net', 'pin'].indexOf(key) >= 0) {
      out[key] = v;
      i += 1;
    } else if (['x', 'y', 'rotate', 'wireLength'].indexOf(key) >= 0) {
      out[key] = Number(v);
      i += 1;
    }
  }
  return out;
}

function pinsOf(resolved) {
  const sym = resolved && resolved.symbol;
  if (!sym) return [];
  if (Array.isArray(sym.pins)) return sym.pins;
  if (sym.pins && typeof sym.pins === 'object') return Object.values(sym.pins);
  return [];
}

function tipOf(pin, x, y, rotation) {
  if (!pin || typeof pin.x !== 'number' || typeof pin.y !== 'number') return null;
  try {
    return GEOM.pinTip(pin, x, y, rotation || 0);
  } catch (e) {
    return { x: x + pin.x, y: y + pin.y };
  }
}

function pinNumber(p) {
  return String(p.pinNumber !== undefined ? p.pinNumber : (p.num !== undefined ? p.num : ''));
}

async function main() {
  const a = parseArgs(process.argv);
  const report = {
    probe: 'existing-net-attach',
    mode: a.mode,
    args: {
      page: a.page, x: a.x, y: a.y, rotate: a.rotate, wireLength: a.wireLength,
      lcsc: a.lcsc, name: a.name, designator: a.designator,
      net: a.net, pin: a.pin
    },
    steps: [],
    resolved: null,
    pinTips: [],
    attach: null,
    anchor: null,
    ok: false
  };

  const fail = (step, err) => report.steps.push({
    step, ok: false,
    error: String((err && err.message) || err).slice(0, 600),
    code: (err && err.code) || null
  });
  const pass = (step, detail) => report.steps.push(Object.assign({ step, ok: true }, detail || {}));

  if (['wire-only', 'wire-with-flag'].indexOf(a.mode) < 0) {
    fail('args', new Error('mode must be wire-only or wire-with-flag'));
    return finish(report, a);
  }

  // step 1: 搜库
  let resolved = null;
  try {
    const req = { key: 'RPROBE', name: a.name, lcsc: a.lcsc };
    const list = LIB.resolveDevices([req], { cli: a.cli, timeout: 180000 });
    const first = (list && list[0]) || null;
    if (!first || first.error) {
      fail('resolve', new Error('device not found: ' + JSON.stringify(first)));
    } else {
      resolved = first;
      report.resolved = {
        name: first.name, uuid: first.uuid, libraryUuid: first.libraryUuid,
        designator: first.designator, supplierId: first.supplierId || null,
        pinCount: pinsOf(first).length
      };
      pass('resolve', { name: first.name, pinCount: report.resolved.pinCount });
    }
  } catch (e) {
    fail('resolve', e);
  }
  if (!resolved) {
    report.diagnosis = 'resolve 失败：INVOKE_FAILED + is not a function 判原语不可用；'
      + 'device not found 判候选问题。';
    return finish(report, a);
  }

  const pins = pinsOf(resolved);
  report.pinTips = pins.map((p) => ({
    pinNumber: pinNumber(p), tip: tipOf(p, a.x, a.y, a.rotate)
  }));

  // step 2: 选目标引脚 + 算 stub 端点
  const target = pins.find((p) => pinNumber(p) === String(a.pin)) || pins[0];
  const tip = target ? tipOf(target, a.x, a.y, a.rotate) : null;
  if (!tip) {
    fail('anchor', new Error('no pin geometry to anchor the wire'));
    return finish(report, a);
  }
  const endX = tip.x + a.wireLength;
  const endY = tip.y;
  report.anchor = {
    pinNumber: pinNumber(target), tip, stub: { x: endX, y: endY }, net: a.net
  };
  pass('anchor', { pinNumber: pinNumber(target), tip, endX, endY });

  // step 3: 元件 + 导线（+ 可选同网名 flag）同批放置
  const placement = {
    sch: [{
      deviceName: resolved.name,
      name: resolved.name,
      uuid: resolved.uuid,
      libraryUuid: resolved.libraryUuid,
      designator: a.designator,
      pageName: a.page,
      x: a.x,
      y: a.y,
      rotation: a.rotate
    }],
    wirePlan: [{
      pageName: a.page,
      net: a.net,
      chains: [[tip.x, tip.y, endX, endY]],
      hideLabel: true
    }]
  };
  if (a.mode === 'wire-with-flag') {
    placement.flagPlan = [{
      pageName: a.page, type: 'Power', net: a.net,
      x: endX, y: endY, rotation: 0
    }];
  }

  report.attach = {
    mode: a.mode,
    flagPlan: placement.flagPlan || [],
    wirePlan: placement.wirePlan
  };
  try {
    const res = LIB.placeInstances(a.project, placement, { cli: a.cli, timeout: 600000 });
    report.attach.result = {
      symbols: res.symbols, flags: res.flags, wires: res.wires,
      batches: res.batches, imported: res.imported
    };
    const stepsOk = (res.steps || []).filter((s) => s.ok === false);
    if (stepsOk.length === 0) {
      pass('placeInstances', { symbols: (res.symbols || []).length,
                               wires: (res.wires || []).length });
    } else {
      fail('placeInstances', new Error('steps returned ok:false: ' + JSON.stringify(stepsOk)));
    }
    report.ok = true;  // 仅代表探针跑完；真实判定在 Python readback
  } catch (e) {
    fail('placeInstances', e);
  }
  return finish(report, a);
}

function finish(report, args) {
  fs.mkdirSync(path.dirname(args.out), { recursive: true });
  const text = JSON.stringify(report, null, 2) + '\n';
  fs.writeFileSync(args.out, text);
  process.stdout.write(text);
  return report.ok ? 0 : 1;
}

main().then((code) => process.exit(code)).catch((e) => {
  process.stderr.write(String((e && e.stack) || e) + '\n');
  process.exit(2);
});
