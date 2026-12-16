"""ChatData 查询执行公共端口适配器测试。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from apps.chat_data_app.services.query import execution_adapter as adapter_module
from apps.chat_data_app.services.query.execution_adapter import ChatDataQueryExecutionAdapter
from utils.query_contract import QueryActionContext, QuerySpec


def test_execute_member_raw_async_delegates_to_orchestrator(monkeypatch):
    captured = {}

    async def fake_execute(_self, spec, target):
        captured["spec"] = spec
        captured["target"] = target
        return {"status": "succeeded", "data": [{"id": 1}]}

    monkeypatch.setattr(adapter_module.QueryOrchestrator, "execute_member_raw_async", fake_execute)
    spec = QuerySpec(source="ontology", datasource_group_id="g1", sql="SELECT 1")
    target = {"member_datasource_id": "m1"}
    result = asyncio.run(ChatDataQueryExecutionAdapter().execute_member_raw_async(spec, target))

    assert result == {"status": "succeeded", "data": [{"id": 1}]}
    assert captured == {"spec": spec, "target": target}


def test_execute_readonly_sql_validates_and_delegates(monkeypatch):
    captured = {}

    def fake_validate(action, payload):
        captured["validate"] = (action, payload)
        return SimpleNamespace(sql=payload["sql"], member_datasource_ids=payload["member_datasource_ids"])

    async def fake_execute_sql(*, sql, member_datasource_ids, context):
        captured["execute"] = (sql, member_datasource_ids, context)
        return SimpleNamespace(action="execute_sql", payload={"status": "succeeded"}, query_mode="sql")

    monkeypatch.setattr(adapter_module, "validate_query_action_payload", fake_validate)
    monkeypatch.setattr(adapter_module, "execute_sql", fake_execute_sql)
    context = QueryActionContext(datasource_id="g1", user_id="u1")
    result = asyncio.run(
        ChatDataQueryExecutionAdapter().execute_readonly_sql(
            sql="SELECT 1",
            member_datasource_ids=["m1"],
            context=context,
        )
    )

    assert result.query_mode == "sql"
    assert captured["validate"] == ("execute_sql", {"sql": "SELECT 1", "member_datasource_ids": ["m1"]})
    assert captured["execute"] == ("SELECT 1", ["m1"], context)
