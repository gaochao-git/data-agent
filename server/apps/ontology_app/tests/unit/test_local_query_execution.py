"""本体本地查询执行入口回归测试。"""

from __future__ import annotations

import asyncio

import pytest

from apps.ontology_app.schema import ExecuteSqlRequest
from apps.ontology_app.services.query import execution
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
