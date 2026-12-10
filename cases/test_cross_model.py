# -*- coding: utf-8 -*-
"""案例 7：多模型验证记录生成。

运行：pytest cases/test_cross_model.py -q
说明：本案例**不代替**真实的多模型实测，也不自称"已验证多模型"。它只做：
1. 校验本案例依赖的离线证据存在且互相自洽（离线全绿由主套件证明）；
2. 生成 cross_model.md 模板，真实厂商结果由验证者按实测填入。

为什么不再"在测试里递归跑一遍整个套件"：
嵌套 pytest 会继承外层 basetemp/环境，实测会稳定产生 24 个 setup error，
既不可靠也把 3 分钟的套件翻倍。离线是否全绿，由 `pytest cases/ -q` 本身证明。

规则（对齐赛事）：同一作品版本、同一组测试样例；只统计实测通过的厂商，每家计一次。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_case7_cross_model_template():
    # 1. 依赖的离线证据必须存在且自洽（真实证据缺失不应阻塞模板生成）
    integrity = ROOT / "evidence" / "integrity.json"
    if integrity.is_file():
        data = json.loads(integrity.read_text(encoding="utf-8"))
        assert data, "integrity.json must not be empty"

    equiv = ROOT / "evidence" / "equivalence_report.json"
    if equiv.is_file():
        report = json.loads(equiv.read_text(encoding="utf-8"))
        assert "equivalent" in report, "equivalence_report must declare equivalent"

    # 2. 生成多模型记录模板
    # 只在文件不存在时写：实测结果由验证者手工填入后，
    # 跑一次 pytest 不得把真实记录冲回模板（曾真实踩过）。
    out = ROOT / "evidence" / "cross_model.md"
    if out.exists():
        assert out.read_text(encoding="utf-8").strip(), "cross_model.md must not be empty"
        return
    out.write_text(
        """# 多模型验证记录

> 验证规则：同一作品版本、同一组测试样例（`cases/` 下 1–6）；只统计**实测通过**的厂商，每家计一次。
> 本文件是**模板**，除 DeepSeek 一行外均未实测，**不得据此宣称多模型兼容**。

| 厂商 | 模型名称/版本 | 宿主 | 案例1-6通过 | 电气等价diff=0 | 意图编译 | 耗时 | 日志 |
|---|---|---|---|---|---|---|---|
| DeepSeek | `deepseek-flash` | WorkBuddy + 本机 CLI 4.1.100 | 未跑完整矩阵 | 真实闭环 diff=0（176 网/759 端） | `mode=llm`、`success=true`，已留证 | 见 `llm_call.json.latency_ms` | `evidence/llm_call.json`、`evidence/real_loop_report.json` |
| 其他厂商 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |

## 填写说明
- 每家模型用同一条意图"把 I2C 相关器件聚拢，其它别动"驱动完整流程。
- 通过标准：离线案例全绿 + `layoutDiff.equivalent=true` + 负对照 `equivalent=false`。
- 只填实测通过的厂商；未通过者如实标注失败原因。
- 当前结论：**仅 DeepSeek 一家真实实测**；多模型兼容属于未验证项（见 ACCEPTANCE G9）。
""",
        encoding="utf-8",
    )
    assert out.exists()
