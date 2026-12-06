"""MCP JWT signing and retained MCP server verification contracts."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp.server.auth.provider import AccessToken

_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from mcp_servers.data_profiling_server import mcp_auth as data_profiling_auth
from mcp_servers.data_profiling_server import request_context as data_profiling_request_context
from mcp_servers.db_query_server import mcp_auth as db_auth
from mcp_servers.ssh_exec_server import mcp_auth as ssh_auth

from apps.agent_app.agent_admin.adapters.mcp_identity_adapter import (
    MCP_IDENTITY_PRIVATE_KEY_ENV,
    MCP_IDENTITY_PRIVATE_KEY_FILE_ENV,
    ChatDataMcpIdentity,
)
from apps.agent_app.agent_core.contracts.mcp_identity import McpAccessToken, McpIdentityRequest
from apps.agent_app.agent_core.mcp_identity import register_mcp_identity

_ISSUER = data_profiling_auth.MCP_IDENTITY_ISSUER
_AUDIENCE = "chatdata-query"


@pytest.fixture(autouse=True)
def _jwt_server_import_env(monkeypatch):
    monkeypatch.setenv("MCP_IDENTITY_PUBLIC_KEY", "test-public-key")
    monkeypatch.delenv("MCP_IDENTITY_PUBLIC_KEY_FILE", raising=False)
    monkeypatch.setenv("MCP_IDENTITY_AUDIENCE", "chatdata-query")


@pytest.fixture(scope="module")
def rsa_keys() -> tuple[str, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public_pem = (
        private_key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )
    return private_pem, public_pem


def _claims(**overrides):
    now = int(time.time())
    claims = {
        "iss": _ISSUER,
        "sub": "u_10001",
        "user_name": "测试用户",
        "aud": _AUDIENCE,
        "iat": now,
        "exp": now + 300,
        "jti": "jti-1",
        "ctx": {"project_id": "p_1", "conversation_id": "c_1"},
    }
    claims.update(overrides)
    return claims


def test_chatdata_signs_each_call_with_short_lived_rs256_token(monkeypatch, rsa_keys):
    private_key, public_key = rsa_keys
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_ENV, private_key)
    monkeypatch.delenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, raising=False)
    monkeypatch.setenv("MCP_IDENTITY_ISSUER", "ignored-issuer")
    monkeypatch.setenv("MCP_IDENTITY_TTL_SECONDS", "120")

    issued = ChatDataMcpIdentity().issue_access_token(
        McpIdentityRequest(
            user_id="u_10001",
            user_name="",
            audience=_AUDIENCE,
            project_id="p_1",
            conversation_id="c_1",
        )
    )
    claims = jwt.decode(
        issued.token,
        public_key,
        algorithms=["RS256"],
        issuer=_ISSUER,
        audience=_AUDIENCE,
    )

    assert claims["sub"] == "u_10001"
    assert claims["user_name"] == "u_10001"
    assert "scope" not in claims
    assert claims["ctx"] == {"project_id": "p_1", "conversation_id": "c_1"}
    assert claims["jti"] == issued.jti
    assert 0 < issued.expires_at - int(time.time()) <= 120


@pytest.mark.parametrize("ttl", ["0", "301", "not-a-number"])
def test_chatdata_rejects_invalid_ttl(monkeypatch, rsa_keys, ttl):
    private_key, _public_key = rsa_keys
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_ENV, private_key)
    monkeypatch.setenv("MCP_IDENTITY_TTL_SECONDS", ttl)

    with pytest.raises(RuntimeError, match="MCP_IDENTITY_TTL_SECONDS"):
        ChatDataMcpIdentity().issue_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        )


def test_chatdata_requires_exactly_one_private_key_source(monkeypatch, rsa_keys):
    private_key, _public_key = rsa_keys
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_ENV, private_key)
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, "/tmp/unused.pem")

    with pytest.raises(RuntimeError, match="mutually exclusive"):
        ChatDataMcpIdentity().issue_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        )


@pytest.mark.skipif(os.name == "nt", reason="POSIX 文件权限语义")
def test_private_key_file_rejects_group_or_other_permissions(monkeypatch, tmp_path, rsa_keys):
    private_key, _public_key = rsa_keys
    key_file = tmp_path / "private.pem"
    key_file.write_text(private_key, encoding="utf-8")
    key_file.chmod(0o644)
    monkeypatch.delenv(MCP_IDENTITY_PRIVATE_KEY_ENV, raising=False)
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, str(key_file))

    with pytest.raises(RuntimeError, match="permissions are too open"):
        ChatDataMcpIdentity().issue_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        )


@pytest.mark.skipif(os.name == "nt", reason="POSIX 文件权限语义")
def test_private_key_file_accepts_owner_only_permissions(monkeypatch, tmp_path, rsa_keys):
    private_key, _public_key = rsa_keys
    key_file = tmp_path / "private.pem"
    key_file.write_text(private_key, encoding="utf-8")
    key_file.chmod(0o600)
    monkeypatch.delenv(MCP_IDENTITY_PRIVATE_KEY_ENV, raising=False)
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, str(key_file))

    issued = ChatDataMcpIdentity().issue_access_token(
        McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
    )

    assert issued.token
    assert issued.expires_at > int(time.time())


def test_identity_registry_fails_closed_before_registration(monkeypatch):
    from apps.agent_app.agent_core import mcp_identity

    monkeypatch.setattr(mcp_identity, "_provider", None)
    with pytest.raises(RuntimeError, match="尚未装配"):
        mcp_identity.issue_mcp_access_token(McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE))

    class _Provider:
        def issue_access_token(self, request):
            assert request.user_id == "u_1"
            return McpAccessToken(token="token", expires_at=int(time.time()) + 10, jti="jti")

    register_mcp_identity(_Provider())
    assert (
        mcp_identity.issue_mcp_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        ).token
        == "token"
    )


def test_data_profiling_context_ignores_spoofed_identity_meta(monkeypatch):
    token = AccessToken(
        token="signed",
        client_id="chatdata-data-profiling",
        scopes=[],
        subject="u_10001",
        claims=_claims(aud="chatdata-data-profiling"),
    )
    monkeypatch.setattr(data_profiling_request_context, "get_access_token", lambda: token)
    ctx = SimpleNamespace(
        request_context=SimpleNamespace(
            meta={
                "user_id": "attacker",
                "user_name": "伪造用户",
                "request_time": "2026-12-04 12:00:00",
                "conversation_id": "meta-conv",
            }
        )
    )

    caller = data_profiling_request_context.read_caller_context(ctx)

    assert caller.user_id == "u_10001"
    assert caller.user_name == "测试用户"
    assert caller.jti == "jti-1"
    assert caller.project_id == "p_1"
    assert caller.conversation_id == "c_1"
    assert caller.request_time == "2026-12-04 12:00:00"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "auth_module,audience",
    [
        (data_profiling_auth, "chatdata-data-profiling"),
        (db_auth, "chatdata-db-query"),
        (ssh_auth, "chatdata-ssh"),
    ],
    ids=["data_profiling_server", "db_query_server", "ssh_exec_server"],
)
async def test_retained_mcp_servers_support_jwt_verification(monkeypatch, rsa_keys, auth_module, audience):
    private_key, public_key = rsa_keys
    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_ENV, public_key)
    monkeypatch.setenv(auth_module.MCP_IDENTITY_AUDIENCE_ENV, audience)

    _auth, verifier = auth_module.build_bearer_auth()
    token = jwt.encode(_claims(aud=audience), private_key, algorithm="RS256")

    assert await verifier.verify_token(token) is not None


def test_startup_validation_requires_public_key(monkeypatch):
    from apps.chat_data_app.mcp import auth as main_mcp_auth

    monkeypatch.delenv(main_mcp_auth.MCP_IDENTITY_PUBLIC_KEY_ENV, raising=False)
    monkeypatch.delenv(main_mcp_auth.MCP_IDENTITY_PUBLIC_KEY_FILE_ENV, raising=False)
    with pytest.raises(RuntimeError, match="MCP_IDENTITY_PUBLIC_KEY"):
        main_mcp_auth.validate_auth_configuration()
