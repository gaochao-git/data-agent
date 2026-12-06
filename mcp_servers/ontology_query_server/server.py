"""ChatData 本体查询 MCP server.

对象类型、属性、关系与物理表口径保存在项目 ``ontology/`` 文件中，由智能体自行读取；
本 server 只把对象查询与只读 SQL 转发到 ChatData 内部接口，不直接连接业务库。
"""

from __future__ import annotations

import os
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcp_servers.query_common.internal import (
    allowed_member_ids,
    authorized_member_ids,
    call_internal,
    datasource_id,
    json_text,
    query_result,
    tool_result,
)
from mcp_servers.query_common.mcp_auth import build_bearer_auth, validate_auth_configuration
from mcp_servers.query_common.permissions import load_member_permission_provider

auth_settings, token_verifier = build_bearer_auth()
mcp = MCPServer(
    "ChatData Ontology Query Server",
    version="0.1.0",
    auth=auth_settings,
    token_verifier=token_verifier,
)


async def _authorized_ontology_params(
    ctx: Context,
    operation: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    """把本体对象查询的成员范围收敛到当前用户授权集合（防越权兜底）。"""
    if operation == "object_dsl":
        allowed = await allowed_member_ids(ctx)
        if allowed is None:
            return params
        return {
            **params,
            "member_datasource_ids": authorized_member_ids(params.get("member_datasource_ids"), allowed),
        }
    if operation == "object_detail":
        member_id = str(params.get("member_datasource_id") or "").strip()
        if not member_id:
            return params
        allowed = await allowed_member_ids(ctx)
        if allowed is not None and member_id not in allowed:
            raise ToolError(f"无权查询成员: {member_id}")
    return params


async def _ontology_query(ctx: Context, *, operation: str, params: dict[str, Any] | None = None) -> str:
    action_payload = {
        "operation": operation,
        "params": await _authorized_ontology_params(ctx, operation, params or {}),
    }
    try:
        result = await call_internal(ctx, action="ontology_query", action_payload=action_payload)
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(f"本体查询失败（operation={operation}）: {exc}") from exc
    return tool_result(result)


@mcp.tool(name="mcp_ontology_list_targets")
async def list_targets(ctx: Context) -> str:
    """List execution members authorized for the current user."""
    return await _ontology_query(ctx, operation="targets")


@mcp.tool(name="mcp_ontology_query_dsl")
async def query_dsl(
    ctx: Context,
    object_type: str,
    dsl: dict[str, Any],
    member_datasource_ids: list[str] | None = None,
) -> str:
    """Query or aggregate projected objects with the ontology object DSL."""
    params: dict[str, Any] = {"object_type": object_type, "dsl": dsl}
    if member_datasource_ids:
        params["member_datasource_ids"] = member_datasource_ids
    return await _ontology_query(ctx, operation="object_dsl", params=params)


@mcp.tool(name="mcp_ontology_query_sql")
async def query_sql(
    ctx: Context,
    sql: str,
    member_datasource_ids: list[str] | None = None,
) -> str:
    """Execute one read-only SQL fallback query against authorized members."""
    action_payload: dict[str, Any] = {
        "sql": sql,
        "member_datasource_ids": authorized_member_ids(
            member_datasource_ids,
            await allowed_member_ids(ctx),
        ),
    }
    result = await call_internal(ctx, action="execute_sql", action_payload=action_payload)
    return query_result(result)


@mcp.tool(name="mcp_ontology_object_detail")
async def object_detail(
    ctx: Context,
    object_type: str,
    object_key: str,
    member_datasource_id: str = "",
) -> str:
    """Read one object by primary key together with its one-hop links."""
    params = {"object_type": object_type, "object_key": object_key}
    if member_datasource_id:
        params["member_datasource_id"] = member_datasource_id
    return await _ontology_query(ctx, operation="object_detail", params=params)


@mcp.tool(name="mcp_ontology_help")
async def help(ctx: Context) -> str:
    """Get the ontology query contract, parameters and reference docs."""
    return await _ontology_query(ctx, operation="help")


def main() -> None:
    validate_auth_configuration()
    datasource_id()
    load_member_permission_provider()
    host = os.getenv("QUERY_MCP_HOST", "0.0.0.0")
    port = int(os.getenv("QUERY_MCP_PORT", "3007"))
    mcp.run(transport="streamable-http", host=host, port=port, streamable_http_path="/mcp")


if __name__ == "__main__":
    main()
