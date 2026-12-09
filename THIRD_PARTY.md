# 第三方代码说明（vendored）

## `scripts/validate.js` + `scripts/lib/`

- **来源**：`easyeda-eprj3-skill`（作者：easyeda-eprj3-skill contributors）
- **许可**：MIT，全文见 `scripts/lib/LICENSE`
- **用途**：对 `.eprj3` 目录工程做**格式结构校验**（index 结构、容器记录、sheet 引用一致性、
  PCB 前导与 PAD_NET 引用等）。
- **为何随仓库分发**：该脚本原本只存在于个人 skill 安装目录（绝对路径），
  第三方克隆本仓库后无法复现结构校验门禁（P0-4）。因此按 MIT 条款原样收录，未做修改。
- **调用方式**：`node scripts/validate.js --dir <工程目录> --json`
- **边界**：它只做格式校验，**不是电气等价证明**；电气等价由真实 CLI 导出网表 + `netlist_diff` 判定。

## 不属于第三方代码的部分

`src/`、`cases/`、`evidence/`、`skills/`、`README.md`、`ACCEPTANCE.md` 均为本项目原创实现。
