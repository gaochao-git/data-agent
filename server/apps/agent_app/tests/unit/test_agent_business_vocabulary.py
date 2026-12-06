"""护栏：智能体核心域源码不得重新写入业务词汇。

业务词汇应留在业务层（信号、指标、问数等领域概念）；智能体层只处理通用
Agent 编排。``指标集合``/``数据源组合`` 这类通用词不算业务词汇。
"""

from __future__ import annotations

import re
from pathlib import Path

AGENT_APP_ROOT = Path(__file__).resolve().parents[2] / "agent_core"
BUSINESS_TERM_PATTERN = re.compile(r"语义模型|本体查询|智能问数|指标集(?!合)|数据源组(?!合)")
EXCLUDED_DIRS = {"tests", "__pycache__"}


def test_agent_app_source_has_no_business_vocabulary():
    offenders: list[str] = []
    for path in AGENT_APP_ROOT.rglob("*.py"):
        if any(part in EXCLUDED_DIRS for part in path.relative_to(AGENT_APP_ROOT).parts):
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if BUSINESS_TERM_PATTERN.search(line):
                offenders.append(f"{path.relative_to(AGENT_APP_ROOT)}:{lineno}: {line.strip()}")
    assert not offenders, "agent_app 源码出现业务词汇：\n" + "\n".join(offenders)
