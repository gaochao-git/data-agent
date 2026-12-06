"""ChatData 内部查询接口适配：可信上下文、鉴权头、结果信封与成员范围收敛。"""

from __future__ import annotations

import json
import logging
import os
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from .permissions import load_member_permission_provider
from .request_context import CallerContext, read_caller_context

logger = logging.getLogger("chatdata.query_mcp")


def internal_base_url() -> str:
    return str(os.getenv("CHAT_DATA_INTERNAL_BASE_URL") or "http://127.0.0.1:5001").rstrip("/")


def internal_service_token() -> str:
    token = str(os.getenv("CHAT_DATA_INTERNAL_SERVICE_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("CHAT_DATA_INTERNAL_SERVICE_TOKEN is required")
    return token


def datasource_id() -> str:
    """Return the datasource group bound to this Query MCP instance."""
    value = str(os.getenv("QUERY_DATASOURCE_ID") or "").strip()
    if not value:
        raise RuntimeError("QUERY_DATASOURCE_ID is required")
    return value


def meta_value(ctx: Context, name: str) -> str:
    return str((ctx.request_context.meta or {}).get(name) or "").strip()


def header_text(value: str) -> str:
    """Carry arbitrary text through ASCII-only HTTP header values."""
    return quote(value, safe="")


def request_context(
    ctx: Context,
    *,
    caller: CallerContext | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    caller = caller or read_caller_context(ctx)
    if not caller.user_id:
        raise ValueError("缺少可信调用者身份")
    request_body = {
        "datasource_id": datasource_id(),
        "conversation_id": caller.conversation_id or None,
        "query_text": meta_value(ctx, "query_text"),
    }
    headers = {
        "X-Service-Token": internal_service_token(),
        "X-User-Id": caller.user_id,
        "X-Username": header_text(caller.user_name),
    }
    return headers, request_body


async def call_internal(
    ctx: Context,
    *,
    action: str,
    action_payload: dict[str, Any],
) -> dict[str, Any]:
    caller = read_caller_context(ctx)
    headers, base_body = request_context(ctx, caller=caller)
    logger.info(
        "mcp_call user_id=%s user_name=%s tool=%s jti=%s project_id=%s",
        caller.user_id or "-",
        caller.user_name or "-",
        action,
        caller.jti or "-",
        caller.project_id or "-",
    )
    body = {**base_body, "action": action, "action_payload": action_payload}
    timeout = float(os.getenv("CHAT_DATA_INTERNAL_TIMEOUT_SECONDS", "60"))
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{internal_base_url()}/internal/query/actions",
            json=body,
            headers=headers,
        )
    try:
        response_payload = response.json()
    except ValueError as exc:
        raise RuntimeError(
            f"ChatData internal API returned non-JSON response: HTTP {response.status_code}"
        ) from exc
    if response.status_code >= 400 or response_payload.get("status") == "error":
        # 内部错误必须原样透给模型，否则 FastMCP 只会返回 “Error executing tool xxx”，
        # 模型无法区分“未启用本体模式”“对象类型不存在”等原因，容易反复瞎猜参数。
        raise ToolError(
            str(response_payload.get("msg") or f"ChatData internal API failed: HTTP {response.status_code}")
        )
    data = response_payload.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("ChatData internal API response is missing data")
    return data


def json_text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


def query_result(result: dict[str, Any]) -> str:
    """把内部查询结果包装成统一的 query_result 信封。"""
    return json_text(
        {
            "type": "chatdata_internal_tool_result",
            "version": 1,
            "kind": "query_result",
            "payload": result["payload"],
            "meta": {"query_mode": result.get("query_mode") or ""},
        }
    )


def tool_result(result: dict[str, Any]) -> str:
    """有 query_mode 的查询走 query_result 信封，普通 JSON 结果原样返回。"""
    query_mode = str(result.get("query_mode") or "")
    return query_result(result) if query_mode else json_text(result["payload"])


async def allowed_member_ids(ctx: Context) -> frozenset[str] | None:
    caller = read_caller_context(ctx)
    return await load_member_permission_provider().allowed_member_ids(
        user_id=caller.user_id,
        user_name=caller.user_name,
        datasource_id=datasource_id(),
    )


def filter_execution_targets(
    payload: dict[str, Any],
    allowed: frozenset[str] | None,
) -> dict[str, Any]:
    if allowed is None:
        return payload
    targets = payload.get("execution_targets")
    if not isinstance(targets, list):
        raise RuntimeError("ChatData internal API returned invalid execution_targets")
    filtered = [
        target
        for target in targets
        if isinstance(target, dict) and str(target.get("member_datasource_id") or "").strip() in allowed
    ]
    return {**payload, "execution_targets": filtered, "count": len(filtered)}


def authorized_member_ids(
    requested_member_ids: list[str] | None,
    allowed: frozenset[str] | None,
) -> list[str]:
    requested = [
        str(member_id or "").strip() for member_id in (requested_member_ids or []) if str(member_id or "").strip()
    ]
    if allowed is None:
        return requested
    denied = sorted(set(requested) - allowed)
    if denied:
        raise ToolError(f"无权查询成员: {', '.join(denied)}")
    if requested:
        return requested
    if not allowed:
        raise ToolError("当前用户没有可查询成员")
    return sorted(allowed)


__all__ = [
    "allowed_member_ids",
    "authorized_member_ids",
    "call_internal",
    "datasource_id",
    "filter_execution_targets",
    "header_text",
    "internal_base_url",
    "internal_service_token",
    "json_text",
    "meta_value",
    "query_result",
    "request_context",
    "tool_result",
]
