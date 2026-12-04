"""ChatData Dashboard MCP server.

The server validates SQL-based dashboard specs through the dedicated internal
Dashboard API. It does not depend on Query MCP or semantic model IDs.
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
    "ChatData Dashboard Server",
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


def _datasource_id() -> str:
    """Return the datasource group bound to this Dashboard MCP instance."""
    datasource_id = str(os.getenv("DASHBOARD_DATASOURCE_ID") or "").strip()
    if not datasource_id:
        raise RuntimeError("DASHBOARD_DATASOURCE_ID is required")
    return datasource_id


def _http_header_text(value: str) -> str:
    """Carry arbitrary text through ASCII-only HTTP header values."""
    return quote(value, safe="")


def _request_context(ctx: Context) -> tuple[dict[str, str], dict[str, Any]]:
    caller = read_caller_context(ctx)
    if not caller.user_id:
        raise ValueError("缺少可信调用者身份")
    headers = {
        "X-Service-Token": _internal_service_token(),
        "X-User-Id": caller.user_id,
        "X-Username": _http_header_text(caller.user_name),
    }
    body = {"datasource_id": _datasource_id()}
    return headers, body


async def _call_internal(
    ctx: Context,
    *,
    dashboard_spec: dict[str, Any],
) -> dict[str, Any]:
    headers, base_body = _request_context(ctx)
    timeout = float(os.getenv("CHAT_DATA_INTERNAL_TIMEOUT_SECONDS", "180"))
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            f"{_internal_base_url()}/internal/dashboard/validate",
            json={**base_body, "dashboard_spec": dashboard_spec},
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
async def validate(dashboard_spec: dict[str, Any], ctx: Context) -> str:
    """Validate a SQL dashboard spec and return per-card execution results."""
    return _json(await _call_internal(ctx, dashboard_spec=dashboard_spec))


def main() -> None:
    token = os.getenv("MCP_AUTH_TOKEN", "").strip()
    if not token:
        raise RuntimeError("MCP_AUTH_TOKEN is required; clients must send Authorization: Bearer <token>")
    _datasource_id()
    host = os.getenv("DASHBOARD_MCP_HOST", "0.0.0.0")
    port = int(os.getenv("DASHBOARD_MCP_PORT", "3006"))
    mcp.run(transport="streamable-http", host=host, port=port, streamable_http_path="/mcp")


if __name__ == "__main__":
    main()
