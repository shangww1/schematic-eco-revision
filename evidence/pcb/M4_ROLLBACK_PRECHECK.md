# M4 S1 回滚语义补测：命令组能否包住 `startAutoRouting`（rollback / undo 是否归零）

> 执行日期 **2026-12-16**；EDA 客户端 `4.1.128.eafc08c8`（`doctor.bridgeVersion`）。
> 对象：脚本生成的 INA199 after 板（`scripts/build_ina199_demo.js --variant after`，placement-only：21 件 / 55 焊盘 / 14 网 / 0 走线 / 0 过孔），每个变体一份独立工作副本（`.work/runs/pcb-m4-s1-<ts>/<variant>/ina199_after`）。
> 证据：`evidence/pcb/M4/rollback_probe.json`；CLI 日志 `evidence/pcb/M4/logs/rb*.json`。
> 执行体：`scripts/pcb_autoroute_invoke.js`（渲染侧，无 require）；测试 `pcb_cases/test_pcb_m4_real.py::test_s1_rollback_semantics_probe`（gate `RUN_REAL_CLI_PCB=1`，本次 1 passed，201 s）。
> 口径：只记录实测；未观测到的不声称。

---

## 1. 为什么要补测

- S0 探针 5 只测了「手画一条线（`pcb_PrimitiveLine.create`）」的命令组语义：commit 之后 `rollbackCommandGroup` 报 `CONFLICT`；**commit 后 `undoLastCommandGroup` 能否撤销未测**。
- 自动布线作业是否受命令组包裹、能否被 rollback / undo 撤销，**从未实测**（S0 探针 6 只测了 classes / skipNets 生效）。
- 这是 P7（回滚有效）的设计根基：M4 计划 §1 要求先答「① 不 commit 直接 rollback → 在线 lines 归零？② commit 后 undo → 归零？③ 都不行 → 记录「命令组路径不可用」」。

## 2. 探针设计

- **首跑参数（计划 §4）**：`optimization: 2`（ULTRA_FAST）、`existingPrimitiveMode: "remove"`、
  `engineConfig: { classes: [{name:"M4_KEY", nets:["ADC_IN","INA_OUT","SENSE_IN_N","SENSE_IN_P"], width:8, priority:50}], skipNets: 其余 10 网（3V3, GND, I2C_SCL, I2C_SDA, LED_A, LED_DRV, LOAD_5V, NC, RESET, VBUS_5V） }`。
  **不传** `layers` / `pairClasses` / `extraPairs` / `gap`。
- **5 个变体**（每个独立工作副本 + 独立会话；`readback` 用 `pcb_PrimitiveLine/Via/Pad.getAllPrimitiveId()` + `pcb_PrimitiveLine.getAll()` 做 (net,width) 直方）：

| 变体 | 调用方式 | 序列 |
|---|---|---|
| `wrap_control` | 单 invoke | start → poll → 回读（**基线**：布线确实产生走线） |
| `wrap_rollback` | 单 invoke | beginCommandGroup → start → poll → 回读 → **rollbackCommandGroup** → 回读 |
| `wrap_commitUndo` | 单 invoke | begin → start → poll → 回读 → **commitCommandGroup** → 回读 → **undoLastCommandGroup** → 回读 |
| `cross_rollback` | 跨 invoke（编排器式） | begin / start / status 轮询 / 回读 / rollback / 回读 |
| `cross_commitUndo` | 跨 invoke | begin / start / status 轮询 / 回读 / commit / 回读 / undo / 回读 |

- **复查 `followup.residue_check`**：rollback → 回读 → 等 2 s 再回读（排除异步竞态）→ 再调 `undoLastCommandGroup`（看残线是否在 undo 历史里）→ 回读。
- 单 invoke（wrap）与跨 invoke（cross）**两种调用方式都做**：确认「每个 invoke 都 `openDocument+activateDocument`」不会改变命令组语义。

## 3. 实测结果

### 3.1 布线本身（5 个变体 + 复查全部一致）

| 项 | 值 |
|---|---|
| 作业 | `completed`，`progress: 100`，`partial: false`（启动后 1.5–2.2 s 即完成；单 invoke 内轮询 2 次、跨 invoke 轮询 1 次） |
| 在线回读（布线后） | **30 条线 / 2 个过孔**；byNet：`ADC_IN` 5、`INA_OUT` 6、`SENSE_IN_N` 8、`SENSE_IN_P` 11（线宽均 8 mil） |
| 未参与布线的网 | 其余 10 网 0 条线（skipNets 生效） |
| 作业日志末尾 | `已写回：过孔 2、导线 33、新建铺铜 0、重建铺铜 0`；`极速引擎布线完成` |

> 如实注记：作业日志记「导线 33」，在线回读 `pcb_PrimitiveLine.getAll()` 为 **30** 条（差 3 条，原因**未查明**，不作解释；S4 以落盘 `.epcb2` 的离线几何为准，也在 S4 里核对这个差值）。

### 3.2 回滚 / 撤销

| 变体 | rollback / commit / undo 返回值 | 布线后 | 回滚/撤销后 |
|---|---|---|---|
| `wrap_rollback` | `rollbackCommandGroup` → `true` | 30 线 / 2 过孔 | **2 线 / 0 过孔**（ADC_IN 1、INA_OUT 1） |
| `wrap_commitUndo` | `commitCommandGroup` → `true`；`undoLastCommandGroup` → `true` | 30 线 / 2 过孔（commit 后不变） | **2 线 / 0 过孔**（ADC_IN 1、INA_OUT 1） |
| `cross_rollback` | `rollbackCommandGroup` → `true` | 30 线 / 2 过孔 | **2 线 / 0 过孔**（ADC_IN 1、INA_OUT 1） |
| `cross_commitUndo` | `commitCommandGroup` → `true`；`undoLastCommandGroup` → `true` | 30 线 / 2 过孔（commit 后不变） | **2 线 / 0 过孔**（ADC_IN 1、INA_OUT 1） |

### 3.3 残线复查（`followup.residue_check`）

| 步骤 | 结果 |
|---|---|
| rollback 后立即回读 | 2 线（ADC_IN 1、INA_OUT 1，均 8 mil）/ 0 过孔 |
| **等 2 s** 再回读 | **仍是 2 线**（排除「undo 异步未完成」的竞态解释） |
| 再调 `undoLastCommandGroup` | 抛 `SYS_ApiError [NOTHING_TO_UNDO] 没有可撤销的历史记录` |
| 再调后回读 | 仍 2 线 |

→ 残线是**留在板上但不在 undo 历史里的孤儿图元**，`rollbackCommandGroup` / `undoLastCommandGroup` 都清不掉。

## 4. 结论（回答 3 个问题）

| # | 问题 | 结论 |
|---|---|---|
| 1 | 命令组能否包住 `startAutoRouting`？ | **不完整**：`beginCommandGroup` → `startAutoRouting` 被接受、作业 `completed`、`rollbackCommandGroup` 返回 `true`，但**回滚不彻底**（30 → 2 条线，vias 2 → 0） |
| 2 | 不 commit 直接 rollback → 在线 lines 归零？ | **否**（残留 2 条线：ADC_IN 1 条、INA_OUT 1 条） |
| 3 | commit 后 `undoLastCommandGroup` 是否可撤销？ | **否**（可调用、返回 `true`、同样回滚到 2 条线；残线不在 undo 历史里，再 undo 报 `NOTHING_TO_UNDO`） |

**判定（按计划 §1 的预设退路）：命令组路径对自动布线「不完整可用」** → S3/S4 的 P7 回滚**以字节级恢复为主路径**，命令组 rollback/undo 只能作辅助（不能单独作为 P7 达标依据）。

## 5. 对 S3 / S4 设计的影响（必须遵守）

1. **P7 回滚主路径 = 字节级恢复**：S4 运行前把 `.epcb2` 复制为 `before.epcb2`（记录 sha256）；需要回滚时，关闭会话后**用 before 副本字节覆盖** → 判据：**字节 sha256 == before**（同时语义指纹 == before）。计划 §1 / §6 已授权该退路，FINDINGS 须如实写「命令组路径不完整」。
2. **不得**在回滚后 `save()`：S0 探针 5 已证 `save()` 无改动也重写磁盘（sha 变）。回滚后如需落盘核验，以副本覆盖后的 sha 为准。
3. 编排器仍按 12 步保留 `beginCommandGroup` / `commitCommandGroup`（成功路径：仅 `completed` 才 commit；`partial===true` 不 commit）——但**一旦任一 P 判据 fail 或状态异常 → 不依赖 rollbackCommandGroup 归零，直接走字节级恢复**。
4. `cross_*` 与 `wrap_*` 结果一致 → 编排器**跨 invoke** 的调用方式（begin / start / status / commit / rollback / undo 各自独立 invoke、每次都 `openDocument+activateDocument`）不影响命令组与作业语义，S3 可放心用跨 invoke 编排。
5. `readback` 口径（`pcb_PrimitiveLine.getAll()` 等）与离线 `drc.pcbGeometry` 的差异（33 vs 30）待 S4 落盘后核对，不在 S1 下结论。

## 6. 复现

```bash
cd schematic-revision-skill
export LCEDA_PRO_EXE="<EDA_EXE>"
export RUN_REAL_CLI_PCB=1
pytest pcb_cases/test_pcb_m4_real.py -q   # 约 3.5 分钟；写 evidence/pcb/M4/rollback_probe.json + logs/rb*.json
```
