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
| `real_loop_report.json` | 真实闭环总报告（含 DRC/结构相对基线判定） |
| `llm_call.json` | DeepSeek 真实调用契约与响应（密钥白名单脱敏） |

## 2. 真实 LLM 证据

`llm_call.json` 由 `compile_intent()` 在真实调用时写入；字段白名单为
`provider/model/api_version/endpoint/timestamp/success/mode/fallback_reason/latency_ms/usage/prompt/response_raw/compiled`。
**不含 `apiKey` / `Authorization`**。`cases/test_llm_client.py::test_no_secret_leak` 扫描全目录。

## 3. 离线单元测试产物（不构成真实 EDA 联调证据）

`integrity.json`、`intent_mapping.json`、`equivalence_report.json`、`diffs/equivalence.json`、
`logs/readback.log`、`logs/reject.log`、`logs/validate.log`、`cross_model.md`
均由 fixtures 驱动，仅验证代码逻辑。

## 基线工程自带问题（如实记录）

- DRC：`DIFFERENCEPAIRINPAIR`（MIC/USB 差分对）等，基线即存在。
- `validate.js`：示例工程自带 1106 条 `LINE references missing WIRE` 结构告警。
- 门禁口径：**不得新增错误**，不宣称"绝对 0 错误"。
