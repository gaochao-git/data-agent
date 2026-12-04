"""Trusted caller context for the ChatData Dashboard MCP server."""

from __future__ import annotations

from dataclasses import dataclass

from mcp.server.mcpserver import Context


@dataclass(frozen=True)
class CallerContext:
    """Caller information injected by ChatData into ``tools/call`` metadata."""

    user_id: str = ""
    user_name: str = ""
    request_time: str = ""

    @property
    def authenticated(self) -> bool:
        return bool(self.user_id)


def read_caller_context(ctx: Context) -> CallerContext:
    """Read trusted caller context; third-party clients receive an empty identity."""
    meta = ctx.request_context.meta or {}
    return CallerContext(
        user_id=str(meta.get("user_id") or "").strip(),
        user_name=str(meta.get("user_name") or "").strip(),
        request_time=str(meta.get("request_time") or "").strip(),
    )


__all__ = ["CallerContext", "read_caller_context"]
