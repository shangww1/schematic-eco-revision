# PCB 约束链多模型补测（2026-12-17）

> 范围：**PCB 约束链**（LLM 出约束 → schema/几何/板况三层校验 → 翻译），不是原理图那套 8 model id / 4 网关。
> 对象：INA199 after 板（21 件 / 55 焊盘 / 14 网，`board_id=ina199_demo`），同一 `INTENT_1`（4 关键网 + 10 skip）。
> 证据：`evidence/pcb/M4/multimodel/summary.json` 与 `deepseek-flash.json` / `kimi-k3.1-pro.json` / `glm-5.3.json`。
> 复现：`RUN_REAL_LLM_PCB=1 pytest pcb_cases/test_pcb_m2_multi_model.py -q`（key 由 `scripts/load_models_env.py` 注入）。

## 结果（3 家厂商，均 1 次通过）

| 模型 | 厂商 | accepted | attempts | latency_ms | validation | equiv（4 关键网 + 10 skip，无未实测字段） | 负对照(16/16) | total_tokens |
|---|---|---|---|---|---|---|---|---|
| `deepseek-flash` | deepseek | true | 1 | 1649 | passed | true | allBlocked | 1828 |
| `kimi-k3.1-pro` | kimi | true | 1 | 8195 | passed | true | allBlocked | 1981 |
| `glm-5.3` | zhipu | true | 1 | 4373 | passed | true | allBlocked | 1965 |

三家输出语义一致：1 个网络类（4 网：`ADC_IN / INA_OUT / SENSE_IN_N / SENSE_IN_P`，`width_mil=8`、`priority=50`）、`skip_nets` 恰为其余 10 网、`existing_copper=remove`、`optimization=ultra_fast`、无 `diff_pairs/keepouts/layer_dirs`；仅 class 命名不同（`current_sense` / `CurrentSense`）。

## 已知局限（不得宣称泛化）

- `intentEnumeration = {mentioned: 14, total: 14, ratio: 1.0, level: "high"}`——意图文本把 14 个网名**全部逐字列出**，属「强提示」场景；
- `knownLimitation`（原文）：「本补测的 intent 把 14 个网名全部逐字列出（netNameMentionRatio=1.0），属『强提示』场景；只能证明约束链可换多家模型跑通，不能宣称弱意图/高层语义泛化。」
- 也就是说：**这只证明「换模型能跑通、结果一致」，不证明「给一句模糊需求模型也能自己列出正确网络」**。弱意图/高层语义补测未做。
- 仅 3 家厂商、1 块板（INA199）；MiniMax / 方舟未纳入本轮 PCB 补测。

## 与原理图多模型的关系

- 原理图阶段：8 个 model id / 4 家官方网关（见 `evidence/cross_model.md`）；
- PCB 阶段：本篇 3 家 / 1 块板 / 1 个 intent；**两者数字不可混算**。
