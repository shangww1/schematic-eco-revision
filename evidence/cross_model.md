# 多模型验证记录

> 验证规则：同一作品版本、同一组测试样例（`cases/` 下 1–6）；只统计**实测通过**的厂商，每家计一次。
> 本文件是**模板**，除 DeepSeek 一行外均未实测，**不得据此宣称多模型兼容**。

| 厂商 | 模型名称/版本 | 宿主 | 案例1-6通过 | 电气等价diff=0 | 意图编译 | 耗时 | 日志 |
|---|---|---|---|---|---|---|---|
| DeepSeek | `deepseek-flash` | WorkBuddy + 本机 CLI 4.1.100 | 未跑完整矩阵 | 真实闭环 diff=0（176 网/759 端） | `mode=llm`、`success=true`，已留证 | 见 `llm_call.json.latency_ms` | `evidence/llm_call.json`、`evidence/real_loop_report.json` |
| 其他厂商 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |

## 填写说明
- 每家模型用同一条意图"把 I2C 相关器件聚拢，其它别动"驱动完整流程。
- 通过标准：离线案例全绿 + `layoutDiff.equivalent=true` + 负对照 `equivalent=false`。
- 只填实测通过的厂商；未通过者如实标注失败原因。
- 当前结论：**仅 DeepSeek 一家真实实测**；多模型兼容属于未验证项（见 ACCEPTANCE G9）。
