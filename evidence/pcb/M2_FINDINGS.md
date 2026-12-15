# M2 约束链 + M1 DFM 7 项补丁结论（P3 / P4）

> 执行日期 **2026-12-15**（原计划 M2 窗口 D13–D18，提前执行）。
> 对象：`.work/probe-persist/pcb/PCB2.epcb2`（只读母本，sha256 `15e6c230a1b6f3ef…`，执行前后一致）。
> 口径：LLM **只出约束、不出坐标与路径**；未实测字段逐项标 tier，**不虚标**；所有数字来自 `evidence/pcb/M2/*.json` 与重跑的 `evidence/pcb/M1/dfm_before.json`。
> 用户决策落地：① M2 + 7 项 DFM 一起补；② `high_dit` 保持人工写死在 `rules/pcb-rules.json`（**未进**约束 schema）；③ P3 真实调用 LLM。

---

## 1. 交付物

| 文件 | 作用 |
|---|---|
| `rules/pcb-constraint-schema.json` | 约束 schema `pcb-constraint/1`（draft 2020-12，`additionalProperties:false`；字段：`net_classes`/`skip_nets`/`layer_dirs`/`diff_pairs`/`keepouts`/`existing_copper`/`optimization`） |
| `scripts/pcb_board_summary.js` | 离线板况摘要（铜层 / 网名 / 位号 / 计数 / `min_trace_width_mil`），只读 `.epcb2` |
| `src/pcb_constraints.py` | 约束生成 + 三层校验（schema / 禁几何护栏 / 板况护栏）+ 14 例负对照 + 证据写出 + CLI |
| `src/pcb_translate.py` | 纯函数 `translate(constraints, board)` → `props`(`engineConfig`) + `prologue_ops` + warnings + `field_map`；`write_translation_evidence` |
| `evidence/pcb/M2/board_summary.json` | 板况快照（LLM 输入的可复核版本） |
| `evidence/pcb/M2/constraints.json` | 真实 LLM 产出的合规约束 + 校验报告（P3） |
| `evidence/pcb/M2/bad_constraints.json` | 负对照矩阵 14 例全部拦截 + 正样本通过（P3） |
| `evidence/pcb/M2/llm_call.json` | LLM 调用证据（白名单：provider/model/prompt/raw/latency/usage；无 key） |
| `evidence/pcb/M2/translation.json` | 约束 → `engineConfig` 翻译结果 + 逐字段映射表（P4） |
| `rules/jlc-dfm-standards.json`（改） | 补 `sharedDfmStandards`（移植自 `src/dfm/types.ts` `SHARED_DFM_STANDARDS`）；注明 `standards.ts + types.ts` |
| `scripts/lib/dfm_check.js`（改） | 7 项移植（PCB 13/14/17/18；SMT 5/6/7）+ 几何 helper 移植 + 数据层增补（`components`/`designatorTexts`/封装名/焊盘层镜像） |
| `evidence/pcb/M1/dfm_before.json`（重跑） | 25 项 0 skip 的新 before 基线（21 success / 4 error） |
| `pcb_cases/test_pcb_m2_constraints.py` / `test_pcb_m2_translate.py` / `test_pcb_m2_real_llm.py`（gate） | M2 离线单测与真实 LLM 门 |
| `pcb_cases/test_pcb_m1_dfm.py`（改）/ `test_pcb_m1_dfm_patch.py`（新） | DFM 0 skip 断言 + 7 项合成数据明/暗两态单测 |
| `THIRD_PARTY.md` / `evidence/pcb/M1_FINDINGS.md`（改） | 补 geometry helper 署名；M1 溯源加 2026-12-15 补丁注记 |

---

## 2. P3：LLM 约束 100% 过 schema + 护栏

### 2.1 真实 LLM 调用（`llm_call.json` / `constraints.json`）

- provider / model：`deepseek` / `deepseek-flash`（经 `scripts/load_models_env.py --provider deepseek-flash` 注入，密钥不入库）
- 调用次数：**1 次通过**（`attempts=1`），延迟 4135 ms，`finish_reason=stop`，`total_tokens=4516`（reasoning 1704 chars）
- 意图：`USB 差分对与时钟信号优先布线；电源网络（VBUS/ESP_3V3）加宽到 20mil 并高优先级；GND 本轮不参与自动布线；U2 周边 120mil 禁布；已有走线全部重布；使用极速模式。`
- 产出约束（`source: "llm"`，校验 `passed: true`，三类错误均为 0）：
  - `net_classes` 6 个：`90OHM-USB`（USB0_DP/USB0_DN，width_mil 6，priority 95）、`PWR-20MIL`（VBUS/ESP_3V3，20，90）、`CLK-PRI`（XTAL_N/XTAL_P/DVP_XCLK/SD_CLK/SPICLK，4.5，85）、`POW-3V3`（AUD_3V3/IMU_3V3/LCD_3V3/PORT_3V3/SD_3V3/VDD_SPI，12，70）、`POW-5V`（PORT_5V/VCC，12，70）、`POW-BAT`（VBAT，12，65）
  - `skip_nets`: `["GND"]`；`diff_pairs`: `[{"name":"90OHM-USB","positive_net":"USB0_DP","negative_net":"USB0_DN","layers":[1,2]}]`
  - `keepouts`: `[{"anchor_ref":"U2","radius_mil":120,"rule_type":"no_route"}]`
  - `existing_copper: "remove"`；`optimization: "ultra_fast"`
- 如实注记：本次模型输出**省略了** `layer_dirs`（schema 中可选；不是错误）。翻译层按「缺省不编造」处理，未补默认值（`counts.layers=0`）。
- 说明（2026-12-15 审核 + pairClasses 探针后重跑）：第一次运行的环境 `ARK_API_KEY` 返回 401，改用 `models.json` 的 deepseek 通道；审核后修复板况摘要 `refs`（补 0 焊盘元件 `LCD1`）；M4 前置 pairClasses 探针后（见 `M4_PRECHECK.md`）给 schema 的 `diff_pairs` 增加可选 `positive_net/negative_net`、板况摘要增加 `net_classes`/`diff_pairs`，重新真实调用一次——**模型这次给出了 `positive_net/negative_net`**，翻译层因此写出 `extraPairs`。canonical 证据为本次结果（前两版已被覆盖）。
- 板况摘要：`counts.components=244`、`counts.refs=244`（含 0 焊盘安全载波 `LCD1`）；新增 `net_classes` 7 个（与在线 `getAllNetClasses()` 一致）、`diff_pairs=[]`（与在线 `getAllDifferentialPairs()` 一致）、`counts.declared_nets=220`（`.epcb2` NET 记录声明的网名数；其中 44 个无任何焊盘/走线几何，`nets` 仍只取几何网名 176 以与在线 `getAllNetsName()` 口径一致）。

### 2.2 三层校验

| 层 | 实现 | 说明 |
|---|---|---|
| JSON Schema | `rules/pcb-constraint-schema.json` | `additionalProperties:false`；`schema=const pcb-constraint/1`；`board_id` 正则；数值范围 |
| 几何护栏 | `validate_no_geometry` | 递归扫**键名**（`x/y/x1/y1/x2/y2/points/points/path/route/track/polygon/region/outline/coords/bbox` 等 34 个）→ `GEOMETRY_FIELD`；扫**字符串**坐标/路径模式（`(30.5, 42.0)`、`100,200`、`x=12`、`M 10 20` 等）→ `GEOMETRY_STRING`；合法网名/位号/中文意图零误报（单测覆盖） |
| 板况护栏 | `validate_against_board` | `BOARD_ID_MISMATCH` / `UNKNOWN_NET` / `UNKNOWN_LAYER` / `UNKNOWN_REF` / `NET_CONFLICT` / `DUPLICATE_CLASS_NAME` / `WIDTH_BELOW_PROCESS_MIN`（3.54 mil） |

### 2.3 负对照（`bad_constraints.json`）：14/14 拦截

| # | 篡改 | 命中错误码 |
|---|---|---|
| NC01 | 根级 `x`/`y` | `GEOMETRY_FIELD`（+SCHEMA） |
| NC02 | `net_classes[0].points` | `GEOMETRY_FIELD`（+SCHEMA） |
| NC03 | `keepouts[0].path` | `GEOMETRY_FIELD`（+SCHEMA） |
| NC04 | `intent` 含 `(30.5, 42.0)` | `GEOMETRY_STRING` |
| NC05 | `skip_nets[0]="100,200"` | `GEOMETRY_STRING`（+UNKNOWN_NET） |
| NC06 | 根级 `route`/`track` | `GEOMETRY_FIELD`（+SCHEMA） |
| NC07 | 发明网名 `NOT_A_NET` | `UNKNOWN_NET` |
| NC08 | `layer_id=99` | `UNKNOWN_LAYER`（+SCHEMA） |
| NC09 | `width_mil=2`（schema 下限 3） | `SCHEMA`（+WIDTH_BELOW_PROCESS_MIN） |
| NC10 | `width_mil=3.2`（工艺下限 3.54） | `WIDTH_BELOW_PROCESS_MIN` |
| NC11 | 同网既 class 又 skip | `NET_CONFLICT` |
| NC12 | `anchor_ref="U999"` | `UNKNOWN_REF` |
| NC13 | 缺 `board_id` | `SCHEMA` |
| NC14 | `board_id` 与板况不一致 | `BOARD_ID_MISMATCH` |

- 正样本（`valid_constraints`，按真实板况构造）：`passed: true`；负对照 `total 14 / blocked 14 / allBlocked: true`。
- 正/负样本单测另覆盖：嵌套禁键、坐标串、合法串零误报、板况各错误码。

---

## 3. P4：约束 → `engineConfig` 翻译（`translation.json`）

`props` 实际输出（本次证据）：

```json
{
  "optimization": 2,
  "existingPrimitiveMode": "remove",
  "engineConfig": {
    "classes": [
      {"name": "90OHM-USB", "nets": ["USB0_DP","USB0_DN"], "width": 6, "priority": 95},
      {"name": "PWR-20MIL", "nets": ["VBUS","ESP_3V3"], "width": 20, "priority": 90},
      {"name": "CLK-PRI", "nets": ["XTAL_N","XTAL_P","DVP_XCLK","SD_CLK","SPICLK"], "width": 4.5, "priority": 85},
      {"name": "POW-3V3", "nets": ["AUD_3V3","IMU_3V3","LCD_3V3","PORT_3V3","SD_3V3","VDD_SPI"], "width": 12, "priority": 70},
      {"name": "POW-5V", "nets": ["PORT_5V","VCC"], "width": 12, "priority": 70},
      {"name": "POW-BAT", "nets": ["VBAT"], "width": 12, "priority": 65}
    ],
    "skipNets": ["GND"],
    "pairClasses": [{"pairs": ["90OHM-USB"], "layers": [1,2]}],
    "extraPairs": [{"name": "90OHM-USB", "p": "USB0_DP", "n": "USB0_DN"}]
  }
}
```
- `counts`: classes 6 / skip_nets 1 / layers 0 / pair_classes 1 / extra_pairs 1 / keepouts 1。
- `keepouts` 未进 `engineConfig`：进 `prologue_ops`（`op: create_keepout_region`, `anchor_ref: U2`, `radius_mil: 120`, `rule_type: no_route`, `status: deferred_unverified`），并写 warning + `skipped`。
- `warnings` 2 条：`diff_pairs → pairClasses`（按 M4 探针结论：需差分对存在才生效；gap 未观测到差异）；`keepouts` deferred。
- `checks`: `noGeometryInOutput: true`（对整个 translation 对象再跑 `validate_no_geometry`）；`fieldMapComplete: true`。

字段映射表（每行含 `tier` / `ref` / `present`）：

| 约束字段 | 目标 | tier | 依据 |
|---|---|---|---|
| `net_classes[].name` / `.nets` | `engineConfig.classes[].name` / `.nets` | verified | 探针 6 |
| `net_classes[].width_mil` | `engineConfig.classes[].width`（同值） | verified | 探针 6（10→20 生效） |
| `net_classes[].priority` | `engineConfig.classes[].priority` | accepted_unmeasured | 探针 6 下发 100 被接受，未度量效果 |
| `skip_nets` | `engineConfig.skipNets` | verified | 探针 6（线 2263→27） |
| `layer_dirs` | `engineConfig.layers`（`[{id,dir}]`） | accepted_unmeasured | 探针 6 下发 1/2/15/16 未单独度量方向 |
| `diff_pairs` | `engineConfig.pairClasses`（`pairs:[name]`） | verified_conditional | M4 探针 `pairclass_probe.json`：仅当差分对存在（extraPairs/板内既有）才匹配；匹配后 width 生效（12 覆盖 class 8）；gap 无观测差异（unverified） |
| `diff_pairs[].positive_net/.negative_net` | `engineConfig.extraPairs`（`{name,p,n}`） | verified | M4 探针：extraPairs+pairClasses 时 width=12 生效；无 extraPairs 且板内无同名对 → pairClasses 静默不生效（宽度仍 8） |
| `existing_copper` | `props.existingPrimitiveMode` | verified | 探针 6 |
| `optimization` | `props.optimization`（ultra_fast→2, completion→1） | verified | 枚举实读 + 探针 1/6 |
| `keepouts` | `prologue_ops[]` | deferred_unverified | 无已实测画布 Region API；不硬塞 |

- 缺省不编造：`width_mil`/`priority`/`optimization` 缺失时不写对应键；`minimal constraints` → `props == {"engineConfig": {}}`（单测）。
- 护栏纵深：`translate()` 入口再调 `validate_no_geometry`，含几何字段直接 `ValueError`（单测）。

---

## 4. M1 补丁：7 项 DFM 离线移植（当前 `dfm_before.json`）

汇总：**total 25 / success 21 / warning 0 / error 4 / skip 0**（tier=offline-parse；全量 ~0.8s）。

| # | 项 | 结果 | actual | 标准 | 违规数 |
|---|---|---|---|---|---|
| P13 | 最小线距 | success | 线对线 0.102mm | 最小 0.09mm（多层板） | 0 |
| P14 | 焊盘/过孔到线间距 | success | 最小 0.152mm | 最小 0.1mm | 0 |
| P17 | BGA 焊盘 | success | 无 BGA 焊盘 | 直径≥0.2 / 到线≥0.09mm（多层板，仅限沉金） | 0 |
| P18 | 丝印字符 | **error** | 265 字符，最小高度 1.000/粗细 0.150mm | 高度≥0.8mm，粗细≥0.15mm | 4 |
| S1 | 焊接面 | **error** | TOP + BOT（双面）（经济型仅支持单面） | 仅支持单面 | 0 |
| S5 | 最小封装 | **error** | 0201 | 最小 0402 | 10 |
| S6 | 最小IC引脚间距 | **error** | 最小 0.350mm | 最小 0.4mm | 3 |
| S7 | BGA球径间距 | success | 无 BGA 器件 | 最小 0.5mm | 0 |

（其余 17 项与 M1 初版一致，均 success。）

- **数据层增补**：封装名取自 FOOTPRINT 文档 `META.name`（实测 44 个封装，如 `C0201`/`QFN-80_L8.0-W8.0-P0.35-BL-EP5.5`/`BGA-…`）；位号文本取自 main PCB `ATTR key=Designator`（244 条，均带 x/y/fontSize/strokeWidth）；焊盘形状/旋转取 `defaultPad.padType`（RECT 220 / OVAL 124 / POLYGON 1）与 `component.angle + pad.padAngle`。
- **焊盘层镜像修正（影响 S1）**：元件 `layerId=2`（底层，142/244）的顶层焊盘在板上实际位于底层 → 焊盘层按元件所在面镜像（多引脚 12 不变）。修正后本板为双面贴装，economy 仅支持单面 → **S1 由 M1 初版「TOP（单面）success」变为「TOP + BOT（双面）error」**（真实结果；standard 标准才支持双面）。
- **浮点边界（如实保留，未加容差，与官方扩展同为严格 `<`）**：P18 的 4 条违规描边 5.9055 mil → 0.1499997mm < 0.15mm；S6 的 J2 显示 0.400mm 但实际略小于 0.4。U4/U2 为 0.350mm 实超阈。
- **离线等价说明**：#13/#14 按层分组 + bbox 预筛（不改变判据，只跳远距对）；#14 同网跳过用离线 `PAD_NET`/`LINE.netName`，并用 `drc.pcbCopperPolygons` 的点内判定补铜皮网络推断（近似在线扩展的 pour 回溯 + 几何相接推断）；焊盘用矩形精确间距（RECT）/胶囊精确间距（OVAL），与扩展 `padRectToSegClearanceMil`/`padOvalToSegClearanceMil` 同算法。
- **合成数据明/暗两态单测**（`pcb_cases/test_pcb_m1_dfm_patch.py`，8 例）：7 项各自「暗态→error / 明态→success」（含同网跳过、BGA 排除于 IC pitch、无 BGA/无字符分支）+ shared 阈值存在性。

---

## 5. 验证

| 项 | 结果 |
|---|---|
| `pytest pcb_cases/ -q`（离线） | **67 passed / 7 skipped**（6 在线 EDA gate + 1 真实 LLM gate） |
| `RUN_REAL_LLM_PCB=1` + deepseek 注入 → `test_pcb_m2_real_llm.py` | **1 passed**（真实模型一次生成 accepted） |
| `pytest cases/ -q` | **102 passed / 25 skipped**（零回归，未改 `cases/`） |
| 五面 `check_no_secrets.py`（worktree/tracked/evidence/history/personal --no-history） | 0 命中 |
| 母本 sha256 | 执行前后均为 `15e6c230a1b6f3ef…` |
| 约束/翻译确定性 | 离线单测全过；`translation.json` 的 `noGeometryInOutput=true` / `fieldMapComplete=true` |

## 6. 已知边界 / 未验证

- `pairClasses` 已由 M4 前置探针实测（`evidence/pcb/M4/pairclass_probe.json` / `M4_PRECHECK.md`）：匹配须差分对存在（`extraPairs` 定义或板内既有对），匹配后 `width` 生效、`gap` 无观测差异（仍 unverified）；`priority`、`layer_dirs` 仍为 `accepted_unmeasured`。
- `keepouts` 只落 `prologue_ops` 结构化请求（`deferred_unverified`），画布 Region API 未验证，未落地。
- LLM 输出为非确定性：本次省略了部分可选字段（`width_mil`/`layer_dirs`），未影响合规性；不同次调用内容会变，证据记录的是本次真实响应。
- DFM 为离线解析（`tier=offline-parse`），与在线扩展数值可能因数据来源（网络名推断 / 焊盘形状近似 / 元件面镜像）有差异；阈值与判定语义按同一 commit `a384a0f` 移植。
- `high_dit_nets` 按用户决策未进约束 schema，R1 仍读 `rules/pcb-rules.json`。
- 板况 `nets=176`：取自焊盘/走线/过孔上的网名全集（与在线 `getAllNetsName()` 一致）；`.epcb2` 的 `NET` 记录声明 220 个网名（其中 44 个无几何），只用于离线收集 `net_classes`（`netType`）与 `diff_pairs`（`differentialName`，本板为空）。LLM 上下文的合法网名以 176 个为准。

## 7. 复现

```bash
cd schematic-revision-skill
# 板况摘要（离线）
node scripts/pcb_board_summary.js --pcb .work/probe-persist/pcb/PCB2.epcb2 --rules rules/pcb-rules.json
# P3：真实 LLM 生成 + 负对照（密钥经 models.json 注入，不落盘）
python scripts/load_models_env.py --provider deepseek-flash -- python src/pcb_constraints.py \
  --pcb .work/probe-persist/pcb/PCB2.epcb2 \
  --intent "USB 差分对与时钟信号优先布线；电源网络（VBUS/ESP_3V3）加宽到 20mil 并高优先级；GND 本轮不参与自动布线；U2 周边 120mil 禁布；已有走线全部重布；使用极速模式。" \
  --out-dir evidence/pcb/M2
# P4：翻译 + 证据
python src/pcb_translate.py --constraints evidence/pcb/M2/constraints.json \
  --pcb .work/probe-persist/pcb/PCB2.epcb2 --out-dir evidence/pcb/M2
# DFM（25 项 0 skip）
node scripts/dfm_check.js --pcb .work/probe-persist/pcb/PCB2.epcb2 --standards rules/jlc-dfm-standards.json \
  --material FR4 --thickness 1.6 --smt-standard economy --out evidence/pcb/M1/dfm_before.json

pytest pcb_cases/ -q          # 67 passed / 7 skipped
pytest cases/ -q              # 102 passed / 25 skipped
```
