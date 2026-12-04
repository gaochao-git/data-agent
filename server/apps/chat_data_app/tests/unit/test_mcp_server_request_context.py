"""mcp_servers 内置 server 的调用者上下文读取回归。"""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from mcp_servers.dashboard_server.request_context import read_caller_context as read_dashboard_context  # noqa: E402
from mcp_servers.db_query_server.request_context import read_caller_context as read_db_context  # noqa: E402
from mcp_servers.ontology_query_server.request_context import (  # noqa: E402
    read_caller_context as read_ontology_context,
)
from mcp_servers.query_server.request_context import read_caller_context as read_query_context  # noqa: E402
from mcp_servers.ssh_exec_server.request_context import read_caller_context as read_ssh_context  # noqa: E402

from auth import _normalize_header_text  # noqa: E402

_MCP_ROOT = _REPO_ROOT / "mcp_servers"
_INDEPENDENT_SERVERS = (
    "dashboard_server",
    "db_query_server",
    "ontology_query_server",
    "query_server",
    "ssh_exec_server",
)


def _context(meta):
    return SimpleNamespace(request_context=SimpleNamespace(meta=meta))


def test_mcp_servers_have_no_shared_or_cross_server_code():
    assert not (_MCP_ROOT / "common").exists()

    for server_name in _INDEPENDENT_SERVERS:
        server_dir = _MCP_ROOT / server_name
        assert (server_dir / ".env.example").is_file()
        assert (server_dir / "requirements.txt").is_file()
        for python_file in server_dir.rglob("*.py"):
            source = python_file.read_text(encoding="utf-8")
            assert "mcp_servers." not in source, f"{python_file} 引用了共享代码或其他 MCP server"


@pytest.mark.parametrize(
    "read_caller_context",
    [read_dashboard_context, read_db_context, read_ontology_context, read_query_context, read_ssh_context],
    ids=["dashboard_server", "db_query_server", "ontology_query_server", "query_server", "ssh_exec_server"],
)
def test_read_caller_context_extracts_trusted_meta(read_caller_context):
    caller = read_caller_context(
        _context(
            {
                "user_id": "10001",
                "user_name": "测试用户",
                "request_time": "2026-12-03 18:00:00",
            }
        )
    )

    assert caller.user_id == "10001"
    assert caller.user_name == "测试用户"
    assert caller.request_time == "2026-12-03 18:00:00"
    assert caller.authenticated is True


@pytest.mark.parametrize(
    "read_caller_context",
    [read_dashboard_context, read_db_context, read_ontology_context, read_query_context, read_ssh_context],
    ids=["dashboard_server", "db_query_server", "ontology_query_server", "query_server", "ssh_exec_server"],
)
def test_read_caller_context_tolerates_missing_meta(read_caller_context):
    caller = read_caller_context(_context(None))

    assert caller.user_id == ""
    assert caller.user_name == ""
    assert caller.request_time == ""
    assert caller.authenticated is False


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
    assert "2026-12-03 18:00:00" in captured["args"]
    assert "user_id=10001" in debug_messages[0]
    assert "user_name=测试用户" in debug_messages[0]
    assert "10001" not in result
    assert "测试用户" not in result


def test_query_mcp_builds_trusted_internal_request(monkeypatch):
    from mcp_servers.query_server import server as query_server

    monkeypatch.setenv("CHAT_DATA_INTERNAL_SERVICE_TOKEN", "service-token")
    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_bound")
    headers, body = query_server._request_context(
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


def test_query_mcp_requires_its_own_datasource_binding(monkeypatch):
    from mcp_servers.query_server import server as query_server

    monkeypatch.setenv("CHAT_DATA_INTERNAL_SERVICE_TOKEN", "service-token")
    monkeypatch.delenv("QUERY_DATASOURCE_ID", raising=False)

    with pytest.raises(RuntimeError, match="QUERY_DATASOURCE_ID"):
        query_server._request_context(_context({"user_id": "10001", "datasource_id": "ds_untrusted"}))


def test_query_mcp_execute_preserves_internal_query_protocol(monkeypatch):
    from mcp_servers.query_server import server as query_server

    monkeypatch.setenv("QUERY_DATASOURCE_ID", "ds_bound")
    monkeypatch.delenv("MOCK_MEMBER_PERMISSIONS_JSON", raising=False)

    async def fake_call_internal(_ctx, *, action, action_payload):
        assert action == "execute_query"
        assert action_payload["sql"] == "select 1"
        assert "dsl" not in action_payload
        assert "semantic_config_id" not in action_payload
        return {"payload": {"success": True, "data": [{"v": 1}]}, "query_mode": "sql"}

    monkeypatch.setattr(query_server, "_call_internal", fake_call_internal)
    result = asyncio.run(
        query_server.query_execute(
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
    assert "2026-12-03 18:00:00" in captured["args"]
    assert "user_id=10001" in debug_messages[0]
    assert "user_name=测试用户" in debug_messages[0]
    assert "10001" not in result
    assert "测试用户" not in result
