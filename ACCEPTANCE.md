# 目标验收表

> 逐项对应立项目标与评审"对照立项目标逐项核验"的要求。证据文件在 `evidence/`。

| 编号 | 目标 | 量化验收 | 证据文件 | 状态 |
|---|---|---|---|---|
| G1 | 电气等价 | 改版前后 `pinInfoMap` 网映射 100% 一致，成员级 diff=0 | `evidence/integrity.json`、`evidence/diffs/equivalence.json` | 待验证 |
| G2 | 正交走线 | 100% wire 满足 dx=0 或 dy=0 | `evidence/logs/reject.log` | 待验证 |
| G3 | 端点保持 | 平移后 stub 自由端同步，孤立网络=0 | `evidence/logs/reject.log` | 待验证 |
| G4 | 写后读回 | 每次写后读回网表并 diff，异常不落盘 | `evidence/logs/readback.log` | 待验证 |
| G5 | 落盘安全 | diff≠0 不 save；回滚后网表哈希=基线 | `evidence/logs/readback.log` | 待验证 |
| G6 | 意图约束 | ≥3 条自然语言意图编译为锁定约束，越界改动被拦截 | `evidence/intent_mapping.json` | 待验证 |
| G7 | 端到端可编辑 | 生成 .eprj3 通过 `format validate`，ERC/DRC 通过 | `evidence/logs/validate.log` | 待验证 |
| G8 | 可复现 | 7 案例一键全绿，README 含安装/命令/预期 | CI 日志 / `pytest -q` 输出 | 待验证 |
| G9 | 多模型 | ≥2 家模型驱动同一流程，全部通过案例 1–6 | `evidence/cross_model.md` | 待验证 |
| G10 | 受控电气变更（ECO） | 器件重选+引脚重映射，引脚电气属性匹配 100%，保留网成员不变 | `evidence/eco/*.json` 的 guard_pin 结果 | 待验证 |
| G11 | ECO 记录逐项核验 | 实测网表 diff 与 ECO 计划变更一一对应（net_changes/pin_map/bom_delta） | `evidence/eco/*.json` 的 diff_match | 待验证 |
| G12 | BOM 联动 | bom_delta 与元件变更一致，BOM 导出验证 | `evidence/eco/*.json` + BOM 导出文件 | 待验证 |
| G13 | 真实 CLI 接入 | 真实工程 doctor/invoke/读写/format validate/DRC 全流程 | `evidence/logs/cli_*.log` | 待验证 |

## 验收方法

1. 每个案例由独立 pytest 文件驱动，命令见 README。
2. 断言失败即判该目标未达成；证据文件由测试运行自动生成。
3. 真实 EDA 联调案例（5/7）在有客户端的环境运行；无 EDA 时以离线模式跳过并标注。
4. 多模型验证使用同一 tag v1.0 与同一组测试样例，只统计实测通过厂商。
