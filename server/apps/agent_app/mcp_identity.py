"""MCP 调用者身份签发入口。"""

from __future__ import annotations

from .contracts.mcp_identity import McpAccessToken, McpIdentityPort, McpIdentityRequest

_provider: McpIdentityPort | None = None


def register_mcp_identity(provider: McpIdentityPort) -> None:
    global _provider
    _provider = provider


def issue_mcp_access_token(request: McpIdentityRequest) -> McpAccessToken:
    if _provider is None:
        raise RuntimeError("MCP 身份签发尚未装配")
    return _provider.issue_access_token(request)


__all__ = ["issue_mcp_access_token", "register_mcp_identity"]
