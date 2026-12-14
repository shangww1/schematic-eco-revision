# 原理图工程改版 Skill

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
