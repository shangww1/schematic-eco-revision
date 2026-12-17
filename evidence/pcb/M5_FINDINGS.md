# M5 结论：制造数据与四级一致性校验（P8 / L1–L4）

> 执行日期 **2026-12-17**；EDA 客户端 `4.1.128`（headless，CLI 直连）。
> 对象：**第二轮 7 网布线后的 INA199 板**——`evidence/pcb/M4/round2/run-20261217-000046/commit/after.epcb2.gz`
> 解压后 sha256 `20e5e2db…`（55 焊盘 / 88 走线 / 9 过孔 / 8 个通孔焊盘；2 层）。每次真跑复制到独立工作副本
> （`.work/runs/pcb-m5-real-<ts>/ina199_after`），源板只读。
> 证据：`evidence/pcb/M5/`（`manufacture/*`、`manufacture_consistency.json`、`negative_control.json`、
> `pcb_mfg_report.json`、`logs/`、`MANIFEST.sha256.json`）。
> 口径：`offline-parse+eda-export`——制造数据由官方 CLI 导出，校验由**离线 Python 解析**自算（不复调 EDA 判据）。

---

## 0. 判定汇总（P8：L1–L4）

| 判据 | 状态 | 证据 | 关键数字 |
|---|---|---|---|
| **L1 网表一致性** | **PASS** | `manufacture_consistency.json` `checks.L1` | 在线 `getNetlist()` 55 引脚 == 离线焊盘网表 55 引脚（`(位号,引脚,网络)` 集合完全相等）；位号 21 == BOM 21 == PnP 21；网络 14 个 |
| **L2 Gerber 层** | **PASS** | `checks.L2`、`manufacture/gerber.zip` | 启用层应有 8 个 Gerber（1,2,3,4,5,6,7,11）+ 可选 56(GDD)：实测 present 9 个（含 GDD），**missing/extra/empty = 0**；`G04 Layer` 头与扩展名逐文件一致；GKO 4 段 |
| **L3 钻孔一致性** | **PASS** | `checks.L3` | 跨 `.drl` 去重后 PTH **17** == 过孔 9 + THT 焊盘 8；逐孔径 `{0.300: 9, 1.016: 8}` 完全一致；在线过孔读回 9 == 离线 9；PnP THT 引脚 8 旁证一致 |
| **L4 BOM / PnP** | **PASS** | `checks.L4`、`manufacture/bom.csv`、`manufacture/pnp.csv` | 位号集合三方相等（21）；BOM `Quantity` 合计 21 == PnP 行数 21；坐标全可解析；封装名三方一致；PnP 18 SMD + 3 THT（全 T 面） |

- 汇总：`verdict = PASS`（`summary.passed = 4 / total = 4`）。
- 负对照：`negative_control.json` **13 例**（12 条破坏 + 1 条合法基线）`allBlocked=true`、`allAsExpected=true`、`baselineVerdict=PASS`。
- 配置写入证据：`config = {material: "FR4", thickness_mm: 1.6, layerCount: 2}`（代码默认值，见 `pcb_mfg_validate.DEFAULT_CONFIG`）。

---

## 1. 交付物

| 文件 | 说明 |
|---|---|
| `scripts/pcb_mfg_invoke.js`（新） | 渲染侧执行体（无 require）：`gerber` / `bom` / `pnp` / `layers` / `vias` / `netlist` 六个 action；`gerber` 返回 zip 的 base64，`netlist` 返回 `getNetlist()` 原始 JSON 字符串 |
| `scripts/pcb_mfg_offline.js`（新） | 离线几何事实 CLI：过孔（含孔径 mil）、THT 焊盘（layer=12 且 `pad.hole>0`）、`padsByLayer`、`smdByLayer` |
| `src/pcb_mfg_validate.py`（新） | 纯 Python 解析器（Gerber zip / Excellon / BOM / PnP / 在线网表）+ `evaluate_l1..l4` + `evaluate_all` + `negative_control()`（13 例） |
| `src/pcb_mfg.py`（新） | 编排：open → 6 个 invoke → `manufacture/*` 落盘 → 离线事实 → L1–L4 → `manufacture_consistency.json` + `negative_control.json` + `pcb_mfg_report.json` + 递归 `MANIFEST.sha256.json`；CLI `python src/pcb_mfg.py --board-dir … --out-dir …` |
| `pcb_cases/test_pcb_m5_mfg.py`（新） | 离线：解析器、负对照、L3 跨文件去重、离线事实（布线后板）、FakeBridge 全流程、MANIFEST 防篡改；在线 gate（`RUN_REAL_CLI_PCB=1`）：导出 + L1–L4 + 会话不泄漏 |
| `evidence/pcb/M5/` | `manufacture/{gerber.zip,bom.csv,pnp.csv,netlist_online.json,layers.json,vias_online.json,offline_pad_netlist.json,offline_facts.json}`、`manufacture_consistency.json`、`negative_control.json`、`pcb_mfg_report.json`、`logs/`（10 个 CLI 日志）、`MANIFEST.sha256.json` |

---

## 2. 四级校验口径与实测数字

### 2.1 L1 网表一致性
- 在线：`pcb_Net.getNetlist()`（EasyEDA Pro netlist **2.0.0**）返回的是 **JSON 字符串**（不是对象）；解析
  `components[*].props.Designator` + `pinInfoMap[*].{number, net}` → 21 件 / 55 引脚 / 14 网。
- 离线：`scripts/pcb_pad_netlist.js`（`(ref,num,net,layer)` 排序 + digest `ef5a3dbf…`）。
- 结果：两个集合 `(位号, 引脚, 网络)` 完全相等（`onlyOnline=[] / onlyOffline=[]`）；引脚数 55 == 55。

### 2.2 L2 Gerber 层
- 本机 EDA 4.1.128 导出的 Gerber **没有 `%TF.FileFunction`** 标记 → 用「文件头 `G04 Layer: <name>*` + 扩展名」双查：
  `.GTL→1 / .GBL→2 / .GTO→3 / .GBO→4 / .GTS→5 / .GBS→6 / .GTP→7 / .GBP→8 / .GKO→11 / .GDD→56`。
- 期望层由**启用层（`getAllLayers().layerStatus == 1`）∩ 会出 Gerber 的层（1–8,11）** 推出：
  - 顶/底钢网（7/8）按该面是否有表贴焊盘（`offline_facts.smdByLayer`）决定期望；
  - 丝印（3/4）按该面是否有元件；阻焊（5/6）按该面是否有铜（含 THT）；外层铜 1/2 与板框 11 必需。
- INA199 实测：expected `[1,2,3,4,5,6,7,11]`，present `[1..7,11,56]`，missing/extra/empty 全空；
  - **GBO（底层丝印）是空文件**（D01=0/D03=0）：全板元件都在 T 面、底层无丝印对象 → 不属于「必需非空层」，允许；
  - 底层钢网 **GBP 不存在**：底层无表贴焊盘 → 不属于期望层；
  - GDD（钻孔图，56）为可选层，出现且非空。
- 额外发现：zip 内含 `PCB下单必读.txt`（非 Gerber，归入 `others` 忽略）。

### 2.3 L3 钻孔一致性
- 期望：EDA 过孔数（在线 `vias` 动作 9 个，离线 `pcb_mfg_offline.js` 9 个，二者相等）+ 离线 THT 焊盘孔 8 个（J1×2 / J2×2 / J3×4，`layer=12 && pad.hole>0`，孔径 40 mil = 1.016 mm）= **17**。
- 实测：布线后板 EDA 导出**两个**钻孔文件：
  - `Drill_PTH_Through.DRL`：过孔（T01 0.300 mm × 9）+ THT（T02 1.016 mm × 8）= 17 孔；
  - `Drill_PTH_Through_Via.DRL`：**仅过孔**（0.300 mm × 9），与前者重复 → 三处文件合计 raw 26。
  - 去重规则：跨所有 `.drl` 按 `(x, y, 孔径mm)` 唯一化 → `rawPlatedHoles=26 → duplicatesRemoved=9 → drillPlatedHoles=17`；
  - 逐孔径比对 `expected {0.300: 9, 1.016: 8}` == `actual {0.300: 9, 1.016: 8}`；
  - **决策 B**：PnP 的 THT 引脚数（`SMD=No` 行 Pins 合计 8）只作旁证 `pnpAux.consistent=true / tier=auxiliary_skip`，不作硬门。

### 2.4 L4 BOM / PnP
- BOM（TSV，9 行按 Comment 分组）：位号 21 个、`Quantity` 合计 21、行内数量与 Designator 个数一致、无重复。
- PnP（TSV，21 行，每件一行）：`Mid X/Y` 全部可解析为 mm、`Layer` 全 `T`、`SMD` 18 Yes / 3 No（J1/J2/J3）。
- 位号集合：BOM == PnP == 在线网表（21）；同一位号封装名三方一致（如 `SOT-23-3_LDO`、`SC70-6_INA199`）。

---

## 3. 本轮发现并修订的测量缺陷 / 注意事项

| 项 | 现象 | 处理 |
|---|---|---|
| `drc.js` 读 `pad.hole` | `.epcb2` 的 `hole` 是对象 `{"holeType":"ROUND","width":40,"height":40}`，旧实现只认 number → 通孔焊盘 `hole` 恒 null（L3 离线 THT 数会算成 0） | 修 `drc.js pcbGeometry`（取 `hole.width`）；INA199 8 个 THT、PCB2 4 个；DRC 计数不变；语义指纹/netlist `semantic_sha256` 随重生成同步 |
| 布线后双钻孔文件 | `Drill_PTH_Through.DRL` 已含过孔，`Drill_PTH_Through_Via.DRL` 再列一遍过孔（placement-only 板只有 1 个 DRL） | L3 跨文件按 `(x,y,孔径)` 去重；naive 26 vs 实际 17 |
| Gerber 无 `%TF` | 本机导出头是 `G04 Layer: TopLayer*` 等，不是 Ucamco `%TF.FileFunction` | 用 `G04 Layer` 头 + 扩展名双查（并互相校验） |
| `getNetlist()` 返回类型 | 返回 **JSON 字符串** 而非对象 | `pcb_mfg_invoke.js netlist` 回字符串，Python `json.loads` |
| 空层判定 | GBO 为 0 图元但合法（底层无元件）；底钢网 GBP 不存在也合法（底层无表贴） | L2 期望层/非空要求按板况（`padsByLayer`/`smdByLayer`）推导 |

---

## 4. 已知边界 / 未验证（不虚标）

1. **未实际下单/打板**：`gerber.zip` 只经离线解析校验，未提交 JLC 或打样；无 `flyingProbeTestingFile`。
2. **无 NPTH 场景**：本板无铣孔/非金属化孔（`drillNonPlatedHoles=0`）；L2 也未覆盖 4 层板（内层 15–46 未启用）——层映射与期望规则在 2 层板实测，4 层/含 NPTH 板**未验证**。
3. **坐标级核对未做**：L3 只比「孔数 + 孔径分布」，未逐孔比对钻孔坐标与过孔/THT 焊盘坐标（数量级一致，但未写硬门）。
4. **L2 的「必需非空」是按板况规则推导**，不是 EDA 官方口径；空层允许条件（GBO/GBP）依赖 `offline_facts.smdByLayer` 的判定。
5. **Q6 未做**：离线 25 项 DFM 仍无官方扩展在线交叉对照（`tier=offline-parse`），与 M4 的边界一致。
6. **M5 源板是第二轮 7 网布线后板**（布通率 70.0%），不是全板布线；制造数据只反映该板当前状态（`GND` 未布、无铺铜）。
7. 器件封装为 M3 自绘 inline spec（非官方库器件），BOM 中 Manufacturer/Supplier 字段为空属设计使然。

---

## 5. 回归 / 合规（2026-12-17 实测）

- `pytest pcb_cases/test_pcb_m5_mfg.py -q`：**11 passed / 2 skipped**（未设 `RUN_REAL_CLI_PCB=1` 时在线门 skip）。
- 真实门：`RUN_REAL_CLI_PCB=1 pytest pcb_cases/test_pcb_m5_mfg.py::test_real_m5_manufacture_export -q` → **1 passed**（约 30 s；EDA 会话无泄漏）。
- `pytest pcb_cases/ -q`、`pytest cases/ -q`：见 `AGENTS.md` 基线（本轮新增后同步）。
- 脱敏 `scripts/check_no_secrets.py --scope {worktree,tracked,evidence,history}` 0 命中；证据无个人路径。
- 源板 `round2 after.epcb2.gz` sha 未变（`20e5e2db…`）；`MANIFEST.sha256.json` 递归覆盖 `evidence/pcb/M5/` 全部文件（含 `manufacture/*`、`logs/*`）。

---

## 6. 复现

```bash
# 离线（不需要 EDA）
pytest pcb_cases/test_pcb_m5_mfg.py -q

# 真实 EDA：先准备布线后工作副本（脚本内自动从 round2 after.epcb2.gz 解压到 .work/runs/pcb-m5-real-<ts>）
export LCEDA_PRO_EXE="<EDA_EXE>"
RUN_REAL_CLI_PCB=1 pytest pcb_cases/test_pcb_m5_mfg.py::test_real_m5_manufacture_export -q

# 或直接 CLI 跑（需自备 --board-dir，指向含 pcb/*.epcb2 的布线后工程目录）
python src/pcb_mfg.py --board-dir .work/runs/pcb-m5/ina199_after --out-dir evidence/pcb/M5 --board-id ina199_demo
```
