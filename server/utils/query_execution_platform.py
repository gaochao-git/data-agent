"""查询执行公共端口。

查询运行时与语义查询实现仍属于 chat_data_app；主应用组合根保留本端口注册，
ChatData / Agent 调用方按原链路消费。ontology_app 已使用其本地查询运行时，不再依赖本端口。
"""

from __future__ import annotations

from typing import Any, Protocol

from utils.query_contract import QueryActionContext, QueryActionResult, QuerySpec


class QueryExecutionPort(Protocol):
    async def execute_member_raw_async(
        self,
        spec: QuerySpec,
        execution_target: dict[str, Any],
    ) -> dict[str, Any]: ...

    async def execute_readonly_sql(
        self,
        *,
        sql: str,
        member_datasource_ids: list[str] | None,
        context: QueryActionContext,
    ) -> QueryActionResult: ...


_provider: QueryExecutionPort | None = None


def register_query_execution_provider(provider: QueryExecutionPort) -> None:
    """由组合根注册查询执行实现。"""
    global _provider
    _provider = provider


def get_query_execution_service() -> QueryExecutionPort:
    if _provider is None:
        raise RuntimeError("查询执行服务尚未装配")
    return _provider


async def execute_member_raw_async(spec: QuerySpec, execution_target: dict[str, Any]) -> dict[str, Any]:
    return await get_query_execution_service().execute_member_raw_async(spec, execution_target)


async def execute_readonly_sql(
    *,
    sql: str,
    member_datasource_ids: list[str] | None,
    context: QueryActionContext,
) -> QueryActionResult:
    return await get_query_execution_service().execute_readonly_sql(
        sql=sql,
        member_datasource_ids=member_datasource_ids,
        context=context,
    )


__all__ = [
    "QueryExecutionPort",
    "execute_member_raw_async",
    "execute_readonly_sql",
    "get_query_execution_service",
    "register_query_execution_provider",
]
