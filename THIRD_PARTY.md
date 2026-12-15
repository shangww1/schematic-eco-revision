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

## `scripts/build.js` + `templates/`（原样 vendored）

- **来源**：`easyeda-eprj3-skill` v2.2.7（<https://github.com/easyeda/easyeda-eprj3-skill>），MIT，全文见 `scripts/lib/LICENSE`
- **用途**：M3 案例板离线生成（`scripts/build_ina199_demo.js` 调用 `scripts/build.js` 从 design.json 生成 `.eprj3` 工程：原理图布局/连线 + PCB 摆放；**只摆放，不布线不铺铜**）。
- **为何随仓库分发**：第三方复现 M3（`pytest pcb_cases/test_pcb_m3_board.py`）需要离线造板，而本机 skill 目录是个人路径；原样收录使造板脚本不依赖个人环境。`scripts/lib/*` 早已按同许可 vendored（见上节）。
- **边界**：`--layout skill` 路径纯离线；`--layout client` 需 EDA 客户端，本项目不使用。`template/library` 只含无源/电源符号与 9 个常用封装预设（C0402/C0603/L0402/L0603/LED0603/R0402/R0603/SMA/TP0.5）；IC 符号/封装在 `scripts/build_ina199_demo.js` 里用 inline spec 定义（管脚来源见脚本注释与 `evidence/pcb/M3_FINDINGS.md`）。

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
