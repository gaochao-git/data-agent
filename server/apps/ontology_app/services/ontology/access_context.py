"""Ontology 查询与操作共用的调用方范围。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OntologyAccessContext:
    """调用方身份与当前会话的数据源组约束。"""

    user_id: str = ""
    username: str = ""
    datasource_group_id: str = ""
    # 按本体 MCP 入口注入的可信范围；为空表示不限定本体。
    ontology_id: int | None = None
