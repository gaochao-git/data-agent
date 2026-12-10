"""ChatData 的 MCP 调用者 JWT 签发适配器。"""

from __future__ import annotations

import os
import re
import stat
import time
import uuid
from pathlib import Path

import jwt

from apps.agent_app.agent_core.contracts.mcp_identity import McpAccessToken, McpIdentityPort, McpIdentityRequest

MCP_IDENTITY_ISSUER = "chatdata"
MCP_IDENTITY_PRIVATE_KEY_ENV = "MCP_IDENTITY_PRIVATE_KEY"
MCP_IDENTITY_PRIVATE_KEY_FILE_ENV = "MCP_IDENTITY_PRIVATE_KEY_FILE"
MCP_IDENTITY_KEY_ID_ENV = "MCP_IDENTITY_KEY_ID"
MCP_IDENTITY_TTL_SECONDS_ENV = "MCP_IDENTITY_TTL_SECONDS"
MCP_IDENTITY_MAX_TTL_SECONDS = 300
_KEY_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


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


def _key_id() -> str:
    """签发端密钥标识（JWT header ``kid``）；必填，确保验签方按 kid 精确选钥。"""
    raw = str(os.getenv(MCP_IDENTITY_KEY_ID_ENV) or "").strip()
    if not raw:
        raise RuntimeError(f"{MCP_IDENTITY_KEY_ID_ENV} 未配置（必须与公钥目录中的 <kid>.pem 文件名一致）")
    if not _KEY_ID_PATTERN.fullmatch(raw):
        raise RuntimeError(f"{MCP_IDENTITY_KEY_ID_ENV} 非法（需匹配 {_KEY_ID_PATTERN.pattern}）: {raw!r}")
    return raw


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
    path = Path(key_file)
    if os.name != "nt":
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError as exc:
            raise RuntimeError(f"Failed to stat {MCP_IDENTITY_PRIVATE_KEY_FILE_ENV}: {exc}") from exc
        if mode & 0o077:
            raise RuntimeError(f"{MCP_IDENTITY_PRIVATE_KEY_FILE_ENV} permissions are too open: {mode:o}, expected 600")
    try:
        return path.read_text(encoding="utf-8")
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
            "iss": MCP_IDENTITY_ISSUER,
            "sub": user_id,
            "user_name": str(request.user_name or "").strip() or user_id,
            "aud": audience,
            "iat": now,
            "exp": expires_at,
            "jti": jti,
        }
        if context:
            claims["ctx"] = context
        key_id = _key_id()
        token = jwt.encode(claims, self._load_private_key(), algorithm="RS256", headers={"kid": key_id})
        return McpAccessToken(token=token, expires_at=expires_at, jti=jti)


__all__ = [
    "ChatDataMcpIdentity",
    "MCP_IDENTITY_ISSUER",
    "MCP_IDENTITY_KEY_ID_ENV",
    "MCP_IDENTITY_MAX_TTL_SECONDS",
    "MCP_IDENTITY_PRIVATE_KEY_ENV",
    "MCP_IDENTITY_PRIVATE_KEY_FILE_ENV",
    "MCP_IDENTITY_TTL_SECONDS_ENV",
]
