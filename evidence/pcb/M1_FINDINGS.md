# M1 审查器结论（R1–R5 + DFM 移植，before 基线）

> 执行日期 **2026-12-15**（原计划 D4=12-20 起，提前执行）。
> 对象：`.work/probe-persist/pcb/PCB2.epcb2`（只读母本，sha256 `15e6c230a1b6f3ef…`，审查前后一致）。
> 主路径：**离线 node 解析 `.epcb2`**（S0 探针 4 结论：`pcbGeometry` 的 pours 只有 `{net,layer}`，铜多边形必须自写；板框在 layer 11）。
> 口径：做不了的项写 `skip` + 原因，**不虚标**；本文件所有数字来自 `evidence/pcb/M1/*.json`。

---

## 1. 交付物

| 文件 | 作用 |
|---|---|
| `scripts/lib/drc.js`（改） | ① `pcbGeometry` 的 outline：`polyType==='BOARD_OUTLINE'` 找不到时按板框层（layerType=OUTLINE 且 layerName 含 Board）的 POLY 取 bbox（合并）；② 新增 `pcbCopperPolygons(file)`：FILL/POUR/POURED 的 `path`/`pourFill[].path` → 多边形（含 `parsePathPolys` 处理 `L`/`ARC`/`CIRCLE`/`R`） |
| `scripts/lib/pcb_review.js` | 几何原语（`polygonArea` shoelace / `pointInPolygon` / `pointToPolygonDistance` / `convexHull`）+ `loadGeometry` + R1–R5 |
| `scripts/pcb_review.js` | 审查 CLI：`--pcb --rules [--out]` |
| `scripts/lib/dfm_check.js` | 离线 DFM：25 项（18 PCB + 7 SMT）；`standards.ts` 的 resolve* 等价实现 |
| `scripts/dfm_check.js` | DFM CLI：`--pcb --standards [--material FR4 --thickness 1.6 --smt-standard economy --out]` |
| `scripts/pcb_m1_calibrate.js` | 阈值标定（先量后定） |
| `scripts/pcb_m1_negative.js` | 负对照（每条规则造违规必须被检出） |
| `scripts/pcb_review_invoke.js` | 渲染侧在线交叉（无 require；本轮 EDA 未连接 → skipped） |
| `rules/pcb-rules.json` | R1–R5 声明式规则（阈值 + 来源 + tier） |
| `rules/jlc-dfm-standards.json` | 移植自官方开源扩展 `eext-jlc-order-dfm-checker` v1.0.5 / `a384a0f` / Apache-2.0 的 `standards.ts` 阈值表（注明出处） |
| `src/pcb_reviewer.py` | 编排：调 node → 落证据（sha256） |
| `pcb_cases/test_pcb_m1_review.py` / `_dfm.py` / `_negative.py` | 离线单测 13 个 |
| `evidence/pcb/M1/*.json` | `review_before.json`（P1）/ `geometry_before.json`（P1）/ `negative_control.json`（P2）/ `dfm_before.json`（P10 before）/ `threshold_calibration.json` / `cross_check_online.json`（skipped） |

---

## 2. R1–R5 判定（`evidence/pcb/M1/review_before.json`）

| 规则 | 状态 | 阈值 / 来源 | 实测 |
|---|---|---|---|
| **R1 环路面积** | **fail**（1 条） | `max_loop_area_mil2=50000`；tier=calibrated | 8 个 high_dit 网凸包面积 229 … 199424 mil²；**SD_CLK 199424 > 50000** → 违规。其余 7 个通过（USB0_DP 6982 / USB0_DN 6258 / XTAL_P 229 / XTAL_N 14592 / DVP_PCLK 18001 / DVP_XCLK 19859 / SPICLK 21637） |
| **R2 回流连续性** | **pass**（0 条） | `coverage_radius_mil=30`；ground_nets=[GND, AGND] | 436 个 via 全部被 GND/AGND 铜多边形覆盖（点到多边形距离 0，`vias_covered=436`，220 个地铜多边形） |
| **R3 去耦距离** | **fail**（11 条） | `max_distance_mil=200`；52 对显式配对（标定生成：2 脚电容一端 GND/AGND、另一端电源网 → 同网最近 IC 引脚） | 41 对 ≤200 mil，**11 对超阈**（最远：C13→U2 202.7、C82→U3 204.4、C12→U2 235.9、C55→U5 242、…、C78→U4 434 mil） |
| **R4 开尔文接法** | **skip** | 无阈值（拓扑判定） | PCB2.epcb2 **无 shunt/sense/current 声明组**（`rules.R4.groups=[]`）→ 不判；合成几何明/暗两态在负对照里验过 |
| **R5 线宽/间距** | **fail**（243 条） | `clearance=3.54mil, min_track=3.54mil`（嘉立创 FR4 4 层 1oz → 0.09mm，`jlc-dfm-standards.json`）；经 `drc.runDrc` 过滤 D001/D002 | D001 **243**、D002 0（`drc_all_codes`：D001 243 / D003 8 / D004 59 / D007 1 / D010 436 / D011 4）；证据只存前 20 条样本 + 计数。**2026-12-16 口径修订**：D001 由「线段外接矩形 bbox 间距」改为**精确几何间距**（线段到矩形/线段的真实距离 − 线宽一半），PCB2 上 D001 由 2748 → 243（2026-12-17 再修：焊盘层镜像/旋转 + 过孔按圆形几何入列；修订说明见 §6） |

- 几何摘要：pads 792 / tracks 2263 / vias 436 / strings 21 / 铜多边形 315（fill 13 + pour 15 + poured 287；孤立 POURED 8）/ parse_errors 0。
- 板框：layer 11 的 14 条 POLY 合并 bbox = `0,0 → 2519.685, 2519.6856` mil（64.00×64.00 mm）；改 drc.js 后 `runDrc` 不再报 D005。
- 汇总：`pass 1 / fail 3 / skip 1`。

### 2.1 阈值标定（`threshold_calibration.json`）

| 项 | 实测分布 | 取值 |
|---|---|---|
| R1 凸包面积 | n=8：min 228.8 / p50 14592 / p90 21637 / max 199424 mil² | 50000 mil²（≈32 mm²，取在 p90 与 max 之间，SD_CLK 命中） |
| R2 via→地铜距离 | 436 个 via：min=p50=p90=p99=max=0 | 半径 30 mil（≥ 过孔盘量级；所有通过） |
| R3 配对距离 | 52 对：min 6.1 / p50 … / max 434 mil | 200 mil（计划经验值；41 通过 / 11 超阈） |
| R5 DRC | DEFAULTS（10/8 mil）：D001 2605、D002 1231；嘉立创 4 层 1oz（3.54 mil）：D001 243、D002 0（2026-12-17 口径；旧 bbox 为 4823 / 2748） | 用嘉立创阈值（不用 drc DEFAULTS，否则全是误报） |

### 2.2 负对照（P2，`negative_control.json`）——`all_detected: true`

| 规则 | 构造（PCB2 副本上文本改动，母本只读） | 结果 |
|---|---|---|
| R1 | USB0_DP 一条走线 endX 拉到 startX+2500 | fail，2 条违规（含 USB0_DP） |
| R2 | 把一个 via 挪到远离 GND 铜的空白点 (40,1680)（距 230 mil） | fail，1 条违规 |
| R3 | C17 的 COMPONENT.x 右移 1500 | fail，12 条违规（含 C17） |
| R4 | 合成几何：sense 引脚 net === 电流路径 net | fail 1 条；换成独立网络 → pass（明/暗两态） |
| R5 | 一条走线 width 改 1 mil | fail，D002 1 条（D001 791） |

---

## 3. DFM 25 项（`evidence/pcb/M1/dfm_before.json`，FR4 / 1.6mm / economy）

汇总（2026-12-15 初版）：**25 项 = success 18 / warning 0 / error 0 / skip 7**。tier=offline-parse。

> ⚠️ **2026-12-15 补丁**：M2 轮已移植剩余 7 项（P13/P14/P17/P18/S5/S6/S7）并修正焊盘层随元件所在面镜像，`dfm_before.json` 已重跑为 **success 21 / error 4 / skip 0**（见 §3.4 与 `evidence/pcb/M2_FINDINGS.md`）。下面 §3.1–§3.2 保留 M1 当轮快照口径。

### 3.1 已移植（18 项）

| # | 项 | 结果 | actual | 标准 |
|---|---|---|---|---|
| P1 | 板材类型 | success | FR4 | FR4 / HDI板 / 高频板 / 铝基板 / 铜基板 |
| P2 | 层数 | success | 4层 | 1-64层 |
| P3 | 纵横尺寸 | success | 64.00x64.00mm | 3x3 - 663x593mm |
| P4 | 板厚 | success | 1.6mm | 0.4-4.8mm |
| P5 | 外层铜厚 | success | 1oz | （1oz，2oz） |
| P6 | 内层铜厚 | success | 0.5oz | 0.5oz / 1oz / 2oz |
| P7 | 过孔类型 | success | 通孔 436 | 仅通孔 |
| P8 | 钻孔直径 | success | 0.305-0.305mm | 0.15-6.3mm |
| P9 | 过孔/焊盘外径 | success | 最小0.368mm | 最小0.25mm |
| P10 | 有铜槽孔 | success | 4个（槽宽0.600/槽长1.500mm ×2，0.600/1.200mm ×2） | 最小槽宽0.35mm, 槽长0.7mm |
| P11 | 无铜槽孔 | success | 无槽孔 | 最小槽宽1mm |
| P12 | 最小线宽 | success | 最小0.117mm | 最小0.09mm (多层板) |
| P15 | 有铜插件焊盘焊环 | success | 最小0.600mm | 建议≥0.2 / 极限0.15mm(多层板) |
| P16 | 无铜插件焊盘焊环 | success | 无无铜插件焊盘 | 建议≥0.45mm |
| S1 | 焊接面 | success | TOP（单面） | 仅支持单面 |
| S2 | 层数 | success | 4层 | 支持2/4/6层 |
| S3 | 板厚 | success | 1.6mm | 0.8-1.6mm |
| S4 | 纵横尺寸 | success | 64.00x64.00mm | 10x10 - 470x570mm |

### 3.2 SKIP（7 项，逐项写了原因）

| # | 项 | 原因 |
|---|---|---|
| P13 | 最小线距 | M1 未移植：扩展实现为 O(N²) 线段精确间距（~330 行），离线等价需自写 |
| P14 | 焊盘/过孔到线间距 | M1 未移植：矩形精确间距 + `getConnectedPrimitives` 连通推断（~300 行） |
| P17 | BGA焊盘 | M1 未移植：需 BGA 元件识别 + 焊盘到线间距 |
| P18 | 丝印字符 | M1 未移植：需 ATTR 位号文本几何 + 丝印阈值 |
| S5 | 最小封装 | M1 未移植：需元件 footprint 名 → EIA 封装归一 |
| S6 | 最小IC引脚间距 | M1 未移植：需多引脚元件焊盘坐标聚合 |
| S7 | BGA球径间距 | M1 未移植：需 BGA 识别 + 焊盘坐标聚合 |

> 不虚标：上述 7 项在 M1 初版 `dfm_before.json` 里是 `result: "skip"` + `reason`，**不显示为「通过」**。
> ✅ 2026-12-15 补丁后 7 项均已移植，当前 `dfm_before.json` 无 skip；见 §3.4。

### 3.3 阈值出处

- `rules/jlc-dfm-standards.json`：`eext-jlc-order-dfm-checker` **v1.0.5 / commit `a384a0f42dcd9a2305ca348106b9cf03fba3ae67` / Apache-2.0** 的 `src/dfm/standards.ts` 全量阈值（5 种板材 + 2 档 SMT + 封装表）；`THIRD_PARTY.md` 已署名。
- 行业口径差异：官方扩展默认 18 项 PCB（v1.0.5 有 18 项）；SMT 7 项 → 25 项。

---

## 4. 在线交叉校验

`scripts/pcb_review_invoke.js` 已就绪（渲染侧，无 require）。本轮 `doctor connected=false`（EDA 未连接）→ `cross_check_online.json` 记 **skipped**（不影响 P1/P2/P10 离线结论）。EDA 在线且 `RUN_REAL_CLI_PCB=1` 时可补跑。

---

## 5. 验证

- `pytest cases/ -q` → **102 passed / 25 skipped**（零回归）
- `pytest pcb_cases/ -q` → **17 passed / 6 skipped**（S0 离线 4 + M1 13 通过；6 个在线 gate skip）
- 五面 `check_no_secrets` → 0 命中（见提交前记录）
- 母本 `PCB2.epcb2` sha256 审查前后一致（`15e6c230a1b6f3ef…`）
- R1/R2 无地铜 skip 的误报控制单测通过；R4 合成明/暗两态通过

---

## 6. 已知边界 / 未验证

- R1 的「环路面积」= high_dit 网走线端点凸包面积（mil²），是**近似**（不是完整的「信号路径+回流投影」回路积分）；阈值 50000 mil² 为标定经验值。
- R2 用 GND/AGND 的 POUR/POURED/FILL 多边形判断 via 点是否落在铜内/距边界 ≤30 mil；孤立 POURED（8 个，无 POUR 关联、net 未知）不参与判定。
- R4 简化拓扑：「sense 引脚与电流路径同网」视为在焊盘处短接；PCB2 无此场景（skip）。
- DFM 为**离线移植**（数据来自 `.epcb2` 而非在线 API），与扩展在线版的数值可能有差（tier=offline-parse）；已移植 18 项之外 7 项 skip。
- DFM 的板材/板厚由参数给定（FR4 / 1.6mm），与扩展对话框手填一致（非设计文件读取）。
- M1 只做审查（不写 PCB）；after 对比留给 M4。

### 6.1 2026-12-16 口径修订（M4 真实布线暴露的测量缺陷）

M4 在 INA199 上跑官方自动布线后，离线 DRC 给出 24 条「新违规」，逐条复核发现三处测量缺陷并已修（`scripts/lib/drc.js`）：

| 项 | 问题 | 修订 | 影响（PCB2 母本） |
|---|---|---|---|
| **D001 间距** | 旧实现用线段**外接矩形 bbox** 再算 rect 间距；45° 斜线的 bbox 远大于真实铜皮 → 误报（INA199 上 9 条 D001 精确间距 6.33–30.97 mil 全部达标） | 改为**精确几何**：track–track 用线段间距 − 两线宽/2；track–pad 用线段到矩形距离 − 线宽/2；pad–pad 不变 | D001：R5 口径 2748 → **243**；DEFAULTS 口径 4823 → **2605** |
| **D009 钻径** | `minDrill: 12` mil 与 0.30 mm（=11.811 mil）取整不一致 → 0.3 mm 标准过孔（hole=11.811）被误判 | `minDrill` 改 11.81（0.30 mm 精确值） | PCB2 无 D009（无影响） |
| **D012 折角** | 0.35 mil 的焊盘旁微段（路由器数值尾巴）与 45° 段相接，算出 44.84° < 45° → 误报 | 折角检查忽略 < 1 mil 的微段 | PCB2 无 D012（无影响） |

- 受影响的 M1 证据已重生成：`review_before.json`、`geometry_before.json`、`threshold_calibration.json`、`negative_control.json`；`test_pcb_m1_review.py` 对应数字更新（4823→2605、2748→243）。
- 另有 P6 口径对齐（M4 编排器）：`drc_before/after` 统一按 routed 规则集评估（0 走线的 before 板也评 D004/D006），不再与 placed-only 模式的 0 条混比。

### 6.2 2026-12-17 再修（ChatGPT 评审采纳）

ChatGPT 评审指出三处新的测量缺陷，均属实且与 §6.1 已修项不同，已修 `scripts/lib/drc.js`：

| 项 | 问题 | 修订 | 影响（PCB2 母本） |
|---|---|---|---|
| **焊盘层镜像** | `pcbGeometry` 对底层元件的表贴焊盘仍记 layer=1，跨层间距误判 | 仿 `dfm_check.js`：`compOnBottom = Number(b.layerId)===2` → pad layer 2（通孔 12 不变） | 与旋转修正合并后 D001 792 → 243 |
| **焊盘旋转宽高** | 90°/270° 焊盘宽高未交换，AABB 失真 | `rotDeg=(b.angle||0)+(pb.padAngle||0)`，模 180=90 时交换 w/h（dfm 保留 rotRad 走多边形口径，不冲突） | 同上 |
| **过孔未入铜 + D004 死并查集** | copper 仅含 tracks/pads，过孔不参与 D001/D003；D004 用局部 `attached.filter`，并查集 uf 是死代码 | via 按**圆形几何**入列（cx/cy/r，避免 AABB 在 45° 高估 √2 倍导致假阳性 — 实测 track↔via 2.7 mil 系假阳性，圆算后 ≥3.94）；D004 改用 `find(keyPoint(pad))===find('net:'+net)` | R5 D001 792 → 243；DEFAULTS 2787 → 2605；D003 9→8、D011 12→4 |

- M1 / M4 证据已用 `.epcb2.gz` 快照离线重生成（无需重跑 EDA）；`semantic_sha256` / 网表 digest 随镜像与旋转修正同步变化，**before/after 相等性结论不变**，`file_sha256` 不变。
- P6 门禁同步升级为逐码+严重度（`src/pcb_orchestrator.py evaluate_p6`）：默认只拦 error 类新增；D012(warn) 只记录不拦；「D004 降幅掩盖 D001 error 新增」已列为硬负对照（`NC_P6_masked_increase`）。

---

## 7. 复现

```bash
# 离线（不需要 EDA）
node scripts/pcb_review.js --pcb .work/probe-persist/pcb/PCB2.epcb2 \
     --rules rules/pcb-rules.json --out /tmp/review.json
node scripts/dfm_check.js --pcb .work/probe-persist/pcb/PCB2.epcb2 \
     --standards rules/jlc-dfm-standards.json --material FR4 --thickness 1.6 \
     --smt-standard economy --out /tmp/dfm.json
node scripts/pcb_m1_calibrate.js      # 阈值标定 → evidence/pcb/M1/threshold_calibration.json
node scripts/pcb_m1_negative.js       # 负对照 → evidence/pcb/M1/negative_control.json
python -c "import sys; sys.path.insert(0,'src'); import pcb_reviewer as p; p.write_evidence('.work/probe-persist/pcb/PCB2.epcb2')"

pytest pcb_cases/ -q      # 17 passed / 6 skipped
pytest cases/ -q          # 102 passed / 25 skipped
```

### 3.4 2026-12-15 补丁（7 项移植 + 焊盘层镜像修正，当前 `dfm_before.json` 口径）

补丁原因：M2 轮同时补齐 `rules/jlc-dfm-standards.json` 的 `sharedDfmStandards` 与 `scripts/lib/dfm_check.js` 的 7 项离线实现；
并从 FOOTPRINT 文档 `META.name` 取封装名、按元件所在面镜像焊盘层（此前焊盘全按 footprint 顶层记，导致双面贴装被记成单面）。

| # | 项 | 结果 | actual | 标准 | 违规数 |
|---|---|---|---|---|---|
| P13 | 最小线距 | success | 线对线 0.102mm | 最小 0.09mm（多层板） | 0 |
| P14 | 焊盘/过孔到线间距 | success | 最小 0.152mm | 最小 0.1mm | 0 |
| P17 | BGA 焊盘 | success | 无 BGA 焊盘 | 直径≥0.2 / 到线≥0.09mm（多层板，仅限沉金） | 0 |
| P18 | 丝印字符 | **error** | 265 个字符，最小高度 1.000/粗细 0.150mm | 高度≥0.8mm，粗细≥0.15mm | 4 |
| S1 | 焊接面 | **error** | TOP + BOT（双面）（经济型仅支持单面） | 仅支持单面 | 0 |
| S5 | 最小封装 | **error** | 0201 | 最小 0402 | 10 |
| S6 | 最小IC引脚间距 | **error** | 最小 0.350mm | 最小 0.4mm | 3 |
| S7 | BGA球径间距 | success | 无 BGA 器件 | 最小 0.5mm | 0 |

- 补丁后汇总：`total 25 / success 21 / warning 0 / error 4 / skip 0`；全量离线耗时 ~0.8s。
- P18 的 4 条违规为边界浮点：描边 5.9055 mil → 0.1499997mm < 0.15mm（官方扩展同为严格 `<` 比较，未加容差以保持等价）；
- S6 的 J2 0.400mm 同样为浮点边界（显示 0.400 但略小于 0.4）；U4/U2 为 0.350mm 实超阈；
- S1 变 error 是焊盘层镜像修正后的真实结果（本板双面贴装，economy 仅支持单面；标准型 standard 才支持双面）。
