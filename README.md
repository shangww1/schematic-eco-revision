# 原理图工程改版 Agent：电气等价改版与 ECO 变更记录

> 参赛话题：`#嘉立创EDA AI生态热身赛`

## 一句话

面向已有原理图工程的两种改版场景，全程输出可逐项核验的证据链：

- **Mode A 电气等价改版（安全网）**：用自然语言提出布局改版意图（如"把 I²C 相关器件聚拢，其它别动"），Agent 只改布局/走线/标注，改版前后网表成员级 diff=0——杜绝"改版改坏电气"。
- **Mode B 受控电气变更（ECO）**：针对降本换型等需求（如"ADS1115 外置 ADC 换成 MCU 内置 ADC"），LLM 推理器件候选与引脚重映射（JSON Schema 强制输出+确定性校验兜底），联动更新原理图与 BOM，输出完整 **ECO 变更记录**，逐项可核验。

## 目标用户与场景

硬件工程师的两类高频迭代场景：
1. **送板前布局整理**——改布局怕改坏电气，人工核对网表费时易漏（Mode A 解决）。
2. **降本换型/断供替代**——重选器件、重映射引脚、联动更新 BOM，引脚属性错配或网络漏接直接导致废板（Mode B 解决）。

## 真实工程

以「台阶2 无线采集板」为案例：ESP32-C3FH4 主控、双 MPU-6050（I²C 0x68/0x69 冗余）、ADS1115 压力采集、TMI4054 充电、RT9080-33 LDO，共 **38 元件 / 23 个非空网络 / 123 个绑定端**。所有数据来自真实工程的基线快照。

## 核心能力

1. **意图编译**：自然语言改版意图 → 机器可执行的锁定约束（哪些元件/网络/区域不可动）+ 自动生成的验证断言。
2. **Mode A 电气等价改版**：只改布局/走线/标注，`pinInfoMap` 网络映射 100% 不变。
3. **Mode B 受控电气变更（ECO）**：器件重选 + 引脚重映射 + 原理图/BOM 联动更新，输出完整 ECO 变更记录（JSON Schema 结构化，逐项可核验）。
4. **全程留证**：快照 → 意图 → 规划 → 护栏 → 执行 → 读回 → diff → 通过/回滚，每步有日志与断言；异常（静默清网表、串网、斜线丢线）自动拦截并回滚。

## 安装

```bash
# Python 3.10+，无第三方硬性依赖（测试用 pytest）
pip install pytest
# 可选：需要真实 EDA 联调时安装嘉立创 EDA 专业版 v4.1.118+
```

## 测试案例（7 个）

| 案例 | 命令 | 预期 |
|---|---|---|
| 1 基线一致性 | `pytest cases/test_baseline_integrity.py -q` | 38 元件/23 网，`integrity.json` |
| 2 正交与端点 | `pytest cases/test_orthogonal_guard.py -q` | 拒绝斜线、孤立网络=0，`reject.log` |
| 3 写后读回+回滚 | `pytest cases/test_readback_diff.py -q` | diff≠0 阻断、回滚哈希一致 |
| 4 意图编译 | `pytest cases/test_intent_compiler.py -q` | 锁定约束 + 拦截日志 |
| 5 端到端改版 | `pytest cases/test_end_to_end.py -q` | 状态机 PASS + `validate.log` |
| 6 电气等价证明 | `pytest cases/test_equivalence.py -q` | `equivalence_report.json`，diff=0 |
| 7 多模型 | `pytest cases/test_cross_model.py -q` | `cross_model.md` |
| 8 ECO 改版（开发中） | `pytest cases/test_eco_revision.py -q` | `evidence/eco/*.json`：器件重选+引脚重映射+BOM 联动 |

一键全跑：`pytest cases/ -q`

## 目录结构

```
skills/SKILL.md          Agent Skill 定义
src/                     核心实现（netlist_diff / orthogonal_check / intent_compiler / agent）
fixtures/baseline/       脱敏后的基线网表与图元快照
fixtures/intents/        自然语言意图样例
cases/                   7 个 pytest 测试案例
evidence/                运行证据（日志、diff、等价报告、视频脚本）
ACCEPTANCE.md            逐项验收表
```

## 已知限制

- 当前仓库处于开发中期：Mode A 已完成离线验证（7 个测试案例），Mode B（ECO）已有 schema 设计、实现进行中。
- 离线测试基于历史导出的基线快照，验证逻辑正确性；真实 .eprj3 工程的 CLI 改版联调正在接入（验收表 G7/G13）。
- 意图编译当前为规则模板实现，LLM 驱动的意图理解与器件候选推理在 Mode B 路线中接入（验收表 G10）。

## 多模型验证

见 `evidence/cross_model.md`。规则：同一 tag v1.0、同一组测试样例；只统计实测通过厂商，每家计一次。
当前状态：**尚未完成任何厂商的正式实测**——离线测试仅验证代码逻辑，不构成多模型兼容性证据；实测矩阵随 Mode B 开发同步填充。
