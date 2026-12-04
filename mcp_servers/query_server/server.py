"""ChatData Query MCP server.

The server is a thin protocol boundary: it forwards trusted caller context and
query actions to ChatData's ``/internal/query/actions`` endpoint. Query
compilation and execution remain in ChatData.
"""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import Context, MCPServer

from .mcp_auth import build_bearer_auth
from .request_context import read_caller_context

auth_settings, token_verifier = build_bearer_auth()
mcp = MCPServer(
    "ChatData Query Server",
    version="0.1.0",
    auth=auth_settings,
    token_verifier=token_verifier,
)


def _internal_base_url() -> str:
    return str(os.getenv("CHAT_DATA_INTERNAL_BASE_URL") or "http://127.0.0.1:5001").rstrip("/")


def _internal_service_token() -> str:
    token = str(os.getenv("CHAT_DATA_INTERNAL_SERVICE_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("CHAT_DATA_INTERNAL_SERVICE_TOKEN is required")
    return token


def _meta_value(ctx: Context, name: str) -> str:
    return str((ctx.request_context.meta or {}).get(name) or "").strip()


def _http_header_text(value: str) -> str:
    """Carry arbitrary text through ASCII-only HTTP header values."""
    return quote(value, safe="")


def _request_context(ctx: Context) -> tuple[dict[str, str], dict[str, Any]]:
    caller = read_caller_context(ctx)
    if not caller.user_id:
        raise ValueError("缺少可信调用者身份")
    datasource_id = _meta_value(ctx, "datasource_id")
    if not datasource_id:
        raise ValueError("缺少可信 datasource_id")
    request_body = {
        "datasource_id": datasource_id,
        "conversation_id": _meta_value(ctx, "conversation_id") or None,
        "query_text": _meta_value(ctx, "query_text"),
    }
    headers = {
        "X-Service-Token": _internal_service_token(),
        "X-User-Id": caller.user_id,
        "X-Username": _http_header_text(caller.user_name),
    }
    return headers, request_body


async def _call_internal(
    ctx: Context,
    *,
    action: str,
    action_payload: dict[str, Any],
) -> dict[str, Any]:
    headers, base_body = _request_context(ctx)
    body = {
        **base_body,
        "action": action,
        "action_payload": action_payload,
    }
    timeout = float(os.getenv("CHAT_DATA_INTERNAL_TIMEOUT_SECONDS", "60"))
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{_internal_base_url()}/internal/query/actions",
            json=body,
            headers=headers,
        )
    try:
        response_payload = response.json()
    except ValueError as exc:
        raise RuntimeError(f"ChatData internal API returned non-JSON response: HTTP {response.status_code}") from exc
    if response.status_code >= 400 or response_payload.get("status") == "error":
        raise ValueError(
            str(response_payload.get("msg") or f"ChatData internal API failed: HTTP {response.status_code}")
        )
    data = response_payload.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("ChatData internal API response is missing data")
    return data


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


@mcp.tool()
async def query_list_targets(ctx: Context) -> str:
    """List execution members authorized for the current datasource group."""
    result = await _call_internal(ctx, action="list_execution_targets", action_payload={})
    return _json(result["payload"])


@mcp.tool()
async def query_compile(dsl: dict[str, Any], semantic_config_id: str, ctx: Context) -> str:
    """Compile one semantic-model DSL and return SQL without executing it."""
    result = await _call_internal(
        ctx,
        action="validate_dsl",
        action_payload={"dsl": dsl, "semantic_config_id": semantic_config_id},
    )
    return _json(result["payload"])


@mcp.tool()
async def query_execute(
    ctx: Context,
    dsl: dict[str, Any] | None = None,
    sql: str | None = None,
    semantic_config_id: str | None = None,
    member_datasource_ids: list[str] | None = None,
) -> str:
    """Execute a semantic DSL or read-only SQL query. Pass exactly one of dsl/sql."""
    action_payload: dict[str, Any] = {
        "member_datasource_ids": member_datasource_ids or [],
    }
    if dsl is not None:
        action_payload["dsl"] = dsl
    if sql is not None:
        action_payload["sql"] = sql
    if semantic_config_id is not None:
        action_payload["semantic_config_id"] = semantic_config_id
    result = await _call_internal(
        ctx,
        action="execute_query",
        action_payload=action_payload,
    )
    return _json(
        {
            "type": "chatdata_internal_tool_result",
            "version": 1,
            "kind": "query_result",
            "payload": result["payload"],
            "meta": {"query_mode": result.get("query_mode") or ""},
        }
    )


@mcp.tool()
async def dashboard_validate(
    dsl: dict[str, Any] | list[dict[str, Any]],
    ctx: Context,
    semantic_config_id: str | None = None,
) -> str:
    """Validate a complete dashboard spec and return per-card results."""
    result = await _call_internal(
        ctx,
        action="validate_dashboard",
        action_payload={"dsl": dsl, "semantic_config_id": semantic_config_id},
    )
    return _json(result["payload"])


@mcp.tool()
async def semantic_model_check(file_path: str, ctx: Context) -> str:
    """Run semantic-model YAML import checks for a file in the conversation workspace."""
    result = await _call_internal(
        ctx,
        action="check_yaml",
        action_payload={"file_path": file_path},
    )
    return _json(result["payload"])


def main() -> None:
    token = os.getenv("MCP_AUTH_TOKEN", "").strip()
    if not token:
        raise RuntimeError("MCP_AUTH_TOKEN is required; clients must send Authorization: Bearer <token>")
    host = os.getenv("QUERY_MCP_HOST", "0.0.0.0")
    port = int(os.getenv("QUERY_MCP_PORT", "3004"))
    mcp.run(transport="streamable-http", host=host, port=port, streamable_http_path="/mcp")


if __name__ == "__main__":
    main()
