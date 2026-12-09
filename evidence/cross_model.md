# 多模型验证记录

> 验证规则：同一 tag v1.0、同一组测试样例（cases/ 下 1–6）；只统计实测通过厂商，每家计一次。

| 厂商 | 模型名称/版本 | 宿主 | 案例1-6通过 | 电气等价diff=0 | 意图编译 | 耗时 | 日志 |
|---|---|---|---|---|---|---|---|
| （示例）Claude | claude-xxx | WorkBuddy | 待测 | 待测 | 待测 | 待测 | 待测 |
| DeepSeek | deepseek-chat | WorkBuddy + 本机 CLI 4.1.100 | 仅意图编译实测，完整矩阵待测 | 真实闭环 diff=0 | source=llm（已留证） | 见 llm_call.json | evidence/llm_call.json、real_loop_report.json |
| 通义千问/Kimi | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |

## 填写说明
- 每家模型用同一条意图"把 I2C 相关器件聚拢，其它别动"驱动完整流程。
- 通过标准：6 个离线案例全绿 + equivalence_report.json 中 equivalent=true。
- 只填实测通过的厂商；未通过者如实标注失败原因。
