"""mcp_servers 内置 server 的调用者上下文读取回归。"""

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError

_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from mcp_servers.dashboard_server import request_context as dashboard_request_context  # noqa: E402
from mcp_servers.dashboard_server.request_context import read_caller_context as read_dashboard_context  # noqa: E402
from mcp_servers.db_query_server import request_context as db_request_context  # noqa: E402
from mcp_servers.db_query_server.request_context import read_caller_context as read_db_context  # noqa: E402
from mcp_servers.query_common import request_context as query_request_context  # noqa: E402
from mcp_servers.query_common.internal import request_context as build_internal_request_context  # noqa: E402
from mcp_servers.query_common.request_context import read_caller_context as read_query_context  # noqa: E402
from mcp_servers.ssh_exec_server import request_context as ssh_request_context  # noqa: E402
from mcp_servers.ssh_exec_server.request_context import read_caller_context as read_ssh_context  # noqa: E402

from auth import _normalize_header_text  # noqa: E402

_MCP_ROOT = _REPO_ROOT / "mcp_servers"
_INDEPENDENT_SERVERS = (
    "dashboard_server",
    "db_query_server",
    "ssh_exec_server",
)
_QUERY_SERVERS = ("ontology_query_server", "query_common", "semantic_query_server")


@pytest.fixture(autouse=True)
def _jwt_server_import_env(monkeypatch):
    monkeypatch.setenv("MCP_IDENTITY_PUBLIC_KEY", "test-public-key")
    monkeypatch.delenv("MCP_IDENTITY_PUBLIC_KEY_FILE", raising=False)
    monkeypatch.setenv("MCP_IDENTITY_AUDIENCE", "chatdata-test")


def _context(meta):
    return SimpleNamespace(request_context=SimpleNamespace(meta=meta))


def _access_token(user_id: str = "10001", user_name: str = "测试用户") -> AccessToken:
    return AccessToken(
        token="signed",
        client_id="chatdata",
        scopes=[],
        subject=user_id,
        claims={
            "sub": user_id,
            "user_name": user_name,
            "iat": 1764820800,
            "jti": "jti-1",
            "ctx": {"project_id": "p_1", "conversation_id": "conv_a"},
        },
    )


def test_independent_mcp_servers_have_no_shared_or_cross_server_code():
    for server_name in _INDEPENDENT_SERVERS:
        server_dir = _MCP_ROOT / server_name
        assert (server_dir / ".env.example").is_file()
        assert (server_dir / "requirements.txt").is_file()
        assert (server_dir / "mcp_auth.py").is_file()
        assert (server_dir / "request_context.py").is_file()
        for python_file in server_dir.rglob("*.py"):
            source = python_file.read_text(encoding="utf-8")
            assert "mcp_servers." not in source, f"{python_file} 引用了共享代码或其他 MCP server"


def test_query_servers_share_query_common_protocol_layer():
    assert (_MCP_ROOT / "query_common" / "mcp_auth.py").is_file()
    assert (_MCP_ROOT / "query_common" / "request_context.py").is_file()
    assert (_MCP_ROOT / "query_common" / "internal.py").is_file()
    for server_name in ("semantic_query_server", "ontology_query_server"):
        server_dir = _MCP_ROOT / server_name
        assert (server_dir / ".env.example").is_file()
        assert (server_dir / "requirements.txt").is_file()
        source = (server_dir / "server.py").read_text(encoding="utf-8")
        assert "mcp_servers.query_common" in source


@pytest.mark.parametrize(
    "read_caller_context",
    [read_dashboard_context, read_db_context, read_query_context, read_ssh_context],
    ids=["dashboard_server", "db_query_server", "query_common", "ssh_exec_server"],
)
def test_read_caller_context_has_no_identity_without_verified_token(read_caller_context):
    caller = read_caller_context(_context(None))

    assert caller.user_id == ""
    assert caller.user_name == ""
    assert caller.request_time == ""
    assert caller.issued_at == ""
    assert caller.authenticated is False


@pytest.mark.parametrize(
    "request_context_module",
    [
        dashboard_request_context,
        db_request_context,
        query_request_context,
        ssh_request_context,
    ],
    ids=["dashboard_server", "db_query_server", "query_common", "ssh_exec_server"],
)
def test_read_caller_context_uses_claims_only(monkeypatch, request_context_module):
    token = AccessToken(
        token="signed",
        client_id="chatdata",
        scopes=[],
        subject="u_10001",
        claims={
            "sub": "u_10001",
            "user_name": "测试用户",
            "iat": 1764820800,
            "jti": "jti-1",
            "ctx": {"project_id": "p_1", "conversation_id": "c_1"},
        },
    )
    monkeypatch.setattr(request_context_module, "get_access_token", lambda: token)

    caller = request_context_module.read_caller_context(
        _context(
            {
                "user_id": "spoofed",
                "user_name": "伪造用户",
                "request_time": "2026-12-04 12:00:00",
            }
        )
    )

    assert caller.user_id == "u_10001"
    assert caller.user_name == "测试用户"
    assert caller.jti == "jti-1"
    assert caller.project_id == "p_1"
    assert caller.conversation_id == "c_1"
    assert caller.request_time == "2026-12-04 12:00:00"
    assert caller.issued_at == time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1764820800))


def test_percent_encoded_username_header_round_trips():
    assert _normalize_header_text(quote("测试用户", safe="")) == "测试用户"
    assert _normalize_header_text(quote("A%B", safe="")) == "A%B"


def test_db_query_reads_caller_context_without_exposing_it(monkeypatch):
    from mcp_servers.db_query_server import server as db_server

    captured = {}
    debug_messages = []

    def capture_info(message, *args):
        captured["message"] = message
        captured["args"] = args

    monkeypatch.setattr(db_server.logger, "info", capture_info)
    monkeypatch.setattr(db_server, "debug_log", debug_messages.append)
    monkeypatch.setattr(db_request_context, "get_access_token", lambda: _access_token())
    result = asyncio.run(
        db_server.db_query(
            action="help",
            ctx=_context(
                {
                    "user_id": "10001",
                    "user_name": "测试用户",
                    "request_time": "2026-12-03 18:00:00",
                }
            ),
        )
    )

    assert "10001" in captured["args"]
    assert "测试用户" in captured["args"]
    assert "2026-12-03 18:00:00" not in captured["args"]
    assert time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1764820800)) in captured["args"]
    assert "user_id=10001" in debug_messages[0]
    assert "user_name=测试用户" in debug_messages[0]
    assert "10001" not in result
    assert "测试用户" not in result


def test_query_mcp_builds_trusted_internal_request(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_INTERNAL_SERVICE_TOKEN", "service-token")
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_bound")
    monkeypatch.setattr(query_request_context, "get_access_token", lambda: _access_token())
    headers, body = build_internal_request_context(
        _context(
            {
                "user_id": "10001",
                "user_name": "测试用户",
                "datasource_id": "ds_untrusted",
                "conversation_id": "conv_a",
                "query_text": "查交易",
            }
        )
    )

    assert headers == {
        "X-Service-Token": "service-token",
        "X-User-Id": "10001",
        "X-Username": quote("测试用户", safe=""),
    }
    assert body == {
        "datasource_id": "ds_bound",
        "conversation_id": "conv_a",
        "query_text": "查交易",
    }


def test_query_and_dashboard_reject_missing_caller(monkeypatch):
    from mcp_servers.dashboard_server import server as dashboard_server

    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("DASHBOARD_DATASOURCE_ID", "ds_a")
    monkeypatch.setenv("CHAT_DATA_INTERNAL_SERVICE_TOKEN", "service-token")

    with pytest.raises(ValueError, match="缺少可信调用者身份"):
        build_internal_request_context(_context(None))
    with pytest.raises(ValueError, match="缺少可信调用者身份"):
        dashboard_server._request_context(_context(None))


def test_ontology_rejects_missing_caller_even_for_help():
    from mcp_servers.ontology_query_server import server as ontology_server

    with pytest.raises(ToolError, match="缺少可信调用者身份"):
        asyncio.run(ontology_server.help(_context(None)))


def test_query_mcp_requires_its_own_datasource_binding(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_INTERNAL_SERVICE_TOKEN", "service-token")
    monkeypatch.delenv("QUERY_DATASOURCE_ID", raising=False)
    monkeypatch.setattr(query_request_context, "get_access_token", lambda: _access_token())

    with pytest.raises(RuntimeError, match="QUERY_DATASOURCE_ID"):
        build_internal_request_context(_context({"user_id": "10001", "datasource_id": "ds_untrusted"}))


def test_query_mcp_sql_preserves_internal_query_protocol(monkeypatch):
    from mcp_servers.semantic_query_server import server as semantic_server

    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_bound")
    monkeypatch.delenv("MOCK_MEMBER_PERMISSIONS_JSON", raising=False)

    async def fake_call_internal(_ctx, *, action, action_payload):
        assert action == "execute_sql"
        assert action_payload["sql"] == "select 1"
        assert "dsl" not in action_payload
        assert "semantic_config_id" not in action_payload
        return {"payload": {"success": True, "data": [{"v": 1}]}, "query_mode": "sql"}

    monkeypatch.setattr(semantic_server, "call_internal", fake_call_internal)
    result = asyncio.run(
        semantic_server.query_sql(
            ctx=_context({"user_id": "10001"}),
            sql="select 1",
        )
    )
    payload = json.loads(result)

    assert payload["type"] == "chatdata_internal_tool_result"
    assert payload["kind"] == "query_result"
    assert payload["payload"]["success"] is True
    assert payload["meta"]["query_mode"] == "sql"


def test_ssh_exec_reads_caller_context_without_exposing_it(monkeypatch):
    from mcp_servers.ssh_exec_server import server as ssh_server

    captured = {}
    debug_messages = []

    def capture_info(message, *args):
        captured["message"] = message
        captured["args"] = args

    monkeypatch.setattr(ssh_server.logger, "info", capture_info)
    monkeypatch.setattr(ssh_server, "debug_log", debug_messages.append)
    monkeypatch.setattr(ssh_request_context, "get_access_token", lambda: _access_token())
    result = asyncio.run(
        ssh_server.ssh_exec(
            action="help",
            ctx=_context(
                {
                    "user_id": "10001",
                    "user_name": "测试用户",
                    "request_time": "2026-12-03 18:00:00",
                }
            ),
        )
    )

    assert "10001" in captured["args"]
    assert "测试用户" in captured["args"]
    assert "2026-12-03 18:00:00" not in captured["args"]
    assert time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1764820800)) in captured["args"]
    assert "user_id=10001" in debug_messages[0]
    assert "user_name=测试用户" in debug_messages[0]
    assert "10001" not in result
    assert "测试用户" not in result


@pytest.mark.parametrize(
    "tool",
    ["db_query", "ssh_exec"],
)
def test_sensitive_servers_reject_help_without_caller_identity(tool):
    if tool == "db_query":
        from mcp_servers.db_query_server import server as target_server
    else:
        from mcp_servers.ssh_exec_server import server as target_server

    with pytest.raises(ToolError, match="缺少可信调用者身份"):
        asyncio.run(getattr(target_server, tool)(action="help", ctx=_context(None)))
