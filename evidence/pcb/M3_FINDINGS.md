# M3 案例板结论（INA199 演示板，脚本生成 + before/after）

> 执行日期 **2026-12-15**（原计划 M3 窗口 D19–D26，提前执行；S0 探针 7 已判 API 建板 **No**，本轮走离线 `.eprj3` 生成备选）。
> 判据（总计划）：**板可解析、规则命中随改动变化**。
> 口径：板为 **placement-only**（只有原理图与 PCB 摆放，**无走线、无铺铜**）；R1/R2 因无走线/无地铜按规则 skip，**不伪造走线**，routed 规则的前后对比留给 M4 官方自动布线（P6/P10）。不自研布线/铺铜。
> 证据文件：`evidence/pcb/M3/*.json`；测试：`pcb_cases/test_pcb_m3_board.py`（7 passed）。

---

## 0. 本轮先做的审核整改（M2 审核 P1 项）

| 项 | 修复 | 验证 |
|---|---|---|
| 板况 `refs` 漏 0 焊盘元件 `LCD1` | `scripts/pcb_board_summary.js` 的 `refs` 取 COMPONENT + Designator ATTR 全集 | `counts.components=244`、`counts.refs=244`，`LCD1` 在列；`test_pcb_m2_constraints.py` 新断言 |
| LLM 失败重跑残留旧 `constraints.json` | `src/pcb_constraints.py` 失败分支删除旧 `constraints.json` | 新单测 `test_failed_llm_run_removes_stale_constraints` |
| `M2_FINDINGS` 的 `NET` 记录口径不准 | 改为「176 网名来自焊盘/走线/过孔；NET 记录只存网络属性、无网名字段」 | 文档 |
| M2 证据重跑（refs 244 后真实 LLM 一次通过，`layer_dirs` 仍缺省） | `evidence/pcb/M2/*` 重新生成；`M2_FINDINGS.md` 数值同步 | 43 passed（M2 两个测试文件） |

---

## 1. 交付物

| 文件 | 作用 |
|---|---|
| `scripts/build_ina199_demo.js`（新） | INA199 板生成器：`--variant before|after --out <dir>`；inline 符号/封装 + 显式摆放；调用 `scripts/build.js` 离线 build |
| `scripts/build.js` + `templates/`（vendored） | 来自 `easyeda-eprj3-skill` v2.2.7（MIT，`THIRD_PARTY.md` 已补署名）；`--layout skill` 纯离线，只摆放不布线不铺铜 |
| `rules/pcb-rules.ina199.json`（新） | 板级规则：R3 三对去耦配对、R4 开尔文声明组、R1 high_dit 清单、R5 阈值（FR4 2 层 1oz → 3.94 mil） |
| `evidence/pcb/M3/board_summary_{before,after}.json` | 板况摘要（sha/层/网/位号/计数） |
| `evidence/pcb/M3/parse_check_{before,after}.json` | `scripts/validate.js --dir --json` 结构校验结果（0 errors / 0 warnings） |
| `evidence/pcb/M3/review_{before,after}.json` | 同一审查器（`pcb_review.js` + `rules/pcb-rules.ina199.json`）R1–R5 结果 |
| `evidence/pcb/M3/dfm_{before,after}.json` | 25 项 DFM（FR4 / 1.6mm / economy） |
| `evidence/pcb/M3/open_check.json` | 无头打开生成工程并 readback 的操作证据（online vs offline 计数） |
| `pcb_cases/test_pcb_m3_board.py`（新） | 7 个离线用例：解析/计数/规则随改动变化/DFM/确定性/证据 |

---

## 2. 离线造板质检（S0 探针 7=No 后的备选 ② 验证）

1. 极小样板 `blink`（4 件）离线 build 成功：`validate: 0 errors / 0 warnings`；被本仓库审查器/DFM/板况摘要解析（pads 8 / nets 4，2 层）。
2. 生成 INA199 板（after）后用 CLI 无头打开：`open --headless true` 返回 sessionId；`invoke scripts/pcb_review_invoke.js` 读回：
   - `open: {pcbCount:1, pcbName:"PCB1", ready:true, activated:true}`
   - `online: {lines:0, vias:0, pads:55, nets:14, copperLayers:2, signal_layers:[1,2]}`
   - 与离线板况摘要一致（`components 21 / pads 55 / nets 14 / tracks 0`）；`session close --destroy true` 已关闭（无泄漏）。
   - 记录在 `evidence/pcb/M3/open_check.json`（`openOk/invokeOk=true`，路径已脱敏）。
3. 结论：**离线生成 `.eprj3` → validate.js → EDA 可打开并激活 PCB** 主路径成立，不需要回退模板副本 / mini fixture。

---

## 3. 板定义（脚本生成，不手画）

- 结构：电源（J1 5V 输入 → U1 XC6206P332MR LDO 3V3 + C5/C6）/ 检测（R1 2mΩ 分流 → U2 INA199A1DCKR + 输入滤波/输出滤波）/ MCU（U3 ATtiny85-20SU：PB3=ADC3 采 INA_OUT，PB0=SDA，PB2=SCL，PB1 驱动 LED，PB5/RESET 上拉 R8，VCC 去耦 C2）/ 接口（J2 负载输出，J3 I2C 4P）。
- 规模：**after 21 件 / 55 焊盘 / 14 网**（含 1 个 `NC`：ATtiny85 PB4 未用，`autoNC`）；**before 18 件 / 49 焊盘 / 12 网**。2 层板，板框实测 `2810×1565 mil`（`build.js` 按摆放自动定板框，声明的 2600×1700 被忽略，日志已注明）。
- **管脚来源（不凭记忆）**：
  - INA199（SC70-6 / DCK）：`1 REF / 2 GND / 3 V+ / 4 IN+ / 5 IN- / 6 OUT` —— TI SBOS469H Table 5-1（2026-12-15 查证）
  - ATtiny85（SOIC-8）：`1 PB5 / 2 PB3 / 3 PB4 / 4 GND / 5 PB0(SDA) / 6 PB1 / 7 PB2(SCL) / 8 VCC` —— Microchip ATtiny25/45/85 数据手册（2026-12-15 查证）
  - XC6206P332MR（SOT-23）：`1 VSS / 2 VOUT / 3 VIN` —— Torex XC6206 数据手册（2026-12-15 查证）
- **如实标注（build.js 的提示，非错误）**：
  - `library: 2 multi-pin part(s) use a self-drawn inline symbol, not the official library` —— U2/U3 符号、U1/U2/U3 封装为本板 inline spec（按数据手册管脚 + 常用封装尺寸自绘），**不是 LCSC/EDA 官方库器件**；本板仅作为演示/审查载体，不声称官方库封装一致。
  - `8 informational note(s) (stub+label fallback / flag on pin)`；`validate: 0 errors, 0 warnings`；`lint 100/100`、`drc 100/100`、`netcheck OK（55 pins）`。
  - `build.js` 生成的是 placement-only 板（`rats: 13 net(s)`），**无走线无铺铜**。

---

## 4. before / after（唯一变量：去耦摆放 + 采样接法）

| 变量 | before | after |
|---|---|---|
| 去耦摆放 | C1/C2/C5 远离对应 IC | C1/C2/C5 贴近对应 IC |
| 电流采样 | U2 IN+ 直接并 `VBUS_5V`、IN− 直接并 `LOAD_5V`（无输入滤波） | 经 R2/R3 10Ω 到独立网 `SENSE_IN_P`/`SENSE_IN_N` + C3 100nF 差分滤波；U2 IN+/IN− 接采样网 |
| 器件/焊盘/网 | 18 / 49 / 12 | 21 / 55 / 14 |

**实测距离（R3 判据，mil）**：

| 配对 | before | after | 阈值 |
|---|---|---|---|
| C1 → U2（3V3） | 1509.0 | 163.5 | 200 |
| C2 → U3（3V3） | 1608.3 | 187.7 | 200 |
| C5 → U1（3V3） | 1960.6 | 96.9 | 200 |

**审查结果（同一审查器 `scripts/pcb_review.js` + `rules/pcb-rules.ina199.json`）**：

| 规则 | before | after | 变化原因 |
|---|---|---|---|
| R1 环路面积 | skip（无地铜） | skip（无地铜） | 无铺铜；留给 M4 后 |
| R2 回流连续性 | skip（无地铜） | skip（无地铜） | 无铺铜/无过孔；留给 M4 后 |
| R3 去耦距离 | **fail（3/3 对超阈）** | **pass（0）** | 去耦电容摆放改变 |
| R4 开尔文接法 | **fail（1：IN+ 与电流网同网）** | **pass（0）** | 采样接法改为独立采样网 |
| R5 线宽/间距 | pass（0） | pass（0） | 无走线（0 违规） |
| 汇总 | pass 1 / fail 2 / skip 2 | pass 3 / fail 0 / skip 2 | — |

- 判据「**规则命中随改动变化**」成立：同一份板生成器、同一审查器、同一规则；仅改摆放与采样接法 → R3 由 3 条违例变 0，R4 由 1 条变 0。
- **DFM（25 项）两版均 `success 25 / error 0 / skip 0`**（FR4 / 1.6mm / economy；`evidence/pcb/M3/dfm_{before,after}.json`）。
- 结构校验两版均 `{"errors": [], "warnings": []}`。
- 生成确定性：同一 variant 两次构建，PCB 字节 sha 不同（文档/时间戳），但审查结果（去掉 `pcbSha256`/`generatedAt`）完全一致（单测断言）。

---

## 5. 验证

| 项 | 结果 |
|---|---|
| `pytest pcb_cases/test_pcb_m3_board.py -q` | **7 passed** |
| `pytest pcb_cases/ -q` | **75 passed / 7 skipped**（6 在线 EDA gate + 1 真实 LLM gate；M4 探针加入后为 8 skipped，见 `M4_PRECHECK.md`） |
| `pytest pcb_cases/test_pcb_m2_constraints.py pcb_cases/test_pcb_m2_translate.py -q` | 43 passed |
| `pytest cases/ -q` | 102 passed / 25 skipped（零回归） |
| `check_no_secrets` 五面 | 0 命中 |
| 母本 `PCB2.epcb2` sha256 | 仍 `15e6c230…` 未变（未触碰） |
| EDA 会话 | 生成板打开会话已 `closed`（无 alive 泄漏） |

---

## 6. 已知边界 / 未验证

- **placement-only**：无走线、无过孔、无铺铜 → R1/R2 skip、R5 无违规；「布通率 / DRC 前后 / DFM 前后」的真实对比在 M4 官方自动布线后才有（P5/P6/P7/P10）。本文件不把 R5 pass 当布线结论。
- **器件库**：U2/U3 符号与 U1/U2/U3 封装为 inline 自绘（管脚按数据手册，封装尺寸为常用近似），非官方库器件；不声称可制造性（M5 制造证据另做）。
- **R4 为简化拓扑判定**（M1 定义）：「sense 引脚与电流路径同网」视为在焊盘处短接；after 用独立采样网满足该规则，**不等于**完成了真实开尔文布线的几何验证（需 M4 布线后在铜层核对）。
- **before/after 的「唯一变量」口径**：两版共用一个生成器与同一器件定义函数，差异仅为去耦摆放位置与采样接法（after 多 R2/R3/C3 与 2 条采样网），不是「同一网表两次摆放」；如实记录。
- `build.js` 会忽略声明板宽高按摆放自动定板框（2810×1565 mil，占 2 层 FR4 常规尺寸内）。
- 本板 2 层，`rules/pcb-rules.ina199.json` 的 R5 用 FR4 **2 层** 1oz 阈值 3.94 mil（与母本 4 层的 3.54 mil 不同，按板材档位取）。
- 板况摘要里的 `NC` 网是 `autoNC` 生成的未用引脚网（ATtiny85 PB4），不参与约束校验（LLM 约束只用真实功能网）。

---

## 7. 复现

```bash
cd schematic-revision-skill
# 1) 生成 before / after（离线；只摆放不布线）
node scripts/build_ina199_demo.js --variant before --out .work/m3/ina199_before --force
node scripts/build_ina199_demo.js --variant after  --out .work/m3/ina199_after  --force
# 2) 结构校验
node scripts/validate.js --dir .work/m3/ina199_before --json
node scripts/validate.js --dir .work/m3/ina199_after  --json
# 3) 审查（板级规则）与 DFM
node scripts/pcb_review.js --pcb .work/m3/ina199_before/pcb/PCB1.epcb2 --rules rules/pcb-rules.ina199.json
node scripts/pcb_review.js --pcb .work/m3/ina199_after/pcb/PCB1.epcb2  --rules rules/pcb-rules.ina199.json
node scripts/dfm_check.js --pcb .work/m3/ina199_after/pcb/PCB1.epcb2 \
     --standards rules/jlc-dfm-standards.json --material FR4 --thickness 1.6 --smt-standard economy
# 4) 无头打开（需要 EDA 客户端）
lceda-pro.exe open --path <abs>/.work/m3/ina199_after/ina199_demo.eprj3 --headless true
lceda-pro.exe invoke --session <sid> --code-file scripts/pcb_review_invoke.js
lceda-pro.exe session close --session <sid> --destroy true

pytest pcb_cases/test_pcb_m3_board.py -q   # 7 passed
```
