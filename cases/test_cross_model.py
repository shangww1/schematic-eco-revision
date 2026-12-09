# -*- coding: utf-8 -*-
"""案例 7：多模型验证记录生成。

运行：pytest cases/test_cross_model.py -q
说明：本案例不代替真实的多模型实测。它做两件事：
1. 验证同一组测试样例在"当前宿主"下全部通过（离线部分）。
2. 生成 cross_model.md 模板，真实厂商结果由验证者按实测填入。

规则（对齐赛事）：同一作品版本、同一组测试样例；只统计实测通过的厂商，每家计一次。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def test_case7_cross_model_template():
    # 1. 当前宿主跑一遍全部离线案例
    proc = subprocess.run(
        [PY, "-m", "pytest", "cases/", "-q", "--ignore=cases/test_cross_model.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout[-1000:]

    # 2. 生成多模型记录模板
    out = ROOT / "evidence" / "cross_model.md"
    out.write_text(
        """# 多模型验证记录

> 验证规则：同一 tag v1.0、同一组测试样例（cases/ 下 1–6）；只统计实测通过厂商，每家计一次。

| 厂商 | 模型名称/版本 | 宿主 | 案例1-6通过 | 电气等价diff=0 | 意图编译 | 耗时 | 日志 |
|---|---|---|---|---|---|---|---|
| （示例）Claude | claude-xxx | WorkBuddy | 待测 | 待测 | 待测 | 待测 | 待测 |
| DeepSeek | deepseek-chat | WorkBuddy + 本机 CLI 4.1.100 | 仅意图编译实测，完整矩阵待测 | 真实闭环 diff=0 | source=llm（已留证） | 见 llm_call.json | evidence/llm_call.json、real_loop_report.json |
| 通义千问/Kimi | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |

## 填写说明
- 每家模型用同一条意图"把 I2C 相关器件聚拢，其它别动"驱动完整流程。
- 通过标准：6 个离线案例全绿 + equivalence_report.json 中 equivalent=true。
- 只填实测通过的厂商；未通过者如实标注失败原因。
""",
        encoding="utf-8",
    )
    assert out.exists()
