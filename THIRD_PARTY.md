# 第三方代码说明（vendored）

## `scripts/validate.js` + `scripts/lib/`

- **来源**：`easyeda-eprj3-skill`（作者：easyeda-eprj3-skill contributors）
- **许可**：MIT，全文见 `scripts/lib/LICENSE`
- **用途**：对 `.eprj3` 目录工程做**格式结构校验**（index 结构、容器记录、sheet 引用一致性、
  PCB 前导与 PAD_NET 引用等）。
- **为何随仓库分发**：该脚本原本只存在于个人 skill 安装目录（绝对路径），
  第三方克隆本仓库后无法复现结构校验门禁（P0-4）。因此按 MIT 条款原样收录，未做修改。
- **调用方式**：`node scripts/validate.js --dir <工程目录> --json`
- **边界**：它只做格式校验，**不是电气等价证明**；电气等价由真实 CLI 导出网表 + `netlist_diff` 判定。

## `rules/jlc-dfm-standards.json`（阈值表移植）

- **来源**：`easyeda/eext-jlc-order-dfm-checker`（嘉立创 EDA 官方开源 DFM 扩展）
  <https://github.com/easyeda/eext-jlc-order-dfm-checker>
  - 版本 `1.0.5`，commit `a384a0f42dcd9a2305ca348106b9cf03fba3ae67`，文件 `src/dfm/standards.ts`、`src/dfm/types.ts`（`SHARED_DFM_STANDARDS`）、`src/dfm/geometry.ts` 与 `src/index.ts` 几何 helper
- **许可**：Apache-2.0（保留出处与许可声明，未改数值）
- **用途**：`scripts/lib/dfm_check.js` 的工艺阈值与判定分段（板材 / 层数 / 尺寸 / 铜厚 / 线宽线距 / 过孔 / 槽孔 / SMT 等）直接取自该表；
  `resolveMinTrace` / `resolveOuterCopper` / `resolveViaSpec` / `resolveSlotWithCopper` / `normalizeEiaPackage` / `isPackageSmaller` 为原 TS 函数的等价 JS 实现；
  2026-12-15 补丁（M1 补丁）移植的 `pointToLineSegmentDistance` / `segmentToSegmentDistance` / `segmentToBoxDistance` / `padRectToSegClearanceMil` / `padOvalToSegClearanceMil` 等几何 helper 取自同仓库 `src/dfm/geometry.ts` 与 `src/index.ts`。
- **边界**：只移植了**阈值表**与**判定语义**；检查取数改为离线解析 `.epcb2`（原扩展是在线调 `eda.pcb_*`）。
  25/25 项已移植（M1 初版 18 项 + 2026-12-15 补丁 7 项），`evidence/pcb/M1/dfm_before.json` 无 skip。

## 不属于第三方代码的部分

`src/`、`cases/`、`evidence/`、`skills/`、`README.md`、`ACCEPTANCE.md` 均为本项目原创实现。
