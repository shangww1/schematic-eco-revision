# 原理图 + PCB 双阶段改版 Skill

## 触发

用户说"把原理图某模块聚拢/重排/优化布局，其它别动"、"检查改版有没有改坏电气连接"、"生成改版后的可核验工程"时使用本 Skill。

## 输入

- 自然语言改版意图（如"聚拢 I²C 模块，其它别动"）。
- 真实工程：skill 自带示例 `esp32-s31.eprj3` 或用户提供的 `.eprj3`（复制到 `.work/` 操作，不改原件）。
- 基线网表与图元快照（`fixtures/baseline/` 下，仅用于单元测试）。

## 铁律（不可违反）

1. **从母本重置工作副本**：每轮真实运行前用 `workspace.reset_workspace()` 从只读母本
   （`EPRJ3_PRISTINE_DIR`）重建工作副本（`EPRJ3_WORKSPACE`）。带历史状态跑会污染
   "before"，让 diff=0 变成在已损坏工程上自证。
2. **先快照，后改动**：任何改动前由真实 CLI 导出基线网表。
3. **电气等价**：真实 before/after 成员级 diff≠0 即回滚，不落盘。**离线模拟的 diff=0 不构成证据。**
4. **写后必读回**：保存后重新由 CLI 导出网表比对，不能只看 `save()` 的布尔返回。
5. **原理图连通性是几何的**：引脚靠坐标与导线重合连接。单独移动有引脚元件会脱线；安全布局改动必须连同导线一起搬移，或使用网络标签。无引脚图元（如 LCD1）可作为 netlist-equivalent 布局载波。
6. **负对照是硬门**：必须做一次真实可逆改动并证明 diff≠0，否则说明 diff 是循环论证。
7. **落盘以磁盘指纹为准**：headless `save()` 可能假成功，目录式 `.eprj3` 的双向同步还会在
   mutate 阶段提前写盘，导致 `preSave→postSave` 窗口为空。权威判据是 **postSave 工作副本与只读母本的
   sha256 差异**（`differsFromPristine` 的 changed/added/removed 任一非空），见 `disk_persistence.json`
   与 `agent.py` 的 `authoritativeRule`；`preSave→postSave` 差异只作旁证。不满足即 `IN-MEMORY-ONLY`。
8. **离线夹具只用于单元测试**：不得作为真实 EDA 联调证据。
9. **密钥只进环境变量**：`DEEPSEEK_API_KEY` / `KIMI_API_KEY` / `ZHIPU_API_KEY` / `MINIMAX_API_KEY` 等绝不写入项目文件或证据。
10. **不依赖先进模型能力**：本项目面向通用模型，禁止要求结构化输出、reasoning_effort 调档、tool calling 等只有顶尖模型才有的能力；参数不兼容时走 `chat()` 的自动降级阶梯（上限 4 步，记入证据 `adaptations`）。
11. **不替人做选型决策**：只把用户已定的设计意图编译成受约束变更；拓扑与型号由用户给定，`want` 须含「型号+规格+封装」，缺型号或搜库无法核验时 REJECT，不自行"挑一颗能搜到的"。

## 工作流（真实 CLI）

0. `RESET` → `workspace.reset_workspace(EPRJ3_PRISTINE_DIR, EPRJ3_WORKSPACE)`，并记录母本指纹。
1. `DOCTOR` → 检查 bridge 连接与版本（要求 v4.1.70+）。
2. `OPEN` → `lceda-pro open --path <.eprj3 索引> --headless true` 取 sessionId。
3. `EXPORT_BEFORE` → `invoke --code-file scripts/export_netlist.js`（逐页打开并等待就绪，`getNetlistFile('eco_probe','JLCEDA')`）。
4. `COMPILE_INTENT` → `compile_intent()` LLM-first（OpenAI 兼容，provider 可切换：DeepSeek / 火山方舟 / 通义 / Kimi / 智谱，或任意兼容端点）+ 契约校验 + 确定性兜底；运行时断言 locked_nets/scope_refs 均来自真实网表。
5. `NEGATIVE_CONTROL` → `scripts/mutate_designator.js` 真实改位号 → 导出 → 必须 diff≠0 且 can_save=False → 回退 → diff=0。
6. `APPLY` → `scripts/mutate_layout.js` 做安全布局改动（默认 LCD1；有引脚元件仅作危险探针）→ 导出 → diff=0 + stub 通过。
7. `SAVE_AND_VERIFY` → `scripts/save_and_probe.js` + 磁盘指纹比对（`evidence/disk_persistence.json`）→ 再导出读回 → readback 哈希一致。
8. `DRC_AND_STRUCTURE` → `scripts/drc_probe.js` + `scripts/validate.js --dir <工程> --json`（已随仓库分发）；按"不得新增错误"判定。
9. `CLOSE` → `session close --session <id> --destroy true`，并确认无 alive 会话泄漏。

## 输出

- 改版后的 `.eprj3` 工程（在嘉立创 EDA 专业版可编辑）。
- 证据包：`evidence/` 下真实网表、负对照、危险探针、护栏汇总、闭环报告、LLM 调用留证。

## 验证

```bash
# 离线/跳过真实门
pytest cases/ -q

# 全部真实门（路径全部走环境变量，无个人绝对路径；<EDA_EXE>/<PRISTINE>/<WORKSPACE> 为占位符，按需替换为实际路径）
export LCEDA_PRO_EXE="<EDA_EXE>"
export EPRJ3_PRISTINE_DIR="/path/to/examples/esp32-s31"
export EPRJ3_WORKSPACE="$PWD/.work/eprj3/esp32-s31"
export DEEPSEEK_API_KEY="..."          # 只从环境变量读取
# 或切换 provider：LLM_PROVIDER=kimi|zhipu|minimax|ark + 对应 *_API_KEY/*_MODEL
# 或从 models.json 注入：python scripts/load_models_env.py --provider glm-5.3 -- pytest cases/ -q
RUN_REAL_CLI=1 RUN_REAL_LLM=1 pytest cases/ -q

# 多模型实测（每个 model id 独立工作副本 + 独立证据目录）
RUN_REAL_CLI=1 RUN_REAL_LLM=1 pytest cases/test_multi_model_loop.py -q      # 聚合网关
RUN_REAL_CLI=1 RUN_REAL_LLM=1 pytest cases/test_official_providers.py -k real_cli -q  # 官方网关直连

# 密钥泄漏硬门
pytest cases/test_no_secrets.py -q
```
真实门未启用时 skip 记 BLOCKED，不得用离线结果冒充。

## 已知限制

- 边界：不做拓扑与芯片选型决策；器件必须由真实商城搜库（`batchSearchDevices` / `getByLcscIds`）核验，搜不到即 REJECT。搜库结构化字段不含电压/容值/精度/库存/价格。
- Mode B（ECO）已实现并通过真实闭环：`replace` 同站替换保持位号与 Unique ID，引脚映射由代码按真实引脚名求解。**边界是同封装替料**——容差为「引脚号集合一致 + 符号体宽/高偏差各 ≤5%」，跨封装换型会被 `REPLACE_REJECTED`；引脚方向实测全为 `Undefined`，故按引脚名语义判定，不声称电气类型匹配。用例：`eco_cases/test_eco_guards.py`（离线 21 例）+ `eco_cases/test_real_cli_eco.py`（真实门，`RUN_REAL_CLI_ECO=1`）。
- 多模型：8 个 model id 已完成真实闭环 —— 4 家厂商官方网关直连（DeepSeek / Kimi / 智谱 / MiniMax）+ 方舟聚合网关 4 个 model id。口径：按独立厂商官方网关计 4、按 model id 计 8，聚合网关 model id 不与厂商网关混算。逐条记录见 `evidence/cross_model.md`。
- 刻意选用非最先进型号：验证目标是"通用模型能否被护栏接住"，不依赖先进能力。
- 示例工程自带 DRC/结构基线问题，门禁口径为"不得新增错误"。
- 需嘉立创 EDA 专业版 v4.1.70+ 做真实联调；本机实测 4.1.128.eafc08c8。


---

## PCB 阶段工作流（P1–P10）

> 与原理图共用同一套护栏哲学：**模型只出约束、不出坐标**；Agent 编译成受约束的工程变更并落地、逐项留证。
> 详细判据见 `ACCEPTANCE.md` 的 P 段与 `evidence/pcb/M4_FINDINGS.md`。

1. `BOARD_SUMMARY` → `pcb_board_summary.js --pcb <.epcb2> --rules <rules>`（离线；网表/层/位号/焊盘点数 + `net_classes`/`diff_pairs`）
2. `COMPILE_CONSTRAINTS` → `pcb_constraints.generate_constraints()`：LLM 只产出 schema 合规的约束（出现坐标/路径字段即拒）+ 板况护栏 + 负对照 16/16
3. `TRANSLATE` → `pcb_translate.translate()`：约束 → `engineConfig`（`classes`/`skipNets` 等）；`keepouts` 只进 `prologue_ops` 标 `deferred_unverified`
4. `OPEN` + `beginCommandGroup` → `scripts/pcb_autoroute_invoke.js`（渲染侧 action：begin/start/status/cancel/commit/rollback/undo/save/readback）
5. `POLL` → `getAutoJobStatus` 轮询到终态；`partial=true` **不 commit** 直接进 ROLLBACK
6. `COMMIT` + `SAVE` + `VERIFY_DISK` → 磁盘指纹稳定且语义指纹 tracks 增加（在线 readback 只作交叉记录，非硬门）
7. `REVIEW` → `pcb_reviewer.run_review`（R1–R5）+ `run_drc_full --mode routed`（P6 同口径）+ 25 项 DFM（P10）
8. `ROLLBACK` → 失败或 `force_rollback=True` 时：**字节级恢复**（关闭会话后用 before 副本覆盖，sha256 + 语义指纹双相等）；命令组 `rollbackCommandGroup` 仅作辅助（实测残 2 条线）
9. `MFG_EXPORT` → `scripts/pcb_mfg_invoke.js`（gerber/bom/pnp/layers/vias/netlist）+ `scripts/pcb_mfg_offline.js`（过孔/THT/层事实）
10. `MFG_VERIFY` → `pcb_mfg_validate.evaluate_all`（L1 网表在线==离线 + 位号三方一致；L2 Gerber 层↔启用层，G04 Layer 头+扩展名双查；L3 跨 .drl 去重后 PTH 孔数==过孔+THT、逐孔径；L4 BOM/PnP 位号/数量/封装/坐标）；负对照 13/13

```bash
pytest pcb_cases/ -q                                    # 离线 128 passed / 14 skipped
RUN_REAL_CLI_PCB=1 pytest pcb_cases/ -q                 # 真实 EDA 门
RUN_REAL_LLM_PCB=1 pytest pcb_cases/test_pcb_m4_constraints.py -q  # 真实 LLM 约束链
```

### PCB 已知限制（不虚标）
- 关键信号布线，不做全板；GND 平面/自动铺铜未落地（D006=1 保留）；布通率是**下界**（铺铜不参与连通）。
- `priority`/`layer_dirs`/`gap` 效果未实测；`keepouts` Region API 未落地；`pairClasses/extraPairs` 在 INA199 上未启用。
- P6 为 `offline-parse` 逐码+严重度门禁（error 拦、warn 只记录）；DFM 为移植阈值自算，官方 `PCB_Dfm.getDfmAvailability()` 探测返回 `NOT_PRIVATE`（仅私有化构建可用，`evidence/pcb/Q6/online_dfm_crosscheck.json`），故无在线交叉。
- PCB 约束链多模型：deepseek-flash / kimi-k3.1-pro / glm-5.3 同一 intent 均 1 次通过、等价 props；intent 枚举度 1.0（强提示，不宣称泛化，见 `evidence/pcb/M4/multimodel/summary.json`）。
- P7 另有真实失败自动回滚证据（收紧 R5 min_track=20mil → P6 guard_failed → ROLLBACK，`forced=false`；回滚后 `eda_readback.json` 重开读回 lines=0）。
- P7 由 `force_rollback=True` 注入取证；恢复后 sha/semantic 双相等，但命令组路径残 2 条线。
- M5 制造数据只做离线解析校验，未实际下单/打板；L3 只比孔数+孔径，未逐孔比坐标；L2 期望层规则按 2 层板（含空层 GBO/无底层钢网 GBP）标定，4 层/NPTH 未验证；`getNetlist()` 返回 JSON 字符串、`pad.hole` 是对象（`hole.width`）。

### 官方面向 Agent 的接入方式（本项目选型）
CLI 直连（`lceda-pro open/invoke/session close`，已用）为核心；MCP server / Run API Gateway / `easyeda-api` Skill 只写文档、不进核心（多一层依赖、破坏证据链，详见总计划 §2.5）。
