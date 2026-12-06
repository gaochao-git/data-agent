"""项目内置 MCP 入口的 JWT 验签。

MCP 客户端使用 ChatData 签发的短时 RS256 JWT，audience 绑定具体 server id
（``semantic`` / ``ontology`` / ``dashboard``）。本模块只验签，不签发。

公钥采用首次验签时懒加载：主进程启动阶段不因为 MCP 配置缺失而阻塞其它 API；
真正收到 MCP 请求时才校验配置，缺配置会记录明确错误并拒绝该请求。
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

from utils.logger import get_logger

logger = get_logger(__name__)

MCP_IDENTITY_PUBLIC_KEY_ENV = "MCP_IDENTITY_PUBLIC_KEY"
MCP_IDENTITY_PUBLIC_KEY_FILE_ENV = "MCP_IDENTITY_PUBLIC_KEY_FILE"
MCP_IDENTITY_ISSUER = "chatdata"
MCP_IDENTITY_ALGORITHM = "RS256"


def _load_public_key() -> str:
    inline = str(os.getenv(MCP_IDENTITY_PUBLIC_KEY_ENV) or "").strip()
    key_file = str(os.getenv(MCP_IDENTITY_PUBLIC_KEY_FILE_ENV) or "").strip()
    if inline and key_file:
        raise RuntimeError(
            f"{MCP_IDENTITY_PUBLIC_KEY_ENV} and {MCP_IDENTITY_PUBLIC_KEY_FILE_ENV} are mutually exclusive"
        )
    if inline:
        return inline.replace("\\n", "\n")
    if not key_file:
        raise RuntimeError(f"{MCP_IDENTITY_PUBLIC_KEY_ENV} or {MCP_IDENTITY_PUBLIC_KEY_FILE_ENV} is required")
    try:
        return Path(key_file).read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Failed to read {MCP_IDENTITY_PUBLIC_KEY_FILE_ENV}: {exc}") from exc


class JwtAccessTokenVerifier(TokenVerifier):
    """只校验签名与 claims；公钥懒加载并缓存。"""

    def __init__(
        self,
        *,
        audience: str,
        public_key_provider: Callable[[], str] = _load_public_key,
    ) -> None:
        self._audience = audience
        self._public_key_provider = public_key_provider
        self._public_key: str | None = None

    def _public_key_value(self) -> str:
        if self._public_key is None:
            self._public_key = self._public_key_provider()
        return self._public_key

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token.strip():
            return None
        try:
            public_key = self._public_key_value()
        except RuntimeError:
            logger.error("MCP JWT 验签公钥未配置，拒绝请求", exc_info=True)
            return None
        try:
            claims = jwt.decode(
                token,
                public_key,
                algorithms=[MCP_IDENTITY_ALGORITHM],
                issuer=MCP_IDENTITY_ISSUER,
                audience=self._audience,
                options={"require": ["iss", "sub", "aud", "iat", "exp", "jti"]},
            )
        except (jwt.PyJWTError, TypeError, ValueError):
            return None
        subject = str(claims.get("sub") or "").strip()
        if not subject:
            return None
        return AccessToken(
            token=token,
            client_id="chatdata-mcp",
            scopes=[],
            expires_at=int(claims["exp"]),
            resource=self._audience,
            subject=subject,
            claims=dict(claims),
        )


def build_bearer_auth(audience: str) -> tuple[AuthSettings, TokenVerifier]:
    """按 MCP server id 构建鉴权配置；audience 必须与插件 manifest 的 id 一致。"""
    auth = AuthSettings(
        issuer_url=AnyHttpUrl(str(os.getenv("MCP_IDENTITY_ISSUER_URL") or "https://chatdata.local")),
        resource_server_url=AnyHttpUrl(str(os.getenv("MCP_IDENTITY_RESOURCE_URL") or "http://localhost")),
        required_scopes=[],
        validate_token_resource=False,
    )
    return auth, JwtAccessTokenVerifier(audience=audience)


def validate_auth_configuration() -> None:
    """启动时快速暴露配置缺失；公钥本身仍然只加载一次。"""
    _load_public_key()


__all__ = [
    "JwtAccessTokenVerifier",
    "MCP_IDENTITY_ISSUER",
    "MCP_IDENTITY_PUBLIC_KEY_ENV",
    "MCP_IDENTITY_PUBLIC_KEY_FILE_ENV",
    "build_bearer_auth",
    "validate_auth_configuration",
]
