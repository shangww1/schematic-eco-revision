# PCB S0 探针结论（范围定型）

> 执行日期 **2026-12-14**（原计划 D1 = 12-17 起；EDA 客户端提前就绪，故提前执行，时间线如实记录）。
> 探针对象：`.work/probe-persist`（esp32-s31 只读母本，PCB `PCB2.epcb2`，sha256 `15e6c230a1b6f3ef…`，探查前后一致）。
> EDA 客户端：`4.1.128.eafc08c8`（`doctor.bridgeVersion`）。
> 证据：`evidence/pcb/S0/probe{1..8}_*.json` + `env.json` + `logs/`。
> 口径：**未实测的不写「已验证」**；判定为 No 的如实标注，并写清退路。

---

## 1. 判定表（8 项全部有结论）

| # | 探针 | 判定 | 实测要点 | 对后续的影响 |
|---|---|---|---|---|
| 1 | `openDocument` + 激活后 `startAutoRouting` 可调用？ | **Yes** | `openDocument`→`waitForDocumentReady`→`activateDocument` 全 true；`startAutoRouting({optimization:2, engineConfig:{}})` 返回 `jobId=fe-auto-mxnf9qtv-y2bvgd`，`cancelAutoJob` 返回 true；母本 sha 不变。**补充**：未 `openDocument` 直接调也返回 `jobId`（未抛 `DOCUMENT_NOT_ACTIVE`）——「激活前置」在本机没有强制体现 | M4 作业模型可做 |
| 2 | `jobId` 是否跨 invoke 存活？ | **Yes** | 同一 session 内 start（invoke #1）→ status（invoke #2）`found=true`；轮询 60s：`state=running`, `progress=20` 未完成 → 由 cancel 收尾 | 作业模型成立；但**全板 ULTRA_FAST 60s 只到 20%** → M4 需分批/只布关键网，或延长轮询（每次 invoke 独立 openDocument 还额外耗时间） |
| 3 | `getDfmAvailability()` 的 `buildType` / `reason` | 取证：`available=false` / `reason=NOT_PRIVATE` / `buildType=unknown` | 与静态核实一致（非私有化构建入口拒绝） | 仅存档；DFM 能力继续走官方开源扩展（硬门 P10 不变） |
| 4 | `pcbGeometry` 能否解析 `FILL` / `POURED` 记录字段？ | **No（drc.js 不给多边形）**；但**自写解析可成立 → R2 可行（需自写）** | `pcbGeometry` 的 `pours` 15 条，**只有 `{net, layer}` 两个键**（无 points/path）；`FILL` 626 / `POUR` 15 / `POURED` 23（23 个 `pourFill` 都有 `path` 数值坐标，152 层）；`POURED` 自身无 `layerId/netName`，靠 id `[\"POURED\",\"<pourId>\"]` 关联 POUR：**15 匹配 / 8 不匹配**。另：`outline=false`——drc.js 只认 `polyType==='BOARD_OUTLINE'`，本板板框在 layerId **11**（Board Outline Layer）的 `POLY` 里（14 条，`polyType=NORMAL`） | M1 的 R2 需**自写** FILL/POURED/POUR 多边形解析（`geom.js` 无面积原语，也要补）；板框识别需按层 id 11 而非 polyType（否则 D 系列会误报 outline 缺失）；8 个孤立 POURED 需单独处理（可能无 POUR 对应） |
| 5 | `save()` 落盘语义（mtime/size/sha 是否变） | **以磁盘 sha 为准**；`save()` 无改动也会重写；`mutate` 不 save 不落盘；**`commitCommandGroup` 之后 `rollbackCommandGroup` 报 CONFLICT** | ① 打开后无改动 `save()` → sha 0.01s 内变（`15e6…`→`d2ff…`），`saveResult=true`；② `mutate`（命令组+`pcb_PrimitiveLine.create`+commit，线数 2263→2264）后不 save → 磁盘 sha 不变；③ 再 `save()` → sha 变 `e984…`（立即）；④ `rollbackCommandGroup(groupId)` → `SYS_ApiError [CONFLICT] 命令组 … 已关闭，不能重复操作` | 落盘核验=「磁盘 sha（或内容）变化」**不能**用「sha 变了」单独判定（无改动 save 也会变）；P7 回滚**必须在 commit 前**做 `rollbackCommandGroup`，commit 后只能 `undoLastCommandGroup` 或 before 副本字节恢复（M4 设计按此走） |
| 6 | `engineConfig` 的 `classes` / `pairClasses` / `skipNets` 是否生效 | **Yes（classes 宽度 + skipNets 实测生效）** | 目标网 `$3N142`：宽 `{10:1}` → `{20:3}`（设 `width:20`）；`skipNets` 其余网后总线数 `2263→27`；3.4 次轮询（1.9s→6.8s→11.6s）`completed, progress=100, partial=false` | 约束翻译（P4）可用：线宽/网络类/跳过网都被引擎接受；`pairClasses` 未单独实测（本轮板无差分对配置）→ 标「部分验证」 |
| 7 | 脚本能否造出可用的板（**最小可行性**） | **No（API 建板路径不成立）** | `dmt_Project.createProject(name,…)` → 返回 uuid 成功（工程 `s0_build_probe` 的确存在）；但 `openProject(uuid)` 返回 false；`dmt_Board.createBoard()` 与 `dmt_Pcb.createPcb()` 均为 `typeof function` 但调用返回 `undefined`（无抛错）；`createBoard` 官方 `visibility: beta`。裸编辑器与已打开工作副本两种上下文结果一致 | M3 不能靠「云端/API 新建工程+建板」；**备选方案**（M3 开工时再试，本轮未测）：① 在只读母本/模板副本内做板级改动；② 直接按 eprj3 格式写文件（`scripts/lib/*` 生成器 + `lceda-pro format validate`）；③ 若都不行 → 退「模板板副本」路径并在文档标「未验证」 |
| 8 | Gerber / Excellon 能否被自写解析器读取 | **Yes** | `getGerberFile('S0_GERBER', false, undefined, undefined, {metallicDrillingInformation:true, nonMetallicDrillingInformation:true, drillTable:true, flyingProbeTestingFile:false})` → `File{name:'S0_GERBER', size:619517, type:'application/zip'}`；zip 解出 **17 项**：13 Gerber 层（GTL/GBL/GTO/GBO/GTS/GBS/GTP/GBP…）+ 3 个 DRL（`Drill_PTH_Through.DRL`、`Drill_NPTH_Through.DRL`、`Drill_PTH_Through_Via.DRL`）；Excellon 含 `M48`、`T01C0.30500`、`X…Y…` 坐标行 | P8 的 L2（层映射）与 L3（钻孔数）可行：可直接 zipfile+文本解析，不需要 EDA 接口 |

---

## 2. 复核口径

- 母本 `PCB2.epcb2` 探针前后 sha256 一致（`15e6c230a1b6f3ef…`）→ 所有改动都在 `.work/runs/pcb-s0-*` 工作副本里。
- 所有 CLI 会话（`session list`）为 `closed`，无 alive 泄漏；日志经 `redact.py` 脱敏（`<EDA_EXE>` / `<REPO>`）。
- 离线回归未受影响：`pytest cases/ -q` = 102 passed / 25 skipped（未改 `cases/`）；`pytest pcb_cases/ -q`（未设 `RUN_REAL_CLI_PCB`）= 4 passed / 6 skipped；`eco_cases/` = 21 passed / 1 skipped。
- 探针 4 的 `drc.js` 观察（`outline=false` / 无多边形）不是本轮要修的代码 —— 记录为 M1 的输入，**未改** `scripts/lib/drc.js`。

---

## 3. 对 M1–M4 的直接影响（范围定型）

| 里程碑 | 受影响的点 | 结论 |
|---|---|---|
| **M1 审查器（R1–R5）** | R2 需要多边形面积/覆盖率：drc.js 的 `pcbGeometry` 不含，**自写解析可行**（探针 4）；板框按层 11 识别；`DRC` 的 `outline` 判据需要修（本轮未改） | R2 保留（自写解析，非 drc.js 现成）；R1/R3/R4/R5 不受影响 |
| **M2 约束链** | `engineConfig` 的 `classes`/`skipNets` 生效（探针 6）；`pairClasses` 未单独实测 | P4 翻译可做；`pairClasses` 标「部分验证」 |
| **M3 案例板** | API 建板不成立（探针 7） | 改走备选（模板副本 / 直接生成 .eprj3 文件 + `format validate`），M3 开工前先验证备选；失败则退「模板板副本」并如实标「未验证」 |
| **M4 官方布线** | 作业模型成立（探针 1、2）；全板 ULTRA_FAST 慢（60s→20%）；回滚必须在 commit 前或 before 副本恢复（探针 5） | M4 用 `startAutoRouting` + 多次短 invoke 轮询；**只布关键网**（分网/`skipNets`）；回滚 = commit 前 `rollbackCommandGroup` + before 副本双保险 |

---

## 4. 未验证 / 不在本轮

- `pairClasses` / `extraPairs` 生效性（本板无差分对配置，未单测）→ 「未验证」。
- `undoLastCommandGroup` 在 commit 后能否撤销（探针 5 只测到 rollback CONFLICT）→ 待 M4 补测。
- 脚本直接写 `.eprj3` 文件是否被 EDA 正常打开（探针 7 备选）→ 待 M3。
- 耗时/体积：Gerber zip 619,517 bytes 已可读；未做 L2/L3 全量一致性校验（那是 M5）。

---

## 5. 复现

```bash
export LCEDA_PRO_EXE="<EDA_EXE>"
export EPRJ3_PRISTINE_DIR="<PRISTINE>"        # .work/probe-persist（只读）
export RUN_REAL_CLI_PCB=1

pytest pcb_cases/ -q                    # 4 passed / 6 skipped（离线）
pytest pcb_cases/test_pcb_s0_real.py -q # 需 EDA 在线：探针 1/2/3/5/6/7/8
pytest pcb_cases/test_pcb_s0_offline.py -q  # 探针 4（离线）
```

> 注：探针 1 的「未激活也返回 jobId」属于实测现象，不代表官方推荐用法；M4 仍按「open → waitForDocumentReady → activate → startAutoRouting」执行。
