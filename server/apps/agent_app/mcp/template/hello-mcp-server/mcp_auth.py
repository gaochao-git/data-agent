"""JWT authentication for the Hello MCP Server template."""

from __future__ import annotations

import os
from pathlib import Path

import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

MCP_IDENTITY_PUBLIC_KEY_ENV = "MCP_IDENTITY_PUBLIC_KEY"
MCP_IDENTITY_PUBLIC_KEY_FILE_ENV = "MCP_IDENTITY_PUBLIC_KEY_FILE"
MCP_IDENTITY_ISSUER = "chatdata"
MCP_IDENTITY_AUDIENCE_ENV = "MCP_IDENTITY_AUDIENCE"
MCP_IDENTITY_ALGORITHM = "RS256"


def _required_env(name: str) -> str:
    value = str(os.getenv(name) or "").strip()
    if not value:
        raise RuntimeError(f"{name} is required")
    return value


def _public_key() -> str:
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
    """Verify short-lived RS256 tokens issued by ChatData."""

    def __init__(self, *, public_key: str, issuer: str, audience: str) -> None:
        self._public_key = public_key
        self._issuer = issuer
        self._audience = audience

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token.strip():
            return None
        try:
            claims = jwt.decode(
                token,
                self._public_key,
                algorithms=[MCP_IDENTITY_ALGORITHM],
                issuer=self._issuer,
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
            client_id="hello-mcp-server",
            scopes=[],
            expires_at=int(claims["exp"]),
            resource=self._audience,
            subject=subject,
            claims=dict(claims),
        )


def build_bearer_auth() -> tuple[AuthSettings, JwtAccessTokenVerifier]:
    auth = AuthSettings(
        issuer_url=AnyHttpUrl(str(os.getenv("MCP_IDENTITY_ISSUER_URL") or "https://chatdata.local")),
        resource_server_url=AnyHttpUrl(str(os.getenv("MCP_IDENTITY_RESOURCE_URL") or "http://localhost")),
        required_scopes=[],
        validate_token_resource=False,
    )
    verifier = JwtAccessTokenVerifier(
        public_key=_public_key(),
        issuer=MCP_IDENTITY_ISSUER,
        audience=_required_env(MCP_IDENTITY_AUDIENCE_ENV),
    )
    return auth, verifier


def validate_auth_configuration() -> None:
    _required_env(MCP_IDENTITY_AUDIENCE_ENV)
    _public_key()


__all__ = [
    "JwtAccessTokenVerifier",
    "MCP_IDENTITY_AUDIENCE_ENV",
    "MCP_IDENTITY_ISSUER",
    "MCP_IDENTITY_PUBLIC_KEY_ENV",
    "MCP_IDENTITY_PUBLIC_KEY_FILE_ENV",
    "build_bearer_auth",
    "validate_auth_configuration",
]
