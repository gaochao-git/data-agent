"""MCP JWT signing and Query MCP verification contracts."""

from __future__ import annotations

import asyncio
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

from mcp_servers.dashboard_server import mcp_auth as dashboard_auth
from mcp_servers.data_profiling_server import mcp_auth as data_profiling_auth
from mcp_servers.data_profiling_server import request_context as data_profiling_request_context
from mcp_servers.db_query_server import mcp_auth as db_auth
from mcp_servers.ontology_query_server import mcp_auth as ontology_auth
from mcp_servers.ontology_query_server import request_context as query_request_context
from mcp_servers.ontology_query_server.mcp_auth import JwtAccessTokenVerifier
from mcp_servers.ontology_query_server.permissions import MockMemberPermissionProvider
from mcp_servers.semantic_query_server import mcp_auth as semantic_auth
from mcp_servers.ssh_exec_server import mcp_auth as ssh_auth

from apps.agent_app.agent_admin.adapters.mcp_identity_adapter import (
    MCP_IDENTITY_PRIVATE_KEY_ENV,
    MCP_IDENTITY_PRIVATE_KEY_FILE_ENV,
    ChatDataMcpIdentity,
)
from apps.agent_app.agent_core.contracts.mcp_identity import McpAccessToken, McpIdentityRequest
from apps.agent_app.agent_core.mcp_identity import register_mcp_identity

_ISSUER = ontology_auth.MCP_IDENTITY_ISSUER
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
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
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


def _verifier(public_key: str) -> JwtAccessTokenVerifier:
    return JwtAccessTokenVerifier(
        public_key=public_key,
        issuer=_ISSUER,
        audience=_AUDIENCE,
    )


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


@pytest.mark.asyncio
async def test_jwt_verifier_extracts_only_signed_claims(rsa_keys):
    private_key, public_key = rsa_keys
    token = jwt.encode(_claims(), private_key, algorithm="RS256")

    access_token = await _verifier(public_key).verify_token(token)

    assert access_token is not None
    assert access_token.subject == "u_10001"
    assert access_token.claims["user_name"] == "测试用户"
    assert access_token.claims["jti"] == "jti-1"
    assert access_token.expires_at == access_token.claims["exp"]
    assert access_token.scopes == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claims_override",
    [
        {"exp": int(time.time()) - 1},
        {"iss": "other-issuer"},
        {"aud": "other-audience"},
        {"sub": ""},
    ],
)
async def test_jwt_verifier_rejects_untrusted_claims(rsa_keys, claims_override):
    private_key, public_key = rsa_keys
    token = jwt.encode(_claims(**claims_override), private_key, algorithm="RS256")

    assert await _verifier(public_key).verify_token(token) is None


@pytest.mark.asyncio
async def test_jwt_verifier_rejects_missing_jti(rsa_keys):
    private_key, public_key = rsa_keys
    claims = _claims()
    claims.pop("jti")
    token = jwt.encode(claims, private_key, algorithm="RS256")

    assert await _verifier(public_key).verify_token(token) is None


@pytest.mark.asyncio
async def test_jwt_verifier_ignores_legacy_scope_claim(rsa_keys):
    private_key, public_key = rsa_keys
    token = jwt.encode(_claims(scope="legacy:write"), private_key, algorithm="RS256")

    assert await _verifier(public_key).verify_token(token) is not None


@pytest.mark.asyncio
async def test_jwt_verifier_rejects_empty_bad_signature_and_wrong_algorithm(rsa_keys):
    private_key, public_key = rsa_keys
    bad_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    assert await _verifier(public_key).verify_token("") is None
    assert await _verifier(public_key).verify_token(jwt.encode(_claims(), bad_key, algorithm="RS256")) is None
    assert await _verifier(public_key).verify_token(jwt.encode(_claims(), "shared-secret", algorithm="HS256")) is None


def test_read_caller_context_ignores_spoofed_meta(monkeypatch):
    token = AccessToken(
        token="signed",
        client_id="chatdata",
        scopes=[],
        subject="u_10001",
        claims=_claims(),
    )
    monkeypatch.setattr(query_request_context, "get_access_token", lambda: token)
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

    caller = query_request_context.read_caller_context(ctx)

    assert caller.user_id == "u_10001"
    assert caller.user_name == "测试用户"
    assert caller.jti == "jti-1"
    assert caller.project_id == "p_1"
    assert caller.conversation_id == "c_1"
    assert caller.request_time == "2026-12-04 12:00:00"


def test_read_caller_context_falls_back_to_user_id_and_fails_closed(monkeypatch):
    token = AccessToken(
        token="signed",
        client_id="chatdata",
        scopes=[],
        subject="u_10001",
        claims={**_claims(), "user_name": ""},
    )
    monkeypatch.setattr(query_request_context, "get_access_token", lambda: token)
    ctx = SimpleNamespace(request_context=SimpleNamespace(meta=None))

    assert query_request_context.read_caller_context(ctx).user_name == "u_10001"

    monkeypatch.setattr(query_request_context, "get_access_token", lambda: None)
    caller = query_request_context.read_caller_context(ctx)
    assert caller.user_id == ""
    assert caller.authenticated is False


def test_read_caller_context_does_not_read_identity_from_meta(monkeypatch):
    ctx = SimpleNamespace(
        request_context=SimpleNamespace(
            meta={
                "user_id": "legacy-user",
                "user_name": "旧模式用户",
                "conversation_id": "legacy-conv",
            }
        )
    )

    monkeypatch.setattr(query_request_context, "get_access_token", lambda: None)
    caller = query_request_context.read_caller_context(ctx)

    assert caller.user_id == ""
    assert caller.user_name == ""
    assert caller.conversation_id == "legacy-conv"
    assert caller.jti == ""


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
async def test_member_permission_never_uses_user_name():
    provider = MockMemberPermissionProvider(permissions={"测试用户": frozenset({"m1"}), "*": frozenset()})

    allowed = await provider.allowed_member_ids(
        user_id="u_10001",
        user_name="测试用户",
        datasource_id="ds_a",
    )

    assert allowed == frozenset()


def test_build_bearer_auth_uses_jwt_only(monkeypatch, rsa_keys):
    private_key, public_key = rsa_keys
    monkeypatch.setenv(ontology_auth.MCP_IDENTITY_PUBLIC_KEY_ENV, public_key)
    monkeypatch.setenv(ontology_auth.MCP_IDENTITY_AUDIENCE_ENV, _AUDIENCE)

    jwt_auth, jwt_verifier = ontology_auth.build_bearer_auth()
    assert jwt_auth.required_scopes == []
    assert isinstance(jwt_verifier, JwtAccessTokenVerifier)
    token = jwt.encode(_claims(), private_key, algorithm="RS256")
    assert asyncio.run(jwt_verifier.verify_token(token)) is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "auth_module,audience",
    [
        (dashboard_auth, "chatdata-dashboard"),
        (data_profiling_auth, "chatdata-data-profiling"),
        (db_auth, "chatdata-db-query"),
        (ontology_auth, "ontology"),
        (semantic_auth, "semantic"),
        (ssh_auth, "chatdata-ssh"),
    ],
    ids=[
        "dashboard_server",
        "data_profiling_server",
        "db_query_server",
        "ontology_query_server",
        "semantic_query_server",
        "ssh_exec_server",
    ],
)
async def test_every_mcp_server_supports_jwt_verification(monkeypatch, rsa_keys, auth_module, audience):
    private_key, public_key = rsa_keys
    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_ENV, public_key)
    monkeypatch.setenv(auth_module.MCP_IDENTITY_AUDIENCE_ENV, audience)

    _auth, verifier = auth_module.build_bearer_auth()
    token = jwt.encode(_claims(aud=audience), private_key, algorithm="RS256")

    assert await verifier.verify_token(token) is not None


def test_startup_validation_requires_public_key(monkeypatch):
    monkeypatch.setenv(ontology_auth.MCP_IDENTITY_AUDIENCE_ENV, _AUDIENCE)
    monkeypatch.delenv(ontology_auth.MCP_IDENTITY_PUBLIC_KEY_ENV, raising=False)
    monkeypatch.delenv(ontology_auth.MCP_IDENTITY_PUBLIC_KEY_FILE_ENV, raising=False)
    with pytest.raises(RuntimeError, match="MCP_IDENTITY_PUBLIC_KEY"):
        ontology_auth.validate_auth_configuration()


def test_query_server_passes_verified_context_to_internal_request(monkeypatch):
    from mcp_servers.ontology_query_server.internal import request_context

    caller = query_request_context.CallerContext(
        user_id="u_10001",
        user_name="测试用户",
        jti="jti-1",
        project_id="p_1",
        conversation_id="c_1",
    )
    monkeypatch.setenv("CHAT_DATA_INTERNAL_SERVICE_TOKEN", "service-token")
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_bound")

    headers, body = request_context(
        SimpleNamespace(request_context=SimpleNamespace(meta={"query_text": "查交易"})),
        caller=caller,
    )

    assert headers["X-User-Id"] == "u_10001"
    assert body["conversation_id"] == "c_1"
    assert body["query_text"] == "查交易"
