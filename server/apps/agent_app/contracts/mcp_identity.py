"""MCP 调用者身份签发端口。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class McpIdentityRequest:
    """一次 MCP 调用签发票据所需的最小可信上下文。"""

    user_id: str
    user_name: str
    audience: str
    scope: str
    project_id: str = ""
    conversation_id: str = ""


@dataclass(frozen=True)
class McpAccessToken:
    """签发结果；过期时间用于调用前自检，不进入模型上下文。"""

    token: str
    expires_at: int
    jti: str


class McpIdentityPort(Protocol):
    """由业务层签名 MCP 调用者票据，Agent 内核不持有私钥。"""

    def issue_access_token(self, request: McpIdentityRequest) -> McpAccessToken: ...


__all__ = ["McpAccessToken", "McpIdentityPort", "McpIdentityRequest"]
