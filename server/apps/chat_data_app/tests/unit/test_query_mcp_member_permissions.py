"""Query MCP member permission mock regression tests."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError

_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

os.environ.setdefault("MCP_IDENTITY_PUBLIC_KEY", "test-public-key")
os.environ.setdefault("MCP_IDENTITY_AUDIENCE", "chatdata-query")

from mcp_servers.query_server import request_context as query_request_context  # noqa: E402
from mcp_servers.query_server import server as query_server  # noqa: E402
from mcp_servers.query_server.permissions import load_member_permission_provider  # noqa: E402


def _context(*, user_id: str = "10001", user_name: str = "测试用户"):
    return SimpleNamespace(
        request_context=SimpleNamespace(
            meta={
                "user_id": user_id,
                "user_name": user_name,
                "request_time": "2026-12-04 12:00:00",
            }
        )
    )


def _login(monkeypatch, *, user_id: str = "10001", user_name: str = "测试用户"):
    token = AccessToken(
        token="signed",
        client_id="chatdata-query",
        scopes=[],
        subject=user_id,
        claims={"sub": user_id, "name": user_name, "jti": "jti-1"},
    )
    monkeypatch.setattr(query_request_context, "get_access_token", lambda: token)


def _targets_payload():
    return {
        "success": True,
        "count": 2,
        "execution_targets": [
            {"member_name": "机构一", "member_datasource_id": "m1", "org_code": "ORG1"},
            {"member_name": "机构二", "member_datasource_id": "m2", "org_code": "ORG2"},
        ],
    }


def test_query_list_targets_filters_members_by_user_id(monkeypatch):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("MOCK_MEMBER_PERMISSIONS_JSON", json.dumps({"10001": ["m1"]}))

    async def fake_call_internal(_ctx, *, action, action_payload):
        assert action == "list_execution_targets"
        assert action_payload == {}
        return {"payload": _targets_payload()}

    monkeypatch.setattr(query_server, "_call_internal", fake_call_internal)

    payload = json.loads(asyncio.run(query_server.query_list_targets(_context())))

    assert payload["count"] == 1
    assert [item["member_datasource_id"] for item in payload["execution_targets"]] == ["m1"]


def test_query_list_targets_does_not_grant_by_user_name(monkeypatch):
    _login(monkeypatch, user_id="unknown")
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("MOCK_MEMBER_PERMISSIONS_JSON", json.dumps({"测试用户": ["m2"]}))

    async def fake_call_internal(_ctx, *, action, action_payload):
        return {"payload": _targets_payload()}

    monkeypatch.setattr(query_server, "_call_internal", fake_call_internal)

    payload = json.loads(asyncio.run(query_server.query_list_targets(_context(user_id="unknown"))))

    assert payload["execution_targets"] == []


def test_query_list_targets_passes_through_without_mock_permissions(monkeypatch):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.delenv("MOCK_MEMBER_PERMISSIONS_JSON", raising=False)

    async def fake_call_internal(_ctx, *, action, action_payload):
        return {"payload": _targets_payload()}

    monkeypatch.setattr(query_server, "_call_internal", fake_call_internal)

    payload = json.loads(asyncio.run(query_server.query_list_targets(_context())))

    assert payload["count"] == 2


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        (["m1"], ["m1"]),
        (None, ["m1", "m2"]),
        ([], ["m1", "m2"]),
    ],
)
def test_query_execute_uses_only_allowed_members(monkeypatch, requested, expected):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("MOCK_MEMBER_PERMISSIONS_JSON", json.dumps({"10001": ["m1", "m2"]}))
    captured = {}

    async def fake_call_internal(_ctx, *, action, action_payload):
        captured.update(action=action, payload=action_payload)
        return {"payload": {"success": True}, "query_mode": "sql"}

    monkeypatch.setattr(query_server, "_call_internal", fake_call_internal)

    asyncio.run(
        query_server.query_execute(
            ctx=_context(),
            sql="select 1",
            member_datasource_ids=requested,
        )
    )

    assert captured["action"] == "execute_query"
    assert captured["payload"]["member_datasource_ids"] == expected


def test_query_execute_rejects_unauthorized_member(monkeypatch):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("MOCK_MEMBER_PERMISSIONS_JSON", json.dumps({"10001": ["m1"]}))

    with pytest.raises(ToolError, match="m2"):
        asyncio.run(
            query_server.query_execute(
                ctx=_context(),
                sql="select 1",
                member_datasource_ids=["m2"],
            )
        )


def test_query_execute_rejects_empty_visible_member_set(monkeypatch):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("MOCK_MEMBER_PERMISSIONS_JSON", json.dumps({"10001": []}))

    with pytest.raises(ToolError, match="没有可查询成员"):
        asyncio.run(query_server.query_execute(ctx=_context(), sql="select 1"))


def test_invalid_mock_permissions_fail_fast(monkeypatch):
    monkeypatch.setenv("MOCK_MEMBER_PERMISSIONS_JSON", "not-json")

    with pytest.raises(RuntimeError, match="MOCK_MEMBER_PERMISSIONS_JSON"):
        load_member_permission_provider()


def test_ontology_query_forwards_help_and_returns_plain_payload(monkeypatch):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    captured = {}

    async def fake_call_internal(_ctx, *, action, action_payload):
        captured.update(action=action, payload=action_payload)
        return {"payload": {"success": True, "operations": []}, "query_mode": None}

    monkeypatch.setattr(query_server, "_call_internal", fake_call_internal)

    payload = json.loads(asyncio.run(query_server.ontology_query(_context(), operation="help")))

    assert captured["action"] == "ontology_query"
    assert captured["payload"] == {"operation": "help", "params": {}, "intent": ""}
    assert payload == {"success": True, "operations": []}


def test_ontology_query_wraps_query_mode_result(monkeypatch):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")

    async def fake_call_internal(_ctx, *, action, action_payload):
        assert action == "ontology_query"
        return {"payload": {"results": [], "total_count": 0}, "query_mode": "ontology_find_objects"}

    monkeypatch.setattr(query_server, "_call_internal", fake_call_internal)

    payload = json.loads(
        asyncio.run(
            query_server.ontology_query(
                _context(),
                operation="object_dsl",
                params={"object_type": "customer", "dsl": {}},
            )
        )
    )

    assert payload["type"] == "chatdata_internal_tool_result"
    assert payload["kind"] == "query_result"
    assert payload["meta"]["query_mode"] == "ontology_find_objects"


def test_ontology_query_converges_object_dsl_members(monkeypatch):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("MOCK_MEMBER_PERMISSIONS_JSON", json.dumps({"10001": ["m1"]}))
    captured = {}

    async def fake_call_internal(_ctx, *, action, action_payload):
        captured.update(action=action, payload=action_payload)
        return {"payload": {"results": []}, "query_mode": "ontology_find_objects"}

    monkeypatch.setattr(query_server, "_call_internal", fake_call_internal)

    asyncio.run(
        query_server.ontology_query(
            _context(),
            operation="object_dsl",
            params={"object_type": "customer", "dsl": {}, "member_datasource_ids": ["m1"]},
        )
    )

    assert captured["payload"]["params"]["member_datasource_ids"] == ["m1"]


def test_ontology_query_rejects_unauthorized_object_dsl_member(monkeypatch):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("MOCK_MEMBER_PERMISSIONS_JSON", json.dumps({"10001": ["m1"]}))

    with pytest.raises(ToolError, match="m2"):
        asyncio.run(
            query_server.ontology_query(
                _context(),
                operation="object_dsl",
                params={"object_type": "customer", "dsl": {}, "member_datasource_ids": ["m2"]},
            )
        )


def test_ontology_query_rejects_unauthorized_object_detail_member(monkeypatch):
    _login(monkeypatch)
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("MOCK_MEMBER_PERMISSIONS_JSON", json.dumps({"10001": ["m1"]}))

    with pytest.raises(ToolError, match="m2"):
        asyncio.run(
            query_server.ontology_query(
                _context(),
                operation="object_detail",
                params={"object_type": "customer", "object_key": "k1", "member_datasource_id": "m2"},
            )
        )
