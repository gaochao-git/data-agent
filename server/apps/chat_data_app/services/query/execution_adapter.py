"""ChatData 查询执行适配器：对公共查询执行端口的实现。"""

from __future__ import annotations

from typing import Any

from apps.chat_data_app.schema import validate_query_action_payload
from apps.chat_data_app.services.query.actions import execute_sql
from apps.chat_data_app.services.query.orchestrator import QueryOrchestrator
from utils.query_contract import QueryActionContext, QueryActionResult, QuerySpec


class ChatDataQueryExecutionAdapter:
    """把 ChatData 查询编排与只读 SQL 能力暴露给公共查询执行端口。"""

    async def execute_member_raw_async(
        self,
        spec: QuerySpec,
        execution_target: dict[str, Any],
    ) -> dict[str, Any]:
        return await QueryOrchestrator().execute_member_raw_async(spec, execution_target)

    async def execute_readonly_sql(
        self,
        *,
        sql: str,
        member_datasource_ids: list[str] | None,
        context: QueryActionContext,
    ) -> QueryActionResult:
        payload = validate_query_action_payload(
            "execute_sql",
            {"sql": sql, "member_datasource_ids": member_datasource_ids},
        )
        return await execute_sql(
            sql=payload.sql,
            member_datasource_ids=payload.member_datasource_ids,
            context=context,
        )


__all__ = ["ChatDataQueryExecutionAdapter"]
