"""项目内置 MCP 直调工具与主进程挂载回归测试。"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.routing import Mount

from apps.chat_data_app.mcp import auth as auth_module
from apps.chat_data_app.mcp import caller as caller_module
from apps.chat_data_app.mcp import tools as tools_module
from apps.chat_data_app.mcp.auth import JwtAccessTokenVerifier, build_bearer_auth
from apps.chat_data_app.mcp.caller import CallerContext, read_caller_context
from apps.chat_data_app.mcp.mount import MCP_MOUNTS, mcp_lifespan, mount_mcp_servers
from apps.chat_data_app.mcp.result import query_result
from apps.chat_data_app.services.query.actions import QueryActionContext, QueryActionResult


def _action_context() -> QueryActionContext:
    return QueryActionContext(datasource_id="ds_1", user_id="u1", operator_name="测试用户")


def _targets(*member_ids: str) -> list[dict[str, str]]:
    return [{"member_datasource_id": member_id, "member_name": member_id} for member_id in member_ids]


def test_build_server_supports_three_audiences() -> None:
    for name in ("semantic", "ontology", "dashboard"):
        assert isinstance(tools_module.build_server(name), MCPServer)
    with pytest.raises(RuntimeError):
        tools_module.build_server("unknown")


def test_mount_paths_use_one_main_app() -> None:
    app = FastAPI()
    mount_mcp_servers(app)
    mounted = {route.path for route in app.routes if isinstance(route, Mount)}
    assert set(MCP_MOUNTS.values()) <= mounted
    assert mounted == {"/mcp/semantic", "/mcp/ontology", "/mcp/dashboard"}


def test_require_datasource_access_validates_user_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Manager:
        async def can_access_datasource_async(self, datasource_id, *, user_id, username):
            return datasource_id == "ds_allowed" and user_id == "u1"

    monkeypatch.setattr(tools_module, "get_datasource_manager", lambda: _Manager())
    monkeypatch.setattr(
        tools_module,
        "read_caller_context",
        lambda ctx: CallerContext(user_id="u1", user_name="测试用户"),
    )
    ctx: Any = SimpleNamespace(request_context=SimpleNamespace(meta={}))
    context = asyncio.run(tools_module._require_datasource_access(ctx, "ds_allowed"))
    assert context.datasource_id == "ds_allowed"
    with pytest.raises(ToolError):
        asyncio.run(tools_module._require_datasource_access(ctx, "ds_denied"))
    with pytest.raises(ToolError):
        asyncio.run(tools_module._require_datasource_access(ctx, ""))


def test_list_datasources_returns_authorized_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Manager:
        async def get_authorized_datasources_async(self, *, include_tables, user_id, username):
            assert include_tables is False
            assert user_id == "u1"
            return [
                {"group_id": "ds_1", "group_name": "语义库", "source_type": "mysql"},
                {"group_id": "", "group_name": "无 ID", "source_type": "hive"},
            ]

    monkeypatch.setattr(tools_module, "get_datasource_manager", lambda: _Manager())
    monkeypatch.setattr(
        tools_module,
        "read_caller_context",
        lambda ctx: CallerContext(user_id="u1", user_name="测试用户"),
    )
    ctx: Any = SimpleNamespace(request_context=SimpleNamespace(meta={}))
    payload = json.loads(asyncio.run(tools_module.list_datasources(ctx)))
    assert payload["count"] == 1
    assert payload["datasources"][0]["datasource_id"] == "ds_1"
    assert payload["datasources"][0]["dialect"] == "MySQL"


def test_authorized_member_ids_accepts_and_rejects(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Manager:
        async def list_authorized_execution_targets_async(self, datasource_id, *, user_id, username):
            assert datasource_id == "ds_1"
            assert user_id == "u1"
            return _targets("m1", "m2")

    monkeypatch.setattr(tools_module, "get_datasource_manager", lambda: _Manager())
    accepted = asyncio.run(tools_module._authorized_member_ids(_action_context(), ["m1", "m1"]))
    assert accepted == ["m1"]
    with pytest.raises(ToolError):
        asyncio.run(tools_module._authorized_member_ids(_action_context(), ["m3"]))


def test_apply_member_scope_covers_ontology_params(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Manager:
        async def list_authorized_execution_targets_async(self, datasource_id, *, user_id, username):
            return _targets("m1")

    monkeypatch.setattr(tools_module, "get_datasource_manager", lambda: _Manager())
    payload = {"params": {"member_datasource_ids": ["m1"], "member_datasource_id": "m1"}}
    asyncio.run(tools_module._apply_member_scope(_action_context(), payload))
    assert payload["params"]["member_datasource_ids"] == ["m1"]
    with pytest.raises(ToolError):
        asyncio.run(
            tools_module._apply_member_scope(
                _action_context(),
                {"params": {"member_datasource_id": "m9"}},
            )
        )


def test_query_result_envelope_is_stable() -> None:
    payload = {"status": "succeeded", "results": []}
    result = query_result({"payload": payload, "query_mode": "dsl"})
    assert '"type": "chatdata_internal_tool_result"' in result
    assert '"kind": "query_result"' in result
    assert '"query_mode": "dsl"' in result


def test_read_caller_context_reads_datasource_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    token = AccessToken(
        token="signed",
        client_id="chatdata-mcp",
        scopes=[],
        subject="u1",
        claims={
            "sub": "u1",
            "user_name": "测试用户",
            "iat": int(time.time()),
            "jti": "jti-1",
            "ctx": {"project_id": "p1", "conversation_id": "c1", "datasource_id": "ds_1"},
        },
    )
    monkeypatch.setattr(caller_module, "get_access_token", lambda: token)
    ctx: Any = SimpleNamespace(request_context=SimpleNamespace(meta={}))
    caller = read_caller_context(ctx)
    assert caller.user_id == "u1"
    assert caller.datasource_id == "ds_1"
    assert caller.project_id == "p1"


def test_verifier_accepts_valid_token_and_rejects_wrong_audience() -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    now = int(time.time())
    claims = {
        "iss": "chatdata",
        "sub": "u1",
        "aud": "semantic",
        "iat": now,
        "exp": now + 60,
        "jti": "jti-1",
    }
    token = jwt.encode(claims, private_pem, algorithm="RS256")
    verifier = JwtAccessTokenVerifier(
        audience="semantic",
        public_key_provider=lambda: public_pem.decode("utf-8"),
    )
    access_token = asyncio.run(verifier.verify_token(token))
    assert access_token is not None
    assert access_token.subject == "u1"

    wrong_audience = JwtAccessTokenVerifier(
        audience="ontology",
        public_key_provider=lambda: public_pem.decode("utf-8"),
    )
    assert asyncio.run(wrong_audience.verify_token(token)) is None


def test_verifier_without_public_key_rejects() -> None:
    def _missing_key() -> str:
        raise RuntimeError("missing key")

    verifier = JwtAccessTokenVerifier(audience="semantic", public_key_provider=_missing_key)
    assert asyncio.run(verifier.verify_token("signed-token")) is None
    assert asyncio.run(verifier.verify_token("")) is None


def test_build_bearer_auth_binds_audience() -> None:
    auth, verifier = build_bearer_auth("dashboard")
    assert str(auth.resource_server_url).startswith("http")
    assert isinstance(verifier, JwtAccessTokenVerifier)


def test_startup_validation_requires_public_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_ENV, raising=False)
    monkeypatch.delenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_FILE_ENV, raising=False)

    with pytest.raises(RuntimeError, match="MCP_IDENTITY_PUBLIC_KEY"):
        auth_module.validate_auth_configuration()


def test_semantic_query_dsl_calls_service_directly(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    async def _fake_dispatch(*, action, action_payload, context):
        calls.append({"action": action, "payload": action_payload, "context": context})
        return QueryActionResult(action=action, payload={"status": "succeeded"}, query_mode="dsl")

    monkeypatch.setattr(tools_module, "dispatch_query_action", _fake_dispatch)

    async def _access(ctx, datasource_id):
        return _action_context()

    monkeypatch.setattr(tools_module, "_require_datasource_access", _access)
    monkeypatch.setattr(
        tools_module,
        "read_caller_context",
        lambda ctx: CallerContext(user_id="u1", user_name="测试用户", datasource_id="ds_1"),
    )
    ctx: Any = SimpleNamespace(request_context=SimpleNamespace(meta={}))
    result = asyncio.run(tools_module.semantic_query_dsl(ctx, "ds_1", {"metrics": []}, "cfg_1"))
    assert len(calls) == 1
    assert calls[0]["action"] == "execute_query"
    assert calls[0]["payload"]["semantic_config_id"] == "cfg_1"
    assert calls[0]["context"].datasource_id == "ds_1"
    assert '"status": "succeeded"' in result


def test_mcp_lifespan_starts_and_stops(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    key_file = tmp_path / "public.pem"
    key_file.write_bytes(public_pem)
    monkeypatch.setenv("MCP_IDENTITY_PUBLIC_KEY_FILE", str(key_file))
    monkeypatch.delenv("MCP_IDENTITY_PUBLIC_KEY", raising=False)

    async def _run() -> bool:
        async with mcp_lifespan():
            return True

    assert asyncio.run(_run()) is True
