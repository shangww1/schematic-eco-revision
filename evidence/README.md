# 证据分层说明

本目录的证据分三层，**不得混用**：

## 1. 真实 CLI 证据（本轮新增，最高优先级）

由 `lceda-pro` 对 `esp32-s31.eprj3` 副本的真实操作产生：

| 文件 | 说明 |
|---|---|
| `logs/cli_*.json` | 每次 CLI 调用的原始 stdout/stderr 信封留证 |
| `netlist_before.json` | 真实 CLI 导出的基线网表 |
| `netlist_after_negative.json` | 真实改位号后导出（负对照，diff≠0） |
| `netlist_after_revert.json` | 回退后导出（diff=0） |
| `netlist_after_layout.json` | 安全布局改动后导出（diff=0） |
| `netlist_readback.json` | 保存后读回导出（哈希一致） |
| `negative_control.json` | 循环论证破除证明 |
| `layout_hazard_probe.json` | 危险布局被护栏 ROLLBACK 的安全测试 |
| `guard_real_path.json` | 真实路径护栏汇总 |
| `real_loop_report.json` | 真实闭环总报告（含 DRC/结构相对基线判定、网表规模、落盘判定） |
| `disk_persistence.json` | 落盘证据：preSave / postSave 指纹差异 + 与母本的差异（替代无效的 `diskChangedFiles`） |
| `layout_decision.json` | 布局载波选择依据：LLM scope 中有引脚元件被拒绝，改用 0 引脚真实图元 |

## 1.1 工作区卫生（本轮新增的真实教训）

真实闭环与危险探针都要求 `pristine_dir`，运行前先从只读母本重置工作副本。

不加这一步会出真问题：上一轮移动 U2 后的状态被保存进 `ESP32-S31.esch2`，
下一轮导出的 "before" 就变成 **173 网 / 680 端**（母本为 **176 网 / 759 端**），
于是危险探针"再移 200 单位"检测不到新破坏，误报 `MISSED_HAZARD`。

这也解释了评审看到的数字矛盾（176/759 与 173/684 并存）：根因是工作副本被污染，
不只是文档口径问题。现在 `real_loop_report.json` 的 `netlistStats` 会同时给出
before / afterLayout / readback 三组数字，并附 `workspaceReset` 溯源。

## 2. 真实 LLM 证据

`llm_call.json` 是 **canonical 证据**：只记录真正驱动已验收改版的那一通 DeepSeek 调用，
`mode=llm`、`success=true`。字段白名单为
`provider/model/api_version/endpoint/timestamp/success/mode/fallback_reason/latency_ms/usage/prompt/response_raw/compiled/context_summary`。
**不含 `apiKey` / `Authorization`**。`cases/test_llm_client.py::test_no_secret_leak` 扫描全目录。

`llm_call_fallback.json` 是 **sidecar 诊断证据**：离线测试、无 key 调用或真实调用失败时的
fallback 记录。它不会覆盖 canonical 证据，以免把成功留证冲成 `mode=fallback`。

`context_summary` 记录本次调用实际看到的网表窗口：`focus_tokens` / `focus_nets` 证明
SDA/SCL 等意图点名网络被强制前置，不受字母序截断影响。模型统一为 `deepseek-flash`
（WorkBuddy `models.json` 中的 DeepSeek-V4.1-Flash id）。
因为该模型是推理模型，`max_tokens` 默认 8000：预算过小时 `reasoning_content` 会吃满额度、
`content` 为空，契约无法解析，属于已知失败模式（见 sidecar）。

## 3. 离线单元测试产物（不构成真实 EDA 联调证据）

`integrity.json`、`intent_mapping.json`、`equivalence_report.json`、`diffs/equivalence.json`、
`logs/readback.log`、`logs/reject.log`、`logs/validate.log`、`cross_model.md`
均由 fixtures 驱动，仅验证代码逻辑。

## 基线工程自带问题（如实记录）

- DRC：`DIFFERENCEPAIRINPAIR`（MIC/USB 差分对）等，基线即存在。
- `validate.js`：示例工程自带 1106 条 `LINE references missing WIRE` 结构告警。
- 门禁口径：**不得新增错误**，不宣称"绝对 0 错误"。
