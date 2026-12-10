# 多模型 Provider 配置指南

> 当前状态：**骨架已实现，等待第二家 key 到位后实测**。
> G9（多模型）在 `ACCEPTANCE.md` 中仍标"未实测"，本文件不宣称任何未验证的兼容性。

## 1. 设计原则

- **OpenAI 兼容优先**：所有厂商走 chat/completions，不引入 SDK 依赖。
- **向后兼容**：默认 DeepSeek，`DEEPSEEK_*` 变量继续有效；现有证据与闭环不受影响。
- **密钥只进环境变量**：任何 key 不得写入文件、证据或日志。
- **证据分文件**：DeepSeek 写 `llm_call.json`（canonical），其他厂商写 `llm_call_<provider>.json`，避免互相覆盖。
- **不冒充完成**：未实测的厂商不写进 `cross_model.md` 的通过行。

## 2. 两种配置方式

### 方式 A：预设 provider（推荐）

设置 `LLM_PROVIDER`，各家读自己的环境变量：

| provider | key 变量 | base_url 变量 | model 变量 | 默认 endpoint |
|---|---|---|---|---|
| `deepseek` | `DEEPSEEK_API_KEY` | `DEEPSEEK_API_URL` | `DEEPSEEK_MODEL` | api.deepseek.com |
| `ark`（豆包） | `ARK_API_KEY` | `ARK_BASE_URL` | `ARK_MODEL` | ark.cn-beijing.volces.com |
| `qwen` | `QWEN_API_KEY` | `QWEN_BASE_URL` | `QWEN_MODEL` | dashscope.aliyuncs.com |
| `kimi` | `KIMI_API_KEY` | `KIMI_BASE_URL` | `KIMI_MODEL` | api.moonshot.cn |
| `zhipu` | `ZHIPU_API_KEY` | `ZHIPU_BASE_URL` | `ZHIPU_MODEL` | open.bigmodel.cn |

新增一家只需在 `src/llm_client.py: PROVIDER_PRESETS` 加一行。

### 方式 B：通用配置（任意 OpenAI 兼容端点）

```
LLM_API_KEY=...
LLM_BASE_URL=https://your-endpoint/v1/chat/completions
LLM_MODEL=your-model-name
```

通用 `LLM_*` 变量**优先级高于**预设，可覆盖任何厂商配置。

### 特殊选项

| 变量 | 作用 |
|---|---|
| `LLM_NO_RESPONSE_FORMAT=1` | 厂商不支持 `response_format=json_object` 时，去掉该字段并在 system prompt 里加强 JSON 约束 |
| `LLM_MAX_TOKENS` | 默认 8000（推理模型需要）；非推理模型可调小 |
| `LLM_TIMEOUT` | 默认 120 秒 |

## 3. 实测第二家模型的命令

```bash
# 以通义千问为例（换成你实际拿到的 key/endpoint/model）
export LLM_PROVIDER=qwen
export QWEN_API_KEY="..."
export QWEN_MODEL="qwen-plus"

# 冒烟测试（gated：无 key 自动 skip）
RUN_REAL_LLM=1 pytest cases/test_llm_client.py::test_real_llm_second_provider -q

# 完整闭环（可选：验证第二家也能驱动真实改版）
export RUN_REAL_CLI=1
export RUN_REAL_LLM=1
export LCEDA_PRO_EXE="..."
export EPRJ3_PRISTINE_DIR="..."
pytest cases/test_cli_loop.py -q
```

测试通过后：
- 证据写在 `evidence/llm_call_qwen.json`（不碰 canonical）
- 更新 `evidence/cross_model.md` 的通过行（注明模型名称与版本、测试样例、运行命令）
- 更新 `ACCEPTANCE.md` G9 状态
- **不要**把未实测的厂商写成通过

## 4. 已实现的改动

| 文件 | 改动 |
|---|---|
| `src/llm_client.py` | 新增 `PROVIDER_PRESETS`、`provider_name()`、`provider_config()`；`chat()` 加 `provider` 参数；证据 provider 字段动态化；`LLM_NO_RESPONSE_FORMAT` 降级 |
| `src/intent_compiler.py` | 新增 `provider_evidence_path()`；fallback 证据 provider/model/endpoint 动态化；非 DeepSeek 写独立文件与独立 sidecar |
| `cases/conftest.py` | `REAL_LLM_PREFIX` 改为 `REAL_LLM_PREFIXES`（`test_real_llm_` + `test_real_deepseek_`），让任意厂商的真实测试能过 gate |
| `cases/test_llm_client.py` | 新增 `test_real_llm_second_provider`（gated）+ `test_provider_presets_and_generic_override`（离线单测） |

## 5. 验证状态

| 项 | 状态 |
|---|---|
| 离线单测（provider 解析、分文件路径） | ✅ 通过 |
| DeepSeek 真实闭环回归 | 待确认（provider 抽象后需重跑） |
| 第二家模型真实调用 | ⏸ 等待用户提供 key |
| G9 多模型 | 未实测（不得宣称完成） |
