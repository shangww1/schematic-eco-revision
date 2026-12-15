# M4 前置小探针：`pairClasses` / `extraPairs` 实测（约束翻译 → 官方自动布线）

> 执行日期 **2026-12-15**；EDA 客户端 `4.1.128.eafc08c8`（`doctor.bridgeVersion`）。
> 对象：`PCB2.epcb2` 的工作副本（母本只读，sha 不变）。
> 证据：`evidence/pcb/M4/pairclass_probe.json`；CLI 日志 `evidence/pcb/M4/logs/`。
> 探针：`scripts/pcb_pair_class_probe.js`（渲染侧执行体）；测试 `pcb_cases/test_pcb_pair_class_probe.py`（gate `RUN_REAL_CLI_PCB=1`）。
> 口径：只记录实测；未观测到的（如 `gap`）标「未见可观测差异」，**不声称生效**。

---

## 1. 为什么要探

- S0 探针 6 只验证了 `engineConfig.classes.width` 与 `skipNets`；`pairClasses` 当时标「部分验证/未实测」（板内无差分对配置）。
- M2 翻译层把约束 `diff_pairs` → `engineConfig.pairClasses`，并标 tier `unverified`。
- M4 首次真跑要用 `translate()` 的输出直接调 `startAutoRouting`，所以先确认：
  ① 板上现有差分对是什么；② `pairClasses` 是否被接受；③ `pairs` 匹配语义（按差分对名 / 正网络名？）；
  ④ 是否有可观测效果（`width` / `gap`）；⑤ 无差分对定义时会不会静默失效。

## 2. 探针设计（全部用 `startAutoRouting` 只布 `USB0_DP`+`USB0_DN` 两网）

- 公共 props：`optimization: 2`（ULTRA_FAST）、`existingPrimitiveMode: "remove"`、
  `engineConfig: { layers: [1:V,2:H,15:V,16:H], classes: [{name:"USB_HS", nets:[USB0_DP,USB0_DN], width:8, priority:60}], skipNets: 其余 174 网 }`。
- 变体（唯一变量是 `extraPairs` / `pairClasses`）：

| 运行 | extraPairs | pairClasses | 目的 |
|---|---|---|---|
| `control_classOnly` | — | — | 基线：不用 pairClasses 时的线宽/间距 |
| `pairName_width12_gap20` | `USB0 = USB0_DP/USB0_DN` | `pairs:["USB0"], width:12, gap:20, layers:[1,2]` | `pairs` 按**差分对名**匹配 + width/gap 效果 |
| `positiveNet_width12_gap20` | 同上 | `pairs:["USB0_DP"], width:12, gap:20, layers:[1,2]` | `pairs` 按 **P 网络名**匹配 |
| `noExtraPairs_name_width12_gap20` | —（板内无差分对） | `pairs:["USB0"], width:12, gap:20, layers:[1,2]` | 无差分对定义时是否静默失效 |
| `pairName_width12_gap40` | 同上 | `pairs:["USB0"], width:12, gap:40, layers:[1,2]` | `gap` 从 20 改 40 是否有可观测差异 |

- 匹配探测 `matchDetection`：`pairClasses[].layers` 故意传对象 `[{"id":1}]`（文档：「只接受数字数组；传对象会让布线在匹配到该差分对时直接抛错，不会静默忽略」），
  `pairs` 分别取 `[对名]`、`[P 网络名]`、`[不存在的名]` → 看是否抛错及错误信息。

## 3. 实测结果

### 3.1 板况事实（`boardFacts`）

| 项 | 实测 |
|---|---|
| `getAllDifferentialPairs()` | **0 个**（array，空）→ 板内没有定义任何差分对 |
| `getAllNetClasses()` | 7 个：`POW-5V`(3) / `POW-BAT`(1) / `POW-3V3`(7) / `50OHM-SDIO`(6) / **`90OHM-USB`(USB0_DN, USB0_DP)** / `50OHM-ANT`(4) / `POW-2V8`(1) |
| `getCurrentRuleConfiguration().config.Physics['Differential Pair']` | 存在（规则名 `differentialPair`） |
| `getNetRules()` 中带 `Differential Pair` 字段的条目 | 0（`netRuleCount = 160`） |
| `pcb_Net.getAllNetsName()` | 176 |

### 3.2 5 个布线运行（均 `completed, progress 100, partial false`，约 6–7 s）

| 运行 | 起止 | DP 线宽直方 | DN 线宽直方 | DP 行数 | DN 行数 | 最小边距 DP–DN |
|---|---|---|---|---|---|---|
| control_classOnly | 接受→completed | `{8:13}` | `{8:18}` | 13 | 18 | 11.24 mil |
| pairName_width12_gap20 | 接受→completed | `{4:2, 12:10}` | `{12:22, 4:2}` | 12 | 24 | 7.64 mil |
| positiveNet_width12_gap20 | 接受→completed | `{4:2, 12:10}` | `{12:22, 4:2}` | 12 | 24 | 7.64 mil |
| noExtraPairs_name_width12_gap20 | 接受→completed | `{8:13}` | `{8:18}` | 13 | 18 | 11.24 mil |
| pairName_width12_gap40 | 接受→completed | `{4:2, 12:10}` | `{12:22, 4:2}` | 12 | 24 | 7.64 mil |

- `{4:2}` 是每网 2 段 4 mil 的焊盘出线短段（pad entry stub），其余主体线段为 12 mil。
- `pairName` 与 `positiveNet` 两个变体结果**逐项相同**（width 12 生效、gap 结果一致）。
- `noExtraPairs` 与 `control_classOnly` **逐项相同**（仍 8 mil，布局/线数完全一致）→ pairClasses 未生效。
- `gap=20` 与 `gap=40` 结果**逐项相同**（minEdgeGap 7.64 mil、36 段）→ 未观测到 `gap` 的效果。最小边距 7.64 mil = 焊盘中心距 19.6 mil（0.5 mm 引脚间距）− 12 mil 线宽，受焊盘位置约束；无法区分「gap 未生效」还是「受焊盘间距限制」。

### 3.3 匹配探测（对象型 layers）

| pairs | 结果 |
|---|---|
| `["USB0"]`（对名） | 抛错 `SYS_ApiError [INVALID_PARAM]`：`engineConfig.pairClasses[0].layers[0] 必须是数字型图层 ID，收到 object` |
| `["USB0_DP"]`（P 网络名） | 同上，**同一错误** |
| `["NO_SUCH_PAIR"]`（不存在） | 同上，**同一错误** |

→ `layers` 的类型校验是**在匹配之前的同步校验**（不命中也会抛），因此它**不能**用来区分「命中/未命中」；「是否匹配」只能由 3.2 的效果对比判断（已由 3.2 给出明确答案）。

## 4. 结论（回答 5 个问题）

| # | 问题 | 结论 |
|---|---|---|
| 1 | `pairClasses` 是否被接受？ | **是**（`layers` 为数字数组、`pairs` 为字符串数组时正常启动并 completed） |
| 2 | `layers` 传非数字？ | **同步抛错** `INVALID_PARAM`（"必须是数字型图层 ID，收到 object"）→ 翻译层必须输出数字数组（当前 `translate()` 已输出数字） |
| 3 | 匹配语义？ | `pairs` 可按**差分对名**或**P 网络名**匹配；但**前提是差分对存在**（板内 `getAllDifferentialPairs()` 有该对，或 `extraPairs` 临时定义）；本板 0 个差分对，所以必须靠 `extraPairs` |
| 4 | 效果？ | 匹配后 **`width` 生效**（12 覆盖 `classes` 的 8，另每网 2 段 4 mil 出线短段）；`gap`（20 vs 40）**未观测到差异** → 仍标 unverified |
| 5 | 无差分对定义时？ | **静默忽略**（不报错、几何与 control 完全一致、仍用 class 宽度 8） |

**对 M2 原翻译的直接影响（已修）**：原 `translate()` 只输出 `pairClasses: [{pairs:["USB0"], layers:[1,2]}]`，而板内无差分对且无名 `"USB0"` → 在 PCB2 上**是静默 no-op**。已按实测定向修订：

### 4.1 本轮随之做的改动（已通过离线单测）

| 文件 | 改动 |
|---|---|
| `rules/pcb-constraint-schema.json` | `diff_pairs[]` 增加可选 `positive_net` / `negative_net`（`dependentRequired` 成对出现） |
| `scripts/pcb_board_summary.js` | 摘要增加 `net_classes`（离线由 `NET.netType` 收集，7 个，与在线 `getAllNetClasses()` 一致）、`diff_pairs`（离线由 `NET.differentialName` 收集，本板 `[]`）、`counts.declared_nets`（220；`nets` 仍为几何网名 176，与在线 `getAllNetsName()` 一致） |
| `src/pcb_constraints.py` | 板况校验新增 `diff_pairs[].positive_net/negative_net` 校验（`UNKNOWN_NET` / `DIFF_PAIR_SAME_NET`）；负对照 +2 例（NC15/NC16，现 16/16 拦截）；`valid_constraints` 正样本补 nets；system prompt 说明 `positive_net/negative_net` 与 `extraPairs`；上下文附 `net_classes`/`diff_pairs` |
| `src/pcb_translate.py` | `diff_pairs[].positive_net/negative_net` → `engineConfig.extraPairs [{"name","p","n"}]`；`diff_pairs` 行 tier 改 **`verified_conditional`**（引 `pairclass_probe.json`）；缺 nets 且板内无同名对 → 追加 warning「pairClasses 将静默不生效」；`counts.extra_pairs` |
| M2 证据重跑 | 真实 LLM（deepseek-flash，1 次通过，4135 ms）在新 schema 下**输出了** `diff_pairs: [{"name":"90OHM-USB","positive_net":"USB0_DP","negative_net":"USB0_DN","layers":[1,2]}]`；翻译输出 `extraPairs: [{"name":"90OHM-USB","p":"USB0_DP","n":"USB0_DN"}]`（`M2_FINDINGS.md` 已同步） |
| 测试 | `test_pcb_m2_translate.py`（extraPairs/warning/field_map tier）、`test_pcb_m2_constraints.py`（diff 校验/dependentRequired/板况摘要 net_classes） |

## 5. 对 M4 的操作提醒（不是本轮改动）

1. M4 传 `props` 时，用 `evidence/pcb/M2/translation.json` 的 `translation.props` 即可（已含 `pairClasses` + `extraPairs`）。**不要**依赖 `gap`（未验证）。
2. `engineConfig.classes` / `pairClasses` 是**数组整体替换**（API 文档）——本轮探针把 `classes` 只给 USB 两网是因为 `skipNets` 加了其余 174 网；M4 真跑时若只布部分网，同样要用 `skipNets` 限定，否则 classes 数组会覆盖板上原有类（官方提示：「改写 classes/pairClasses 时必须保留仍需的条目」）。
3. 板上已有的 net class 名（如 `90OHM-USB`、`POW-3V3`）若被 LLM 的 constraints 复用/覆盖，属预期行为；M4 如需保留其余类，应在合并时自行补全。
4. 本探针只测了 `USB0_DP/USB0_DN` 一对、一块板；其他板/其他差分对的结论按同一 API 语义外推，M4 实测为准。

## 6. 复现

```bash
cd schematic-revision-skill
export LCEDA_PRO_EXE="<EDA_EXE>"
export EPRJ3_PRISTINE_DIR="<PRISTINE>"
export RUN_REAL_CLI_PCB=1
pytest pcb_cases/test_pcb_pair_class_probe.py -q    # 约 4 分钟；写 evidence/pcb/M4/pairclass_probe.json + logs/
```
