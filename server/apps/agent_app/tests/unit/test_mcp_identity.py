"""MCP JWT signing and server-side identity contracts."""

from __future__ import annotations

import os
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from apps.agent_app.agent_admin.adapters import mcp_identity_adapter as adapter_module
from apps.agent_app.agent_admin.adapters.mcp_identity_adapter import (
    MCP_IDENTITY_KEY_ID_ENV,
    MCP_IDENTITY_PRIVATE_KEY_FILE_ENV,
    ChatDataMcpIdentity,
    validate_identity_configuration,
)
from apps.agent_app.agent_core.contracts.mcp_identity import McpAccessToken, McpIdentityRequest
from apps.agent_app.agent_core.mcp_identity import register_mcp_identity

_ISSUER = adapter_module.MCP_IDENTITY_ISSUER
_AUDIENCE = "chatdata-query"


@pytest.fixture(autouse=True)
def _jwt_server_import_env(monkeypatch):
    monkeypatch.setenv("MCP_IDENTITY_AUDIENCE", "chatdata-query")
    monkeypatch.setenv(MCP_IDENTITY_KEY_ID_ENV, "public_20261210")
    monkeypatch.setenv("MCP_IDENTITY_KEY_ID", "test-kid")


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


def test_chatdata_signs_each_call_with_short_lived_rs256_token(monkeypatch, tmp_path, rsa_keys):
    private_key, public_key = rsa_keys
    key_file = tmp_path / "private.pem"
    key_file.write_text(private_key, encoding="utf-8")
    key_file.chmod(0o600)
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, str(key_file))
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
def test_chatdata_rejects_invalid_ttl(monkeypatch, tmp_path, rsa_keys, ttl):
    private_key, _public_key = rsa_keys
    key_file = tmp_path / "private.pem"
    key_file.write_text(private_key, encoding="utf-8")
    key_file.chmod(0o600)
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, str(key_file))
    monkeypatch.setenv("MCP_IDENTITY_TTL_SECONDS", ttl)

    with pytest.raises(RuntimeError, match="MCP_IDENTITY_TTL_SECONDS"):
        ChatDataMcpIdentity().issue_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        )


@pytest.mark.skipif(os.name == "nt", reason="POSIX 文件权限语义")
def test_private_key_file_rejects_group_or_other_permissions(monkeypatch, tmp_path, rsa_keys):
    private_key, _public_key = rsa_keys
    key_file = tmp_path / "private.pem"
    key_file.write_text(private_key, encoding="utf-8")
    key_file.chmod(0o644)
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
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, str(key_file))

    issued = ChatDataMcpIdentity().issue_access_token(
        McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
    )

    assert issued.token
    assert issued.expires_at > int(time.time())


@pytest.mark.skipif(os.name == "nt", reason="POSIX 文件权限语义")
def test_issue_access_token_includes_configured_kid(monkeypatch, tmp_path, rsa_keys):
    private_key, _public_key = rsa_keys
    key_file = tmp_path / "private.pem"
    key_file.write_text(private_key, encoding="utf-8")
    key_file.chmod(0o600)
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, str(key_file))
    monkeypatch.setenv(MCP_IDENTITY_KEY_ID_ENV, "public_20261210")

    issued = ChatDataMcpIdentity().issue_access_token(
        McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
    )

    assert jwt.get_unverified_header(issued.token)["kid"] == "public_20261210"


def test_issue_access_token_requires_kid(monkeypatch):
    monkeypatch.delenv(MCP_IDENTITY_KEY_ID_ENV, raising=False)

    with pytest.raises(RuntimeError, match="MCP_IDENTITY_KEY_ID"):
        ChatDataMcpIdentity().issue_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        )


def test_validate_identity_configuration_skips_when_issuer_unconfigured(monkeypatch):
    monkeypatch.delenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, raising=False)
    monkeypatch.delenv(MCP_IDENTITY_KEY_ID_ENV, raising=False)

    # 未配置签发私钥的部署（不使用 MCP 插件）不应被启动校验阻断
    validate_identity_configuration()


def test_validate_identity_configuration_requires_kid_when_issuer_configured(monkeypatch, tmp_path, rsa_keys):
    private_key, _public_key = rsa_keys
    key_file = tmp_path / "private.pem"
    key_file.write_text(private_key, encoding="utf-8")
    key_file.chmod(0o600)
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, str(key_file))
    monkeypatch.delenv(MCP_IDENTITY_KEY_ID_ENV, raising=False)

    with pytest.raises(RuntimeError, match="MCP_IDENTITY_KEY_ID"):
        validate_identity_configuration()


def test_issue_access_token_requires_user_and_audience():
    with pytest.raises(RuntimeError, match="user_id"):
        ChatDataMcpIdentity().issue_access_token(McpIdentityRequest(user_id="", user_name="用户", audience=_AUDIENCE))
    with pytest.raises(RuntimeError, match="audience"):
        ChatDataMcpIdentity().issue_access_token(McpIdentityRequest(user_id="u_1", user_name="用户", audience=""))


def test_issue_access_token_requires_private_key(monkeypatch):
    monkeypatch.delenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, raising=False)

    with pytest.raises(RuntimeError, match="MCP_IDENTITY_PRIVATE_KEY_FILE"):
        ChatDataMcpIdentity().issue_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        )


@pytest.mark.skipif(os.name == "nt", reason="POSIX 文件权限语义")
def test_private_key_file_stat_and_read_errors(monkeypatch, tmp_path, rsa_keys):
    private_key, _public_key = rsa_keys

    missing = tmp_path / "missing.pem"
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, str(missing))
    with pytest.raises(RuntimeError, match="Failed to stat"):
        ChatDataMcpIdentity().issue_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        )

    key_file = tmp_path / "private.pem"
    key_file.write_text(private_key, encoding="utf-8")
    key_file.chmod(0o600)
    monkeypatch.setenv(MCP_IDENTITY_PRIVATE_KEY_FILE_ENV, str(key_file))

    def _boom(self, *args, **kwargs):
        raise OSError("denied")

    monkeypatch.setattr(adapter_module.Path, "read_text", _boom)
    with pytest.raises(RuntimeError, match="Failed to read"):
        ChatDataMcpIdentity().issue_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        )


def test_private_key_is_cached_across_issues(monkeypatch, rsa_keys):
    private_key, _public_key = rsa_keys
    calls = {"count": 0}

    def _provider() -> str:
        calls["count"] += 1
        return private_key

    monkeypatch.setattr(adapter_module, "_private_key", _provider)
    identity = ChatDataMcpIdentity()
    for _ in range(2):
        identity.issue_access_token(McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE))

    assert calls["count"] == 1


def test_issue_access_token_rejects_illegal_kid(monkeypatch, rsa_keys):
    monkeypatch.setenv(MCP_IDENTITY_KEY_ID_ENV, "bad kid/with space")

    with pytest.raises(RuntimeError, match="MCP_IDENTITY_KEY_ID"):
        ChatDataMcpIdentity().issue_access_token(
            McpIdentityRequest(user_id="u_1", user_name="用户", audience=_AUDIENCE)
        )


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
