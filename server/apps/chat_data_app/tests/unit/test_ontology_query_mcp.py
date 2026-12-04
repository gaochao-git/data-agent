"""Independent ontology query MCP regression tests."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.server.auth.provider import AccessToken

_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

os.environ.setdefault("MCP_IDENTITY_PUBLIC_KEY", "test-public-key")
os.environ.setdefault("MCP_IDENTITY_ISSUER", "chatdata")
os.environ.setdefault("MCP_IDENTITY_AUDIENCE", "chatdata-ontology")
os.environ.setdefault("MCP_IDENTITY_SCOPE", "ontology:read")

from mcp_servers.ontology_query_server import request_context as ontology_request_context  # noqa: E402
from mcp_servers.ontology_query_server import server as ontology_server  # noqa: E402
from mcp_servers.ontology_query_server.sql_guard import (  # noqa: E402
    SQLValidationError,
    validate_readonly_sql,
)

from apps.agent_app import tool_results  # noqa: E402


def _context():
    return SimpleNamespace(
        request_context=SimpleNamespace(
            meta={
                "user_id": "10001",
                "user_name": "测试用户",
                "request_time": "2026-12-04 16:00:00",
            }
        )
    )


@pytest.fixture(autouse=True)
def _ontology_env(monkeypatch):
    monkeypatch.setenv("ONTOLOGY_LOG_DIR", "/tmp/fxcjg_ontology_query_test/logs")
    monkeypatch.setenv("ONTOLOGY_DB_TYPE", "hive")
    monkeypatch.setenv("ONTOLOGY_DB_HOST", "127.0.0.1")
    monkeypatch.setenv("ONTOLOGY_DB_PORT", "10000")
    monkeypatch.setenv("ONTOLOGY_DB_NAME", "poc_test")
    monkeypatch.setenv("ONTOLOGY_DB_USER", "hive")
    monkeypatch.setenv("ONTOLOGY_DB_PASSWORD", "test")
    monkeypatch.setenv("ONTOLOGY_QUERY_MAX_ROWS", "100")
    monkeypatch.setenv("ONTOLOGY_QUERY_TIMEOUT_SECONDS", "10")
    monkeypatch.setattr(
        ontology_request_context,
        "get_access_token",
        lambda: AccessToken(
            token="signed",
            client_id="chatdata-ontology",
            scopes=["ontology:read"],
            subject="10001",
            claims={
                "sub": "10001",
                "name": "测试用户",
                "jti": "jti-ontology",
                "scope": "ontology:read",
            },
        ),
    )


@pytest.mark.parametrize(
    "sql",
    [
        "select 1",
        "WITH x AS (SELECT 1 AS value) SELECT value FROM x",
        "-- comment\nSELECT 1",
        "SELECT 1;",
    ],
)
def test_validate_readonly_sql_accepts_select(sql):
    assert validate_readonly_sql(sql) == sql


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "update t set value = 1",
        "select 1; drop table t",
        "WITH x AS (DELETE FROM t RETURNING id) SELECT id FROM x",
        "select * into outfile '/tmp/result' from t",
        "select * from t for update",
        "/*!50000 select 1 */",
    ],
)
def test_validate_readonly_sql_rejects_unsafe_sql(sql):
    with pytest.raises(SQLValidationError):
        validate_readonly_sql(sql)


def test_help_requires_caller_identity_but_does_not_expose_it():
    payload = json.loads(asyncio.run(ontology_server.ontology_help(_context())))

    assert payload["status"] == "success"
    assert payload["database"] == {"type": "hive", "name": "poc_test"}
    assert payload["query_policy"]["max_rows"] == 100
    assert "10001" not in json.dumps(payload)
    assert "测试用户" not in json.dumps(payload)


def test_list_tables_calls_bound_database(monkeypatch):
    captured = {}

    async def fake_run_db(method_name, **kwargs):
        captured.update(method=method_name, **kwargs)
        return [{"table_name": "obj_customer_view", "table_type": "TABLE", "table_comment": ""}]

    monkeypatch.setattr(ontology_server, "_run_db", fake_run_db)

    payload = json.loads(asyncio.run(ontology_server.ontology_list_tables(_context(), keyword="customer", limit=20)))

    assert captured == {"method": "list_tables", "keyword": "customer", "limit": 20}
    assert payload["count"] == 1
    assert payload["tables"][0]["table_name"] == "obj_customer_view"


def test_describe_table_returns_metadata(monkeypatch):
    async def fake_run_db(method_name, **kwargs):
        assert method_name == "describe_table"
        assert kwargs == {"table_name": "obj_customer_view"}
        return {
            "table_name": "obj_customer_view",
            "columns": [{"name": "customer_key", "data_type": "string"}],
        }

    monkeypatch.setattr(ontology_server, "_run_db", fake_run_db)

    payload = json.loads(asyncio.run(ontology_server.ontology_describe_table("obj_customer_view", _context())))

    assert payload["status"] == "success"
    assert payload["table"]["columns"][0]["name"] == "customer_key"


def test_query_clamps_max_rows_and_returns_result(monkeypatch):
    captured = {}

    async def fake_run_db(method_name, **kwargs):
        captured.update(method=method_name, **kwargs)
        return {
            "columns": ["row_count"],
            "rows": [{"row_count": 1}],
            "row_count": 1,
            "truncated": False,
            "elapsed_ms": 3,
        }

    monkeypatch.setattr(ontology_server, "_run_db", fake_run_db)

    raw = asyncio.run(ontology_server.ontology_query("SELECT COUNT(*) AS row_count FROM t", _context(), 9999))
    payload = json.loads(raw)

    assert captured == {"method": "query", "sql": "SELECT COUNT(*) AS row_count FROM t", "max_rows": 100}
    assert tool_results.parse_internal_tool_result(raw) is not None
    assert payload["type"] == "chatdata_internal_tool_result"
    assert payload["kind"] == "query_result"
    assert payload["meta"]["query_mode"] == "ontology"
    query_result = payload["payload"]
    assert query_result["status"] == "succeeded"
    assert query_result["query_mode"] == "ontology"
    assert query_result["sql"] == "SELECT COUNT(*) AS row_count FROM t"
    assert query_result["total_count"] == 1
    assert query_result["results"][0]["columns"] == ["row_count"]
    assert query_result["results"][0]["data"] == [{"row_count": 1}]
    assert query_result["results"][0]["member_datasource_id"] == "ontology"


def test_query_rejects_unsafe_sql_before_database_call(monkeypatch):
    async def fail_if_called(*args, **kwargs):
        raise AssertionError("database must not be called")

    monkeypatch.setattr(ontology_server, "_run_db", fail_if_called)

    payload = json.loads(asyncio.run(ontology_server.ontology_query("DELETE FROM t", _context())))

    assert payload["type"] == "chatdata_internal_tool_result"
    assert payload["kind"] == "query_result"
    assert payload["payload"]["status"] == "failed"
    assert payload["payload"]["error_source"] == "service"
    assert payload["payload"]["results"][0]["status"] == "failed"
    assert payload["payload"]["results"][0]["error_source"] == "service"
    assert "SELECT" in payload["payload"]["hint"]
