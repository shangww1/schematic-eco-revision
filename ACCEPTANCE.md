# 目标验收表

> 逐项对应立项目标与评审"对照立项目标逐项核验"的要求。证据文件在 `evidence/`。
> 状态区分：**已验证（本轮）**=有真实 CLI/LLM 证据；**单元测试**=仅离线逻辑验证；**下一轮**=本轮未实现；**未实测**=不得宣称。

| 编号 | 目标 | 量化验收 | 证据文件 | 状态 |
|---|---|---|---|---|
| G1 | 电气等价 | 真实 CLI 改版前后成员级 diff=0（`layoutDiff.equivalent=true`）；before/after 均为 176 网 / 759 端 | `evidence/real_loop_report.json`（`netlistStats`）、`evidence/netlist_before.json`、`evidence/netlist_after_layout.json` | 已验证（本轮） |
| G2 | 正交走线 | 100% wire 满足 dx=0 或 dy=0（离线护栏） | `evidence/logs/reject.log` | 单元测试 |
| G3 | 端点保持 | 改版后 `check_stub_integrity.passed=true`，无端点丢失 | `evidence/guard_real_path.json` | 已验证（本轮） |
| G4 | 写后读回 | 保存后重新导出网表，读回哈希与改版后一致（176 网 / 759 端） | `evidence/guard_real_path.json`、`evidence/netlist_readback.json` | 已验证（本轮） |
| G5 | 落盘安全 | 负对照 diff≠0 时 can_save=False；危险布局 ROLLBACK（79→4 引脚） | `evidence/negative_control.json`、`evidence/layout_hazard_probe.json` | 已验证（本轮） |
| G6 | 意图约束 | LLM 输出结构化契约；虚构网络/位号被拒；断言在真实路径执行 | `evidence/llm_call.json`、`evidence/guard_real_path.json` | 已验证（本轮） |
| G7 | 端到端可编辑 | `validate.js` 与 DRC **不得新增错误**（基线问题如实记录，口径见下注） | `evidence/logs/cli_validate_structure*.json`、`evidence/logs/cli_drc*.json`、`evidence/real_loop_report.json` | 已验证（本轮） |
| G8 | 可复现 | `pytest cases/ -q` 全绿（真实用例按 env gate 运行或 skip 记 BLOCKED） | `pytest -q` 输出 | 单元测试 |
| G9 | 多模型 | ≥2 个 model id 驱动同一流程，全部通过案例 1–6 与真实闭环；含**厂商官方网关直连** | `evidence/cross_model.md`、`evidence/multimodel/*/real_loop_report.json` | 已验证（本轮，8 个 model id / 4 家官方网关） |
| G10 | 受控电气变更（ECO） | 器件重选+引脚重映射，引脚映射逐脚落到实测网表 | `evidence/eco/*/eco_guards.json` | 已验证（本轮，C47 100nF→1µF 同封装替料） |
| G11 | ECO 记录逐项核验 | 实测网表 diff 与 ECO 计划变更一一对应 | `evidence/eco/*/eco_guards.json` | 已验证（本轮，176 网/759 端零变化，`diff_match=true`） |
| G12 | BOM 联动 | bom_delta 与元件变更一致 | `evidence/eco/*/eco_contract_final.json` | 已验证（本轮，replace 记 1 出 1 进） |
| G13 | 真实 CLI 接入 | doctor / open headless / invoke 导出 / 可逆负对照 / 读回 / DRC / 结构校验 / session destroy 全流程 | `evidence/logs/cli_*.json`、`evidence/real_loop_report.json` | 已验证（本轮） |
| G14 | LLM 进核心链路 | 真实闭环 `intentSource=llm`；`llm_call.json` 为 `mode=llm/success=true`；无密钥泄漏 | `evidence/llm_call.json`、`cases/test_llm_client.py` | 已验证（本轮） |
| G15 | 落盘可核验 | `persisted=true` 且 `differsFromPristine` 非空（母本 sha256 差异） | `evidence/disk_persistence.json` | 已验证（本轮） |
| G16 | 工作区卫生 | 每轮从只读母本重置；复用污染副本必须被 `is_clean` 识别 | `evidence/real_loop_report.json`（`workspaceReset`）、`cases/test_workspace.py` | 已验证（本轮） |
| G17 | 生成能力探针 | 在 244 元件 / 176 网真实工程上新增 1 元件 + 1 导线 + 1 网络标签：新位号入网表、网络 176→177、既有网络 `removed=0`/`changed=0` | `evidence/generation/spike/spike_summary.json`、`probe_wire.json`、`netlist_{before,after}.json.gz` | **已验证（本轮）** |
| G18 | 子系统级增量生成 | 中文构想 → 器件拆解 → 系统库真实搜库（SHTC3 温湿度芯片，非 ADC 冒充）→ 副本内放置 → 三层护栏（锁定网全等 / 接入网按计划增员 / 新网自洽）+ 3 个负对照 + 非循环论证 + **契约与放置三方一致性交叉校验** + DRC 无新增 + `verdict=COMMIT` + `persisted=true`。实测：176 网不变、端点 759→763（+4 对应 4 个 attach）、DRC 新增 0 / 结构新增 0、after 与 readback 哈希相等；`resolve.json` / `gen_contract.verification` / `gen_placement.sch[0]` 三处均为 SHTC3 / C9900176667 / 5 脚，`crossCheck` 为空 | `evidence/generation/run/run-gen-5709308/run_loop_report.json`、`gen_contract.json`、`resolve_compiler.json`、`gen_guards_report.json`、`gen_placement.json`、`netlist_{before,after,readback}.json.gz`、`evidence/generation/existing_net_attach/summary_wire-only.json`、`evidence/generation/candidates/temp_humidity_resolve.json` | **已验证（本轮）** |

> **结构校验口径（消除 726 / 1106 矛盾）**：`validate.js` 逐条输出总数为 `structure.totalErrorCount`（本轮 1106）；
> `structure.dedupBaselineErrorCount`（726）是"规则+对象"去重后的基线集合，**只用于判定新增错误**。
> 两者不是同一口径，不能互相替代。DRC 同理由 `drc.baselineErrorCount` 与 `drc.newErrors` 分开记录。

> **G10–G12 口径（本轮实测边界，不夸大）**：
> 1. **`replace` 的真实语义是「同封装替料」，不是「跨封装换型」**。实测容差为三条硬规则：
>    引脚号集合完全一致、符号体宽度偏差 ≤5%、符号体高度偏差 ≤5%。测了 7 个 14 脚 IMU，
>    **没有一个**能同时满足后两条（如 QMI8658C 宽偏差 0%、高偏差 25%），故本轮案例
>    落在同封装无源件上（C47 100nF→1µF，均 0402 / 2 脚 / body 21×17）。
> 2. **G10 的「电气属性匹配」按引脚名语义判定，未声称电气类型匹配**。实测所有器件
>    `pins[].direction` 均为 `Undefined`（含三极管、电容、二极管、LDO），电气类型数据源
>    为空，因此判据是「引脚名语义 + 别名表（`rules/eco-pin-rule.json`）+ 对照实测网表核验落点」，
>    证据里逐行标 `basis: pin-name-semantic`。
> 3. **`replace` 保留走线**：实测替换后 176 网 / 759 端一字不变，定位脚网络归属不变，
>    因此同封装替料**不需要断线重接**，规避了「先断线再接线」的错连风险。
> 4. **身份保持**：`replace` 后 `primitiveId` 与位号均不变（`identityPreserved=true`），
>    优于会丢 Unique ID 的 `remove+add` 降级路径。
> 5. **型号/料号冲突即拒**：实测模型曾写 `new_part=CL05A105KA5NQNC`（1µF）却把料号写成
>    `C19702`（实为 10µF），搜库按料号精确查会静默换错料。已在 resolve 后加独立校验
>    `resolve_identity`，冲突一律 REJECT，不做「二选一碰运气」。

> **决策边界口径**：AI 仅执行"已想好方案 → 受约束变更"的编译与落地；拓扑结构与芯片/器件选型属人的决策，不在本项目的自动化范围内。G18 中的器件由用户给定型号，经真实商城搜库（`getByLcscIds` 料号精确 / `batchSearchDevices` 关键字）核验后才落地，**不是** AI 自主选型。ECO（Mode B）同理：换哪个型号由用户给定，AI 只做契约编译、引脚映射自动求解与落地核验。

> **G9 脚注（口径不叠加）**：上表 G9 的「8 个 model id / 4 家官方网关」专指**改版闭环**口径，计数不变。
> 另有两组**独立**的多模型证据，各自计数、**不并入上述 8 个**：
> - `cross_model.md` §1.4：G18 **生成闭环**，4 家厂商官方网关直连，4 个 model id；
> - `cross_model.md` §1.5：G18 生成闭环经**火山方舟 Code Plan** 聚合网关，4 个 model id
>   （`doubao-seed-2.1-pro` / `kimi-k3.1-pro` / `glm-5.4` / `minimax-m4.1`），四家均 `COMMIT`。
>
> 三组口径互不换算，也不得相加成「16 个模型」。`kimi-k3.1-pro` 在 §1.4 与 §1.5 各出现一次，
> 属**不同接入路径**，不合并为一条。

## PCB 独立验收段 P1–P10

> PCB 走独立 P 段，不与 G1–G18 混算。状态分档同前文：已验证 / 单元测试 / 下一轮 / 未实测。

| 编号 | 判据 | 证据 | 状态 |
|---|---|---|---|
| P1 | 审查器在 `PCB2.epcb2` 上产出可复现几何与规则结果（含 sha256） | `evidence/pcb/M1/review_before.json`、`geometry_before.json` | 已验证 |
| P2 | 负对照：故意错配必须被规则检出 | `evidence/pcb/M1/negative_control.json`（`allBlocked=true`） | 已验证 |
| P3 | LLM 约束 100% 过 schema + 护栏，出现坐标/路径即拒 | `evidence/pcb/M2/constraints.json`、`bad_constraints.json`（16/16）、`evidence/pcb/M4/multimodel/` | 已验证（PCB 约束链 3 家厂商 deepseek-flash / kimi-k3.1-pro / glm-5.3 均 1 次通过且 equiv=true；intent 网名枚举度 1.0，不宣称泛化） |
| P4 | 约束 → `engineConfig` 翻译正确 | `evidence/pcb/M2/translation.json`、`M4/constraints/translation.json` | 已验证 |
| P5 | 官方 `autoRouting` 跑通，布通率可量化 | `evidence/pcb/M4/run-*/commit/route_rate_after.json`（71.43% / 70.0%） | 已验证（4/7 网，非全板） |
| P6 | 布线后 DRC 违规数不增、网表一致（逐码 + 严重度门禁） | `drc_before/after.json`、`netlist_*.json`、`pcb_run_report.json` | 已验证（14→12 / 14→11） |
| P7 | 失败后 `.epcb2` 回到 before 指纹 | `rollback.json`、`disk_persistence.json`、`M4/failure_rollback/run-*/`（真实失败）、`M4/run-*/rollback/`（强制回滚） | 已验证（① 真实失败：收紧 R5 min_track=20mil → P6 guard_failed → 自动 ROLLBACK，`forced=false`、`sha_equal/semantic_equal=true`、回滚后另开会话读回 `eda_readback.json` ok、lines=0；② `force_rollback` 注入运行；命令组 rollback 路径残 2 条线，主路径=字节级恢复） |
| P8 | 制造数据最小集 + 四级一致性 L1–L4 | `evidence/pcb/M5/{manufacture_consistency.json,negative_control.json,manufacture/*}` + `M5_FINDINGS.md` | 已验证（4/4 PASS：L1 在线/离线网表 55 引脚相等；L2 Gerber 8 层+GDD 无缺/无空；L3 去重后 17 孔==9 过孔+8 THT，逐孔径一致；L4 位号 21 三方一致；负对照 13/13；未实际下单/打板） |
| P9 | `pytest cases/ -q` 零回归 | CI 输出（102 passed / 25 skipped） | 已验证 |
| P10 | DFM 硬门：25 项 before/after 结构化结果且违规不增 | `dfm_before.json` / `dfm_after.json`（25/25 success，0 违规）、`evidence/pcb/Q6/online_dfm_crosscheck.json` | 已验证（offline-parse；Q6 在线对照**已探测**：官方 `PCB_Dfm.getDfmAvailability()` 返回 `available=false / reason=NOT_PRIVATE`，属构建限制，离线口径维持并如实标注） |

## 验收方法

1. 离线案例由独立 pytest 文件驱动，命令见 README；真实 CLI/LLM 案例需 `RUN_REAL_CLI=1` / `RUN_REAL_LLM=1`，否则 skip 并标注 BLOCKED，**不得用离线结果冒充**。
2. 断言失败即判该目标未达成；证据文件由测试运行自动生成。
3. 负对照门是硬门：真实改动必须使 diff≠0；若 diff 仍为 0，说明循环论证未破，禁止宣称 G1/G5。
4. 危险布局探针必须被 ROLLBACK：本轮 U2 移动 200 单位后 79 个有线引脚只剩 4 个、176 网降到 173 网，证明护栏能识别"元件脱离导线"的真实电气破坏。
5. DRC/结构门禁采用相对基线口径：示例工程自带 `DIFFERENCEPAIRINPAIR`（1 条）与结构告警（逐条 1106 / 去重 726），只拦新增错误，不谎称绝对零错误。
6. 多模型验证使用**同一作品版本、同一组测试样例、同一条意图**（"把 I2C 相关器件聚拢，其它别动"），每个 model id 跑一次完整真实 CLI 闭环，通过标准为：`status=PASS`、`verdict=COMMIT`、`intentSource=llm`、`layoutDiff.equivalent=true`、负对照 `equivalent=false`、`diskEvidence.persisted=true`。
   本轮实测 **8 个 model id**，分两类接入：
   - **4 家厂商官方网关直连**：DeepSeek `deepseek-flash`、Kimi `kimi-k3.1-pro`、智谱 `glm-5.3`、MiniMax `MiniMax-M3.1-Flash`；
   - **1 个聚合网关**（火山方舟 Code Plan）下的 4 个 model id：`doubao-seed-2.1-pro` / `glm-5.4` / `kimi-k3.1-pro` / `minimax-m4`。
   **口径**：按独立厂商官方网关计 **4**，按 model id 计 **8**。聚合网关的 4 个 model id 单独列示，不与之混算。逐条实测记录见 `evidence/cross_model.md`。
7. 密钥只经环境变量注入（`DEEPSEEK_API_KEY` / `KIMI_API_KEY` / `ZHIPU_API_KEY` / `MINIMAX_API_KEY` / `ARK_API_KEY` 等），证据文件字段白名单脱敏。
   `scripts/check_no_secrets.py` 提供四层检测（精确 key / 滑段 / 格式正则含 `ve-` 与 `id.secret` / 高熵兜底），覆盖 worktree、tracked、history、evidence、stdin 五个扫描面；`cases/test_no_secrets.py` 作为硬门，0 命中。
8. 落盘结论以 `disk_persistence.json` 的 sha256 差异为准；`save()` 返回值与 `probeError` 均不作为依据。

