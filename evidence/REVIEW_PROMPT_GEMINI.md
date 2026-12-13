# 给 Gemini 的项目评审材料（现状评审 + 补齐路线）

> **首页必读：本项目 PCB 为零实现。** 只有原理图闭环（改版 / 子系统级增量生成 / 相对基线 DRC 不新增）有可复核证据。
> 群内「别人用 AI 做出了 PCB」属二手观察，无截图、无工程文件、无可复核指标，不能作为实证对比。
> 本材料的目的是：让 Gemini 在知道这些边界的前提下，评审现状并给出补齐 PCB 的路线图，**而不是编造一个已经存在的 PCB 能力**。

---

## 使用方式

1. 复制本文「一、评审提示词」代码块的**全部内容**，粘贴到 Gemini 网页版。
2. 按「三、提交顺序」分 4 轮粘贴材料；每轮开头重复那条诚实边界锚点。
3. 第 4 轮要求 Gemini 严格按「四、期望输出格式」输出三块内容。
4. 本文第 2、5 节是给你自己看的（准备清单与脱敏），**不要粘给 Gemini**。

---

## 一、评审提示词（整段复制）

```text
# 角色
你是资深硬件/EDA 架构师 + AI Agent 评审专家。请仅基于我提供的材料，对这个项目做「现状评审 + 补齐路线」分析。不要放宽、不要脑补。

# 一、背景与终极目标
项目目标：用一句话完成「元件选型 → 原理图设计 → PCB 布局布线/铺铜 → 一次性通过 DRC」全流程。
目标板是功率 + 高速 + 敏感模拟混合信号板：爬电距离、阻抗、回流路径、铺铜、等长约束都很关键。

# 二、诚实边界（最高优先级，违反即判本次评审无效）
1. 项目现状：只有「原理图闭环」有可复核证据。PCB 是零实现——仓库内的 pcb-plan.js / pcb-preamble.js / drc.js 是孤儿代码，依赖仓库中并不存在的 build.js；drc.js 源码注释明确写着 never routes / never pours；gen_apply.js 第 219 行 autoLayout=false；主流程只调用原理图 DRC（drc_probe.js）。
2. 关于 ChatGPT 对比：这条信息来自群内二手观察，没有截图、没有工程文件、没有任何可复核指标。因此你只能输出一句：「材料中无 ChatGPT 可复核产物，无法做实证对比」。严禁量化差距有多大，严禁编造对方的实现方式，严禁写「对方做了 XX 而我们没做」这类无证据的推断。
3. 严禁假设本项目已具备 PCB 布线、铺铜或 DRC 归零能力。所有结论必须绑定到我提供的具体文件名与字段名；材料没写的就写「材料未提供」。

# 三、逐项评审要点
1. 元件选型依据：材料是否记录了电压/电流/成本/封装的权衡过程，还是只记录「搜到了什么」（name / supplierId / pinCount / footprint）。
2. 原理图完整性与约束：网表导出与等价 diff 的证据链、锁定网机制、跨页一致性、约束如何表达与校验。
3. PCB 布局与调整记录：是否存在真实的布局/布线/铺铜记录与可复核产物；如果没有，明确指出断点在哪一层。
4. DRC 问题与整改目标：基线错误与新增错误的口径，距离「一次性通过」还差什么。

# 四、数字口径铁律（不得混淆）
- 244 元件 / 176 网 / 759 端点 / 5 页只属于真实工程，唯一来源是 real_loop_report.json 的 netlistStats；离线夹具的 38 / 23 / 123 不得混用。
- 结构检查 726（去重）与 1106（逐条）是两个口径，不可互换。
- DRC：drcBaselineCount=1 是基线存量，drcNewCount=0 是新增 0（不是总数 0），gate=false。验收口径是「不得相对基线新增」，不是「绝对零错误」。
- G17 生成探针是 176→177 网；G18 子系统级增量生成是 176→176 网、759→763 端点。两者不可混写。

# 五、输出要求（严格按这三块输出，不要加别的章节）
## A. 评审结论
先用一句话给总体结论。然后用表格按 5 个维度评级：元件选型依据 / 原理图闭环 / PCB 实现 / DRC 归零 / 证据可复核性。
表格列：维度｜等级｜支撑证据文件｜一句话理由。
等级只能用这四个词之一：已验证 / 部分验证 / 无证据 / 明确缺失。

## B. 差距分析
用四级断点表逐项标注：
- L1 = 已实现且有证据
- L2 = 有代码但未接入主流程
- L3 = 仅声明、无证据
- L4 = 完全缺失
表格列：能力项｜现状｜目标｜断点级别｜证据或缺失说明。
至少覆盖：意图编译、器件选型、原理图改版、PCB 布局、PCB 布线、PCB 铺铜、DRC 归零、一次性通过。

## C. 改进建议
按 P0 / P1 / P2 分级，表格列：优先级｜具体动作｜绑定材料｜验收判据｜先做什么。
表格之后必须单列一节「混合信号板 PCB 技术要点清单」，逐条覆盖下面 8 项：
1. 爬电距离与安规间距
2. 阻抗控制与叠层设计
3. 关键信号回流路径
4. 差分对与等长
5. 铺铜孤岛与地平面完整性
6. 热焊盘与散热
7. 功率与敏感模拟分区
8. 高速串扰
每项写三列：为何关键｜当前材料中是否可见对应设计｜建议如何实现与验证。

# 六、输出约束
- 只基于我提供的材料下结论；材料未覆盖的写「材料未提供」，不要臆测、不要补全。
- 每条结论与每条建议都必须引用具体文件名或字段名。
- 若材料内部数字冲突，指出冲突，并按第四节的数字铁律为准。
- 禁止虚构 ChatGPT 成果；禁止假设已有 PCB 实现；禁止把「新增 0」写成「DRC 通过」。
```

---

## 二、材料摘要（可直接粘贴，已脱敏）

这几段是给你**直接复制进对话**的浓缩材料，避免贴大文件和本机路径。

### 2.1 唯一数字来源（来自 `evidence/real_loop_report.json` → `netlistStats`）

```json
{
  "before":      { "nets": 176, "endpoints": 759, "components": 244 },
  "afterLayout": { "nets": 176, "endpoints": 759 },
  "readback":    { "nets": 176, "endpoints": 759 }
}
```

### 2.2 DRC 实况（来自 `evidence/logs/cli_drc.json`，文本日志，仅摘字段）

```json
{
  "gate": false,
  "errorCount": 1,
  "warnCount": 5,
  "errorRules": ["DIFFERENCEPAIRINPAIR"],
  "warnRules": ["SHOWDANDLING", "NETOBJECTONGRID", "ATTRMATCHCODE"]
}
```

> 这是**原理图 DRC**，不是 PCB DRC。`gate=false`、`errorCount=1`，从未达到「一次性通过」。

### 2.3 G18 生成式闭环（来自 `run-gen-5709308/` 与 `run-gen-4926211/`）

```json
{
  "verdict": "COMMIT",
  "persisted": true,
  "crossCheck": [],
  "steps": ["export_before","resolve","contract","cross_check","non_circular",
            "apply","guards","drc_structure","readback","persisted"],
  "_steps说明": "源文件中每步是含 ok 字段的对象；此处只列步骤名，10 步 ok 全为 true",
  "nets": "176 → 176",
  "endpoints": "759 → 763 (+4)",
  "device": { "name": "SHTC3", "supplierId": "C9900176667", "pinCount": 5 },
  "attach": ["U90.1→IMU_3V3", "U90.2→IMU_SCL", "U90.3→IMU_SDA", "U90.4→GND"],
  "ncPlan": ["U90.5"],
  "drcNewCount": 0,
  "structureNewCount": 0,
  "independentRerun": "run-gen-4926211 同构 COMMIT"
}
```

### 2.4 PCB 断点证据（三行原文，直接贴）

```text
scripts/lib/drc.js:348   // this skill never routes, so its own boards run in placed-only mode.
scripts/lib/drc.js:362   fix: `add the ground pour in the EasyEDA client (this skill never pours); ...`
scripts/gen_apply.js:219 autoLayout: false
scripts/build.js         [不存在] —— pcb-plan.js / drc.js / intake.js 均引用它
```

### 2.5 选型证据的字段边界（来自 `resolve_compiler.json`）

```json
{
  "requests": [{ "key": "C9900176667", "lcsc": "C9900176667",
                 "name": "SHTC3 I2C temperature humidity sensor" }],
  "candidates": [{ "name": "SHTC3", "supplierId": "C9900176667", "pinCount": 5 }]
}
```

> 证据只记录「搜到了什么」。**没有**电压、电流、成本、封装、温漂、噪声等任何选型权衡字段。

---

## 三、文件准备清单（按轮次，必交 / 选交）

> 网页版粘贴总量控制在 **150KB 以内**。必交约 85KB；代码只贴关键片段，不贴全文。

| 轮 | 文件 | 形式 | 必/选 | 给 Gemini 看什么 |
|---|---|---|---|---|
| 1 | `README.md`（117 行） | 全文 | 必 | 项目自述、核心能力、已知限制 |
| 1 | `ACCEPTANCE.md`（46 行） | 全文 | 必 | G1–G18 验收表、G10–G12「下一轮」、数字口径注 |
| 1 | `skills/SKILL.md`（77 行） | 全文 | 必 | 10 条铁律、十步闭环 |
| 1 | `evidence/README.md`、`cross_model.md`、`MULTI_PROVIDER.md` | 全文 | 必 | 证据分层；8 model id / 4 家官方网关，**无 OpenAI** |
| 2 | `evidence/VIDEO_SCRIPT_G18.md`、`EXAMPLE_PROJECT.md` | 全文 | 必 | 一句话→生成的叙事、母本校验 |
| 2 | `run-gen-5709308/{run_loop_report,gen_contract,gen_guards_report,resolve_compiler,drc_structure}.json` | 全文（约 10KB） | 必 | COMMIT / persisted / crossCheck=[] / A1-A4 / DRC 新增 0 |
| 2 | `guards/guard_nc_g{1,2,3}.json` | 全文 | 必 | 3 个负对照 GUARD_BLOCKED |
| 2 | `run-gen-4926211/run_loop_report.json` | 仅 verdict/persisted/crossCheck/端点/器件 | 选 | 第二次独立运行同构成功 |
| 3 | 本文 2.1–2.3 三摘要 | 全文 | 必 | 唯一数字来源、DRC、G18；**不要贴 173KB 原文** |
| 3 | `evidence/integrity.json`、`equivalence_report.json` | 全文 | 选 | sha256 为准、网表等价 diff |
| 4 | `src/gen_compiler.py` 的 `select_devices` / `_pool_lookup` | 片段 | 必 | 选型是"说要什么搜什么"的实现证据 |
| 4 | `src/gen_guards.py` 的 A1/A2/B/C 判定 | 片段 | 必 | 护栏实现 |
| 4 | `src/generation_chain.py` 的 `run_generation` | 片段 | 必 | 十步执行链与 cross_check |
| 4 | 本文 2.4 PCB 断点三行 | 全文 | 必 | PCB 零实现的铁证 |
| 4 | `rules/device-pool.json`、`gen-schema.json` | 全文（约 10KB） | 选 | 9 个候选、契约结构 |

**`.gz` 网表（206 份）不贴原文**。如需要，只给这一行摘要：

```text
文件：netlist_before.json.gz ｜ schema: sch-netlist/1 ｜ 5页/244元件/176网/759端 ｜
用途：等价基线 ｜ sha256 前16位：<取文件 MANIFEST 中的值>
```

---

## 四、提交顺序（4 轮）

| 轮 | 粘贴内容 | 贴完发这句 |
|---|---|---|
| 1 | 第一节提示词全文 + 第 1 批文件/摘要 2.1 | "以上是项目自述与验收口径。请先复述你理解的诚实边界和数字铁律，暂不下结论。" |
| 2 | 摘要 2.3 + 第 2 批生成式证据 | "这是原理图闭环与 G18 增量生成的可复核证据。请核对证据链是否闭合。" |
| 3 | 摘要 2.2 + 第 3 批数字与 DRC | "这是唯一数字来源与 DRC 实况。注意 gate=false，不要写成 DRC 通过。" |
| 4 | 摘要 2.4 / 2.5 + 第 4 批代码断点 + 规则 | "这是规则、关键代码与 PCB 断点证据。现在严格按第五节输出 A/B/C 三块，不要加别的章节。" |

**每轮开头重复这一行锚点**：

```text
【诚实边界重申】PCB 零实现；ChatGPT 无实证对比；DRC 是「新增 0」不是「总数 0」。
```

**第 4 轮结束时**，如果 Gemini 没有先复述诚实边界就开始输出，立刻补一句：

```text
先回答：你认为这个项目目前有没有 PCB 布线能力？证据是哪一行？然后再输出三块评审。
```

---

## 五、期望输出格式（把这段贴给 Gemini 作为格式模板）

```text
## A. 评审结论
一句话总论：...

| 维度 | 等级 | 支撑证据文件 | 理由 |
|---|---|---|---|
| 元件选型依据 | ... | ... | ... |
| 原理图闭环 | ... | ... | ... |
| PCB 实现 | ... | ... | ... |
| DRC 归零 | ... | ... | ... |
| 证据可复核性 | ... | ... | ... |

## B. 差距分析
| 能力项 | 现状 | 目标 | 断点级别 | 证据或缺失说明 |
|---|---|---|---|---|
| 意图编译 | ... | ... | L? | ... |
| 器件选型 | ... | ... | L? | ... |
| 原理图改版 | ... | ... | L? | ... |
| PCB 布局 | ... | ... | L? | ... |
| PCB 布线 | ... | ... | L? | ... |
| PCB 铺铜 | ... | ... | L? | ... |
| DRC 归零 | ... | ... | L? | ... |
| 一次性通过 | ... | ... | L? | ... |

## C. 改进建议
| 优先级 | 具体动作 | 绑定材料 | 验收判据 | 先做什么 |
|---|---|---|---|---|
| P0 | ... | ... | ... | ... |
| P1 | ... | ... | ... | ... |
| P2 | ... | ... | ... | ... |

### 混合信号板 PCB 技术要点清单
| 技术要点 | 为何关键 | 当前材料中是否可见 | 建议实现与验证 |
|---|---|---|---|
| 爬电距离与安规间距 | ... | ... | ... |
| 阻抗控制与叠层 | ... | ... | ... |
| 关键信号回流路径 | ... | ... | ... |
| 差分对与等长 | ... | ... | ... |
| 铺铜孤岛与地平面 | ... | ... | ... |
| 热焊盘与散热 | ... | ... | ... |
| 功率/模拟分区 | ... | ... | ... |
| 高速串扰 | ... | ... | ... |
```

---

## 六、脱敏提醒（给你看，不要贴给 Gemini）

| 敏感项 | 位置 | 处理 |
|---|---|---|
| `C:/eda/lceda-pro-4.1.100/lceda-pro.exe` | `evidence/logs/*.json`（约 23 份，DRC 日志首行就有） | **只贴本文 2.2 的四字段摘要**，不贴日志原文 |
| `C:\eda\video_work` | `VIDEO_SCRIPT_G18.md:131` | 若贴该文件，把这行改成 `<WORKDIR>` |
| GitHub 账号 `shangww1` | `.git/config` | 不贴该文件 |
| 真实 API key / 用户名路径 | 全仓历史已清洗（0 命中） | 无需处理 |

---

## 七、自检清单

- [x] 提示词整段可复制，无占位符、无省略号
- [x] 诚实边界置顶，标注「违反即判本次评审无效」
- [x] 明确写出「材料中无 ChatGPT 可复核产物，无法做实证对比」
- [x] 8 项混合信号板技术要点齐全
- [x] 清单区分必交/选交，总量 ≤150KB
- [x] DRC 日志标注「文本日志、只摘字段、不可全文贴」
- [x] 文档中不含本机绝对路径与账号（本文 2.4 的三行是源码片段，无个人路径）
