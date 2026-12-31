"""本体本地查询执行入口回归测试。"""

from __future__ import annotations

import asyncio

import pytest

from apps.ontology_app.schema import ExecuteSqlRequest
from apps.ontology_app.services.datasource import credentials as ontology_credentials
from apps.ontology_app.services.query import execution
from apps.ontology_app.services.sql_run import executor as ontology_executor
from apps.ontology_app.services.sql_run import runtime as sql_runtime
from utils.query_contract import QueryActionContext, QueryResult, QuerySource


def test_execute_readonly_sql_uses_local_orchestrator(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = []

    class _FakeOrchestrator:
        async def execute_agent_async(self, spec):
            captured.append(spec)
            member = {
                "member_datasource_id": "m1",
                "member_name": "m1",
                "status": "succeeded",
                "sql": spec.sql,
                "columns": ["x"],
                "data": [{"x": 1}],
                "total_count": 1,
                "execution_time_ms": 1,
                "error": None,
            }
            return QueryResult(
                source="ontology",
                query_mode="sql",
                sql=spec.sql,
                members=[member],
                total_count=1,
                execution_time_ms=1,
            )

    monkeypatch.setattr(execution, "QueryOrchestrator", _FakeOrchestrator)
    context = QueryActionContext(
        datasource_id="ds_1",
        user_id="u1",
        operator_name="测试用户",
        conversation_id="conv_1",
        query_text="查一下",
    )

    result = asyncio.run(
        execution.execute_readonly_sql(
            sql=" SELECT 1 ",
            member_datasource_ids=["m2", "m1", "m1"],
            context=context,
        )
    )

    assert result.action == "execute_sql"
    assert result.query_mode == "sql"
    assert result.payload["sql"] == "SELECT 1"
    assert result.payload["query_mode"] == "sql"
    assert result.payload["results"][0]["status"] == "succeeded"
    spec = captured[0]
    assert spec.source == QuerySource.ONTOLOGY
    assert spec.sql == "SELECT 1"
    assert spec.member_datasource_ids == ("m2", "m1")
    assert spec.datasource_group_id == "ds_1"
    assert spec.user_id == "u1"
    assert spec.query_mode == "sql"


def test_local_runtime_rejects_semantic_builder() -> None:
    request = ExecuteSqlRequest(
        sql="select 1",
        datasource_id="ds_1",
        query_type="builder",
        semantic_builder_config={"dimensions": []},
    )
    with pytest.raises(ValueError, match="不支持语义可视化查询"):
        asyncio.run(sql_runtime.prepare_sql_request_for_execution(request))


def test_hive_read_timeout_is_not_masked_by_close_failure(monkeypatch):
    class _Cursor:
        def execute(self, _sql):
            raise TimeoutError("read timeout")

    class _Connection:
        def cursor(self):
            return _Cursor()

        def close(self):
            raise UnicodeDecodeError("utf-8", b"\xf9", 0, 1, "invalid start byte")

    executor = ontology_executor.HiveExecutor("127.0.0.1", 10000, "default")
    monkeypatch.setattr(executor, "_get_connection", lambda: _Connection())

    result = executor._execute_sync("select 1", 10)

    assert result["status"] == "failed"
    assert "Hive 数据源响应超时" in result["error"]
    assert "UTF-8" not in result["error"]


def test_hive_decode_error_is_friendly(monkeypatch):
    class _Cursor:
        def execute(self, _sql):
            raise UnicodeDecodeError("utf-8", b"\xe7", 0, 1, "invalid continuation byte")

    class _Connection:
        def cursor(self):
            return _Cursor()

        def close(self):
            return None

    executor = ontology_executor.HiveExecutor("127.0.0.1", 10000, "default")
    monkeypatch.setattr(executor, "_get_connection", lambda: _Connection())

    result = executor._execute_sync("select 1", 10)

    assert result["status"] == "failed"
    assert "Hive 返回的数据不是合法 UTF-8 编码" in result["error"]
    assert "codec can't decode" not in result["error"]


def test_password_config_error_identifies_variable(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_MYSQL_USER", "mysql_user")
    monkeypatch.setenv("CHAT_DATA_MYSQL_PASSWORD", "plain-text-password")

    def _invalid_decrypt(_value):
        raise ValueError("密码格式错误，应为 base64(iv):base64(ciphertext)")

    monkeypatch.setattr(ontology_credentials, "decrypt_password", _invalid_decrypt)

    with pytest.raises(ValueError, match="CHAT_DATA_MYSQL_PASSWORD 配置错误: 密码格式错误"):
        ontology_credentials.resolve_mysql_credentials({})


def test_http_executor_combines_top_and_nested_data_msg() -> None:
    payload = {"code": 50000, "msg": "查询失败", "data": {"status": "failed", "msg": "字段 customer_id 不存在"}}

    assert ontology_executor._extract_remote_message(payload, "默认") == "查询失败：字段 customer_id 不存在"
    assert ontology_executor._http_response_summary(payload) == {
        "code": 50000,
        "msg": "查询失败：字段 customer_id 不存在",
        "status": "failed",
    }
    assert ontology_executor._extract_remote_message({"code": 50000, "msg": "查询失败"}, "默认") == "查询失败"
    assert ontology_executor._extract_remote_message({"code": 50000, "data": {"status": "failed"}}, "默认") == "默认"
