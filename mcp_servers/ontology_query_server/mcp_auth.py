"""Static bearer authentication for the ontology query MCP server."""

from __future__ import annotations

import hmac
import os

from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl


class StaticBearerTokenVerifier(TokenVerifier):
    def __init__(self, expected_token: str) -> None:
        self._expected = expected_token

    async def verify_token(self, token: str) -> AccessToken | None:
        if not self._expected or not hmac.compare_digest(token, self._expected):
            return None
        return AccessToken(token=token, client_id="ontology-query", scopes=[])


def build_bearer_auth(token: str | None = None) -> tuple[AuthSettings, StaticBearerTokenVerifier]:
    expected = (token if token is not None else os.getenv("MCP_AUTH_TOKEN", "")).strip()
    auth = AuthSettings(
        issuer_url=AnyHttpUrl("http://localhost"),
        resource_server_url=AnyHttpUrl("http://localhost"),
        validate_token_resource=False,
    )
    return auth, StaticBearerTokenVerifier(expected)


__all__ = ["StaticBearerTokenVerifier", "build_bearer_auth"]
