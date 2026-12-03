"""mcp_servers 内置 server 的调用者上下文读取回归。"""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from mcp_servers.common.request_context import read_caller_context  # noqa: E402


def _context(meta):
    return SimpleNamespace(request_context=SimpleNamespace(meta=meta))


def test_read_caller_context_extracts_trusted_meta():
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


def test_read_caller_context_tolerates_missing_meta():
    caller = read_caller_context(_context(None))

    assert caller.user_id == ""
    assert caller.user_name == ""
    assert caller.request_time == ""
    assert caller.authenticated is False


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
