# 演示视频脚本（4–5 分钟，全部对应真实证据）

> 话题：`#嘉立创EDA AI生态热身赛`
> 主线：**真实客户端、真实工程、真实模型**——改版前后 176 个网络的成员一个没变，且改动真实落盘。

## 拍摄前必须准备（避免临场数字对不上）

| 项 | 值 |
|---|---|
| 母本工程 | `esp32-s31`（5 个原理图页，244 元件 / 176 网络 / 759 绑定端） |
| 客户端 | 嘉立创 EDA 专业版 `4.1.128.eafc08c8` |
| 模型 | DeepSeek `deepseek-flash`（`DEEPSEEK_API_KEY` 只从环境变量注入） |
| 必开证据 | `real_loop_report.json`、`negative_control.json`、`layout_hazard_probe.json`、`disk_persistence.json`、`llm_call.json` |

一键跑（先跑完再录屏，避免等待）：

```bash
export LCEDA_PRO_EXE="/path/to/lceda-pro.exe"
export EPRJ3_PRISTINE_DIR="/path/to/examples/esp32-s31"
export DEEPSEEK_API_KEY="..."
RUN_REAL_CLI=1 RUN_REAL_LLM=1 pytest cases/test_cli_loop.py -q -s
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

## 5:20–5:30 收尾

- 口播："这就是我要证的：AI 可以改原理图，但每一处改动都必须能被你逐项复核。"
- 画面：仓库首页 + 话题标签。

---

## 拍摄提示

- 所有 JSON 用等宽字体，关键数字（176 / 759 / 79→4 / diff=0）高亮放大。
- 负对照与危险探针建议"失败瞬间"给特写：`equivalent: false`、`ROLLBACK`。
- 数字口径只允许来自 `real_loop_report.json`；不要口播离线夹具的历史基线数字（容易被评委判为混淆）。
- **不得把聚合网关与官方网关混算**：已实测 4 家厂商官方网关（DeepSeek / Kimi / 智谱 / MiniMax）+ 火山方舟聚合网关 4 个 model id；按官方网关计 4、按 model id 计 8，逐条见 `evidence/cross_model.md`。
