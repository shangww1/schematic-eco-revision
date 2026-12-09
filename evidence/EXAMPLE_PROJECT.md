# 示例工程获取与校验（第三方复现前提）

本仓库**不收录** `.esch2` / `.epcb2` 等二进制工程文件（体积约 11 MB，且属于他人示例资产）。
真实闭环使用嘉立创官方 skill 自带示例 `esp32-s31`，按下面步骤获取并校验即可完全复现。

## 1. 获取

示例来自 `easyeda-eprj3-skill`（MIT License）：

- 本地已安装该 skill：目录 `.../easyeda-eprj3-skill/examples/esp32-s31/`
- 未安装：从该 skill 的发布源获取同名示例目录

**它必须作为只读母本使用**：任何运行都不得写入它。本仓库的 `workspace.reset_workspace()`
会把母本复制到独立工作目录（`EPRJ3_WORKSPACE_ROOT`），只改副本。

## 2. 校验（防止用错版本导致数字对不上）

母本应为 **9 个文件 / 11,117,946 字节**，关键文件 sha256 前 16 位：

| 文件 | 字节 | sha256[:16] |
|---|---:|---|
| `esp32-s31.eprj3` | 3,240 | `06eef708531adf3b` |
| `sch/Schematic2/OVERVIEW.esch2` | 222,547 | `bd372b19dc66e697` |
| `sch/Schematic2/ESP32-S31.esch2` | 1,878,692 | `a79dcd50c1ff27f1` |
| `sch/Schematic2/AUDIO.esch2` | 1,201,737 | `26b83e9e98faf36e` |
| `sch/Schematic2/DEVICE.esch2` | 1,573,111 | `59b5113ea322ff17` |
| `sch/Schematic2/POWER.esch2` | 2,071,069 | `fd3505986e43c7df` |
| `sch/Schematic2/Schematic2.ecfg` | 961 | `c614c07b171b455b` |
| `pcb/PCB2.epcb2` | 4,160,613 | `15e6c230a1b6f3ef` |
| `eprj3-intro.md` | 5,976 | `aa51d38bb0c3cc0f` |

一键校验：

```bash
python - <<'PY'
import hashlib, pathlib, os
root = pathlib.Path(os.environ["EPRJ3_PRISTINE_DIR"])
expect = {
 "esp32-s31.eprj3": "06eef708531adf3b",
 "sch/Schematic2/ESP32-S31.esch2": "a79dcd50c1ff27f1",
 "sch/Schematic2/DEVICE.esch2": "59b5113ea322ff17",
}
for rel, want in expect.items():
    got = hashlib.sha256((root / rel).read_bytes()).hexdigest()[:16]
    print(("OK  " if got == want else "MISMATCH ") + rel, got)
PY
```

## 3. 母本的基线数字（用于对齐证据）

| 指标 | 值 | 来源 |
|---|---:|---|
| 原理图页数 | 5 | `netlist_before.json:pageNames` |
| 元件数 | 244 | `real_loop_report.json:netlistStats.before.components` |
| 网络数 | 176 | `netlistStats.before.nets` |
| 绑定端数 | 759 | `netlistStats.before.endpoints` |
| DRC 基线错误 | 1（`DIFFERENCEPAIRINPAIR`） | `drc.baselineErrorCount` |
| 结构校验告警 | 逐条 1106 / 去重 726 | `structure.totalErrorCount` / `structure.dedupBaselineErrorCount` |

> 若你看到的数字不是 176 / 759 / 244，说明母本版本不符，或工作副本未从母本重置（被历史改动污染）。
> 这两种情况都会让"改版前后 diff=0"失去意义。
