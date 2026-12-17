# M4 结论：接官方自动布线（P5 / P6 / P7 + P10 after）

> 执行日期 **2026-12-16 ~ 12-17**；EDA 客户端 `4.1.128.eafc08c8`；LLM `deepseek-flash`（deepseek 通道，`scripts/load_models_env.py`）。
> 对象：脚本生成的 **INA199 after 板**（`.work/m3/ina199_after/pcb/PCB1.epcb2`，sha256 `30936ec5…`，21 件 / 55 焊盘 / 14 网 / 2 层，placement-only）。每轮运行前复制到独立工作副本（`.work/runs/...`），源板只读。
> 母本 PCB2 **不跑**自动布线，只作审查器基准（用户拍板）。
> 证据：`evidence/pcb/M4/`（`pairclass_probe.json`、`rollback_probe.json`、`constraints/`、`run-20261216-234456/`、`round2/`）+ `M4_PRECHECK.md` / `M4_ROLLBACK_PRECHECK.md`；CLI 日志 `evidence/pcb/M4/logs/`。
> 口径：**未实测一律标 unverified**；「已验证」只指证据文件里有的结果。

---

## 0. 判定汇总（P5 / P6 / P7 / P10）

| 判据 | 状态 | 证据 | 关键数字（两轮同表） |
|---|---|---|---|
| **P5** 官方 `autoRouting` 在 INA199 板上跑通、布通率可量化 | **PASS** | `run-20261216-234456/commit/route_rate_after.json`、`round2/run-20261217-000046/commit/route_rate_after.json` | 第一轮（4 网）**71.43 %**（5/7）；第二轮（7 网）**70.0 %**（14/20）；作业均 `completed / progress 100 / partial false` |
| **P6** 布线后 DRC 违规数不增、网表一致 | **PASS** | `drc_before/after.json`、`netlist_before/after.json`（两轮 `commit/` 目录） | 焊盘级网表 digest 两轮均相等（成员级 diff=0）；DRC 同口径 before 14 → after **12**（R1）/ **11**（R2）；无新增 error 类违规（R2 新增 D012 warn 1 条，见 §6.3） |
| **P7** 失败后 `.epcb2` 回到 before 指纹（回滚有效） | **PASS** | `M4/failure_rollback/run-20261217-151157/{failure_rollback_report.json,eda_readback.json}`（真实失败）、`run-20261216-234456/rollback/rollback.json`、`round2/.../rollback/rollback.json`（强制回滚） | ① 真实失败：收紧 R5 `min_track_mil=20` → D002=28 → P6 `guard_failed` → 自动 ROLLBACK（`forced=false`），`sha_equal/semantic_equal=true`，回滚后另开会话读回 `eda_readback.json` ok、lines=0；② `force_rollback=True` 注入运行同样 `rollback_ok=true`；恢复后 tracks=0 |
| **P10**（DFM 硬门）25 项结构化 DFM before/after，违规不增 | **PASS** | `dfm_before.json` / `dfm_after.json`（两轮） | 两轮均 `total 25 / success 25 / warning 0 / error 0 / skip 0`；`config = FR4 / 1.6 mm / economy` 由代码写入证据；tier=`offline-parse` |

**结论**：M4 的 4 个 P 判据在 INA199 板上全部达标（真实 EDA + 真实 LLM）。**P7 两路取证**：① 真实失败——收紧 R5 `min_track=20mil` 触发 P6 `guard_failed` → 自动 ROLLBACK（`forced=false`，`sha_equal/semantic_equal=true`，回滚后读回 lines=0）；② `force_rollback=True` 注入运行。**命令组 rollback/undo 不完整**（S1 实测残 2 条线），回滚主路径为字节级恢复（见 §2、§8）。

---

## 1. 交付物

| 文件 | 说明 |
|---|---|
| `src/pcb_orchestrator.py`（新） | 编排（LOAD→PROPS→BEFORE→OPEN→GROUP→START→POLL→COMMIT→SAVE→VERIFY_DISK→REVIEW→EVAL→ROLLBACK/COMMIT→EVIDENCE）+ 4 个 `evaluate_p5/p6/p7/p10` + `negative_control()`（10 条：9 条必拦 + 1 条 warn 应放行，`allBlocked=true` / `allAsExpected=true`）+ `verify_disk` / `restore_from_copy` + `run_drc_full`（同口径 DRC） + `eda_readback_verify`（D1 回滚读回旁证） |
| `scripts/pcb_autoroute_invoke.js`（新） | 渲染侧执行体（无 require），action：`begin/start/status/cancel/commit/rollback/undo/save/readback/wrap` |
| `scripts/pcb_route_rate.js` + `scripts/lib/pcb_route_rate.js`（新） | 布通率：并查集按 pad/track/via 铜皮接触判连通；`required=Σ(pads−1)`、`routed=Σ(pads−components)` |
| `scripts/pcb_pad_netlist.js` + `scripts/lib/pcb_pad_netlist.js`（新） | 焊盘级网表 `(ref,num,net,layer)` + digest；**语义指纹**（几何规范化排序后 sha256） |
| `scripts/pcb_drc_full.js`（新） | 全量 DRC 明细（`--mode routed` 同口径比较用） |
| `scripts/lib/drc.js`（修） | **测量缺陷修订**（§7）：D001 精确几何、D009 `minDrill 11.81`、D012 忽略 <1 mil 微段 |
| `pcb_cases/test_pcb_m4_offline.py`（新，29 用例） | S2 度量器 + S3 编排器（FakeBridge 状态机全分支、判据正负对照、证据 schema） |
| `pcb_cases/test_pcb_m4_constraints.py`（新，10 用例 = 8 离线 + 2 真实 LLM gate） | INA199 板况 + 约束链（4 网与 7 网两套）+ 等价校验 + canonical 一致性 |
| `pcb_cases/test_pcb_m4_real.py`（新，3 用例，gate `RUN_REAL_CLI_PCB=1`） | S1 回滚语义探针、S4 首跑（4 网）、S4 第二轮（7 网），均 commit + 强制回滚双运行 |
| 证据 | `evidence/pcb/M4/constraints/`（首轮约束链 6 文件）、`evidence/pcb/M4/run-20261216-234456/`（首跑 `commit/`+`rollback/`+`s4_report.json`）、`evidence/pcb/M4/round2/`（`constraints/` 6 文件 + `run-20261217-000046/` + `round2_report.json`）、`evidence/pcb/M4/rollback_probe.json`、`evidence/pcb/M4_ROLLBACK_PRECHECK.md` |
| 修改 | `evidence/pcb/M3/board_summary_{before,after}.json` 用现版脚本重生成（补 `net_classes`/`diff_pairs`/`counts.declared_nets`）；`scripts/lib/drc.js` 修订后 M1 证据重生成（`M1_FINDINGS.md` §6.1 已记，`test_pcb_m1_review.py` 数字已同步） |
| 评审 Phase A–E 增补（2026-12-17） | `scripts/lib/drc.js`（P6 逐码门禁相关：`pad.hole` 对象解析、焊盘镜像/旋转、过孔圆几何、D004 并查集）；`src/pcb_orchestrator.py`（`evaluate_p6` 逐码 + `levels`、`eda_readback_verify`、`_drop_tmp`）；`scripts/pcb_mfg_invoke.js` / `pcb_mfg_offline.js` / `pcb_online_dfm_probe.js`；`src/pcb_mfg.py` / `pcb_mfg_validate.py`；`pcb_cases/test_pcb_m4_real_failure_rollback.py` / `test_pcb_m4_q6_online_dfm.py` / `test_pcb_m5_mfg.py` / `test_pcb_m2_multi_model.py`；证据 `M4/failure_rollback/`、`M4/multimodel/`、`Q6/`、`M5/` |

---

## 2. S1 回滚语义探针（详见 `M4_ROLLBACK_PRECHECK.md`）

- 5 个变体（单 invoke `wrap_*` 与跨 invoke `cross_*` 各测 control / rollback / commitUndo）：布线后在线回读 **30 条线 / 2 过孔**（`ADC_IN 5、INA_OUT 6、SENSE_IN_N 8、SENSE_IN_P 11`，均 8 mil）。
- **`beginCommandGroup` 能包住 `startAutoRouting`，但撤不干净**：`rollbackCommandGroup` 返回 `true`、`commitCommandGroup`+`undoLastCommandGroup` 也返回 `true`，两者都是 **30 条 → 残 2 条**（`ADC_IN` 1 条、`INA_OUT` 1 条；过孔归零）。
- 复查：等 2 s 仍残 2 条（非异步竞态）；再调 `undoLastCommandGroup` 抛 `NOTHING_TO_UNDO`（残线不在 undo 历史里）。
- **判定**：命令组路径对自动布线**不完整可用** → **P7 主路径 = 字节级恢复**（运行前存 `before.epcb2` 副本，失败/强制回滚时关会话后覆盖，判据 = 字节 sha256 == before，且语义指纹 == before）；`rollbackCommandGroup` 只作辅助记录。
- 如实注记：作业日志记「导线 33」vs 在线回读 30，差 3 条原因未查明。

## 3. S2 离线度量器

- **布通率口径**（避免自证）：数据源为**离线解析磁盘 `.epcb2`**（`drc.pcbGeometry`），**不用**作业自述的 `progress`/`partial` 当布通率；同网 pad/track/via 按铜皮几何接触（线段–焊盘矩形 / 线段相交 / 过孔半径）并查集合并，只数含焊盘的连通分量。**铺铜（FILL/POURED 多边形）不参与**连通判定 → 有铺铜的板 rate 是**下界**；INA199 无铺铜，口径精确。
- 校验：placement-only 板 4 关键网 `required=7 / routed=0 / rate=0`；合成正对照（补一条连通线 → 1；3 焊盘只连 2 个 → 0.5；过孔跨层 → 1）；母本 PCB2 可算（792 焊盘 / 2263 走线 / 436 过孔 / 176 网，rate=0.3497 下界，两次运行逐字一致）。
- **焊盘级网表**：`(ref,num,net,layer)` 排序 + sha256 digest（INA199：55 焊盘 / 14 网，digest `ef5a3dbf…`）；改一个焊盘网名 → digest 变。
- **语义指纹**：对记录顺序、1e-5 浮点尾差不敏感；对增删改走线 / 0.01 级移动 / 板框变化敏感（S0 探针 5：`save()` 无改动也重写磁盘 → P7 不能只用字节 sha）。

## 4. S3 编排器 + 护栏

- 状态机：`LOAD→PROPS→BEFORE→OPEN→GROUP→START→POLL→(CANCEL)→COMMIT→SAVE→VERIFY_DISK→REVIEW→EVAL→(ROLLBACK|COMMIT|ABORTED)→EVIDENCE`；每步写 `states`，`pcb_run_report.json` 含 `P5/P6/P7/P10/verdict/states` + `MANIFEST.sha256.json`。
- 错误分支（逐条落证据）：`activated=false` → `ABORTED`（不启动）；`start threw` / 轮询超时（`cancel` + `geometryDiscarded`）/ `state≠completed` / **`partial=true`（不 commit）** / commit 失败 / save 失败 / 未落盘 → `ROLLBACK`；判据失败 → `ROLLBACK`。
- 四个判据返回值风格 `{P5:{passed,detail}}`；**负对照 10 条**：9 条必拦 + 1 条 warn 应放行（`NC_P6_warn_not_blocking`，`expectedBlock=false`）；必拦项覆盖 P5（rate=0 / partial=true / state=failed）、P6（网表改 / DRC 增 / **D004 降幅掩盖 D001 error 新增** `NC_P6_masked_increase`）、P7（未回滚指纹 / 未执行）、P10（DFM 违规增）；`allBlocked=true / allAsExpected=true`。
- 同口径 DRC：before 板 0 走线时 `drc.runDrc` 默认 auto→placed-only（跳过 D004/D006），与 after 不可比 → 编排器统一用 `pcb_drc_full.js --mode routed`（before 用 `placed_only=False`）。
- 离线单测 29 条（S2 9 + S3 20），全部合成/临时副本，不碰 EDA。

## 5. S4a 约束链（INA199，真实 LLM）

- 板况重生成：`net_classes=[]`、`diff_pairs=[]`、`counts.declared_nets=14`（after）/ 12（before）、`min_trace_width_mil=3.94`（`--board-id ina199_demo --rules rules/pcb-rules.ina199.json`）。
- 第一轮（4 网）：`deepseek-flash` **1 次通过**（1483 ms，1847 tokens）；`net_classes`: `CURRENT_SENSE` = `ADC_IN/INA_OUT/SENSE_IN_P/SENSE_IN_N`，`width_mil=8`、`priority=50`；`skip_nets` 恰为其余 10 网；`existing_copper=remove`、`optimization=ultra_fast`；**无** `diff_pairs/keepouts/layer_dirs`；三层校验 0 错；负对照 16/16。`equiv=true`、`fallback=false`。
- 第二轮（7 网）：**1 次通过**（1357 ms，1771 tokens）；类名 `critical`，7 网 = 4 关键网 + `3V3/I2C_SDA/I2C_SCL`，`width_mil=8`、`priority=50`；`skip_nets` 恰为其余 7 网（含 `GND`）。`equiv=true`、`fallback=false`。
- 如实注记：测试期间有一次 LLM 第 1 轮擅自加了 `diff_pairs/keepouts/layer_dirs`，触发第 2 轮收紧后才等价通过（LLM 非确定）；canonical 证据以最后一次运行为准（两轮均第 1 轮通过）。

## 6. S4 首跑与第二轮（官方 `autoRouting`）

参数（两轮同）：`optimization: 2`（ULTRA_FAST）、`existingPrimitiveMode: "remove"`、`engineConfig: { classes: [1 个类], skipNets: 其余网 }`；**不传** `layers`/`pairClasses`/`extraPairs`/`gap`（未实测项不污染）。

### 6.1 布通率（离线几何，route_rate_after.json）

| 轮次 | 关键网 | required | routed | 布通率 | 逐网（routed/required） |
|---|---|---|---|---|---|
| 第一轮 `run-20261216-234456` | ADC_IN, INA_OUT, SENSE_IN_P, SENSE_IN_N | 7 | 5 | **0.7143** | ADC_IN 1/2、INA_OUT 0/1、SENSE_IN_N 2/2、SENSE_IN_P 2/2 |
| 第二轮 `round2/run-20261217-000046` | 上 4 + 3V3, I2C_SDA, I2C_SCL | 20 | 14 | **0.70** | 3V3 **5/9**、ADC_IN 1/2、I2C_SCL 2/2、I2C_SDA 2/2、INA_OUT 0/1、SENSE_IN_N 2/2、SENSE_IN_P 2/2 |

- 两轮作业均 `completed / progress 100 / partial false`（commit 运行 `verdict=COMMIT`），commit 运行约 38–40 s（含离线 before/after 审查）。
- **为什么停在 7 网、不再扩全板**：扩到 7 网后布通率基本不变（71.4 % → 70.0 %），`ADC_IN`、`INA_OUT` 两轮结果**完全相同**（局部摆放/几何卡点，非网数问题）；剩余 7 网里 GND 占 13 焊盘且本板无铺铜（R2 因此 skip），全板布 GND 不是常规回流做法、只会拉低数字；且计划 §7 已把「全板布线」列为本轮 out of scope。
- 上轮结论中「4 网已跑通」需更正口径：**完全布通的只有 SENSE_IN_P / SENSE_IN_N 两网**，ADC_IN 只连 1/2、INA_OUT 0/1。

### 6.2 P6：网表 + DRC（after 对比）

| 轮次 | 焊盘级网表 digest | DRC before → after（routed 同口径） | 说明 |
|---|---|---|---|
| 第一轮 | 相等（`netlistEqual=true`） | 14 → **12**（`D004 13→11`；`D006 1→1`） | D004 = 未完全布通网数；D001/D002/D009/D010/D012 均 0 |
| 第二轮 | 相等（`netlistEqual=true`） | 14 → **11**（`D004 13→9`；`D012 0→1`；`D006 1→1`） | 新增 **D012 warn 1 条**：`I2C_SDA bends 22° at (1848.43, 624.02) on layer 1 — min 45°`（折角告警，非 error，不阻断） |

> P6 判据 2026-12-17 升级（评审采纳）：`evaluate_p6` 由「总数不增」改为**逐码 + 严重度**门禁——只拦 `level=error` 的新增（如 D004 降幅掩盖 D001 新增仍拦），warn 默认只记录（D012 折角不拦）。用 M4 `.epcb2.gz` 快照离线重跑后两轮均 `blockingDelta={}`，PASS 结论不变；`NC_P6_masked_increase` 硬负对照证明新门禁有效（见 `M1_FINDINGS.md` §6.2）。

### 6.3 P10：DFM 25 项

两轮 before / after 均 `total 25 / success 25 / warning 0 / error 0 / skip 0`（0 违规，不增）；`config={material:"FR4", thickness_mm:1.6, smtStandard:"economy"}` 由代码写入证据，`tier=offline-parse`。

### 6.4 P7：回滚运行（真实失败 + 强制回滚）

**6.4.1 强制回滚运行（`force_rollback=True`）**

| 轮次 | verdict | rollback.json | 恢复后 |
|---|---|---|---|
| 第一轮 | `ROLLBACK`（forced=true，trigger=`forced`） | `method="byte-level restore"`、`performed=true`、`rollback_ok=true`、`sha_equal=true`、`semantic_equal=true` | 工作副本 sha == before（`30936ec5…`），tracks 归 0 |
| 第二轮 | 同上 | 同上 | 同上 |

**6.4.2 真实失败自动回滚（D2，收紧规则 → 护栏拦下）**

`M4/failure_rollback/run-20261217-151157/`（`failure_rollback_report.json` / `rollback.json` / `eda_readback.json`）：

| 项 | 值 |
|---|---|
| 触发方式 | 复制 INA199 规则，把 R5 `min_track_mil` 从 3.94 调到 **20 mil**（约束线宽 8 mil）→ 布线后 `drc_after.counts = {D002: 28, D004: 11, D006: 1}` |
| 护栏判定 | P5 PASS、**P6 FAIL**（`D002` 新增）→ `reason = guard_failed` → 自动 ROLLBACK（`trigger=guard_failed`、`forced=false`） |
| 恢复 | `method="byte-level restore"`、`performed=true`、`rollback_ok=true`、`sha_equal=true`、`semantic_equal=true`；工作副本 sha 回到 before（`30936ec5…`） |
| 读回旁证 | `eda_readback.json`：`attempted=true, ok=true, counts={lines:0, vias:0, pads:55, nets:14}`（另开会话重开读回） |
| 会话/源板 | 无泄漏会话；源板 sha 未变 |
| 性质 | **收紧规则注入的真实护栏失败**，非自然 DRC 违规（见 §8 第 2、9 条） |

> 离线单测另有 FakeBridge 覆盖 `partial` / 超时 / `start_failed` / `guard_failed` 等分支（`pcb_cases/test_pcb_m4_offline.py`）。

### 6.5 落盘核验（`disk_persistence.json`）

| 轮次 | before tracks → after tracks | stable | persisted | 交叉核对（只记录，不作硬门） |
|---|---|---|---|---|
| 第一轮 | 0 → 28（vias 2） | true | true | `onlineLines=30` vs `offlineTracks=28`（job log 记「导线 33」） |
| 第二轮 | 0 → 88（vias 9） | true | true | `onlineLines=95` vs `offlineTracks=88`（job log 记「导线 97」） |

> 三个计数（job log / 在线回读 / 离线解析）不一致，**原因未查明**，如实记录、不作解释；`persisted` 硬门是「磁盘稳定 + 语义指纹 tracks 增加」，未把在线计数当硬门。
>
> 2026-12-17 复核（评审追问）：离线解析只统计 `LINE` 记录为 track，在线回读 `pcb_PrimitiveLine.getAll()` 还含 `ARC`/`POLY` 等图元 → 口径差异是**可能原因之一，但未逐段比对证实**；按诚实口径仍标「原因未查明」。`INA_OUT` 两轮 `routed=0/1` 属局部摆放/几何卡点（同板 SENSE 两网 100%），无证据归因于 ARC 或焊盘旋转。

---

## 7. 本轮发现并修订的测量缺陷（`scripts/lib/drc.js`，2026-12-16）

M4 首次真实布线后离线 DRC 报「24 条新违规」，逐条复核发现三处测量缺陷并修复（另一位执行者完成，证据 `M1_FINDINGS.md` §6.1）：

| 项 | 旧实现问题 | 修订 | 对 PCB2 母本的影响 |
|---|---|---|---|
| **D001 铜间距** | 用线段**外接矩形 bbox** 算 rect 间距，45° 斜线 bbox 远大于真实铜皮 → 误报 | 精确几何：track–track 用线段距离 − 两线宽/2；track–pad 用线段到矩形距离 − 线宽/2；pad–pad 不变 | R5 口径 D001 2748 → **243**；DEFAULTS 口径 4823 → **2605**（2026-12-17 再修） |
| **D009 钻径** | `minDrill: 12` mil ≠ 0.30 mm（11.811 mil）→ 0.3 mm 标准过孔被误报（实际遇到 2 个） | `minDrill` 改 **11.81** | PCB2 无 D009（无影响） |
| **D012 折角** | 0.35 mil 焊盘旁微段与 45° 段相接算出 44.84° < 45° → 误报 | 折角检查忽略 < 1 mil 微段 | PCB2 无 D012（无影响） |

- 受影响的 M1 证据已重生成（`review_before.json` / `geometry_before.json` / `threshold_calibration.json` / `negative_control.json`）并同步 `test_pcb_m1_review.py` 数字。
- P6 口径对齐：`drc_before/after` 统一按 routed 规则集（0 走线的 before 板也评 D004/D006），用 `scripts/pcb_drc_full.js --mode routed`。

---

## 8. 已知边界 / 未验证（不虚标）

1. **命令组 rollback/undo 不完整**（S1）：会残留 2 条线且不在 undo 历史里；P7 主路径是字节级恢复（已通过），命令组只作辅助记录。
2. **P7 已补真实失败自动回滚**（2026-12-17，评审 D2）：`pcb_cases/test_pcb_m4_real_failure_rollback.py` 用**收紧的 R5 规则**（`min_track_mil=20`）触发 `guard_failed` → 自动 ROLLBACK（`forced=false`、`sha_equal/semantic_equal=true`、回滚后另开会话读回 `eda_readback.json` lines=0）；**该失败属「收紧规则注入的真实护栏失败」，不是自然产生的 DRC 违规**。`force_rollback=True` 注入运行仍保留作对照；自然违规触发未做。
3. **在线回读 / 离线解析 / 作业日志计数不一致**（30/28/33；95/88/97）原因未查明。
4. **布通率是下界**：铺铜不参与连通判定；INA199 无铺铜故精确，有铺铜的板（如母本 PCB2）偏低。
5. **未实测项**：`priority` / `layer_dirs` 效果；`gap`（M4 前置探针未见差异）；`pairClasses` / `extraPairs` 在 INA199 上未验证（两轮都未启用）；`keepouts` 未落地（`prologue_ops` 标 `deferred_unverified`，Region API 未实测）。
6. **Q6 已探测（2026-12-17）**：新增 `scripts/pcb_online_dfm_probe.js` 直连官方 pro-api `PCB_Dfm.getDfmAvailability()` → 返回 `{available:false, reason:"NOT_PRIVATE", buildType:"unknown"}`（pro-api 文档：DFM 仅私有化构建可用）；证据 `evidence/pcb/Q6/online_dfm_crosscheck.json`（`verdict=skipped_not_private_build`），离线 25 项维持 `tier=offline-parse` 并如实标注。
7. **未做**：全板布线（GND 等 7 网仍 skip）；母本 PCB2 自动布线（只作审查器基准）；自动铺铜（D006=1 保留）；演示视频（M7）。**M5 制造证据已完成**（2026-12-17，L1–L4 4/4 PASS）→ 见 `evidence/pcb/M5_FINDINGS.md`。
8. 实测仅一块板（INA199 after，55 焊盘级别小板）：结论外推到其他板/更大板**未验证**。
9. **口径声明（防误读）**：
   - P7 的「真实失败」= 收紧规则（R5 `min_track_mil=20`）触发 `guard_failed` 的护栏失败，属**规则注入**，不是自然 DRC 违规；
   - PCB 约束链多模型补测的 intent 网名枚举度 **1.0**（14/14 全列出），只能证明多模型可跑通，**不宣称弱意图泛化**（见 `M4/multimodel/summary.json` 的 `knownLimitation`）；
   - Q6 只有「官方 `PCB_Dfm.getDfmAvailability()` 返回 `NOT_PRIVATE`」的探测结论，**无在线对照结果**；离线 25 项 DFM 仍为 `offline-parse` 自算。

---

## 9. 回归 / 合规（2026-12-17 实测）

- `pytest pcb_cases/ -q`：**132 passed / 17 skipped**（含 M5 制造 11 离线 + 2 在线 gate、真实失败回滚、Q6 DFM 探测、多模型 2 离线 + 1 在线；2026-12-17 评审 Phase A–E 后实测）。
- `pytest cases/ -q`：**104 passed / 25 skipped**（含 PCB 文档/数字守卫 2 条）。
- `python -B scripts/check_no_secrets.py --scope {worktree,tracked,evidence,history}`：四 scope **0 命中**。
- 母本 `.work/probe-persist` sha256 前缀 `15e6c230` 未变；源板 `.work/m3/ina199_after` sha `30936ec5…` 未变（每轮只用副本）。
- EDA 会话：`s4_report.json` `sessions.aliveAfter=0`。

## 10. 复现

```bash
cd schematic-revision-skill
export LCEDA_PRO_EXE="<EDA_EXE>"          # 本机 lceda-pro 可执行文件（路径只走环境变量，不写进仓库）

# 离线（不需要 EDA）
pytest pcb_cases/test_pcb_m4_offline.py -q          # S2+S3，29 条
pytest pcb_cases/test_pcb_m4_constraints.py -q      # 8 离线 + canonical 一致性（gate 跑完后）

# 真实 LLM 约束链（写 canonical evidence/pcb/M4/{constraints,round2/constraints}/）
python scripts/load_models_env.py --provider deepseek-flash -- \
  env RUN_REAL_LLM_PCB=1 python -m pytest pcb_cases/test_pcb_m4_constraints.py -q

# 真实 EDA（S1 探针 + S4 两轮）
RUN_REAL_CLI_PCB=1 pytest pcb_cases/test_pcb_m4_real.py -q

# 真实失败自动回滚（D2，收紧 R5 min_track=20mil → guard_failed）
RUN_REAL_CLI_PCB=1 pytest pcb_cases/test_pcb_m4_real_failure_rollback.py -q

# Q6 在线 DFM 可用性探测（官方 PCB_Dfm → NOT_PRIVATE）
RUN_REAL_CLI_PCB=1 pytest pcb_cases/test_pcb_m4_q6_online_dfm.py -q

# M5 制造数据导出 + L1–L4（P8）
RUN_REAL_CLI_PCB=1 pytest pcb_cases/test_pcb_m5_mfg.py::test_real_m5_manufacture_export -q

# Phase E 多模型（需 models.json 配置；deepseek-flash / kimi-k3.1-pro / glm-5.3）
RUN_REAL_LLM_PCB=1 pytest pcb_cases/test_pcb_m2_multi_model.py -q
```
