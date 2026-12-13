# 多模型验证记录

> 验证规则：同一作品版本、同一组测试样例（`cases/` 1–6 + 真实 CLI 闭环）、同一条意图
> 「把 I2C 相关器件聚拢，其它别动」。只统计**实测通过**的 model id，本文件不含推测数据。
>
> **接入前提（用户明确）**：本项目刻意选用**非最先进**的通用型号，因为看重普及性与兼容性。
> 因此验证目标不是"最强模型能做什么"，而是"**通用模型能不能被护栏接住**"。

## 1. 实测结论

### 1.1 厂商官方网关直连（4 家）

| model id | 厂商 | 真实闭环 | 电气等价 | 意图编译 | 负对照 | 落盘 | LLM 耗时 | 证据目录 |
|---|---|---|---|---|---|---|---|---|
| `deepseek-flash` | DeepSeek | PASS / COMMIT（176 网 / 759 端） | ✅ | `mode=llm` | PASS | ✅ | 见 `latency_ms` | `evidence/llm_call.json`、`evidence/real_loop_report.json` |
| `kimi-k3.1-pro` | 月之暗面 | PASS / COMMIT（176 网） | ✅ | `mode=llm`（含 1 次温度适配） | PASS | ✅ | 25005 ms | `evidence/multimodel/kimi_kimi-k3.1-pro/` |
| `glm-5.3` | 智谱 | PASS / COMMIT（176 网） | ✅ | `mode=llm` | PASS | ✅ | 15777 ms | `evidence/multimodel/zhipu_glm-5.3/` |
| `MiniMax-M3.1-Flash` | MiniMax | PASS / COMMIT（176 网） | ✅ | `mode=llm` | PASS | ✅ | 16629 ms | `evidence/multimodel/minimax_MiniMax-M3.1-Flash/` |

### 1.2 聚合网关（火山方舟 Code Plan，4 个 model id）

| model id | 真实闭环 | 电气等价 | 意图编译 | 负对照 | 落盘 | LLM 耗时 | 证据目录 |
|---|---|---|---|---|---|---|---|
| `doubao-seed-2.1-pro` | PASS / COMMIT（176 网） | ✅ | `mode=llm` | PASS | ✅ | 77468 ms | `evidence/multimodel/ark_doubao-seed-2.1-pro/` |
| `glm-5.4` | PASS / COMMIT（176 网） | ✅ | `mode=llm` | PASS | ✅ | 28139 ms | `evidence/multimodel/ark_glm-5.4/` |
| `kimi-k3.1-pro` | PASS / COMMIT（176 网） | ✅ | `mode=llm` | PASS | ✅ | 29196 ms | `evidence/multimodel/ark_kimi-k3.1-pro/` |
| `minimax-m4` | PASS / COMMIT（176 网） | ✅ | `mode=llm` | PASS | ✅ | 42093 ms | `evidence/multimodel/ark_minimax-m4/` |

### 1.3 合计与口径

**8 个 model id 完整闭环通过。**

| 计法 | 数量 | 说明 |
|---|---|---|
| 按独立厂商官方网关 | **4** | DeepSeek / 月之暗面 / 智谱 / MiniMax，各自官方域名直连 |
| 按 model id | **8** | 上述 4 个 + 火山方舟聚合网关下的 4 个 |
| 聚合网关数 | 1 | 火山方舟 Code Plan，其 4 个 model id **单独列示，不并入厂商网关计数** |

> 本节口径与 `ACCEPTANCE.md` G9 一致：聚合网关的 model id 不与独立厂商网关混算。

### 1.4 G18 生成闭环（LLM 自主编译契约 → 真实落库 → 四门全过）

与 §1.1 的**改版闭环**（Mode A，人给意图、AI 出布局决策）不同，本节是**生成闭环**
（Mode G18）：模型从一句话意图出发，自主写出 `gen/1` 契约（器件 / 引脚连接 / 位号），
经真实搜库、引脚名映射、位号分配后落库，再由四门（A1/A2/B/C）判定能否提交。

统一意图（含引脚级连接，体现"拓扑由人定、AI 只负责落地"）：

> 加一路 SHTC3 I2C 温湿度传感器：VDD 接 IMU_3V3、SCL 接 IMU_SCL、SDA 接 IMU_SDA、VSS 接 GND、EP 接 GND

| model id | 厂商 | verdict | intentSource | 选型方式 | 四门 | LLM 耗时 | 证据目录 |
|---|---|---|---|---|---|---|---|
| `deepseek-flash` | DeepSeek | **COMMIT** | `llm` | `free`（首轮真实搜库命中） | A1/A2/B/C 全 true | 5692 ms | `evidence/generation/run/run-gen-9214521/` |
| `kimi-k3.1-pro` | 月之暗面 | **COMMIT** | `llm` | `free` | A1/A2/B/C 全 true | 22658 ms | `evidence/generation/run/run-gen-8483882/` |
| `glm-5.3` | 智谱 | **COMMIT** | `llm` | `free` | A1/A2/B/C 全 true | 174289 ms | `evidence/generation/run/run-gen-8866369/` |
| `MiniMax-M3.1-Flash` | MiniMax | **COMMIT** | `llm` | `free` | A1/A2/B/C 全 true | 19668 ms | `evidence/generation/run/run-gen-8285674/` |

四家全部：`intentSource=llm`、`persisted=true`、`crossCheck=[]`、
器件落到 **`SHTC3` / `C9900176667` / 5 脚**（`pin1=VDD, pin2=SCL, pin3=SDA, pin4=VSS, pin5=EP`）。

> 注意 §1.3 的 **8 个 model id** 是改版闭环口径；本节 4 个 model id 是生成闭环口径，
> **两者不叠加**，各自独立计数。

### 1.5 G18 生成闭环（火山方舟 Code Plan，4 个 model id）

与 §1.4 **完全同口径**（同一句意图、同一组四门断言、同一份只读母本），仅把接入从
厂商官方网关换成 Code Plan 聚合网关：

- 端点：`https://ark.cn-beijing.volces.com/api/plan/v3/chat/completions`
  （标准端 `api/v3` 对 plan 作用域 key 返回 **401**，不可混用；`GET /models` 同样 401，
  型号可用性只能逐个 chat 探测）
- key 处理：仅经 `ARK_API_KEY` **进程环境变量**注入，不写 `models.json`、不写文件、
  不进证据；驱动脚本回执只给 `key_len`
- 型号选择：Code Plan 上每厂商取当前最新可用。实测 `doubao-seed-2.2` / `-2.2-pro` /
  `-3.0` / `-1.6` / `kimi-k4` / `glm-5.5` / `minimax-m5` 均返回 **404 `UnsupportedModel`**，
  故**豆包在 plan 上的最新就是 `doubao-seed-2.1-pro`**

| model id | resolved | verdict | intentSource | selectionMode | guards | crossCheck | finish_reason | LLM 耗时 | 证据目录 |
|---|---|---|---|---|---|---|---|---|---|
| `doubao-seed-2.1-pro` | `doubao-seed-2-1-pro-260915` | **COMMIT** | `llm` | `free` | A1/A2/B/C 全 true | `[]` | `stop` | 88776 ms | `evidence/generation/run/run-gen-2018778/` |
| `kimi-k3.1-pro` | `kimi-k3-1-pro-261024` | **COMMIT** | `llm` | `free` | A1/A2/B/C 全 true | `[]` | `stop` | 27889 ms | `evidence/generation/run/run-gen-2306476/` |
| `glm-5.4` | `glm-5-4-261123` | **COMMIT** | `llm` | `free` | A1/A2/B/C 全 true | `[]` | `stop` | 20607 ms | `evidence/generation/run/run-gen-2573848/` |
| `minimax-m4.1` | `minimax-m4` | **COMMIT** | `llm` | `free` | A1/A2/B/C 全 true | `[]` | `stop` | 37661 ms | `evidence/generation/run/run-gen-2788220/` |

四家全部：`persisted=true`、`afterHash==readbackHash`、器件落到
**`SHTC3` / `C9900176667` / 5 脚**，五脚连接全对（`pin1=VDD→IMU_3V3`、`pin2=SCL→IMU_SCL`、
`pin3=SDA→IMU_SDA`、`pin4=VSS→GND`、`pin5=EP→GND`）。

证据目录名不含模型 id（由测试自动生成），故每个目录内另存 `provider.json`
记录 `modelId` / `resolvedModel` / `endpoint`，便于反查；该文件**不含 key**。

> 口径：§1.3（改版闭环 8 个 model id）、§1.4（官方网关 4 个）、本节（Code Plan 4 个）
> **三者互不叠加**，各自独立计数。`kimi-k3.1-pro` 在 §1.4 与本节各出现一次，
> 属**不同接入路径**，不合并为一条。

## 2. 通过标准（逐项已核验）

| 检查项 | 判据 | 来源字段 |
|---|---|---|
| 真实闭环 | `status == "PASS"` | `real_loop_report.json` |
| 可提交 | `verdict == "COMMIT"` | 同上 |
| LLM 真实驱动 | `intentSource == "llm"`（fallback 不算通过） | 同上 |
| 电气等价 | `layoutDiff.equivalent == true` | 同上 |
| 落盘可核验 | `diskEvidence.persisted == true` | 同上 |
| 负对照破循环 | `negative_control.diff.equivalent == false` | `negative_control.json` |
| 端点保持 / 读回 | `guard_real_path.stub.passed` / `readback.passed` 均 true | `guard_real_path.json` |

## 3. 参数兼容性（实测踩到的真实差异，不是推测）

三家官方网关的模型全部是 `onlyReasoning: true` + `canDisableThinking: false`
（思考无法关闭，会占用 token 预算）。具体差异：

| model id | 实测差异 | 处理方式 |
|---|---|---|
| `kimi-k3.1-pro` | 拒绝 `temperature=0`，HTTP 400 `InvalidParameter` | **自动降级**把 temperature 改成 1（证据 `adaptations` 留痕） |
| `glm-5.3` | 官方只给 base URL（`/api/paas/v4`），照抄会 404；思考长度波动极大（实测 3.4k / 7.1k / 13.4k / 16.7k / 21.9k 字符） | 端点自动补 `/chat/completions`；测试内把预算抬到 16000 并开截断重试 |
| `MiniMax-M3.1-Flash` | 配置里是旧域名 `api.minimaxi.com`，实测**仍可用** | 以配置为准，不自动改；如需回退见 §6 |
| 三家共同 | `response_format=json_object` 支持情况不一 | 400 时自动删字段并改由 prompt 约束；契约校验强度不变 |

### 3.1 G18 生成闭环额外踩到的差异（本轮实测）

| model id | 实测差异 | 处理方式 |
|---|---|---|
| `glm-5.3` | **思考无法关闭**（HTTP 400 `code 1210`：「该模型始终思考，请使用 low/high/max」），单个闭环思考约 17 万 ms；默认 8000 预算下正文被思考挤空（`reasoning_chars=48693`、`content_len=2`） | 生成闭环用 `LLM_MAX_TOKENS=32000` + `LLM_TIMEOUT=300` 跑通；截断重试仍保留 |
| `MiniMax-M3.1-Flash` | 把 SHTC3 当成 **DFN-6**，多写 `ncPlan=[{pins:["NC"]}]`，而该器件实际只有 5 脚、无 NC 脚 | 语义修正：`ncPlan` 声明不存在的引脚属**无害冗余**（既不能悬空真实引脚，也无法掩盖悬空），丢弃并留痕；`attach` 同理情形仍是硬错误 |
| 四家 | 生成闭环要求模型自行给位号，但模型看不到母本已用位号（如写 `U9` 与母本冲突） | 由代码自动分配空闲位号并同步所有引用（记账而非拓扑决策），证据记 `ref_alloc` 步骤 |

#### 3.1.1 Code Plan 网关的额外差异（§1.5 实测）

| model id | 实测差异 | 处理方式 |
|---|---|---|
| `kimi-k3.1-pro` | **只接受 `temperature=1`**，传 0 直接 400 `InvalidParameter` | 驱动脚本对该模型显式置 `LLM_TEMPERATURE=1` |
| `minimax-m4.1` | **不支持 `response_format=json_object`**（400 `InvalidParameter`）；`m4.1` 与 `m4` 解析到同一实体 `minimax-m4` | 置 `LLM_NO_RESPONSE_FORMAT=1` 走 prompt 约束，契约校验强度不变 |
| `minimax-m4.1` | 把 SHTC3 当 DFN-6，`ncPlan` 同时声明 `["5","6"]`——而 `pin5=EP` 已被 `attach` 接到 GND，**声明与连接自相矛盾** | `pin_map` 丢弃不存在的 `"6"`；`"5"` 是真引脚保留为 NC 声明，B 门按实际落网判定，未放行任何悬空脚 |
| `glm-5.4` | 与官方网关的 `glm-5.3` **不同**：在 Code Plan 上**未见思考吃预算**（`reasoning_chars` 为空、20.6s 完成、默认 8000 预算足够） | 不抬预算、不开特殊开关，保持与其他三家同口径 |
| 四家共同 | 均把封装猜成 `DFN-6` 或 `DFN-4`，与实际 5 脚封装不符 | 不影响结果：器件一律由真实搜库决定，`want` 只作为检索意图 |
| 豆包 | plan 上型号带版本后缀，请求名 `doubao-seed-2.1-pro` → resolved `doubao-seed-2-1-pro-260915` | 证据记录 resolved 名，便于日后追版本 |

> 兼容性策略：**不要求模型具备先进能力**。不强制结构化输出、不猜 `reasoning_effort`
> （各家 supportedEfforts 不一致，猜值必 400）、不依赖 tool calling、不依赖超大上下文。

## 4. 复现命令

```bash
# 方式 A（推荐）：从 models.json 注入，密钥不经过 stdout
python scripts/load_models_env.py --provider kimi-k3.1-pro -- \
    pytest cases/test_official_providers.py::test_real_llm_official_smoke -q

# 方式 B：手工设环境变量
export LLM_PROVIDER=kimi
export KIMI_API_KEY="..."          # 只从环境变量读取
export KIMI_MODEL="kimi-k3.1-pro"

# 三级验证
RUN_REAL_LLM=1 pytest cases/test_official_providers.py -k real_llm -q        # L2 冒烟
RUN_REAL_CLI=1 RUN_REAL_LLM=1 pytest cases/test_official_providers.py -k real_cli -q   # L3 闭环

# 聚合网关回归
RUN_REAL_LLM=1 pytest cases/test_multi_model_loop.py::test_real_llm_multi_model_smoke -q

# G18 生成闭环（本节 §1.4）：换 LLM_MODEL_ID 即可复用同一套断言
EPRJ3_PRISTINE_DIR=<只读母本目录> LCEDA_PRO_EXE=<lceda-pro.exe> \
RUN_REAL_CLI=1 LLM_MODEL_ID=kimi-k3.1-pro LLM_TIMEOUT=300 \
    python <注入脚本>            # 注入脚本负责把 models.json 里的 key 塞进环境变量
# glm-5.3 额外需要：LLM_MAX_TOKENS=32000（思考无法关闭，会吃掉预算）
```

> 前置：嘉立创 EDA 专业版需处于运行状态（`doctor` 的 `connected=true`），
> 否则用例以 `CLI bridge unavailable` skip，而不是伪造通过。

## 5. 证据形态说明

8 个 model id 的构成为：**4 家厂商官方网关直连**（DeepSeek `deepseek-flash`、Kimi `kimi-k3.1-pro`、智谱 `glm-5.3`、MiniMax `MiniMax-M3.1-Flash`）+ 方舟聚合网关 4 个 model id，与 §1.3 及 `ACCEPTANCE.md` G9 口径一致。

证据目录形态：**全部 7 个证据目录**（4 家官方直连 + 方舟聚合网关）统一采用以下形态；其中 DeepSeek 的证据落在 canonical `evidence/`，其余 7 个 model id 按厂商/网关分目录存放于 `evidence/multimodel/`：

| 类别 | 形态 | 原因 |
|---|---|---|
| 结论性证据（`real_loop_report` / `negative_control` / `guard_real_path` / `disk_persistence` / `llm_call` / `layout_decision`） | **明文 JSON** | 评审需直接打开核验 |
| 大体积证据（`netlist_*.json` / `logs/cli_*.json`） | **gzip 压缩** + `MANIFEST.sha256.json` | 每套约 5.6MB，压缩后约 670KB（-88%）；sha256 记录压缩前内容，**不解压即可核验** |

- 全部 7 套合计约 **4.6MB**（未压缩约 39MB）。
- 还原：`python scripts/unpack_evidence.py --all --verify`
- 重新压缩：`python scripts/pack_evidence.py --all`（幂等；重跑真实门产生的明文会被识别并按 sha256 处理）

## 6. 如实记录的失败与异常（不美化）

| 现象 | 处理与结论 |
|---|---|
| `glm-5.3` 冒烟首轮出现 1 次失败（`finish_reason=length` 截断） | 复跑 2 次均成功（思考 7.1k / 13.4k 字符），判定为**思考长度波动导致的预算边界**，非能力不足；已将预算抬到 16000 并开 `LLM_TRUNCATION_RETRY=1`，重跑 3/3 通过 |
| `kimi-k3.1-pro` 经方舟首次闭环曾出现一次 `contract missing keys`（content 仅 17 字符） | 单独复跑成功（1909 字符、`finish_reason=stop`）；已加截断检测，同类问题现在会明确报 `truncated` 而非"不是 JSON" |
| `minimax-m4`（方舟版）不支持 `response_format=json_object` | 自动降级为 prompt 约束，未降低契约校验强度 |
| 旧域名 `api.minimaxi.com` 是否长期可用 | 本轮实测可用，未做回退；若将来失效，用 `load_models_env.py --fallback-domain` 切到 `api.minimax.cn`，并在证据 `adaptations` 留痕 |

### 6.1 G18 生成闭环的失败记录（本轮真实发生，全部已定位）

| 现象 | 根因 | 处理 |
|---|---|---|
| `glm-5.3` 首轮 `ReadTimeout`（120s 预算） | 思考型模型单次响应超过默认超时 | 生成闭环统一 `LLM_TIMEOUT=300`；超时未被当成"模型答错" |
| `glm-5.3` 次轮 `truncated: content_len=2`（`max_tokens=16000`） | 思考吃掉全部预算，正文只剩 2 字符 | 抬到 `LLM_MAX_TOKENS=32000` 后 COMMIT |
| `glm-5.3` 两次 HTTP `429 code 1113`「余额不足或无可用资源包」 | **账号余额**问题，不是代码或能力问题 | 充值后复跑通过；此类失败用例会明确报 `LLMError`，不会被当作通过 |
| `MiniMax-M3.1-Flash` `pin_map` 失败：`ncPlan: unknown pin 'NC'` | 模型把 DFN-4 封装误当 DFN-6，多声明一个不存在的 NC 脚 | 改为「丢弃 + 留痕」（`pinMapWarnings`），B 门 floating 仍兜底 |
| `deepseek-flash` 某次 `B` 门未过（只接 4 脚、漏 EP 且未声明 NC） | 模型偶发未按意图接满引脚 | 护栏按设计拦下（**不是**误报）；复跑即 COMMIT |
| `kimi-k3.1-pro` 首轮 `export_before` 超时（180s 预算） | EDA 冷启动导出耗时超过默认预算 | 复跑通过；属基础设施抖动，非模型问题 |
| `batchSearchDevices` 一度稳定报 `result.lists is not an array` | EDA 客户端会话异常（重启后恢复；离线模式下该接口本就不支持） | 重启客户端后 `callOk=true`；并给库调用加「就绪闸门」重试，避免冷启动静默退回池兜底 |

#### 6.1.1 Code Plan 轮次的失败与异常（§1.5）

| 现象 | 根因 | 处理 |
|---|---|---|
| 标准端 `https://ark.cn-beijing.volces.com/api/v3` 一律 401 | 该 key 是 **plan 作用域**，只能走 `/api/plan/v3` | 驱动脚本把端点固定为 plan 路径；此差异已写入 §1.5 |
| `GET /api/plan/v3/models` 返回 401 | plan 网关不提供列模型接口 | 型号可用性改为逐个 chat 探测（见 §1.5 的 404 清单） |
| `kimi-k3.1-pro` 传 `temperature=0` 报 400 | 该模型只接受 `temperature=1` | 驱动脚本对该模型显式置 `LLM_TEMPERATURE=1` |
| `minimax-m4.1` 带 `response_format` 报 400 | 该模型不支持 `json_object` | 置 `LLM_NO_RESPONSE_FORMAT=1`，契约校验强度不变 |
| `kimi-k3.1-pro` 闭环跑完 `1 passed` 但进程退出码为 1 | pytest 清理 `tmp_path` 时要删 56 项，超过环境安全删除钩子阈值 50 被拦截 | **非测试失败**：`verdict=COMMIT`、13 步全过、证据完整；判定以 `run_loop_report.json` 为准 |
| 四家把封装猜成 `DFN-6`/`DFN-4`，与实际 5 脚不符 | `want` 只是检索意图，模型不知道真实封装 | 不影响结果：器件由真实搜库决定；但说明"封装"不能计入模型准确性 |


## 7. 未纳入 G9 的部分

- 未做 PCB 阶段的多模型验证（本轮范围为原理图改版闭环）。
- 未测各家官方网关的**其他**型号（每家只测 1 个 model id，够支撑"该厂商网关可用"的结论即可）。
- 未做多模型并发压测（串行执行，避免 429 干扰结论）。
- §1.5 只覆盖 Code Plan 网关当前开放的型号；`doubao-seed-2.2/3.0`、`kimi-k4`、`glm-5.5`、
  `minimax-m5` 在该网关均返回 404，未做任何替代型号冒充。
