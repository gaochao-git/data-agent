"""可信调用者上下文：只从已验签的 JWT claims 读取身份。"""

from __future__ import annotations

import time
from dataclasses import dataclass

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context


@dataclass(frozen=True)
class CallerContext:
    user_id: str = ""
    user_name: str = ""
    request_time: str = ""
    issued_at: str = ""
    jti: str = ""
    project_id: str = ""
    conversation_id: str = ""
    datasource_id: str = ""

    @property
    def authenticated(self) -> bool:
        return bool(self.user_id)


def read_caller_context(ctx: Context) -> CallerContext:
    """身份与归属只取签名 claims，不接受模型参数。"""
    meta = ctx.request_context.meta or {}
    token = get_access_token()
    claims = dict(getattr(token, "claims", None) or {})
    user_id = str(claims.get("sub") or getattr(token, "subject", None) or "").strip()
    token_context = claims.get("ctx")
    token_context = token_context if isinstance(token_context, dict) else {}
    issued_at = ""
    raw_issued_at = claims.get("iat")
    if raw_issued_at is not None:
        try:
            issued_at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(raw_issued_at)))
        except (TypeError, ValueError, OSError, OverflowError):
            issued_at = ""
    return CallerContext(
        user_id=user_id,
        user_name=str(claims.get("user_name") or "").strip() or user_id,
        request_time=str(meta.get("request_time") or "").strip(),
        issued_at=issued_at,
        jti=str(claims.get("jti") or "").strip(),
        project_id=str(token_context.get("project_id") or "").strip(),
        conversation_id=(
            str(token_context.get("conversation_id") or "").strip() or str(meta.get("conversation_id") or "").strip()
        ),
        datasource_id=str(token_context.get("datasource_id") or "").strip(),
    )


__all__ = ["CallerContext", "read_caller_context"]
