# S0 探针结论（replace 容差边界）

本文件记录 `sch_SourcePrimitiveComponent.replace` 的**实测容差规则**。这些是花了一轮探针才摸出来的，不是从文档抄的——文档只写「是否允许替换由内部容差判定」，没说判什么。

## 1. 环境

- EDA `4.1.128.eafc08c8`
- 母本 `.work/probe-persist`（esp32-s31，176 网 / 759 端 / 243 位号）
- 每次探测都从母本 `cp -r` 到独立副本，**母本全程只读**
- 探针：`scripts/probe_eco_replace.js`（能力位 + 单次替换）、`scripts/probe_symbol_size.js`（批量量尺寸）

## 2. 能力位（7/7 全部可用）

| 能力 | 结果 |
|---|---|
| `sch_SourcePrimitiveComponent.get` | ✅ |
| `sch_SourcePrimitiveComponent.replace` | ✅ |
| `sch_SourcePrimitiveComponent.remove` | ✅ |
| `sch_SourcePrimitiveWire.removePinWires` | ✅ |
| `sch_SourcePrimitiveWire.add` | ✅ |
| `sch_SourceDocument.waitForPersistReady` | ✅ |
| `sch_Document.waitForAllDocsConsistent` | ✅ |

后两个可用很重要：**不需要靠 sleep 猜异步时序**，有官方的落盘/画布就绪等待。

## 3. 容差规则（逐条卡，任一条不过即拒）

| # | 检查项 | 规则 | 实测证据 |
|---|---|---|---|
| 1 | 引脚号集合 | 必须**完全一致** | U8(1–14) → BME280(1–8)：`引脚号集合不一致` |
| 2 | 符号体宽度 | 偏差 **≤5%** | U8(110) → BMI270(70)：`偏差超过 5%（当前 110，目标 70）` |
| 3 | 符号体高度 | 偏差 **≤5%** | U8(80) → QMI8658C(100)：`偏差超过 5%（当前 80，目标 100）` |

> 偏差按 `bodyBBox`（不含引脚伸出部分）算，不是 `fullBBox`。

## 4. 通过的案例（真实同封装替料）

| 位号 | 原器件 | 新器件 | 结果 |
|---|---|---|---|
| `R42` | `0402WGF1003TCE`（100k） | `0402WGF1002TCE`（10k） | ✅ `ok=true`，`identityPreserved=true` |
| `C47` | `CL05B104KO5NNNC`（100nF） | `CL05A105KA5NQNC`（1µF） | ✅ `ok=true`，`identityPreserved=true` |

两者都是 0402、2 脚、bodyBBox 一致（电容均为 21×17），位号与 `primitiveId` **完全保留**。

### 4.1 关键验证：替换后走线保留

这是 ECO 能否成立的技术前提——如果换器件把线弄断，换了等于白换。

对 `C47`（100nF → 1µF）替换后的副本重新导出网表，与母本逐项比对：

| 指标 | 母本 | 替换后 | 结论 |
|---|---|---|---|
| 网络数 | 176 | 176 | 不变 |
| 端点总数 | 759 | 759 | 不变 |
| `C47` 的网络归属 | `AGND:2`、`$5N231:1` | `AGND:2`、`$5N231:1` | **一字不差** |

**结论：`replace` 换器件时保持既有走线，网表拓扑零变化。** 这正是同封装替料应有的行为，也意味着这类 ECO 的
`net_changes` 预期是**空集**（只换料不改网），G11 的判据要写成「diff 必须为空，且与 `net_changes` 空集一致」。

## 5. 被拒的案例（跨封装换型）

| 目标 | 差异 | 拒绝原因 |
|---|---|---|
| `MPU-6500`（C50278） | 25 脚 vs 14 脚 | 引脚号集合不一致 |
| `BME280` | 8 脚 | 引脚号集合不一致 |
| `SHTC3` | 5 脚 | 引脚号集合不一致 |
| `BMI270` | 14 脚，宽 70 | 宽度偏差 36% |
| `LSM6DS3TR` | 14 脚，宽 120 | 宽度偏差 9% |
| `QMI8658C` | 14 脚，高 100 | 高度偏差 25% |
| `LSM6DSL` | 14 脚，100×84 | 宽度偏差 9% |
| `LSM6DSO` | 14 脚，90×80 | 宽度偏差 18% |
| `BMI160` | 14 脚，80×84 | 宽度偏差 27% |
| `ICM-42688-P` | 14 脚，250×80 | 宽度偏差 127% |

另有一次 `MPU-6500` 报 `数据解密失败 / Conversion component format failed`——那是该器件符号源码取不到，属**另一个独立故障**，与容差不相关。

## 6. 结论与影响

**`replace` 的真实语义是「同封装替料」，不是「跨封装换型」。**

- ✅ 适用：断供替代、换品牌、换标称值（降本最主流场景）
- ❌ 不适用：换封装、换引脚数的器件替换

因此 ECO 案例定为 **`C47` 100nF → 1µF 同封装替料**（同时保留 `R42` 100k→10k 作第二个用例），并如实记录「跨封装换型需走 `remove`+`add` 降级路径，会丢 Unique ID/PCB 关联」。

这个边界本身就是有价值的结论：**它说明"保持器件身份"与"任意换型"在 EDA 现有 API 下不可兼得**，不是我们没做到，而是工具约束。

## 7. G10 判据的调整

实测发现**所有器件的 `pins[].direction` 均为 `Undefined`**（测了 U8、MPU-6500、AO3401A、0402 电容、二极管、LDO MT9700-N、双管 NTZD3154NT1G，无一例外）。

即：**库符号没有声明引脚电气方向，无法据此自动判定"电气属性匹配"**。

故 G10 判据改为：

- 依据：**引脚名语义等价**（`1↔1`、`2↔2`，以及 SCL↔SCX / GND↔VSS 等别名）
- 人工审定表：`rules/eco-pin-rule.json`（新增，每条别名需人确认）
- 证据中明确标注：`basis: "pin-name-semantic"`，**不冒充"电气类型匹配"**
- 判定：`pin_map` 每行 `semantic_match=true` 且 `unresolved=[]`

> 诚实说明：这不是"电气属性匹配 100%"，而是"引脚名语义匹配 100%"。`ACCEPTANCE.md` 的 G10 描述需同步订正，不虚标。

## 8. 复现命令

```bash
# 能力位 + 只读探测目标器件
node scripts/probe_eco_replace.js --cli <bin> --project <副本> --ref U8 --out out.json

# 真正执行替换（务必指向副本）
node scripts/probe_eco_replace.js --cli <bin> --project <副本> --ref C47 \
     --newName CL05A105KA5NQNC --mode replace --out out.json

# 批量量候选符号尺寸
node scripts/probe_symbol_size.js --cli <bin> --names "A,B=C123" --out sizes.json
```
