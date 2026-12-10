# 多模型 Provider 配置指南

> 当前状态：**已验证 8 个 model id 的完整真实闭环**（4 家厂商官方网关直连 + 1 个聚合网关 4 个 model id）。
> `ACCEPTANCE.md` G9 已标"已验证（本轮）"。逐条实测见 `cross_model.md`。
>
> **接入前提**：本项目刻意选用**非最先进**的通用型号，看重普及性与兼容性。
> 因此所有适配都朝"让弱模型也能被护栏接住"的方向做，不依赖先进能力。

## 1. 设计原则

- **OpenAI 兼容优先**：所有厂商走 chat/completions，不引入 SDK 依赖。
- **向后兼容**：默认 DeepSeek，`DEEPSEEK_*` 变量继续有效。
- **密钥只进环境变量**：任何 key 不得写入文件、证据或日志。
- **证据按 provider+model 分目录**：`evidence/multimodel/<provider>_<model>/llm_call.json`，
  同一 provider 下换模型也不会互相覆盖。
- **不冒充完成**：未实测的模型不写进 `cross_model.md` 的通过行。

## 2. 两种配置方式

### 方式 A：预设 provider（推荐）

设置 `LLM_PROVIDER`，各家读自己的环境变量：

| provider | key 变量 | base_url 变量 | model 变量 | 默认 endpoint | 默认 model |
|---|---|---|---|---|---|
| `deepseek` | `DEEPSEEK_API_KEY` | `DEEPSEEK_API_URL` | `DEEPSEEK_MODEL` | api.deepseek.com | `deepseek-flash` |
| `ark` | `ARK_API_KEY` | `ARK_BASE_URL` | `ARK_MODEL` | 标准方舟 `/api/v3`；**Code Plan 用 `/api/plan/v3`** | `doubao-seed-1-6` |
| `qwen` | `QWEN_API_KEY` | `QWEN_BASE_URL` | `QWEN_MODEL` | dashscope.aliyuncs.com | `qwen-plus` |
| `kimi` | `KIMI_API_KEY` | `KIMI_BASE_URL` | `KIMI_MODEL` | api.moonshot.cn | `kimi-k3.1-pro` |
| `zhipu` | `ZHIPU_API_KEY` | `ZHIPU_BASE_URL` | `ZHIPU_MODEL` | open.bigmodel.cn/api/paas/v4 | `glm-5.3` |
| `minimax` | `MINIMAX_API_KEY` | `MINIMAX_BASE_URL` | `MINIMAX_MODEL` | api.minimaxi.com | `MiniMax-M3.1-Flash` |

新增一家只需在 `src/llm_client.py: PROVIDER_PRESETS` 加一行。

**端点补尾**：预设 provider 的 url 若不以 `/chat/completions` 结尾会自动补上
（智谱、方舟 Code Plan 官方给的都是 base URL，照抄会 404）。已带尾缀时幂等。

### 方式 B：通用配置（任意 OpenAI 兼容端点）

```
LLM_API_KEY=...
LLM_BASE_URL=https://your-endpoint/v1/chat/completions
LLM_MODEL=your-model-name
```

通用 `LLM_*` 变量**优先级高于**预设，且 url **原样透传不补尾**（给什么用什么）。

### 方式 C：从 WorkBuddy models.json 注入（本地开发最省事）

```bash
python scripts/load_models_env.py --list                     # 列模型，不读密钥
python scripts/load_models_env.py --provider glm-5.3         # 预览，只打印 key 长度
python scripts/load_models_env.py --provider glm-5.3 -- pytest cases/ -q   # 注入子进程
```

- 环境变量名从 `PROVIDER_PRESETS` 取，不会两处漂移；
- **任何模式都不把 key 打到 stdout**（`--shell` 除外，且必带 stderr 警告）；
- 只读引用 models.json，不修改它。

### 特殊选项

| 变量 | 作用 |
|---|---|
| `LLM_TEMPERATURE` | 默认 0.0；部分模型（如 kimi-k3.1-pro）只允许 1，通常由自动降级处理 |
| `LLM_NO_RESPONSE_FORMAT=1` | 强制不发 `response_format=json_object`，改由 prompt 约束 |
| `LLM_ADAPTATIONS=0` | 关闭自动降级，回到"错就报错"的旧行为 |
| `LLM_MAX_ADAPTATIONS` | 降级步数上限，默认 4 |
| `LLM_MAX_TOKENS` | 默认 8000；`onlyReasoning` 模型建议 16000+ |
| `LLM_TRUNCATION_RETRY=1` | `finish_reason=length` 时预算 ×2 重试一次（默认关） |
| `LLM_TIMEOUT` | 默认 120 秒；思考型模型建议 300 |
| `LLM_REASONING_EFFORT` | 默认**不发**。各家 supportedEfforts 不一致，猜值必 400 |
| `LLM_GLM_AUTH=raw\|jwt\|auto` | 智谱鉴权方式，默认 auto（先 raw，401 再 JWT） |

## 3. 自动降级机制（兼容性核心）

`chat()` 遇到 400 时按固定阶梯退让，**上限 4 步**，每步都记入证据 `adaptations`：

| 步 | 触发信号 | 动作 |
|---|---|---|
| 1 | `temperature` 不被接受 | 改成 1 |
| 2 | 仍拒绝 temperature | 删除该字段 |
| 3 | `response_format` / `json_object` 不支持 | 删字段 + prompt 追加 JSON 约束 |
| 4 | `max_tokens` 参数名非法 | 改名为 `max_completion_tokens` |
| — | 无法识别 | **直接抛错，不猜** |

设计意图：新模型不用预先调参就能跑通，但降级是**可见的**（进证据），
不会静默掩盖真实能力不足。契约校验强度在任何降级下都不降低。

## 4. 截断检测

`onlyReasoning: true` 的模型思考无法关闭，会占用 token 预算。因此 `chat()` 读取
`finish_reason` 并区分两类失败：

| 现象 | 报错 |
|---|---|
| `finish_reason=length` | `truncated: finish_reason=length max_tokens=… reasoning_chars=… content_len=…` |
| content 不是合法 JSON | `LLM response is not JSON: …` |

证据里同时记录 `reasoning_chars`，可判断"是思考吃掉了预算"还是"模型没按格式输出"。

## 5. 确定性补全 `locked_nets`

布局类改版必须锁定全部网络——这是**从网表直接可算的机械事实**，不该让模型逐条抄写
（弱模型枚举 120 个网络名极易漏）。因此：

- 模型只负责语义判断：`is_layout_only` / `scope_refs` / `modules` / `assertions`；
- `locked_nets` 若为上下文网络的子集，由代码补全为全部网络，并置 `compiled.derived_fields = ["locked_nets"]`；
- **发明不存在的网络名 / 位号仍然报错**，语义判断仍必须由模型给出，不放水。

## 6. 已知域名迁移

| 厂商 | 配置里的域名 | 现行官方域名 | 处理 |
|---|---|---|---|
| MiniMax | `api.minimaxi.com` | `api.minimax.cn` | 实测旧域名**仍可用**，以配置为准；如需切换用 `load_models_env.py --fallback-domain`，会在 stderr 明写迁移并在证据留痕 |

## 7. 实测第二家模型的命令

```bash
# 以智谱为例
export LLM_PROVIDER=zhipu
export ZHIPU_API_KEY="..."
export ZHIPU_MODEL="glm-5.3"

# 冒烟测试（gated：无 key 自动 skip）
RUN_REAL_LLM=1 pytest cases/test_official_providers.py -k real_llm -q

# 完整真实 CLI 闭环
export RUN_REAL_CLI=1
export LCEDA_PRO_EXE="..."
export EPRJ3_PRISTINE_DIR="..."
RUN_REAL_CLI=1 RUN_REAL_LLM=1 pytest cases/test_official_providers.py -k real_cli -q
```

测试通过后：
- 证据写在 `evidence/multimodel/<provider>_<model>/`（不碰 canonical）
- 更新 `evidence/cross_model.md` 的通过行
- 更新 `ACCEPTANCE.md` G9 状态
- **不要**把未实测的模型写成通过

## 8. 验证状态

| 项 | 状态 |
|---|---|
| 离线单测（预设 / 补尾 / 降级阶梯 / 截断 / 补全 / 脚本不泄密 / JWT） | ✅ 11 项通过 |
| Kimi 官方网关真实闭环 | ✅ PASS/COMMIT |
| 智谱官方网关真实闭环 | ✅ PASS/COMMIT |
| MiniMax 官方网关真实闭环 | ✅ PASS/COMMIT |
| 方舟聚合网关 4 个 model id 真实闭环 | ✅ PASS/COMMIT |
| DeepSeek canonical 未被覆盖 | ✅ `git diff` 无变化 |
| 密钥泄漏硬门（5 个扫描面） | ✅ 0 命中 |
| G9 多模型 | 已验证：8 个 model id / 4 家官方网关 |
