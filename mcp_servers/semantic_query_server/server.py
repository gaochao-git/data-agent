"""ChatData 语义查询 MCP server.

The server is a thin protocol boundary: it forwards trusted caller context and
query actions to ChatData's ``/internal/query/actions`` endpoint. Query
compilation and execution remain in ChatData.
"""

from __future__ import annotations

import os
from typing import Any

from mcp.server.mcpserver import Context, MCPServer

from mcp_servers.query_common.internal import (
    allowed_member_ids,
    authorized_member_ids,
    call_internal,
    datasource_id,
    filter_execution_targets,
    json_text,
    query_result,
)
from mcp_servers.query_common.mcp_auth import build_bearer_auth, validate_auth_configuration
from mcp_servers.query_common.permissions import load_member_permission_provider

SEMANTIC_HELP_DOC_ROOT = "/mnt/skills/semantic-query/references"

auth_settings, token_verifier = build_bearer_auth()
mcp = MCPServer(
    "ChatData Semantic Query Server",
    version="0.1.0",
    auth=auth_settings,
    token_verifier=token_verifier,
)


@mcp.tool(name="mcp_semantic_list_targets")
async def list_targets(ctx: Context) -> str:
    """List execution members authorized for the current datasource group."""
    result = await call_internal(ctx, action="list_execution_targets", action_payload={})
    return json_text(filter_execution_targets(result["payload"], await allowed_member_ids(ctx)))


@mcp.tool(name="mcp_semantic_query_dsl")
async def query_dsl(
    ctx: Context,
    dsl: dict[str, Any],
    semantic_config_id: str,
    member_datasource_ids: list[str] | None = None,
) -> str:
    """Execute one semantic-model DSL query and return the unified query result."""
    action_payload: dict[str, Any] = {
        "dsl": dsl,
        "semantic_config_id": semantic_config_id,
        "member_datasource_ids": authorized_member_ids(
            member_datasource_ids,
            await allowed_member_ids(ctx),
        ),
    }
    result = await call_internal(ctx, action="execute_query", action_payload=action_payload)
    return query_result(result)


@mcp.tool(name="mcp_semantic_query_sql")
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


@mcp.tool(name="mcp_semantic_help")
async def help(ctx: Context) -> str:
    """Get the semantic query contract, tool parameters and reference docs."""
    return json_text(
        {
            "status": "success",
            "brief": "语义查询：先取授权成员，再用项目语义模型生成 DSL；DSL 无法表达时用只读 SQL。",
            "tools": {
                "list_targets": {
                    "purpose": "实时获取当前用户可查询的执行对象与方言",
                    "parameters": [],
                },
                "query_dsl": {
                    "purpose": "执行一个语义模型 DSL 查询",
                    "parameters": ["dsl", "semantic_config_id", "member_datasource_ids?"],
                },
                "query_sql": {
                    "purpose": "DSL 无法表达时执行单条只读 SQL",
                    "parameters": ["sql", "member_datasource_ids?"],
                },
            },
            "docs": {
                "query": f"{SEMANTIC_HELP_DOC_ROOT}/analysis/query.md",
                "dialect": f"{SEMANTIC_HELP_DOC_ROOT}/analysis/dialect.md",
            },
            "rules": [
                "member_datasource_ids 只能从 list_targets 返回清单中选择；不传表示由服务端按授权范围选择。",
                "query_dsl 必须传 semantic_config_id，一次查询只使用一个语义模型。",
                "query_sql 只在 DSL 无法表达查询结构时使用，不做编译校验。",
                "指标、维度与口径以当前项目 semantic/ 文件为准，不要凭常识编造。",
            ],
        }
    )


def main() -> None:
    validate_auth_configuration()
    datasource_id()
    load_member_permission_provider()
    host = os.getenv("QUERY_MCP_HOST", "0.0.0.0")
    port = int(os.getenv("QUERY_MCP_PORT", "3004"))
    mcp.run(transport="streamable-http", host=host, port=port, streamable_http_path="/mcp")


if __name__ == "__main__":
    main()
