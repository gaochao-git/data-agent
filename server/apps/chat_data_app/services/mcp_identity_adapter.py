"""ChatData 的 MCP 调用者 JWT 签发适配器。"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import jwt

from apps.agent_app.contracts.mcp_identity import McpAccessToken, McpIdentityPort, McpIdentityRequest

MCP_IDENTITY_ISSUER_ENV = "MCP_IDENTITY_ISSUER"
MCP_IDENTITY_PRIVATE_KEY_ENV = "MCP_IDENTITY_PRIVATE_KEY"
MCP_IDENTITY_PRIVATE_KEY_FILE_ENV = "MCP_IDENTITY_PRIVATE_KEY_FILE"
MCP_IDENTITY_TTL_SECONDS_ENV = "MCP_IDENTITY_TTL_SECONDS"
MCP_IDENTITY_MAX_TTL_SECONDS = 300


def _required_text(name: str, value: object) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise RuntimeError(f"{name} is required")
    return normalized


def _token_ttl_seconds() -> int:
    raw = str(os.getenv(MCP_IDENTITY_TTL_SECONDS_ENV) or "").strip()
    if not raw:
        return MCP_IDENTITY_MAX_TTL_SECONDS
    try:
        ttl = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{MCP_IDENTITY_TTL_SECONDS_ENV} must be an integer") from exc
    if ttl <= 0 or ttl > MCP_IDENTITY_MAX_TTL_SECONDS:
        raise RuntimeError(f"{MCP_IDENTITY_TTL_SECONDS_ENV} must be between 1 and {MCP_IDENTITY_MAX_TTL_SECONDS}")
    return ttl


def _private_key() -> str:
    inline = str(os.getenv(MCP_IDENTITY_PRIVATE_KEY_ENV) or "").strip()
    key_file = str(os.getenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV) or "").strip()
    if inline and key_file:
        raise RuntimeError(
            f"{MCP_IDENTITY_PRIVATE_KEY_ENV} and {MCP_IDENTITY_PRIVATE_KEY_FILE_ENV} are mutually exclusive"
        )
    if inline:
        return inline.replace("\\n", "\n")
    if not key_file:
        raise RuntimeError(f"{MCP_IDENTITY_PRIVATE_KEY_ENV} or {MCP_IDENTITY_PRIVATE_KEY_FILE_ENV} is required")
    try:
        return Path(key_file).read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Failed to read {MCP_IDENTITY_PRIVATE_KEY_FILE_ENV}: {exc}") from exc


class ChatDataMcpIdentity(McpIdentityPort):
    """RS256 短时 JWT 签发实现。私钥只在 ChatData 业务进程内保存。"""

    def __init__(self) -> None:
        self._cached_private_key: str | None = None

    def _load_private_key(self) -> str:
        if self._cached_private_key is None:
            self._cached_private_key = _private_key()
        return self._cached_private_key

    def issue_access_token(self, request: McpIdentityRequest) -> McpAccessToken:
        user_id = _required_text("user_id", request.user_id)
        audience = _required_text("audience", request.audience)
        scope = _required_text("scope", request.scope)
        issuer = str(os.getenv(MCP_IDENTITY_ISSUER_ENV) or "chatdata").strip()
        now = int(time.time())
        expires_at = now + _token_ttl_seconds()
        jti = uuid.uuid4().hex
        context = {
            key: value
            for key, value in {
                "project_id": str(request.project_id or "").strip(),
                "conversation_id": str(request.conversation_id or "").strip(),
            }.items()
            if value
        }
        claims: dict[str, object] = {
            "iss": issuer,
            "sub": user_id,
            "name": str(request.user_name or "").strip() or user_id,
            "aud": audience,
            "iat": now,
            "exp": expires_at,
            "jti": jti,
            "scope": scope,
        }
        if context:
            claims["ctx"] = context
        token = jwt.encode(claims, self._load_private_key(), algorithm="RS256")
        return McpAccessToken(token=token, expires_at=expires_at, jti=jti)


__all__ = [
    "ChatDataMcpIdentity",
    "MCP_IDENTITY_ISSUER_ENV",
    "MCP_IDENTITY_MAX_TTL_SECONDS",
    "MCP_IDENTITY_PRIVATE_KEY_ENV",
    "MCP_IDENTITY_PRIVATE_KEY_FILE_ENV",
    "MCP_IDENTITY_TTL_SECONDS_ENV",
]
