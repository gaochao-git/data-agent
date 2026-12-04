"""Ontology query MCP server.

The server owns its database connection and exposes metadata discovery plus
single-statement read-only SQL. Project/Agent context never receives credentials.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .config import get_settings
from .db_client import DatabaseClient
from .logging_utils import diagnostic_log
from .mcp_auth import build_bearer_auth, validate_auth_configuration
from .request_context import CallerContext, read_caller_context
from .sql_guard import SQLValidationError, validate_readonly_sql

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

_QUERY_RESULT_KIND = "query_result"
_QUERY_RESULT_TYPE = "chatdata_internal_tool_result"
_QUERY_RESULT_VERSION = 1
_QUERY_MODE = "ontology"
_ONTOLOGY_MEMBER_ID = "ontology"
_ONTOLOGY_MEMBER_NAME = "本体库"

auth_settings, token_verifier = build_bearer_auth()
mcp = MCPServer(
    "Ontology Query Server",
    version="0.1.0",
    auth=auth_settings,
    token_verifier=token_verifier,
)


def _json_default(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    return str(value)


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, default=_json_default)


def _audit(tool: str, ctx: Context, **details: Any) -> CallerContext:
    caller = read_caller_context(ctx)
    if not caller.user_id:
        raise ToolError("缺少可信调用者身份")
    suffix = " ".join(f"{key}={value}" for key, value in details.items())
    message = (
        f"tool={tool} user_id={caller.user_id} user_name={caller.user_name} request_time={caller.request_time} {suffix}"
    ).strip()
    logger.info(message)
    diagnostic_log(message)
    return caller


async def _run_db(method_name: str, **kwargs: Any) -> Any:
    settings = get_settings()
    client = DatabaseClient(settings)

    def invoke() -> Any:
        return getattr(client, method_name)(**kwargs)

    return await asyncio.wait_for(
        asyncio.to_thread(invoke),
        timeout=settings.query_timeout_seconds,
    )


def _error(tool: str, exc: Exception, *, hint: str = "") -> str:
    payload: dict[str, Any] = {
        "status": "error",
        "tool": tool,
        "error": str(exc),
    }
    if hint:
        payload["hint"] = hint
    return _json(payload)


def _query_result_envelope(
    *,
    status: str,
    sql: str,
    columns: list[str] | None = None,
    rows: list[dict[str, Any]] | None = None,
    total_count: int = 0,
    execution_time_ms: int | None = None,
    error: str | None = None,
    error_source: str | None = None,
    truncated: bool = False,
    hint: str = "",
) -> str:
    """Return the shared ChatData query protocol consumed by ToolResultMiddleware."""
    member: dict[str, Any] = {
        "member_datasource_id": _ONTOLOGY_MEMBER_ID,
        "member_name": _ONTOLOGY_MEMBER_NAME,
        "status": status,
        "sql": sql,
        "columns": columns or [],
        "data": rows or [],
        "total_count": total_count,
        "execution_time_ms": execution_time_ms,
        "error": error,
    }
    if error_source:
        member["error_source"] = error_source
    if truncated:
        member["truncated"] = True

    payload: dict[str, Any] = {
        "status": status,
        "sql": sql,
        "total_count": total_count,
        "execution_time_ms": execution_time_ms,
        "error": error,
        "results": [member],
        "query_mode": _QUERY_MODE,
    }
    if error_source:
        payload["error_source"] = error_source
    if truncated:
        payload["truncated"] = True
    if hint:
        payload["hint"] = hint
    return _json(
        {
            "type": _QUERY_RESULT_TYPE,
            "version": _QUERY_RESULT_VERSION,
            "kind": _QUERY_RESULT_KIND,
            "payload": payload,
            "meta": {"query_mode": _QUERY_MODE},
        }
    )


def _help_payload() -> dict[str, Any]:
    settings = get_settings()
    return {
        "status": "success",
        "database": {"type": settings.db_type, "name": settings.db_name},
        "query_policy": {
            "allowed": ["SELECT", "WITH ... SELECT"],
            "single_statement_only": True,
            "max_rows": settings.query_max_rows,
            "timeout_seconds": settings.query_timeout_seconds,
            "recommended_account": "read-only database user",
        },
        "tools": {
            "ontology_list_tables": {
                "purpose": "列出当前本体库中的表/视图",
                "parameters": ["keyword?", "limit?"],
            },
            "ontology_describe_table": {
                "purpose": "读取表字段、类型、注释、主键和分区信息",
                "parameters": ["table_name"],
            },
            "ontology_query": {
                "purpose": "执行单条只读 SQL",
                "parameters": ["sql", "max_rows?"],
            },
        },
        "workflow": [
            "先读取当前项目中的本体对象和关系定义",
            "用 ontology_list_tables / ontology_describe_table 校验物理表与字段",
            "用 ontology_query 执行只读 SQL",
            "回答时给出业务对象、来源表、SQL 和结果行数",
        ],
    }


@mcp.tool()
async def ontology_help(ctx: Context) -> str:
    """返回本体查询工具、只读边界和推荐调用顺序。"""
    _audit("ontology_help", ctx)
    return _json(_help_payload())


@mcp.tool()
async def ontology_list_tables(
    ctx: Context,
    keyword: str = "",
    limit: int = 200,
) -> str:
    """列出当前独立本体库中的表或视图，可按名称关键字过滤。"""
    _audit("ontology_list_tables", ctx, keyword=keyword, limit=limit)
    try:
        settings = get_settings()
        tables = await _run_db("list_tables", keyword=keyword, limit=limit)
        return _json(
            {
                "status": "success",
                "database": {"type": settings.db_type, "name": settings.db_name},
                "count": len(tables),
                "tables": tables,
            }
        )
    except Exception as exc:  # noqa: BLE001 - MCP boundary returns model-readable errors
        return _error(
            "ontology_list_tables",
            exc,
            hint="检查 MCP 自身的数据库配置、网络和只读账号权限",
        )


@mcp.tool()
async def ontology_describe_table(table_name: str, ctx: Context) -> str:
    """读取当前本体库中一张表的字段、类型、注释、主键和分区信息。"""
    _audit("ontology_describe_table", ctx, table_name=table_name)
    try:
        settings = get_settings()
        table = await _run_db("describe_table", table_name=table_name)
        return _json(
            {
                "status": "success",
                "database": {"type": settings.db_type, "name": settings.db_name},
                "table": table,
            }
        )
    except Exception as exc:  # noqa: BLE001 - MCP boundary returns model-readable errors
        return _error(
            "ontology_describe_table",
            exc,
            hint="先调用 ontology_list_tables 确认表名；表名只允许字母、数字和下划线",
        )


@mcp.tool()
async def ontology_query(
    sql: str,
    ctx: Context,
    max_rows: int | None = None,
) -> str:
    """执行一条只读 SELECT/WITH 查询，结果按配置行数截断。"""
    _audit("ontology_query", ctx, sql=str(sql or "")[:500], max_rows=max_rows)
    started = time.perf_counter()
    raw_sql = str(sql or "")
    try:
        safe_sql = validate_readonly_sql(raw_sql)
        settings = get_settings()
        effective_max_rows = max(1, min(int(max_rows or settings.query_max_rows), settings.query_max_rows))
        result = await _run_db("query", sql=safe_sql, max_rows=effective_max_rows)
        rows = list(result.get("rows") or [])
        return _query_result_envelope(
            status="succeeded",
            sql=safe_sql,
            columns=[str(item) for item in result.get("columns") or []],
            rows=rows,
            total_count=len(rows),
            execution_time_ms=round((time.perf_counter() - started) * 1000),
            truncated=bool(result.get("truncated")),
        )
    except SQLValidationError as exc:
        return _query_result_envelope(
            status="failed",
            sql=raw_sql,
            execution_time_ms=round((time.perf_counter() - started) * 1000),
            error=str(exc),
            error_source="service",
            hint="只允许单条 SELECT 或 WITH ... SELECT，不允许 DML/DDL、OUTFILE 或加锁查询",
        )
    except Exception as exc:  # noqa: BLE001 - MCP boundary returns model-readable errors
        return _query_result_envelope(
            status="failed",
            sql=raw_sql,
            execution_time_ms=round((time.perf_counter() - started) * 1000),
            error=str(exc),
            error_source="datasource",
            hint="检查 SQL、表字段、数据库网络和只读账号权限；大表查询请加过滤条件和 LIMIT",
        )


def main() -> None:
    settings = get_settings()
    validate_auth_configuration()
    logger.info("Starting Ontology Query Server on %s:%s", settings.mcp_host, settings.mcp_port)
    logger.info("Ontology database target: %s", settings.target_label)
    mcp.run(
        transport="streamable-http",
        host=settings.mcp_host,
        port=settings.mcp_port,
        streamable_http_path="/mcp",
    )


if __name__ == "__main__":
    main()
