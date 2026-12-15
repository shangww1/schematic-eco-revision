#!/usr/bin/env node
'use strict';
/**
 * build_ina199_demo.js — 生成 INA199 电流检测案例板（M3）。
 *
 * 用法：
 *   node scripts/build_ina199_demo.js --variant before|after --out <dir> [--force]
 *        [--print-design] [--keep-design <path>]
 *
 * 板内容（原方案「包 E」最小功能块）：
 *   电源：J1 5V 输入 → U1 XC6206P332MR LDO(3V3) + 去耦 C5/C6
 *   检测：R1 2mΩ 分流 → U2 INA199A1DCKR（固定 50V/V，SC70-6）+ 输入滤波 R2/R3/C3（仅 after）
 *        → 输出滤波 R6/C4 → MCU ADC
 *   MCU ：U3 ATtiny85-20SU — PB3(ADC3) 采 INA199 输出；PB0(SDA)/PB2(SCL) USI-I2C 引出 J3；
 *        PB1 驱动 LED(D1+R7)；PB5/RESET 上拉 R8；VCC 去耦 C2
 *   before / after 唯一变量（同一生成器、同一组器件定义）：
 *     1) 去耦摆放：before 的 C1/C2/C5 离对应 IC 远（>200mil）；after 贴近（<200mil）
 *     2) 电流采样接法：before 的 INA199 IN+/IN- 直接并到电流路径网（VBUS_5V / LOAD_5V）；
 *        after 经 R2/R3 输入滤波 + 独立采样网（SENSE_IN_P / SENSE_IN_N）+ C3 差分滤波
 *   ——before/after 均为**只有摆放、没有走线与铺铜**的板（走线由 M4 官方自动布线完成）。
 *
 * 管脚来源（不凭记忆，2026-12-15 查证）：
 *   - INA199 SC70-6 (DCK)：1 REF / 2 GND / 3 V+ / 4 IN+ / 5 IN- / 6 OUT
 *     TI SBOS469H Table 5-1（https://www.ti.com/document-viewer/INA199/datasheet/GUID-13675C0C-C585-4D81-A372-C0AB52A25BD2.html）
 *   - ATtiny85 SOIC-8：1 PB5 / 2 PB3 / 3 PB4 / 4 GND / 5 PB0(SDA) / 6 PB1 / 7 PB2(SCL) / 8 VCC
 *     Microchip ATtiny25/45/85 数据手册（经 pinoutdb / sparklogic 复核）
 *   - XC6206P332MR SOT-23：1 VSS / 2 VOUT / 3 VIN
 *     Torex XC6206 数据手册（ETR03005）
 *   - 封装焊盘坐标为本板自绘 inline spec（非官方封装库），仅用于演示板几何与 DFM/审查；
 *     不声称引脚电气验证（演示板）。
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name);
  if (i < 0) return dflt;
  const v = process.argv[i + 1];
  if (v === undefined || v.startsWith('--')) return true;
  return v;
}

const variant = String(arg('variant', 'after')).toLowerCase();
if (!['before', 'after'].includes(variant)) {
  console.error('variant must be before|after');
  process.exit(2);
}
const outDir = arg('out', '');
if (!outDir) {
  console.error('usage: node scripts/build_ina199_demo.js --variant before|after --out <dir> [--force]');
  process.exit(2);
}
const force = Boolean(arg('force', false));
const keepDesign = arg('keep-design', '');
const printDesign = Boolean(arg('print-design', false));

/* ---------- 内联封装（mil） ---------- */
function sot23(name) {
  return {
    name, designator: 'U',
    pads: [[1, -37.4, -19, 20, 28], [2, 37.4, -19, 20, 28], [3, 0, 19, 20, 28]],
    outline: [-60, -40, 60, 40]
  };
}
function sc70_6(name) {
  return {
    name, designator: 'U',
    // SC70-6: 0.65mm(25.59mil) pitch；pads 1-3 在左（上→下），4-6 在右（下→上）
    pads: [
      [1, -39, 26, 15, 20], [2, -39, 0, 15, 20], [3, -39, -26, 15, 20],
      [4, 39, -26, 15, 20], [5, 39, 0, 15, 20], [6, 39, 26, 15, 20]
    ],
    outline: [-52, -46, 52, 46]
  };
}
function soic8(name) {
  return {
    name, designator: 'U',
    // SOIC-8: 50mil(1.27mm) pitch
    pads: [
      [1, -98, 75, 25, 22], [2, -98, 25, 25, 22], [3, -98, -25, 25, 22], [4, -98, -75, 25, 22],
      [5, 98, -75, 25, 22], [6, 98, -25, 25, 22], [7, 98, 25, 25, 22], [8, 98, 75, 25, 22]
    ],
    outline: [-120, -105, 120, 105]
  };
}
function r2512(name) {
  return {
    name, designator: 'R',
    pads: [[1, -110, 0, 70, 130], [2, 110, 0, 70, 130]],
    outline: [-160, -70, 160, 70]
  };
}
function hdr(name, n) {
  const pads = [];
  const x0 = -((n - 1) * 50);
  for (let i = 0; i < n; i++) pads.push([i + 1, x0 + i * 100, 0, 60, 60, 40]);
  return { name, designator: 'J', pads, outline: [x0 - 55, -50, x0 + (n - 1) * 100 + 55, 50] };
}

/* ---------- 器件定义（before/after 共用；仅 placement 与两处接法不同） ---------- */
const isAfter = variant === 'after';

const parts = [
  // 电源
  {
    id: 'J1', symbol: { name: 'HDR_2P_IN', designator: 'J', pins: ['1:VBUS', '2:GND'] },
    footprint: hdr('HDR_2P', 2), value: '5V_IN', pins: { 1: 'VBUS_5V', 2: 'GND' }
  },
  {
    id: 'U1', symbol: { name: 'LDO_XC6206', designator: 'U', pins: ['1:VSS', '2:VOUT', '3:VIN'] },
    footprint: sot23('SOT-23-3_LDO'), value: 'XC6206P332MR', pins: { 1: 'GND', 2: '3V3', 3: 'VBUS_5V' },
    pinoutSource: 'Torex XC6206 datasheet (SOT-23: 1=VSS 2=VOUT 3=VIN)'
  },
  {
    id: 'C5', symbol: 'CAP', footprint: 'C0603', value: '10uF', pins: { 1: '3V3', 2: 'GND' }
  },
  {
    id: 'C6', symbol: 'CAP', footprint: 'C0603', value: '1uF', pins: { 1: 'VBUS_5V', 2: 'GND' }
  },
  // 检测：分流 + INA199
  {
    id: 'R1', symbol: 'RES', footprint: r2512('R2512'), value: '2mR', pins: { 1: 'VBUS_5V', 2: 'LOAD_5V' }
  },
  {
    id: 'U2', symbol: { name: 'INA199', designator: 'U', pins: ['1:REF', '2:GND', '3:V+', '4:IN+', '5:IN-', '6:OUT'] },
    footprint: sc70_6('SC70-6_INA199'), value: 'INA199A1DCKR',
    pins: {
      1: 'GND', 2: 'GND', 3: '3V3',
      4: isAfter ? 'SENSE_IN_P' : 'VBUS_5V',
      5: isAfter ? 'SENSE_IN_N' : 'LOAD_5V',
      6: 'INA_OUT'
    },
    pinoutSource: 'TI SBOS469H Table 5-1 (SC70: 1 REF,2 GND,3 V+,4 IN+,5 IN-,6 OUT)'
  },
  // after：输入滤波（10Ω + 10Ω + 100nF 差分）
  ...(isAfter ? [
    { id: 'R2', symbol: 'RES', footprint: 'R0603', value: '10R', pins: { 1: 'VBUS_5V', 2: 'SENSE_IN_P' } },
    { id: 'R3', symbol: 'RES', footprint: 'R0603', value: '10R', pins: { 1: 'LOAD_5V', 2: 'SENSE_IN_N' } },
    { id: 'C3', symbol: 'CAP', footprint: 'C0603', value: '100nF', pins: { 1: 'SENSE_IN_P', 2: 'SENSE_IN_N' } }
  ] : []),
  // 输出滤波 → MCU ADC
  { id: 'R6', symbol: 'RES', footprint: 'R0603', value: '100R', pins: { 1: 'INA_OUT', 2: 'ADC_IN' } },
  { id: 'C4', symbol: 'CAP', footprint: 'C0603', value: '100nF', pins: { 1: 'ADC_IN', 2: 'GND' } },
  // MCU
  {
    id: 'U3',
    symbol: { name: 'ATtiny85', designator: 'U', pins: ['1:PB5/RESET', '2:PB3/ADC3', '3:PB4/ADC2', '4:GND', '5:PB0/SDA', '6:PB1', '7:PB2/SCL', '8:VCC'] },
    footprint: soic8('SOIC-8_ATtiny85'), value: 'ATtiny85-20SU', autoNC: true,
    pins: {
      1: 'RESET', 2: 'ADC_IN', 4: 'GND', 5: 'I2C_SDA', 6: 'LED_DRV', 7: 'I2C_SCL', 8: '3V3'
    },
    pinoutSource: 'Microchip ATtiny25/45/85 datasheet (SOIC-8: 1 PB5,2 PB3,3 PB4,4 GND,5 PB0,6 PB1,7 PB2,8 VCC)'
  },
  // I2C / 上拉 / RESET / LED / 去耦
  { id: 'R4', symbol: 'RES', footprint: 'R0603', value: '4.7k', pins: { 1: '3V3', 2: 'I2C_SDA' } },
  { id: 'R5', symbol: 'RES', footprint: 'R0603', value: '4.7k', pins: { 1: '3V3', 2: 'I2C_SCL' } },
  { id: 'R8', symbol: 'RES', footprint: 'R0603', value: '10k', pins: { 1: '3V3', 2: 'RESET' } },
  { id: 'R7', symbol: 'RES', footprint: 'R0603', value: '1k', pins: { 1: 'LED_DRV', 2: 'LED_A' } },
  { id: 'D1', symbol: 'LED', footprint: 'LED0603', polarity: { 1: '+', 2: '-' }, pins: { 1: 'LED_A', 2: 'GND' } },
  { id: 'C1', symbol: 'CAP', footprint: 'C0603', value: '1uF', pins: { 1: '3V3', 2: 'GND' } },
  { id: 'C2', symbol: 'CAP', footprint: 'C0603', value: '1uF', pins: { 1: '3V3', 2: 'GND' } },
  // 负载输出 / I2C 接口
  {
    id: 'J2', symbol: { name: 'HDR_2P_OUT', designator: 'J', pins: ['1:LOAD', '2:GND'] },
    footprint: hdr('HDR_2P', 2), value: 'LOAD_5V', pins: { 1: 'LOAD_5V', 2: 'GND' }
  },
  {
    id: 'J3', symbol: { name: 'HDR_4P_I2C', designator: 'J', pins: ['1:3V3', '2:SDA', '3:SCL', '4:GND'] },
    footprint: hdr('HDR_4P', 4), value: 'I2C', pins: { 1: '3V3', 2: 'I2C_SDA', 3: 'I2C_SCL', 4: 'GND' }
  }
];

/* ---------- 摆放：before/after 唯一差异（显式坐标 mil，Y 向上） ---------- */
const placeAfter = {
  // 电源区（上排）
  J1: [150, 1500, 0], C6: [380, 1500, 0], U1: [620, 1500, 0], C5: [780, 1500, 0],
  // 检测区（中排）
  R1: [900, 1300, 0],
  U2: [900, 1000, 0], C1: [1050, 1000, 0],
  R2: [700, 1150, 0], R3: [700, 850, 0], C3: [520, 1000, 0],
  R6: [1200, 1000, 0], C4: [1350, 1000, 0],
  // MCU 区
  U3: [1750, 700, 0], C2: [1720, 880, 0], R8: [2000, 700, 0],
  R4: [1950, 480, 0], R5: [2120, 480, 0], R7: [1550, 420, 0], D1: [1380, 420, 0],
  // 接口
  J3: [1150, 1500, 0], J2: [2450, 1000, 0]
};
const placeBefore = {
  ...placeAfter,
  // 去耦电容远离对应 IC（> 200 mil）
  C1: [2350, 1350, 0],
  C2: [330, 330, 0],
  C5: [2250, 300, 0]
};
// 只保留实际存在的器件（before 无 R2/R3/C3）
const allPlace = isAfter ? placeAfter : placeBefore;
const place = {};
for (const p of parts) if (allPlace[p.id]) place[p.id] = allPlace[p.id];

const design = {
  name: 'ina199_demo',
  board: { width: 2600, height: 1700 },
  sheet: { schematic: 'Schematic1', name: 'P1' },
  powers: { VBUS_5V: 'up', '3V3': 'up', GND: 'down' },
  blocks: [
    { title: 'POWER', parts: ['J1', 'U1', 'C5', 'C6'] },
    { title: 'CURRENT SENSE', parts: ['R1', 'U2', ...(isAfter ? ['R2', 'R3', 'C3'] : []), 'R6', 'C4', 'C1'] },
    { title: 'MCU', parts: ['U3', 'C2', 'R8', 'R4', 'R5', 'R7', 'D1'] },
    { title: 'INTERFACE', parts: ['J2', 'J3'] }
  ],
  parts,
  pcb: { width: 2600, height: 1700, layout: 'skill', place }
};

if (printDesign) {
  process.stdout.write(JSON.stringify(design, null, 2) + '\n');
  process.exit(0);
}

const tmpDesign = keepDesign || path.join(os.tmpdir(), `ina199_${variant}_${process.pid}.json`);
fs.mkdirSync(path.dirname(tmpDesign), { recursive: true });
fs.writeFileSync(tmpDesign, JSON.stringify(design, null, 2), 'utf8');

const buildArgs = [
  path.join(__dirname, 'build.js'),
  '--design', tmpDesign,
  '--dir', outDir,
  '--layout', 'skill'
];
if (force) buildArgs.push('--force');

const r = spawnSync(process.execPath, buildArgs, { stdio: 'inherit' });
if (!keepDesign) { try { fs.unlinkSync(tmpDesign); } catch (e) { /* ignore */ } }
process.exit(r.status === null ? 1 : r.status);
