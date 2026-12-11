"""查询动作的可信上下文构造与数据源访问校验。

MCP 语义/本体工具与内置 ``semantic_query_tool`` 共用本模块：数据源组访问校验
只允许有一个权威入口，避免两套工具各写一遍越权判断。
"""

from __future__ import annotations

from ..datasource.manager import get_datasource_manager
from .actions import QueryActionContext


async def build_query_action_context(
    *,
    datasource_id: str,
    user_id: str,
    operator_name: str = "",
    conversation_id: str = "",
    query_text: str = "",
) -> QueryActionContext:
    """校验调用者对数据源组的访问权限，返回可信的查询上下文。

    ``datasource_id`` 必须由服务端可信来源给出（会话绑定或 MCP 调用参数），
    不能来自模型自由发挥；无权访问与空 ID 都直接抛 ``ValueError``。
    """
    normalized = str(datasource_id or "").strip()
    if not normalized:
        raise ValueError("datasource_id is required")
    manager = get_datasource_manager()
    allowed = await manager.can_access_datasource_async(
        normalized,
        user_id=str(user_id or ""),
        username=operator_name or None,
    )
    if not allowed:
        raise ValueError(f"无权访问数据源: {normalized}")
    return QueryActionContext(
        datasource_id=normalized,
        user_id=str(user_id or ""),
        operator_name=operator_name or None,
        conversation_id=str(conversation_id or "").strip() or None,
        query_text=str(query_text or "").strip(),
    )


__all__ = ["build_query_action_context"]
