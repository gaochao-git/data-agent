"""query/actions 单元测试：补齐查询上下文、校验、目标列举与分派分支。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from apps.chat_data_app.services.ontology import query_actions as ontology_query_actions
from apps.chat_data_app.services.query import actions as qa
from apps.chat_data_app.services.query.actions import (
    QueryActionContext,
    QueryActionResult,
    _prepare_query_request,
)


def _context() -> QueryActionContext:
    return QueryActionContext(
        datasource_id=" ds_a ",
        user_id=" u1 ",
        operator_name="张三",
        conversation_id=" conv_1 ",
        query_text=" 查询订单 ",
    )


def test_result_to_dict_round_trips_all_fields():
    result = QueryActionResult(action="execute_query", payload={"sql": "select 1"}, query_mode="dsl")

    assert result.to_dict() == {"action": "execute_query", "payload": {"sql": "select 1"}, "query_mode": "dsl"}


def test_prepare_query_request_sql_only_skips_dsl_normalization():
    prepared = _prepare_query_request(dsl=None, sql=" select 1 ")

    assert prepared.has_dsl is False
    assert prepared.dsl is None
    assert prepared.sql == "select 1"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"dsl": {"metrics": []}, "sql": "select 1"}, "必须且只能传入"),
        ({"dsl": None, "sql": "  "}, "必须且只能传入"),
        ({"dsl": ["not", "dict"], "sql": None}, "dsl 必须是对象"),
        ({"dsl": {"sql": "select 1"}, "sql": None}, "sql 必须放在顶层"),
        ({"dsl": {"cards": []}, "sql": None}, "单个查询对象"),
    ],
)
def test_prepare_query_request_rejects_invalid_combinations(kwargs, message):
    with pytest.raises(ValueError, match=message):
        _prepare_query_request(**kwargs)


def test_execute_sql_rejects_blank_sql():
    with pytest.raises(ValueError, match="sql 不能为空"):
        asyncio.run(qa.execute_sql(sql="  ", member_datasource_ids=None, context=_context()))


def test_execute_sql_passes_normalized_context(monkeypatch):
    captured: dict[str, object] = {}

    async def fake_execute(**kwargs):
        captured.update(kwargs)
        return {}

    monkeypatch.setattr(qa, "execute_semantic_query_sql", fake_execute)

    result = asyncio.run(qa.execute_sql(sql=" select 1 ", member_datasource_ids=[" m1 "], context=_context()))

    assert captured["datasource_id"] == "ds_a"
    assert captured["user_id"] == "u1"
    assert captured["query_text"] == "查询订单"
    assert captured["conversation_id"] == "conv_1"
    assert captured["semantic_config_id"] is None
    assert captured["member_datasource_ids"] == ["m1"]
    assert result.payload == {"sql": "select 1", "query_mode": "sql"}
    assert result.query_mode == "sql"


@pytest.mark.parametrize(
    ("config", "compile_result", "message"),
    [
        (None, None, "未找到可用指标集"),
        ({"id": "cfg"}, {"success": False, "error": "编译炸了"}, "编译炸了"),
        ({"id": "cfg"}, {"success": True, "sql": ""}, "未生成 SQL"),
    ],
)
def test_compile_query_reports_missing_config_and_compile_failures(monkeypatch, config, compile_result, message):
    async def fake_load(*_args, **_kwargs):
        return config

    async def fake_setting(_key):
        return 100

    monkeypatch.setattr(qa, "load_runtime_semantic_config", fake_load)
    monkeypatch.setattr(qa, "get_runtime_setting", fake_setting)
    monkeypatch.setattr(qa, "compile_semantic_ai_dsl", lambda *_args, **_kwargs: compile_result)

    prepared = _prepare_query_request(dsl={"metrics": []}, sql=None)
    context = SimpleNamespace(
        datasource_id="ds_a",
        semantic_config_id="cfg_1",
        user_id="u1",
        query_text="",
        operator_name=None,
        conversation_id=None,
        member_datasource_ids=None,
    )

    with pytest.raises(ValueError, match=message):
        asyncio.run(qa._compile_query(prepared, context))


def test_execute_query_rejects_missing_datasource():
    bad_context = QueryActionContext(datasource_id="  ", user_id="")

    with pytest.raises(ValueError, match="未绑定数据源"):
        asyncio.run(
            qa.execute_query(
                dsl={"metrics": []},
                sql=None,
                semantic_config_id="cfg",
                member_datasource_ids=None,
                context=bad_context,
            )
        )


def test_execute_query_compiles_and_executes(monkeypatch):
    async def fake_load(*_args, **_kwargs):
        return {"id": "cfg"}

    async def fake_setting(_key):
        return 100

    async def fake_execute(**kwargs):
        assert kwargs["sql"] == "select 9"
        assert kwargs["semantic_config_id"] == "cfg"
        return {"rows": []}

    monkeypatch.setattr(qa, "load_runtime_semantic_config", fake_load)
    monkeypatch.setattr(qa, "get_runtime_setting", fake_setting)
    monkeypatch.setattr(qa, "compile_semantic_ai_dsl", lambda *_args, **_kwargs: {"success": True, "sql": "select 9"})
    monkeypatch.setattr(qa, "execute_semantic_query_sql", fake_execute)

    result = asyncio.run(
        qa.execute_query(
            dsl={"metrics": []},
            sql=None,
            semantic_config_id=" cfg ",
            member_datasource_ids=[" m1 "],
            context=_context(),
        )
    )

    assert result.action == "execute_query"
    assert result.query_mode == "dsl"
    assert result.payload == {"rows": [], "sql": "select 9", "query_mode": "dsl"}


def test_execute_query_requires_semantic_config_id():
    with pytest.raises(ValueError, match="缺少指标集ID"):
        asyncio.run(
            qa.execute_query(
                dsl={"metrics": []},
                sql=None,
                semantic_config_id=" ",
                member_datasource_ids=None,
                context=_context(),
            )
        )


def test_compile_query_returns_raw_sql_without_loading_dsl(monkeypatch):
    async def fake_load(*_args, **_kwargs):
        return {"id": "cfg"}

    monkeypatch.setattr(qa, "load_runtime_semantic_config", fake_load)
    prepared = _prepare_query_request(dsl=None, sql="select 2")
    context = SimpleNamespace(
        datasource_id="ds_a",
        semantic_config_id="cfg_1",
        user_id="u1",
        query_text="",
        operator_name=None,
        conversation_id=None,
        member_datasource_ids=None,
    )

    assert asyncio.run(qa._compile_query(prepared, context)) == ("select 2", "sql")


def test_compile_query_returns_compiled_dsl_sql(monkeypatch):
    async def fake_load(*_args, **_kwargs):
        return {"id": "cfg"}

    async def fake_setting(_key):
        return 200

    monkeypatch.setattr(qa, "load_runtime_semantic_config", fake_load)
    monkeypatch.setattr(qa, "get_runtime_setting", fake_setting)
    monkeypatch.setattr(qa, "compile_semantic_ai_dsl", lambda *_args, **_kwargs: {"success": True, "sql": "select 3"})
    prepared = _prepare_query_request(dsl={"metrics": []}, sql=None)
    context = SimpleNamespace(
        datasource_id="ds_a",
        semantic_config_id="cfg_1",
        user_id="u1",
        query_text="",
        operator_name=None,
        conversation_id=None,
        member_datasource_ids=None,
    )

    assert asyncio.run(qa._compile_query(prepared, context)) == ("select 3", "dsl")


def _patch_validate_dsl_deps(monkeypatch, compile_result):
    async def fake_load(*_args, **_kwargs):
        return {"id": "cfg"}

    async def fake_setting(_key):
        return 50

    monkeypatch.setattr(qa, "load_semantic_model", fake_load)
    monkeypatch.setattr(qa, "get_runtime_setting", fake_setting)
    monkeypatch.setattr(qa, "remove_mixed_raw_metrics_for_aggregate_dsl", lambda dsl, _model: (dsl, ["warn"]))
    monkeypatch.setattr(qa, "compile_semantic_ai_dsl", lambda *_args, **_kwargs: compile_result)


def test_validate_dsl_returns_compiled_payload(monkeypatch):
    _patch_validate_dsl_deps(monkeypatch, {"success": True, "sql": "select 1", "error": None})

    result = asyncio.run(qa.validate_dsl(dsl={"metrics": []}, semantic_config_id=" cfg_1 ", context=_context()))

    assert result.action == "validate_dsl"
    assert result.payload["success"] is True
    assert result.payload["sql"] == "select 1"
    assert result.payload["warnings"] == ["warn"]
    assert result.payload["datasource_id"] == "ds_a"
    assert result.payload["semantic_config_id"] == "cfg_1"


def test_validate_dsl_rejects_compare_without_compiling(monkeypatch):
    _patch_validate_dsl_deps(monkeypatch, {"success": True, "sql": "select 1"})

    result = asyncio.run(
        qa.validate_dsl(dsl={"compare": {"kind": "yoy"}}, semantic_config_id="cfg_1", context=_context())
    )

    assert result.payload["success"] is False
    assert "compare" in result.payload["error"]
    assert result.payload["sql"] is None


def test_validate_dsl_rejects_non_object_dsl_and_missing_config():
    with pytest.raises(ValueError, match="dsl 必须是对象"):
        asyncio.run(qa.validate_dsl(dsl=["bad"], semantic_config_id="cfg", context=_context()))
    with pytest.raises(ValueError, match="缺少 semantic_config_id"):
        asyncio.run(qa.validate_dsl(dsl={"metrics": []}, semantic_config_id=" ", context=_context()))


class _FakeManager:
    def __init__(self):
        self.meta = {"source_type": " Hive ", "query_context": " org "}

    async def list_authorized_execution_targets_async(self, datasource_id, *, user_id=None, username=None):
        assert datasource_id == "ds_a"
        assert (user_id, username) == ("u1", "张三")
        return [
            {"member_datasource_id": "m1", "name": "北区"},
            {"id": "m2"},
        ]

    async def get_datasource_meta_async(self, _datasource_id):
        return self.meta


def test_list_execution_targets_builds_entries_and_dialect(monkeypatch):
    monkeypatch.setattr(qa, "get_datasource_manager", lambda: _FakeManager())

    result = asyncio.run(qa.list_execution_targets(context=_context()))

    assert result.action == "list_execution_targets"
    assert result.payload["count"] == 2
    assert result.payload["source_type"] == "hive"
    assert result.payload["query_context"] == "org"
    assert result.payload["dialect"]
    assert [item["member_datasource_id"] for item in result.payload["execution_targets"]] == ["m1", "m2"]


def test_list_execution_targets_tolerates_missing_meta(monkeypatch):
    class _Manager(_FakeManager):
        async def get_datasource_meta_async(self, _datasource_id):
            return None

    monkeypatch.setattr(qa, "get_datasource_manager", lambda: _Manager())

    result = asyncio.run(qa.list_execution_targets(context=_context()))

    assert result.payload["source_type"] == ""
    assert result.payload["query_context"] == ""


def _stub_payload(**overrides):
    base = {
        "dsl": None,
        "sql": None,
        "semantic_config_id": None,
        "member_datasource_ids": None,
        "operation": "targets",
        "params": {},
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_dispatch_routes_each_action(monkeypatch):
    async def fake_validate(*, dsl, semantic_config_id, context):
        return QueryActionResult(action="validate_dsl", payload={"dsl": dsl})

    async def fake_query(*, dsl, sql, semantic_config_id, member_datasource_ids, context):
        return QueryActionResult(action="execute_query", payload={"sql": sql})

    async def fake_sql(*, sql, member_datasource_ids, context):
        return QueryActionResult(action="execute_sql", payload={"sql": sql})

    async def fake_targets(*, context):
        return QueryActionResult(action="list_execution_targets", payload={"count": 0})

    monkeypatch.setattr(qa, "validate_dsl", fake_validate)
    monkeypatch.setattr(qa, "execute_query", fake_query)
    monkeypatch.setattr(qa, "execute_sql", fake_sql)
    monkeypatch.setattr(qa, "list_execution_targets", fake_targets)

    payloads = {
        "validate_dsl": _stub_payload(dsl={"metrics": []}, semantic_config_id="cfg"),
        "execute_query": _stub_payload(dsl={"metrics": []}, semantic_config_id="cfg"),
        "execute_sql": _stub_payload(sql="select 1"),
        "list_execution_targets": _stub_payload(),
    }
    monkeypatch.setattr(qa, "validate_query_action_payload", lambda action, payload: payloads[action])

    context = _context()
    assert asyncio.run(qa.dispatch_query_action(action="validate_dsl", action_payload={}, context=context)).action == (
        "validate_dsl"
    )
    assert asyncio.run(qa.dispatch_query_action(action="execute_query", action_payload={}, context=context)).action == (
        "execute_query"
    )
    assert asyncio.run(qa.dispatch_query_action(action="execute_sql", action_payload={}, context=context)).payload == {
        "sql": "select 1"
    }
    assert asyncio.run(
        qa.dispatch_query_action(action="list_execution_targets", action_payload={}, context=context)
    ).payload == {"count": 0}


def test_dispatch_ontology_query_wraps_outcome(monkeypatch):
    monkeypatch.setattr(
        qa,
        "validate_query_action_payload",
        lambda _action, _payload: _stub_payload(operation="object_detail", params={"object_type": "Order"}),
    )

    async def fake_dispatch(*, operation, params, context):
        assert operation == "object_detail"
        assert params == {"object_type": "Order"}
        return SimpleNamespace(payload={"object_key": "K"}, query_mode="find")

    monkeypatch.setattr(ontology_query_actions, "dispatch_ontology_query", fake_dispatch)

    result = asyncio.run(qa.dispatch_query_action(action="ontology_query", action_payload={}, context=_context()))

    assert result.action == "ontology_query"
    assert result.payload == {"object_key": "K"}
    assert result.query_mode == "find"


def test_dispatch_rejects_unsupported_action(monkeypatch):
    monkeypatch.setattr(qa, "validate_query_action_payload", lambda _action, _payload: _stub_payload())

    with pytest.raises(ValueError, match="不支持的 action"):
        asyncio.run(qa.dispatch_query_action(action="drop_database", action_payload={}, context=_context()))
