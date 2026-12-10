'use strict';
/**
 * probe_generation.js — 生成能力探针（spike）。
 *
 * 只回答一件事：能否在既有 244 元件工程上新增 1 个元件 + 1 根导线 + 1 个网络标签，
 * 且不扰动其它网络。
 *
 * 为什么要分级：如果一口气做完再报"失败"，就无法区分
 *   (a) 原语不可用（No-Go，方向作废）
 *   (b) 参数用法错（可修）
 *   (c) 几何/坐标错（可修）
 * 因此按 stage 递进，每步单独报结果：
 *   --stage resolve  只搜库，验证 lib_Device.search* 可用
 *   --stage place    搜库 + 放置符号，验证 sch_SourcePrimitiveComponent.add
 *   --stage wire     搜库 + 放置网络标签与导线，验证 addNetFlag / sch_SourcePrimitiveWire.add
 *
 * 因为原理图元件无法删除，两个 stage 必须在不同副本上跑；调用方负责每轮重置。
 *
 * 用法：
 *   node probe_generation.js --cli <lceda-pro.exe> --project <.eprj3 路径> \
 *        --page DEVICE --stage place --out report.json
 */
const fs = require('fs');
const path = require('path');

const CLI = require('./lib/cli');
const LIB = require('./lib/cli-lib');
const GEOM = require('./lib/geom');

function parseArgs(argv) {
  const out = {
    page: 'DEVICE',
    stage: 'place',
    x: 2000,
    y: 2000,
    lcsc: 'C25804',           // 0603 10kΩ 常用料，系统库命中率高
    name: '0603 10k',
    designator: 'RPROBE1',
    net: 'PROBE_NET',
    rotate: 0,
    wireLength: 80
  };
  for (let i = 2; i < argv.length; i += 1) {
    const k = argv[i];
    const v = argv[i + 1];
    if (!k.startsWith('--')) continue;
    const key = k.slice(2);
    if (key === 'out' || key === 'cli' || key === 'project' || key === 'page'
      || key === 'stage' || key === 'lcsc' || key === 'name'
      || key === 'designator' || key === 'net') {
      out[key] = v;
      i += 1;
    } else if (key === 'x' || key === 'y' || key === 'rotate' || key === 'wireLength') {
      out[key] = Number(v);
      i += 1;
    } else if (key === 'help') {
      out.help = true;
    }
  }
  return out;
}

/** 从 resolveDevices 的结果里取出可用的引脚列表。 */
function pinsOf(resolved) {
  const sym = resolved && resolved.symbol;
  if (!sym) return [];
  if (Array.isArray(sym.pins)) return sym.pins;
  if (sym.pins && typeof sym.pins === 'object') return Object.values(sym.pins);
  return [];
}

/** 与 sch-route 完全一致的引脚热点坐标计算（见 lib/geom.js: pinTip）。 */
function tipOf(pin, x, y, rotation) {
  if (!pin || typeof pin.x !== 'number' || typeof pin.y !== 'number') return null;
  try {
    return GEOM.pinTip(pin, x, y, rotation || 0);
  } catch (e) {
    return { x: x + pin.x, y: y + pin.y };
  }
}

async function main() {
  const a = parseArgs(process.argv);
  if (a.help) {
    process.stdout.write('usage: node probe_generation.js --cli <bin> --project <dir> --page DEVICE --stage place|wire|resolve --out report.json\n');
    return 0;
  }

  const report = {
    probe: 'generation-spike',
    stage: a.stage,
    args: {
      page: a.page, x: a.x, y: a.y, lcsc: a.lcsc, name: a.name,
      designator: a.designator, net: a.net, rotate: a.rotate
    },
    steps: [],
    ok: false,
    resolved: null,
    pinTips: null,
    place: null,
    wire: null
  };

  const fail = (step, err) => {
    report.steps.push({
      step,
      ok: false,
      error: String((err && err.message) || err).slice(0, 600),
      code: (err && err.code) || null
    });
  };
  const pass = (step, detail) => {
    report.steps.push(Object.assign({ step, ok: true }, detail || {}));
  };

  // ---- step 1: 搜库 ----
  let resolved = null;
  try {
    const req = { key: 'RPROBE', name: a.name };
    if (a.lcsc) req.lcsc = a.lcsc;
    const list = LIB.resolveDevices([req], { cli: a.cli, timeout: 180000 });
    const first = (list && list[0]) || null;
    if (!first) {
      fail('resolve', new Error('resolveDevices returned empty list'));
    } else if (first.error) {
      // 明确区分"候选不匹配"与"原语不可用"
      fail('resolve', new Error('device not found: ' + JSON.stringify(first)));
      report.resolveNotFound = true;
    } else {
      resolved = first;
      const pins = pinsOf(first);
      report.resolved = {
        keys: Object.keys(first),
        name: first.name,
        uuid: first.uuid,
        libraryUuid: first.libraryUuid,
        designator: first.designator,
        supplierId: first.supplierId || null,
        symbolName: first.symbolName || null,
        footprintName: first.footprintName || null,
        hasSymbol: !!first.symbol,
        hasFootprint: !!first.footprint,
        pinCount: pins.length,
        pinSample: pins.slice(0, 4).map((p) => ({
          pinNumber: p.pinNumber !== undefined ? p.pinNumber : p.num,
          pinName: p.pinName !== undefined ? p.pinName : (p.name || null),
          x: p.x, y: p.y, side: p.side || null, length: p.length
        }))
      };
      pass('resolve', { name: first.name, pinCount: pins.length });
    }
  } catch (e) {
    fail('resolve', e);
  }

  if (!resolved) {
    report.diagnosis = 'resolve 阶段失败：若 code 为 INVOKE_FAILED 且消息含 is not a function / undefined，'
      + '判定为「原语不可用」；若为 device not found，属候选问题，换 lcsc/name 重试。';
    return finish(a, report);
  }

  const pins = pinsOf(resolved);
  report.pinTips = pins.map((p) => ({
    pinNumber: p.pinNumber !== undefined ? p.pinNumber : p.num,
    tip: tipOf(p, a.x, a.y, a.rotate)
  }));

  // ---- step 2: 放置符号 ----
  if (a.stage === 'place' || a.stage === 'all') {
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
      }]
    };
    try {
      const res = LIB.placeInstances(a.project, placement, { cli: a.cli, timeout: 600000 });
      report.place = {
        symbols: res.symbols,
        batches: res.batches,
        // 关键：确认没有触发 PCB 段（未传 pcbPlan）
        imported: res.imported,
        footprints: (res.footprints || []).length
      };
      const okSym = (res.symbols || []).length > 0 && (res.symbols || []).every((s) => s.ok);
      if (okSym) pass('place', { designator: a.designator });
      else fail('place', new Error('symbol add not ok: ' + JSON.stringify(res.symbols)));
    } catch (e) {
      fail('place', e);
    }
  }

  // ---- step 3: 网络标签 + 导线（必须与符号同批语义，否则导线悬空不进网表） ----
  if (a.stage === 'wire' || a.stage === 'all') {
    const firstPin = pins[0];
    const tip = firstPin ? tipOf(firstPin, a.x, a.y, a.rotate) : null;
    if (!tip) {
      fail('wire', new Error('no pin geometry to anchor the wire'));
    } else {
      const endX = tip.x + a.wireLength;
      const endY = tip.y;
      const placement = {
      // 与符号同批：先放元件，再放标签与导线，网络才能被网表引擎识别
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
      flagPlan: [{
        pageName: a.page,
        type: 'Power',
        net: a.net,
        x: endX,
        y: endY,
        rotation: 0
      }],
      wirePlan: [{
        pageName: a.page,
        net: a.net,
        chains: [[tip.x, tip.y, endX, endY]],
        hideLabel: true
      }]
    };
      try {
        const res = LIB.placeInstances(a.project, placement, { cli: a.cli, timeout: 600000 });
        report.wire = {
          symbols: res.symbols,
          flags: res.flags,
          wires: res.wires,
          anchor: {
            pin: firstPin.pinNumber !== undefined ? firstPin.pinNumber : firstPin.num,
            tip, endX, endY
          }
        };
        const okFlag = (res.flags || []).length > 0 && (res.flags || []).every((f) => f.ok);
        const okWire = (res.wires || []).length > 0 && (res.wires || []).every((w) => w.ok);
        if (okFlag && okWire) pass('wire', { net: a.net });
        else fail('wire', new Error('flag/wire not ok: ' + JSON.stringify({ flags: res.flags, wires: res.wires })));
      } catch (e) {
        fail('wire', e);
      }
    }
  }

  // 仅当需要的 stage 全部通过时才算 ok
  const needPlace = a.stage === 'place' || a.stage === 'all';
  const needWire = a.stage === 'wire' || a.stage === 'all';
  const gotPlace = !needPlace || (report.place && (report.place.symbols || []).every((s) => s.ok));
  const gotWire = !needWire || (report.wire
    && (report.wire.flags || []).every((f) => f.ok)
    && (report.wire.wires || []).every((w) => w.ok));
  report.ok = !!gotPlace && !!gotWire && report.steps.every((s) => s.ok);

  return finish(a, report);
}

function finish(a, report) {
  const text = JSON.stringify(report, null, 2);
  if (a.out) {
    fs.mkdirSync(path.dirname(a.out), { recursive: true });
    fs.writeFileSync(a.out, text + '\n');
  }
  process.stdout.write(text + '\n');
  return report.ok ? 0 : 1;
}

main().then((code) => process.exit(code)).catch((e) => {
  process.stderr.write(String((e && e.stack) || e) + '\n');
  process.exit(2);
});
