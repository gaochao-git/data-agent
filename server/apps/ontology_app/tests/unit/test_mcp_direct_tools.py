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

from apps.ontology_app.mcp import auth as auth_module
from apps.ontology_app.mcp import caller as caller_module
from apps.ontology_app.mcp import tools as tools_module
from apps.ontology_app.mcp.auth import JwtAccessTokenVerifier, build_bearer_auth
from apps.ontology_app.mcp.caller import CallerContext, read_caller_context
from apps.ontology_app.mcp.mount import MCP_MOUNTS, mcp_lifespan, mount_mcp_servers
from apps.ontology_app.mcp.result import query_result
from apps.ontology_app.services.ontology.query_actions import OntologyQueryOutcome
from apps.ontology_app.services.query import access as query_access_module
from utils import storage_paths as storage_paths_module
from utils.query_contract import QueryActionContext


def _action_context() -> QueryActionContext:
    return QueryActionContext(datasource_id="ds_1", user_id="u1", operator_name="测试用户")


def _targets(*member_ids: str) -> list[dict[str, str]]:
    return [{"member_datasource_id": member_id, "member_name": member_id} for member_id in member_ids]


def test_build_server_supports_active_audiences() -> None:
    for name in ("ontology", "ontology-modeling"):
        assert isinstance(tools_module.build_server(name), MCPServer)
    for name in ("semantic", "dashboard", "unknown"):
        with pytest.raises(RuntimeError):
            tools_module.build_server(name)


def test_mount_paths_use_one_main_app() -> None:
    app = FastAPI()
    mount_mcp_servers(app)
    mounted = {route.path for route in app.routes if isinstance(route, Mount)}
    assert set(MCP_MOUNTS.values()) <= mounted
    assert mounted == {"/mcp/ontology", "/mcp/ontology-modeling"}


def test_require_datasource_access_validates_user_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Manager:
        async def can_access_datasource_async(self, datasource_id, *, user_id, username):
            return datasource_id == "ds_allowed" and user_id == "u1"

    monkeypatch.setattr(query_access_module, "get_datasource_manager", lambda: _Manager())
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

    monkeypatch.setattr(query_access_module, "get_datasource_manager", lambda: _Manager())
    accepted = asyncio.run(query_access_module.authorized_member_ids(_action_context(), ["m1", "m1"]))
    assert accepted == ["m1"]
    with pytest.raises(ValueError):
        asyncio.run(query_access_module.authorized_member_ids(_action_context(), ["m3"]))
    # 显式空列表不能被当成“全部授权成员”，直接拒绝
    with pytest.raises(ValueError):
        asyncio.run(query_access_module.authorized_member_ids(_action_context(), []))


def test_apply_member_scope_covers_ontology_params(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Manager:
        async def list_authorized_execution_targets_async(self, datasource_id, *, user_id, username):
            return _targets("m1")

    monkeypatch.setattr(query_access_module, "get_datasource_manager", lambda: _Manager())
    payload = {"params": {"member_datasource_ids": ["m1"], "member_datasource_id": "m1"}}
    asyncio.run(query_access_module.apply_member_scope(_action_context(), payload))
    assert payload["params"]["member_datasource_ids"] == ["m1"]
    with pytest.raises(ValueError):
        asyncio.run(
            query_access_module.apply_member_scope(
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


def test_read_caller_context_ignores_unsigned_meta_conversation_id(monkeypatch: pytest.MonkeyPatch) -> None:
    token = AccessToken(
        token="signed",
        client_id="chatdata-mcp",
        scopes=[],
        subject="u1",
        claims={"sub": "u1", "iat": int(time.time()), "jti": "jti-1", "ctx": {"project_id": "p1"}},
    )
    monkeypatch.setattr(caller_module, "get_access_token", lambda: token)
    ctx: Any = SimpleNamespace(request_context=SimpleNamespace(meta={"conversation_id": "spoofed"}))
    caller = read_caller_context(ctx)
    assert caller.conversation_id == ""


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
        "aud": "ontology",
        "iat": now,
        "exp": now + 60,
        "jti": "jti-1",
    }
    token = jwt.encode(claims, private_pem, algorithm="RS256", headers={"kid": "k1"})
    keys = {"k1": public_pem.decode("utf-8")}
    verifier = JwtAccessTokenVerifier(audience="ontology", keys_provider=lambda: keys)
    access_token = asyncio.run(verifier.verify_token(token))
    assert access_token is not None
    assert access_token.subject == "u1"

    wrong_audience = JwtAccessTokenVerifier(audience="ontology-modeling", keys_provider=lambda: keys)
    assert asyncio.run(wrong_audience.verify_token(token)) is None


def test_verifier_without_public_key_rejects() -> None:
    def _missing_keys() -> dict[str, str]:
        raise RuntimeError("missing key")

    verifier = JwtAccessTokenVerifier(audience="ontology", keys_provider=_missing_keys)
    assert asyncio.run(verifier.verify_token("signed-token")) is None
    assert asyncio.run(verifier.verify_token("")) is None


def test_build_bearer_auth_binds_audience() -> None:
    auth, verifier = build_bearer_auth("dashboard")
    assert str(auth.resource_server_url).startswith("http")
    assert isinstance(verifier, JwtAccessTokenVerifier)


def test_startup_validation_requires_public_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_DIR_ENV, raising=False)

    with pytest.raises(RuntimeError, match="MCP_IDENTITY_PUBLIC_KEY_DIR"):
        auth_module.validate_auth_configuration()


def _rsa_pem_pair() -> tuple[bytes, bytes]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


def _signed_token(private_pem: bytes, *, kid: str | None) -> str:
    now = int(time.time())
    headers = {"kid": kid} if kid else None
    return jwt.encode(
        {"iss": "chatdata", "sub": "u1", "aud": "ontology", "iat": now, "exp": now + 60, "jti": f"jti-{kid or 'none'}"},
        private_pem,
        algorithm="RS256",
        headers=headers,
    )


def test_verifier_multi_key_dir_selects_by_kid_and_hot_reloads(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    key_dir = tmp_path / "keys"
    key_dir.mkdir()
    private_a, public_a = _rsa_pem_pair()
    private_b, public_b = _rsa_pem_pair()
    (key_dir / "k1.pem").write_bytes(public_a)
    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_DIR_ENV, str(key_dir))

    # refresh_seconds=0 让每次验签都重读目录，便于验证"投放即生效"
    verifier = JwtAccessTokenVerifier(audience="ontology", refresh_seconds=0)

    assert asyncio.run(verifier.verify_token(_signed_token(private_a, kid="k1"))) is not None
    # k2 尚未投放：kid 未匹配，拒绝
    assert asyncio.run(verifier.verify_token(_signed_token(private_b, kid="k2"))) is None

    # 投放 k2 后无需重建 verifier，下一次验签即生效
    (key_dir / "k2.pem").write_bytes(public_b)
    assert asyncio.run(verifier.verify_token(_signed_token(private_b, kid="k2"))) is not None
    # 未知 kid 拒绝
    assert asyncio.run(verifier.verify_token(_signed_token(private_b, kid="unknown"))) is None


def test_verifier_dir_mode_accepts_no_kid_token_when_single_key(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    key_dir = tmp_path / "keys"
    key_dir.mkdir()
    private_a, public_a = _rsa_pem_pair()
    (key_dir / "k1.pem").write_bytes(public_a)
    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_DIR_ENV, str(key_dir))

    verifier = JwtAccessTokenVerifier(audience="ontology", refresh_seconds=0)

    # 迁移期旧 token 不带 kid，目录只有一把公钥时按唯一公钥验
    assert asyncio.run(verifier.verify_token(_signed_token(private_a, kid=None))) is not None


def test_refresh_seconds_config_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS_ENV, "abc")
    with pytest.raises(RuntimeError, match="must be an integer"):
        auth_module._refresh_seconds()
    assert auth_module._safe_refresh_seconds() == auth_module._DEFAULT_REFRESH_SECONDS

    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS_ENV, "-1")
    with pytest.raises(RuntimeError, match="must be >= 0"):
        auth_module._refresh_seconds()

    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS_ENV, "5")
    assert auth_module._refresh_seconds() == 5

    monkeypatch.delenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS_ENV)
    assert auth_module._refresh_seconds() == auth_module._DEFAULT_REFRESH_SECONDS


def test_load_public_keys_validates_directory(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.delenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_DIR_ENV, raising=False)
    with pytest.raises(RuntimeError, match="is required"):
        auth_module._load_public_keys()

    not_a_dir = tmp_path / "not-a-dir"
    not_a_dir.write_text("x", encoding="utf-8")
    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_DIR_ENV, str(not_a_dir))
    with pytest.raises(RuntimeError, match="is not a directory"):
        auth_module._load_public_keys()

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_DIR_ENV, str(empty_dir))
    with pytest.raises(RuntimeError, match=r"No \*\.pem"):
        auth_module._load_public_keys()


def test_load_public_keys_skips_non_pem_and_reads_all(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    key_dir = tmp_path / "keys"
    key_dir.mkdir()
    _private_a, public_a = _rsa_pem_pair()
    _private_b, public_b = _rsa_pem_pair()
    (key_dir / "a.pem").write_bytes(public_a)
    (key_dir / "b.pem").write_bytes(public_b)
    (key_dir / "notes.txt").write_text("ignore", encoding="utf-8")
    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_DIR_ENV, str(key_dir))

    assert sorted(auth_module._load_public_keys()) == ["a", "b"]


def test_load_public_keys_wraps_read_errors(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    key_dir = tmp_path / "keys"
    key_dir.mkdir()
    (key_dir / "a.pem").write_text("x", encoding="utf-8")
    monkeypatch.setenv(auth_module.MCP_IDENTITY_PUBLIC_KEY_DIR_ENV, str(key_dir))

    def _boom(self, *args, **kwargs):
        raise OSError("denied")

    monkeypatch.setattr(auth_module.Path, "read_text", _boom)
    with pytest.raises(RuntimeError, match="Failed to read public key"):
        auth_module._load_public_keys()


def test_verifier_caches_keys_within_refresh_window() -> None:
    private_a, public_a = _rsa_pem_pair()
    calls = {"count": 0}

    def _provider() -> dict[str, str]:
        calls["count"] += 1
        return {"k1": public_a.decode("utf-8")}

    verifier = JwtAccessTokenVerifier(audience="ontology", keys_provider=_provider, refresh_seconds=3600)
    token = _signed_token(private_a, kid="k1")

    assert asyncio.run(verifier.verify_token(token)) is not None
    assert asyncio.run(verifier.verify_token(token)) is not None
    assert calls["count"] == 1


def test_verifier_keeps_previous_keys_when_refresh_fails() -> None:
    private_a, public_a = _rsa_pem_pair()
    state = {"fail": False}

    def _provider() -> dict[str, str]:
        if state["fail"]:
            raise RuntimeError("reload boom")
        return {"k1": public_a.decode("utf-8")}

    verifier = JwtAccessTokenVerifier(audience="ontology", keys_provider=_provider, refresh_seconds=0)
    token = _signed_token(private_a, kid="k1")

    assert asyncio.run(verifier.verify_token(token)) is not None
    state["fail"] = True
    # 刷新失败时保留上一版公钥继续服务
    assert asyncio.run(verifier.verify_token(token)) is not None


def test_verifier_rejects_malformed_header_and_empty_subject() -> None:
    private_a, public_a = _rsa_pem_pair()
    verifier = JwtAccessTokenVerifier(
        audience="ontology",
        keys_provider=lambda: {"k1": public_a.decode("utf-8")},
        refresh_seconds=0,
    )

    assert asyncio.run(verifier.verify_token("not-a-jwt")) is None

    now = int(time.time())
    token = jwt.encode(
        {"iss": "chatdata", "sub": "", "aud": "ontology", "iat": now, "exp": now + 60, "jti": "empty-sub"},
        private_a,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    assert asyncio.run(verifier.verify_token(token)) is None


def test_verifier_rejects_no_kid_when_multiple_keys() -> None:
    private_a, public_a = _rsa_pem_pair()
    _private_b, public_b = _rsa_pem_pair()
    verifier = JwtAccessTokenVerifier(
        audience="ontology",
        keys_provider=lambda: {
            "k1": public_a.decode("utf-8"),
            "k2": public_b.decode("utf-8"),
        },
        refresh_seconds=0,
    )

    # 目录有多把公钥时，无 kid 无法唯一确定用哪把，必须拒绝
    assert asyncio.run(verifier.verify_token(_signed_token(private_a, kid=None))) is None


def test_ontology_query_dsl_calls_service_directly(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    async def _fake_dispatch(*, operation, params, context):
        calls.append({"operation": operation, "params": params, "context": context})
        return OntologyQueryOutcome(payload={"status": "succeeded"}, query_mode="ontology")

    monkeypatch.setattr(tools_module, "dispatch_ontology_query", _fake_dispatch)

    async def _access(ctx, datasource_id):
        return _action_context()

    monkeypatch.setattr(tools_module, "_require_datasource_access", _access)
    monkeypatch.setattr(
        tools_module,
        "read_caller_context",
        lambda ctx: CallerContext(user_id="u1", user_name="测试用户", datasource_id="ds_1"),
    )
    ctx: Any = SimpleNamespace(request_context=SimpleNamespace(meta={}))
    result = asyncio.run(tools_module.ontology_query_dsl(ctx, "ds_1", "sales_order", {"filters": []}))
    assert len(calls) == 1
    assert calls[0]["operation"] == "object_dsl"
    assert calls[0]["params"]["object_type"] == "sales_order"
    assert calls[0]["context"].datasource_id == "ds_1"
    assert '"status": "succeeded"' in result


def test_ontology_query_sql_uses_public_execution_port(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    async def _fake_execute(*, sql, member_datasource_ids, context):
        calls.append({"sql": sql, "member_datasource_ids": member_datasource_ids, "context": context})
        return SimpleNamespace(payload={"status": "succeeded", "results": []}, query_mode="sql")

    async def _access(ctx, datasource_id):
        return _action_context()

    monkeypatch.setattr(tools_module, "_require_datasource_access", _access)
    monkeypatch.setattr(tools_module, "execute_readonly_sql", _fake_execute)
    ctx: Any = SimpleNamespace(request_context=SimpleNamespace(meta={}))
    result = asyncio.run(tools_module.ontology_query_sql(ctx, "ds_1", "SELECT 1", None))
    assert calls == [
        {
            "sql": "SELECT 1",
            "member_datasource_ids": None,
            "context": _action_context(),
        }
    ]
    assert '"status": "succeeded"' in result


def test_mcp_lifespan_starts_and_stops(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    key_dir = tmp_path / "keys"
    key_dir.mkdir()
    (key_dir / "k1.pem").write_bytes(public_pem)
    monkeypatch.setenv("MCP_IDENTITY_PUBLIC_KEY_DIR", str(key_dir))

    async def _run() -> bool:
        async with mcp_lifespan():
            return True

    assert asyncio.run(_run()) is True


_MODELING_MAIN = """
format: chatdata.ontology-modeling
schema_version: 1
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
objects:
  - ref: objects/sales_order.yaml
relations: []
"""

_MODELING_OBJECT = """
format: chatdata.ontology-object
schema_version: 1
object:
  object_type_name: sales_order
  display_name: 订单
  identifier_properties: [order_no]
  title_property: order_no
  properties:
    - property_name: order_no
      display_name: 订单编号
      value_type: String
"""

_MODELING_OBJECT_WITH_PHYSICAL_SOURCE = _MODELING_OBJECT.replace(
    "  identifier_properties: [order_no]",
    "  physical_source:\n    source_type: mysql\n    database: fxcjg_ai\n    table: orders\n"
    "  identifier_properties: [order_no]",
)


def _modeling_ctx() -> Any:
    return SimpleNamespace(request_context=SimpleNamespace(meta={}))


def _write_modeling_bundle(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    user_id: str = "u1",
    conversation_id: str = "conv-1",
    main: str = _MODELING_MAIN,
    objects: dict[str, str] | None = None,
) -> tuple[str, Any]:
    """在临时 CHAT_DATA_HOME 下造一个真实会话工作区，返回（虚拟目录, 物理目录）。"""
    monkeypatch.setattr(storage_paths_module, "CHAT_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(storage_paths_module, "THREADS_DIR", tmp_path / "threads")
    monkeypatch.setattr(
        tools_module,
        "read_caller_context",
        lambda ctx: CallerContext(user_id=user_id, conversation_id=conversation_id),
    )
    bundle_dir = (
        tmp_path / "threads" / user_id / "2026-12-12" / conversation_id / "user-data" / "outputs" / "ecommerce-ontology"
    )
    (bundle_dir / "objects").mkdir(parents=True)
    (bundle_dir / "main.yaml").write_text(main, encoding="utf-8")
    files = {"objects/sales_order.yaml": _MODELING_OBJECT} if objects is None else objects
    for relative, text in files.items():
        path = bundle_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return "/mnt/user-data/outputs/ecommerce-ontology", bundle_dir


def test_ontology_modeling_validate_bundle_accepts_valid_bundle(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    bundle_dir, _ = _write_modeling_bundle(tmp_path, monkeypatch)
    payload = json.loads(asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), bundle_dir)))

    assert payload["valid"] is True
    assert payload["errors"] == []
    assert payload["warnings"] == []
    assert payload["summary"] == {
        "ontology_name": "ecommerce",
        "object_count": 1,
        "relation_count": 0,
    }
    assert payload["digest"]


def test_ontology_modeling_validate_bundle_rejects_physical_source(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """建模包只描述业务本体：文件里写物理来源要被契约明确拒绝。"""
    bundle_dir, _ = _write_modeling_bundle(
        tmp_path,
        monkeypatch,
        objects={"objects/sales_order.yaml": _MODELING_OBJECT_WITH_PHYSICAL_SOURCE},
    )
    payload = json.loads(asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), bundle_dir)))

    assert payload["valid"] is False
    assert "physical_source 已移除" in payload["errors"][0]


def test_ontology_modeling_validate_bundle_reports_missing_object_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    bundle_dir, _ = _write_modeling_bundle(tmp_path, monkeypatch, objects={})
    payload = json.loads(asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), bundle_dir)))

    assert payload["valid"] is False
    assert payload["status"] == "error"
    assert "对象文件未提交" in payload["errors"][0]


@pytest.mark.parametrize(
    "bundle_dir",
    [
        "",
        "outputs/ecommerce-ontology",
        "/tmp/ecommerce-ontology",
        "/mnt/user-data/outputs/../ecommerce-ontology",
        "/mnt/user-data/outputs/ecommerce-ontology/",
        "/mnt/user-data/outputs//ecommerce-ontology",
        "/mnt/user-data\\outputs\\ecommerce-ontology",
        "/mnt/user-data/outputs",
        "/mnt/user-data/uploads/ecommerce-ontology",
        "/mnt/skills/ontology-modeling",
    ],
)
def test_ontology_modeling_validate_bundle_rejects_invalid_bundle_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path, bundle_dir: str
) -> None:
    _write_modeling_bundle(tmp_path, monkeypatch)

    with pytest.raises(ToolError):
        asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), bundle_dir))


def test_ontology_modeling_validate_bundle_rejects_unknown_bundle_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _write_modeling_bundle(tmp_path, monkeypatch)

    with pytest.raises(ToolError, match="建模包目录不存在"):
        asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), "/mnt/user-data/outputs/not-exist"))


def test_ontology_modeling_validate_bundle_requires_conversation(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    bundle_dir, _ = _write_modeling_bundle(tmp_path, monkeypatch)
    monkeypatch.setattr(tools_module, "read_caller_context", lambda ctx: CallerContext(user_id="u1"))

    with pytest.raises(ToolError, match="缺少会话身份"):
        asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), bundle_dir))


def test_ontology_modeling_validate_bundle_isolates_conversations(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """建模包写在别的会话工作区时不可见：目录按调用方自己的会话推导。"""
    bundle_dir, _ = _write_modeling_bundle(tmp_path, monkeypatch, conversation_id="conv-1")
    monkeypatch.setattr(
        tools_module,
        "read_caller_context",
        lambda ctx: CallerContext(user_id="u1", conversation_id="conv-2"),
    )

    with pytest.raises(ToolError, match="当前会话工作区不存在"):
        asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), bundle_dir))


def test_ontology_modeling_validate_bundle_rejects_symlink_escape(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _, bundle_dir = _write_modeling_bundle(tmp_path, monkeypatch)
    outside = tmp_path / "outside.yaml"
    outside.write_text(_MODELING_OBJECT, encoding="utf-8")
    (bundle_dir / "objects" / "linked.yaml").symlink_to(outside)

    with pytest.raises(ToolError, match="不能指向包目录之外"):
        asyncio.run(
            tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), "/mnt/user-data/outputs/ecommerce-ontology")
        )


def test_ontology_modeling_validate_bundle_requires_main_file(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _, bundle_dir = _write_modeling_bundle(tmp_path, monkeypatch)
    (bundle_dir / "main.yaml").unlink()

    with pytest.raises(ToolError, match="缺少主文件"):
        asyncio.run(
            tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), "/mnt/user-data/outputs/ecommerce-ontology")
        )


def test_ontology_modeling_validate_bundle_enforces_file_limits(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    bundle_dir, _ = _write_modeling_bundle(tmp_path, monkeypatch)
    monkeypatch.setattr(tools_module, "_MODELING_BUNDLE_MAX_FILE_BYTES", 1)
    with pytest.raises(ToolError, match="MB 上限"):
        asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), bundle_dir))

    monkeypatch.setattr(tools_module, "_MODELING_BUNDLE_MAX_FILE_BYTES", 8 * 1024 * 1024)
    monkeypatch.setattr(tools_module, "_MODELING_BUNDLE_MAX_TOTAL_BYTES", 1)
    with pytest.raises(ToolError, match="合计超过"):
        asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), bundle_dir))

    monkeypatch.setattr(tools_module, "_MODELING_BUNDLE_MAX_TOTAL_BYTES", 40 * 1024 * 1024)
    monkeypatch.setattr(tools_module, "MAX_OBJECT_FILES", 0)
    with pytest.raises(ToolError, match="对象文件不能超过"):
        asyncio.run(tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), bundle_dir))


def test_ontology_modeling_validate_bundle_rejects_non_utf8_file(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _, bundle_dir = _write_modeling_bundle(tmp_path, monkeypatch)
    (bundle_dir / "objects" / "broken.yaml").write_bytes(b"\xff\xfe\x00")

    with pytest.raises(ToolError, match="不是 UTF-8 文本"):
        asyncio.run(
            tools_module.ontology_modeling_validate_bundle(_modeling_ctx(), "/mnt/user-data/outputs/ecommerce-ontology")
        )
