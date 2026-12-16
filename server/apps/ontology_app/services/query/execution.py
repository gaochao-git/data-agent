"""本体查询执行入口。

对外只暴露本体需要的两种能力：
- 对象投影按成员数据源执行（`execute_member_raw_async`）；
- MCP SQL 回退的单条只读 SQL 执行（`execute_readonly_sql`）。

实现全部落在 ontology_app 自己的查询运行时，不再经由 utils 中的进程级 provider。
"""

from __future__ import annotations

from typing import Any

from utils.query_contract import (
    QueryActionContext,
    QueryActionResult,
    QuerySource,
    QuerySpec,
)

from ...schema import ExecuteSqlActionPayload
from .orchestrator import QueryOrchestrator


def _normalize_member_ids(member_datasource_ids: Any) -> list[str]:
    normalized: list[str] = []
    for item in member_datasource_ids or []:
        member_id = str(item or "").strip()
        if member_id and member_id not in normalized:
            normalized.append(member_id)
    return normalized


async def execute_member_raw_async(spec: QuerySpec, execution_target: dict[str, Any]) -> dict[str, Any]:
    """执行单个成员的原始查询，供对象投影复用。"""
    return await QueryOrchestrator().execute_member_raw_async(spec, execution_target)


async def execute_readonly_sql(
    *,
    sql: str,
    member_datasource_ids: list[str] | None,
    context: QueryActionContext,
) -> QueryActionResult:
    """执行本体回退用的单条只读 SQL；不加载语义模型。"""
    validated = ExecuteSqlActionPayload.model_validate({"sql": sql, "member_datasource_ids": member_datasource_ids})
    normalized_sql = validated.sql.strip()
    if not normalized_sql:
        raise ValueError("sql 不能为空")
    spec = QuerySpec(
        source=QuerySource.ONTOLOGY,
        datasource_group_id=context.normalized_datasource_id,
        member_datasource_ids=tuple(_normalize_member_ids(validated.member_datasource_ids)),
        sql=normalized_sql,
        user_id=context.normalized_user_id,
        username=context.operator_name or "",
        query_mode="sql",
        query_text=str(context.query_text or "").strip(),
        conversation_id=str(context.conversation_id or "").strip() or None,
        semantic_config_id=None,
    )
    result = await QueryOrchestrator().execute_agent_async(spec)
    payload = result.to_legacy_payload()
    payload["sql"] = payload.get("sql") or normalized_sql
    payload["query_mode"] = "sql"
    return QueryActionResult(action="execute_sql", payload=payload, query_mode="sql")
