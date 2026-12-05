"""ChatData Query MCP server.

The server is a thin protocol boundary: it forwards trusted caller context and
query actions to ChatData's ``/internal/query/actions`` endpoint. Query
compilation and execution remain in ChatData.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .mcp_auth import build_bearer_auth, validate_auth_configuration
from .permissions import load_member_permission_provider
from .request_context import CallerContext, read_caller_context

auth_settings, token_verifier = build_bearer_auth()
logger = logging.getLogger("chatdata.query_mcp")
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


def _datasource_id() -> str:
    """Return the datasource group bound to this Query MCP instance."""
    datasource_id = str(os.getenv("QUERY_DATASOURCE_ID") or "").strip()
    if not datasource_id:
        raise RuntimeError("QUERY_DATASOURCE_ID is required")
    return datasource_id


def _http_header_text(value: str) -> str:
    """Carry arbitrary text through ASCII-only HTTP header values."""
    return quote(value, safe="")


def _request_context(
    ctx: Context,
    *,
    caller: CallerContext | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    caller = caller or read_caller_context(ctx)
    if not caller.user_id:
        raise ValueError("缺少可信调用者身份")
    request_body = {
        "datasource_id": _datasource_id(),
        "conversation_id": caller.conversation_id or None,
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
    caller = read_caller_context(ctx)
    headers, base_body = _request_context(ctx, caller=caller)
    logger.info(
        "mcp_call user_id=%s user_name=%s tool=%s jti=%s project_id=%s",
        caller.user_id or "-",
        caller.user_name or "-",
        action,
        caller.jti or "-",
        caller.project_id or "-",
    )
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


async def _allowed_member_ids(ctx: Context) -> frozenset[str] | None:
    caller = read_caller_context(ctx)
    return await load_member_permission_provider().allowed_member_ids(
        user_id=caller.user_id,
        user_name=caller.user_name,
        datasource_id=_datasource_id(),
    )


def _filter_execution_targets(payload: dict[str, Any], allowed_member_ids: frozenset[str] | None) -> dict[str, Any]:
    if allowed_member_ids is None:
        return payload
    targets = payload.get("execution_targets")
    if not isinstance(targets, list):
        raise RuntimeError("ChatData internal API returned invalid execution_targets")
    filtered = [
        target
        for target in targets
        if isinstance(target, dict) and str(target.get("member_datasource_id") or "").strip() in allowed_member_ids
    ]
    return {**payload, "execution_targets": filtered, "count": len(filtered)}


def _authorized_member_ids(
    requested_member_ids: list[str] | None,
    allowed_member_ids: frozenset[str] | None,
) -> list[str]:
    requested = [
        str(member_id or "").strip() for member_id in (requested_member_ids or []) if str(member_id or "").strip()
    ]
    if allowed_member_ids is None:
        return requested
    denied = sorted(set(requested) - allowed_member_ids)
    if denied:
        raise ToolError(f"无权查询成员: {', '.join(denied)}")
    if requested:
        return requested
    if not allowed_member_ids:
        raise ToolError("当前用户没有可查询成员")
    return sorted(allowed_member_ids)


@mcp.tool()
async def query_list_targets(ctx: Context) -> str:
    """List execution members authorized for the current datasource group."""
    result = await _call_internal(ctx, action="list_execution_targets", action_payload={})
    return _json(_filter_execution_targets(result["payload"], await _allowed_member_ids(ctx)))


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
        "member_datasource_ids": _authorized_member_ids(
            member_datasource_ids,
            await _allowed_member_ids(ctx),
        ),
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


async def _authorized_ontology_params(ctx: Context, operation: str, params: dict[str, Any]) -> dict[str, Any]:
    """把本体对象查询的成员范围收敛到当前用户授权集合（防越权兜底）。"""
    if operation == "object_dsl":
        allowed = await _allowed_member_ids(ctx)
        if allowed is None:
            return params
        return {
            **params,
            "member_datasource_ids": _authorized_member_ids(params.get("member_datasource_ids"), allowed),
        }
    if operation == "object_detail":
        member_id = str(params.get("member_datasource_id") or "").strip()
        if not member_id:
            return params
        allowed = await _allowed_member_ids(ctx)
        if allowed is not None and member_id not in allowed:
            raise ToolError(f"无权查询成员: {member_id}")
    return params


@mcp.tool()
async def ontology_query(
    ctx: Context,
    operation: str,
    params: dict[str, Any] | None = None,
    intent: str = "",
) -> str:
    """Read ontology metadata or projected object data (read-only).

    Call operation="help" first to get the params contract. Discover object types
    with catalog, inspect hops with relations, then query objects with object_dsl
    or object_detail. Member scope must come from operation="targets".
    """
    action_payload = {
        "operation": operation,
        "params": await _authorized_ontology_params(ctx, operation, params or {}),
        "intent": intent,
    }
    result = await _call_internal(ctx, action="ontology_query", action_payload=action_payload)
    query_mode = str(result.get("query_mode") or "")
    if not query_mode:
        return _json(result["payload"])
    return _json(
        {
            "type": "chatdata_internal_tool_result",
            "version": 1,
            "kind": "query_result",
            "payload": result["payload"],
            "meta": {"query_mode": query_mode},
        }
    )


def main() -> None:
    validate_auth_configuration()
    _datasource_id()
    load_member_permission_provider()
    host = os.getenv("QUERY_MCP_HOST", "0.0.0.0")
    port = int(os.getenv("QUERY_MCP_PORT", "3004"))
    mcp.run(transport="streamable-http", host=host, port=port, streamable_http_path="/mcp")


if __name__ == "__main__":
    main()
