# 演示视频脚本（约 8 分钟，全部对应真实证据）

> 话题：`#嘉立创EDA AI生态热身赛`
> 主线：**真实客户端、真实工程、真实模型**——原理图改版前后 176 个网络的成员一个没变；PCB 阶段在 INA199 板上用官方 `startAutoRouting` 布关键信号 + 离线护栏 + 字节级回滚 + 制造数据 L1–L4 校验，且逐项留证。

## 拍摄前必须准备（避免临场数字对不上）

| 项 | 值 |
|---|---|
| 母本工程 | `esp32-s31`（5 个原理图页，244 元件 / 176 网络 / 759 绑定端）；PCB：INA199 after 板（21 件 / 55 焊盘 / 14 网） |
| 客户端 | 嘉立创 EDA 专业版 `4.1.128.eafc08c8` |
| 模型 | 原理图 DeepSeek `deepseek-flash`；PCB 约束链 `deepseek-flash`（多模型补测 `kimi-k3.1-pro` / `glm-5.3`）；key 只从环境变量注入 |
| 必开证据（原理图） | `real_loop_report.json`、`negative_control.json`、`layout_hazard_probe.json`、`disk_persistence.json`、`llm_call.json` |
| 必开证据（PCB） | `evidence/pcb/M4/constraints/{llm_call,translation}.json`、`evidence/pcb/M4/round2/run-20261217-000046/commit/{route_result,route_rate_after,drc_before,drc_after,dfm_after}.json`、`evidence/pcb/M4/failure_rollback/run-20261217-151157/{failure_rollback_report,eda_readback}.json`、`evidence/pcb/M5/manufacture_consistency.json`、`evidence/pcb/Q6/online_dfm_crosscheck.json`、`evidence/pcb/M4/multimodel/summary.json` |

一键跑（先跑完再录屏，避免等待）：

```bash
export LCEDA_PRO_EXE="/path/to/lceda-pro.exe"
export EPRJ3_PRISTINE_DIR="/path/to/examples/esp32-s31"
export DEEPSEEK_API_KEY="..."
# 原理图（段 1）
RUN_REAL_CLI=1 RUN_REAL_LLM=1 pytest cases/test_cli_loop.py -q -s
# PCB（段 2，可选真实镜头；无 EDA 时用回放证据）
RUN_REAL_CLI_PCB=1 pytest pcb_cases/test_pcb_m5_mfg.py::test_real_m5_manufacture_export -q   # ~30 s
RUN_REAL_CLI_PCB=1 pytest pcb_cases/test_pcb_m4_real_failure_rollback.py -q                     # ~70 s
```

---

## 0:00–0:35 痛点：改版最怕"改坏电气"

- 画面：`esp32-s31` 的 5 页原理图（OVERVIEW / ESP32-S31 / AUDIO / DEVICE / POWER）快速翻页。
- 口播："这块板有 244 个元件、176 个网络、759 个连接端点。想把它改紧凑一点，最怕的是——布局动了，电气连接被悄悄改坏。人工核网表又慢又容易漏。"
- 字幕：244 元件 / 176 网络 / 759 端；怕的不是改不动，是改坏了没人发现。

## 0:35–1:20 真实链路：从 CLI 到真实网表

- 操作：终端依次出现
  - `lceda-pro doctor` → `bridgeVersion: 4.1.128.eafc08c8`
  - `lceda-pro open --path <.eprj3> --headless true` → 返回 `sessionId`
  - `invoke --code-file scripts/export_netlist.js` → 逐页打开、等待就绪、导出真实网表
- 画面：`evidence/logs/cli_export_before.json`，滚到 `pageNames` 与网表头部。
- 口播："所有网表都不是我手写的，是客户端真实导出的。基线：244 元件、176 网络、759 端点。"
- 字幕：真实 CLI 调用，日志含原始信封。

## 1:20–2:10 意图编译：真实模型在链路里

- 操作：输入意图"把 I2C 相关器件聚拢，其它别动"。
- 画面：`evidence/llm_call.json`
  - `mode: llm`、`success: true`、`model: deepseek-flash`
  - `context_summary.focus_nets` 列出 `AUD_SCL / AUD_SDA / CAM_SCL / IMU_SDA / TP_SCL ...`
  - `compiled.scope_refs` 给出 13 个真实位号
- 口播："模型看到的不是缩略示意，而是真实网表窗口。我专门让 I2C 网络强制进窗口，否则 176 个网络按字母序截断，SDA/SCL 根本进不来。"
- 字幕：LLM 真实返回结构化契约；网络名/位号必须真实存在，否则契约校验直接拒绝。

## 2:10–2:55 安全网：布局改了，网表没变

- 画面：`evidence/real_loop_report.json`
  - `netlistStats.before / afterLayout / readback` 三组均为 `176 / 759`
  - `layoutDiff.equivalent: true`、`guards.passed: true`
  - `verdict: COMMIT`
- 口播："改完布局，再导出一次——176 个网络、759 个端点，成员级 diff 为 0。保存后读回，哈希还是一致。"
- 字幕：改布局 ≠ 改电气；diff=0 由真实导出证明。

## 2:55–3:40 破循环论证：负对照

- 画面：`evidence/negative_control.json`
  - `mutated_ref: U7` → `U7_PROBE`，`diff.equivalent: false`，`can_save: false`，`status: PASS`
- 口播："有人会问：你的 diff 是不是永远返回 0？我故意把 U7 的位号改掉，diff 立刻非 0，保存被拦下，然后回退。这才说明前面那个 0 是真结论。"
- 字幕：负对照——真实改动必须让 diff≠0。

## 3:40–4:25 真工程洞察：移动 U2 会脱线

- 画面：`evidence/layout_hazard_probe.json`
  - `wiredPins: {before: 79, after: 4}`
  - `netlistStats: 176 网/759 端 → 173 网/684 端`
  - `verdict: ROLLBACK`、`finding: detached 75 of 79 wired pins`
- 口播："这是我最想讲的一条：EasyEDA 原理图是靠坐标重合连线的。单独把 U2 挪 200 单位，79 个有线引脚只剩 4 个，176 个网络掉到 173——护栏当场拦下，绝不落盘。所以真正的布局改版必须连导线一起搬，不能只改坐标。"
- 字幕：焊盘没动、线没动，只挪元件 = 断线。护栏识别并回滚。

## 4:25–4:55 落盘可核验（不是"我说保存了"）

- 画面：`evidence/disk_persistence.json`
  - `persisted: true`
  - `differsFromPristine: ["esp32-s31.eprj3", "sch/Schematic2/DEVICE.esch2"]`
  - `saveProbeRaw.probeError`：外部交互权限未启用
- 口播："客户端的 save() 返回 true 我不信。我比对母本、运行前、保存前、保存后四重 sha256：DEVICE 页确实变了，说明改动真落盘了。顺带说，目录式工程是双向同步，写盘发生在 save 之前，所以只盯 save 前后这个窗口会误判。"
- 字幕：save() 布尔值不作为依据；以母本 sha256 差异为准。

## 4:55–5:20 一键复现与边界

- 画面：README「安装与真实联调前置」+ `pytest cases/ -q`（离线）与真实门命令。
- 口播："离线测试验证逻辑，真实门验证真实客户端与真实模型，两层分开标注、绝不混用。示例工程的 sha256 清单在 `evidence/EXAMPLE_PROJECT.md`，你可自行校验后复现。"
- 字幕：离线 / 真实分离；示例工程可校验。

## 5:20–5:50 PCB 阶段 · 约束（P3 / P4）

- 画面：`evidence/pcb/M4/constraints/llm_call.json`（`model: deepseek-flash`、`attempts: 1`、`latency_ms: 1483`）→ `evidence/pcb/M4/constraints/translation.json`（`counts: classes 1 / skip_nets 10 / layers 0 / pair_classes 0`）→ `evidence/pcb/M4/multimodel/summary.json`。
- 口播："模型只出约束、不出坐标：一句话意图编译成 1 个网络类（4 个关键网，线宽 8 mil），其余 10 网进 skipNets；出现坐标或路径字段直接拒（负对照 16/16）。同一意图换 3 家模型（DeepSeek / Kimi / 智谱）都是一次通过、结果一致——但 intent 把网名全列了，属强提示，我不宣称弱意图泛化。"
- 字幕：模型禁坐标；约束三层校验（schema / 几何 / 板况）；3 家模型 1 次通过（枚举度高，不宣称泛化）。

## 5:50–6:30 PCB 阶段 · 官方自动布线 + 护栏（P5 / P6 / P10）

- 画面：`evidence/pcb/M4/round2/run-20261217-000046/commit/route_result.json`（`state: completed`、`partial: false`）→ `route_rate_after.json`（`rate 0.70 = 14/20`；第一轮 4 网 0.7143 = 5/7）→ `drc_before.json` / `drc_after.json`（同口径 14 → 11；第一轮 14 → 12）→ `dfm_after.json`（25/25 success，0 违规）。
- 口播："用官方 `startAutoRouting` 在 INA199 板上布关键信号：第一轮 4 网布通 71.43%，第二轮 7 网 70.0%；`INA_OUT` 两轮没布通、`ADC_IN` 只连上一半，布通率还是下界（铺铜不参与连通判定），我如实讲。护栏：焊盘级网表 digest 前后相等；DRC 同口径不增、只按 error 逐码拦（新增的 D012 折角是 warn，只记录）；25 项 DFM 前后 0 违规。"
- 字幕：P5 71.43% / 70.0%（下界，INA_OUT 未通）；P6 网表一致 + 逐码门禁；P10 DFM 25 项 0 违规（offline-parse）。

## 6:30–7:10 PCB 阶段 · 失败护栏 → 自动回滚（P7）

- 画面：`evidence/pcb/M4/failure_rollback/run-20261217-151157/failure_rollback_report.json`（`trigger: guard_failed`、`forced: false`、`verdict: ROLLBACK`、`drcAfter: {D002: 28, D004: 11, D006: 1}`、`sha_equal/semantic_equal: true`）→ `eda_readback.json`（`ok: true`、`counts.lines: 0`）。
- 口播："我故意把线宽规则收紧到 20 mil 触发护栏：布线后 28 条 D002，P6 当场判 FAIL，`guard_failed`，自动回滚——不是强制注入，`forced=false`；字节级恢复后 sha 和语义指纹都回到 before，重开 EDA 读回走线为 0。另外实测了命令组 `rollbackCommandGroup` 会残留 2 条线，所以回滚主路径用字节级恢复。"
- 字幕：收紧规则 → D002=28 → P6 FAIL → 自动 ROLLBACK（非强制）；回滚后 sha 相等 + 读回 lines=0；命令组回滚残 2 条线。

## 7:10–7:40 PCB 阶段 · 制造数据一致性（P8 / M5）

- 画面：`evidence/pcb/M5/manufacture_consistency.json`（`verdict: PASS`、L1–L4 四项 `passed: true`）→ `checks.L3.detail`（`rawPlatedHoles 26 → duplicatesRemoved 9 → drillPlatedHoles 17 == edaVias 9 + offlineThtPads 8`，`byDiameter {0.300: 9, 1.016: 8}`）→ `negative_control.json`（13 例 allBlocked）。
- 口播："在第二轮布线后的板上导出 Gerber（8 层 + 钻孔图）、钻孔、BOM、贴片坐标、网表，做四级一致性：网表在线与离线 55 引脚相等、位号 21 三方一致；Gerber 层与启用层一一对应、无缺无空；钻孔跨文件去重后 17 孔 = 9 过孔 + 8 通孔焊盘，逐孔径一致；BOM/PnP 数量 21 一致。负对照 13 例全部拦住。但我没下单打板，只是离线解析校验。"
- 字幕：L1–L4 4/4 PASS；L3 17 孔 = 9 过孔 + 8 THT（去重 26→17）；负对照 13/13；未实际打板。

## 7:40–7:55 边界声明

- 画面：`ACCEPTANCE.md` P1–P10 表 + `evidence/pcb/Q6/online_dfm_crosscheck.json`（`available: false, reason: NOT_PRIVATE`）。
- 口播："自动铺铜、全板布线、GND 平面未落地；官方 DFM 探测返回 `NOT_PRIVATE`（仅私有化构建可用），离线 DFM 是移植阈值自算；`keepouts` 等未实测项都标在研。"
- 字幕：未做/未验证项如实标注；DFM 无官方在线对照（NOT_PRIVATE）。

## 7:55–8:10 收尾

- 口播："这就是我要证的：AI 可以改原理图、也可以受约束地动 PCB，但每一处改动都必须能被你逐项复核。"
- 画面：仓库首页 + 话题标签。

---

## 拍摄提示

- 所有 JSON 用等宽字体，关键数字（原理图 176 / 759 / 79→4 / diff=0；PCB 71.43% / 70.0% / 14→12 / 14→11 / D002=28 / 17 孔=9+8 / 4/4 PASS / 13/13）高亮放大。
- 负对照与危险探针建议"失败瞬间"给特写：`equivalent: false`、`ROLLBACK`、`guard_failed`。
- 原理图数字口径只允许来自 `real_loop_report.json`；PCB 数字口径只允许来自 `evidence/pcb/M4_FINDINGS.md` / `M5_FINDINGS.md` / `ACCEPTANCE.md` 最终值；不要口播旧基线（112 / 102 / 792 / 2748 等）。
- **不得把聚合网关与官方网关混算**：已实测 4 家厂商官方网关（DeepSeek / Kimi / 智谱 / MiniMax）+ 火山方舟聚合网关 4 个 model id；按官方网关计 4、按 model id 计 8，逐条见 `evidence/cross_model.md`。PCB 多模型只有 3 家（`evidence/pcb/cross_model_pcb.md`），两者不可混算。
- **PCB 段不得口播**：自动铺铜、全板布线、GND 平面、弱意图泛化、官方 DFM 在线对照、实际打板——均为在研/未做/仅探测。
- P7 必须说"收紧规则触发护栏失败 → 自动回滚"，不能说成自然 DRC 违规；回滚主路径是字节级恢复。
- 录屏画面不要出现个人绝对路径与 API key（证据已脱敏；终端不要 echo 密钥）。
