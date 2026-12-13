'use strict';
/**
 * eco_apply.js — Mode B(ECO) 落地：按 eco/1 契约把已有元件换成新器件。
 *
 * 与 gen_apply.js 的分工（刻意不合并）：
 *   - gen_apply.js 只做**新增**（placeInstances），服务 G17/G18；
 *   - 本脚本做**同站替换**（replace），服务 G10–G12。
 * 两者语义相反，合并会让已验证的生成路径出现 add/replace 双语义。
 *
 * S0 实测结论直接决定了本脚本的形态（见 evidence/eco/S0_FINDINGS.md）：
 *   ① `replace` 的容差 = 引脚号集合一致 + 符号体宽/高偏差 ≤5%
 *      → 只支持「同封装替料」，跨封装会 REPLACE_REJECTED；
 *   ② `replace` **保留既有走线**（实测 C47 替换后 176 网/759 端不变，
 *      C47 网络归属一字不差）→ 同封装替料**不需要断线重接**，
 *      这消除了「先删线再接线」带来的错连风险。
 *   ③ 写操作是异步落盘的 → 用官方 waitForPersistReady / waitForAllDocsConsistent
 *      等待，不靠 sleep 猜。
 *
 * 契约里的 pin_map 在本脚本中只用于**核对**：替换后逐脚验证「该脚是否还在
 * 原网络上」，不一致即判 ROLLBACK。它不驱动接线（因为线本来就没断）。
 *
 * 用法：
 *   node eco_apply.js --cli <bin> --project <dir> --contract <eco.json> \
 *        --out <apply.json> [--degrade]
 *   --degrade 走 remove+add 降级路径（会丢 Unique ID，见 README 说明）
 */
const fs = require('fs');
const path = require('path');
const CLI = require('./lib/cli');

const SCRIPT = require('fs').readFileSync(
  require('path').join(__dirname, 'eco_apply_invoke.js'), 'utf8');

function parseArgs(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i += 1) {
    const k = argv[i].replace(/^--/, '');
    const v = argv[i + 1];
    if (v !== undefined && !v.startsWith('--')) { out[k] = v; i += 1; } else { out[k] = true; }
  }
  return out;
}

function main() {
  const a = parseArgs(process.argv);
  const bin = a.cli || process.env.LCEDA_PRO_EXE;
  if (!bin || !a.project || !a.contract || !a.out) {
    process.stderr.write('usage: node eco_apply.js --cli <bin> --project <dir>'
      + ' --contract <eco.json> --out <apply.json>\n');
    return 2;
  }
  const contract = JSON.parse(fs.readFileSync(a.contract, 'utf8'));

  const info = CLI.requireCli({ cli: bin });
  const session = CLI.openProject(info.bin, a.project);
  let report;
  try {
    report = CLI.invoke(info.bin, session, SCRIPT, {
      timeout: 600000, args: { contract: contract },
    });
  } finally {
    CLI.closeSession(info.bin, session);
  }

  const dir = path.dirname(a.out);
  if (dir && dir !== '.') fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(a.out, JSON.stringify(report, null, 2) + '\n', 'utf8');

  const okAll = (report && !report.error
    && (report.changes || []).length > 0
    && (report.changes || []).every((c) => c.ok));
  process.stdout.write(JSON.stringify({
    ok: okAll,
    identityPreserved: report && report.identityPreserved,
    changes: (report && report.changes || []).map((c) => ({
      ref: c.ref, ok: c.ok, error: c.error || null,
      before: c.before && c.before.device,
      after: c.after && c.after.device,
    })),
    error: report && report.error,
  }, null, 2) + '\n');
  return okAll ? 0 : 1;
}

if (require.main === module) {
  process.exitCode = main();
}

module.exports = { main };
