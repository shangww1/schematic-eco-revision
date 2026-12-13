'use strict';
/**
 * resolve_devices.js — 批量真实搜库探针（生成契约的防编造底座）。
 *
 * 复用 scripts/lib/cli-lib.js 里已由 G17 spike 验证过的 resolveDevices：
 * 一次调用 = 一次 CLI 会话，多个请求在同一 JS 片段里循环，
 * 避免多次开关会话踩到代理不稳的问题。
 *
 * 用法：
 *   node resolve_devices.js --cli <lceda-pro.exe> \
 *        --requests <req.json> --out <out.json> [--timeout 180000]
 *
 * req.json: [{key, lscsc?, name?}, ...]
 * out.json: {schema, resolvedAt, count, okCount, candidates:[...]}
 *
 * 安全约束：不输出 CLI 绝对路径、不输出几何 bbox（可能含个人目录），
 * 只留引脚几何与器件元数据。
 */
const fs = require('fs');
const LIB = require('./lib/cli-lib');

function parseArgs(argv) {
  const out = { timeout: 180000 };
  for (let i = 2; i < argv.length; i += 1) {
    const key = argv[i].replace(/^--/, '');
    const value = argv[i + 1];
    if (value === undefined) continue;
    if (key === 'timeout') out[key] = Number(value);
    else out[key] = value;
    i += 1;
  }
  return out;
}

function main() {
  const a = parseArgs(process.argv);
  if (!a.cli || !a.requests || !a.out) {
    process.stderr.write('usage: node resolve_devices.js --cli <bin> --requests <req.json> --out <out.json>\n');
    return 2;
  }

  let requests;
  try {
    requests = JSON.parse(fs.readFileSync(a.requests, 'utf8'));
  } catch (e) {
    process.stderr.write('bad requests file: ' + String(e && e.message || e) + '\n');
    return 2;
  }
  if (!Array.isArray(requests) || requests.length === 0) {
    process.stderr.write('requests must be a non-empty array\n');
    return 2;
  }

  let resolved;
  try {
    resolved = LIB.resolveDevices(requests, { cli: a.cli, timeout: a.timeout });
  } catch (e) {
    const report = {
      schema: 'device-resolve/1',
      resolvedAt: new Date().toISOString(),
      count: requests.length,
      okCount: 0,
      error: String((e && e.message) || e).slice(0, 600),
      errorCode: (e && e.code) || null,
      candidates: []
    };
    fs.mkdirSync(require('path').dirname(a.out), { recursive: true });
    fs.writeFileSync(a.out, JSON.stringify(report, null, 2) + '\n');
    process.stdout.write(JSON.stringify(report, null, 2) + '\n');
    return 1;
  }

  const candidates = (resolved || []).map((d) => {
    if (!d || d.error) {
      return { key: (d && d.key) || '?', error: (d && d.error) || 'not found' };
    }
    const pins = (d.symbol && d.symbol.pins) || [];
    return {
      key: d.key,
      name: d.name,
      uuid: d.uuid,
      libraryUuid: d.libraryUuid,
      designator: d.designator,
      supplierId: d.supplierId,
      symbolName: d.symbolName,
      footprintName: d.footprintName,
      pinCount: pins.length,
      // 候选池里排第几、得分多少：用于判断「是不是靠打分选出来的」，
      // 也便于排查「为什么选中了这颗」
      candidateCount: (d.candidateCount === undefined ? null : d.candidateCount),
      candidateScore: (d.candidateScore === undefined ? null : d.candidateScore),
      // 引脚几何是 gen_apply 算 pinTip 的必需输入，不是个人信息；
      // 真正要防的是 CLI 绝对路径与器件 bbox 里的目录信息。
      // direction 是 ECO(G10) 的电气判据来源：lib_Symbol.getGeometry 会返回它，
      // 但实测绝大多数符号的值为 "Undefined"（见 evidence/eco/S0_FINDINGS.md §7），
      // 所以 ECO 侧主判据是引脚名语义，direction 仅在有值时作为二次校验。
      pins: pins.map((p) => ({
        pinNumber: String(p.pinNumber !== undefined ? p.pinNumber : (p.num || '')),
        pinName: String(p.pinName !== undefined ? p.pinName : (p.name || '')),
        direction: (p.direction === undefined ? null : p.direction),
        side: p.side || null,
        x: (typeof p.x === 'number' ? p.x : null),
        y: (typeof p.y === 'number' ? p.y : null),
        length: (typeof p.length === 'number' ? p.length : null)
      }))
    };
  });

  // 检索路径元信息：batch / lcsc / fallback 各走了多少条，降级原因是什么。
  // 不写这段的话，「有没有真用上批量检索」只能靠猜。
  const meta = (resolved && resolved.__meta) || {};
  const report = {
    schema: 'device-resolve/1',
    resolvedAt: new Date().toISOString(),
    count: candidates.length,
    okCount: candidates.filter((c) => !c.error && c.uuid && c.libraryUuid && c.supplierId).length,
    searchMode: meta.searchMode || null,
    batchUsed: meta.batchUsed || 0,
    lcscRequests: meta.lcscRequests || 0,
    keywordRequests: meta.keywordRequests || 0,
    fallbackRequests: meta.fallbackRequests || 0,
    fallbackReason: meta.fallbackReason || null,
    candidates
  };
  fs.mkdirSync(require('path').dirname(a.out), { recursive: true });
  fs.writeFileSync(a.out, JSON.stringify(report, null, 2) + '\n');
  process.stdout.write(JSON.stringify(report, null, 2) + '\n');
  return report.okCount > 0 ? 0 : 1;
}

try {
  process.exit(main());
} catch (e) {
  process.stderr.write(String((e && e.stack) || e) + '\n');
  process.exit(2);
}
