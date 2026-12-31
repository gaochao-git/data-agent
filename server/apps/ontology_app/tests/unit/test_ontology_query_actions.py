"""本体只读查询 action 与参数契约的单元测试（不触库）。"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

import pytest

from apps.ontology_app.schema import validate_ontology_query_action_payload
from apps.ontology_app.services.ontology import query_actions
from apps.ontology_app.services.ontology.query_models import (
    ONTOLOGY_HELP_DOC_ROOT,
    ObjectQueryDSL,
    _type_label,
    dsl_for_display,
    metric_for_projection,
    validate_dsl_mode,
    validate_query_params,
)
from utils.query_contract import QueryActionContext, QueryActionResult

CONTEXT = QueryActionContext(datasource_id="ds_a", user_id="u_1", operator_name="测试用户")


@pytest.fixture(autouse=True)
def _ontology_mode(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "ontology")


def _dispatch(operation: str, params: dict[str, Any] | None = None) -> query_actions.OntologyQueryOutcome:
    return asyncio.run(query_actions.dispatch_ontology_query(operation=operation, params=params, context=CONTEXT))


# ============ 参数契约 ============


def test_validate_query_params_object_dsl_accepts_dsl():
    params = validate_query_params("object_dsl", {"object_type": "sales_order", "dsl": {"limit": 5}})

    assert params.object_type == "sales_order"
    assert params.dsl.limit == 5


def test_validate_query_params_rejects_unknown_fields():
    with pytest.raises(ValueError, match="params 校验失败"):
        validate_query_params("object_dsl", {"object_type": "sales_order", "dsl": {}, "unknown": 1})


def test_validate_query_params_object_detail_requires_key():
    with pytest.raises(ValueError, match="object_key"):
        validate_query_params("object_detail", {"object_type": "customer"})


def test_validate_query_params_targets_accepts_empty():
    assert validate_query_params("targets", {}).model_dump() == {}


def test_validate_query_params_rejects_unknown_operation():
    with pytest.raises(ValueError, match="不支持的 operation"):
        validate_query_params("unknown", {})


@pytest.mark.parametrize(
    ("dsl", "expected_aggregate", "error_part"),
    [
        (ObjectQueryDSL(), False, ""),
        (ObjectQueryDSL(limit=50), False, ""),
        (ObjectQueryDSL(limit=51), False, "50"),
        (
            ObjectQueryDSL.model_validate(
                {"aggregate": {"metrics": [{"operation": "count"}]}, "sort": [{"field": "city"}]}
            ),
            True,
            "sort",
        ),
        (
            ObjectQueryDSL.model_validate(
                {
                    "aggregate": {"metrics": [{"operation": "count"}]},
                    "include_derived_properties": ["city"],
                }
            ),
            True,
            "include_derived_properties",
        ),
        (
            ObjectQueryDSL.model_validate({"aggregate": {"metrics": [{"operation": "count"}]}, "offset": 1}),
            True,
            "offset",
        ),
        (
            ObjectQueryDSL.model_validate({"limit": 200, "aggregate": {"metrics": [{"operation": "count"}]}}),
            True,
            "",
        ),
    ],
)
def test_validate_dsl_mode(dsl, expected_aggregate, error_part):
    is_aggregate, error = validate_dsl_mode(dsl)

    assert is_aggregate is expected_aggregate
    assert (error_part in error) if error_part else error == ""


def test_dsl_for_display_drops_empty_values():
    assert dsl_for_display(ObjectQueryDSL()) == {"limit": 20, "offset": 0}


def test_type_label_covers_container_enum_and_fallback():
    assert _type_label(dict[str, object]) == "object"
    assert _type_label(Literal["a", "b"]) == "enum(a|b)"
    assert "|" in _type_label(int | str)


def test_metric_for_projection_only_keeps_relation_for_relation_metric():
    regular_dsl = ObjectQueryDSL.model_validate({"aggregate": {"metrics": [{"operation": "count"}]}})
    related_dsl = ObjectQueryDSL.model_validate(
        {"aggregate": {"metrics": [{"operation": "count", "relation_type_name": "customer_orders"}]}}
    )
    assert regular_dsl.aggregate is not None
    assert related_dsl.aggregate is not None

    regular = regular_dsl.aggregate.metrics[0]
    related = related_dsl.aggregate.metrics[0]

    assert "relation_type_name" not in metric_for_projection(regular)
    assert metric_for_projection(related)["relation_type_name"] == "customer_orders"


def test_schema_registers_ontology_query_action():
    payload = validate_ontology_query_action_payload({"operation": "targets", "params": {}})

    assert payload.operation == "targets"
    assert payload.intent == ""


def test_schema_rejects_unknown_ontology_operation():
    with pytest.raises(ValueError, match="action_payload 校验失败"):
        validate_ontology_query_action_payload({"operation": "drop_table"})


# ============ operation 分派 ============


def test_help_lists_operations_with_independent_doc_root():
    outcome = _dispatch("help", {})

    operations = {item["operation"]: item for item in outcome.payload["operations"]}
    assert outcome.query_mode is None
    assert set(operations) == {
        "object_dsl",
        "object_detail",
        "targets",
    }
    assert operations["object_dsl"]["doc"] == f"{ONTOLOGY_HELP_DOC_ROOT}/query.md"
    assert "object_type" in operations["object_dsl"]["params"]
    assert ONTOLOGY_HELP_DOC_ROOT == "/mnt/skills/ontology-query/references"


def test_object_detail_does_not_depend_on_global_query_mode(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "semantic")

    async def fake_object_type(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"object_type_name": "customer"}

    async def fake_read(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"object_key": "k1", "properties": []}

    monkeypatch.setattr(query_actions, "_ensure_object_type", fake_object_type)
    monkeypatch.setattr(query_actions, "read_object_projection", fake_read)

    outcome = _dispatch("object_detail", {"object_type": "customer", "object_key": "k1"})

    assert outcome.payload["object_key"] == "k1"


def test_object_detail_reads_one_object(monkeypatch):
    async def fake_object_type(object_type_name: str, **_kwargs) -> dict[str, Any]:
        return {"object_type_name": object_type_name}

    async def fake_read(object_type, object_key, *, member_datasource_ids, access):
        return {
            "object_type": object_type,
            "object_key": object_key,
            "member_datasource_ids": member_datasource_ids,
            "user_id": access.user_id,
        }

    monkeypatch.setattr(query_actions.ontology_service, "get_object_type_async", fake_object_type)
    monkeypatch.setattr(query_actions, "read_object_projection", fake_read)

    outcome = _dispatch("object_detail", {"object_type": "customer", "object_key": "k1"})

    assert outcome.query_mode is None
    assert outcome.payload["object_key"] == "k1"
    assert outcome.payload["member_datasource_ids"] is None
    assert outcome.payload["user_id"] == "u_1"


def test_object_detail_propagates_ontology_scope(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_object_type(object_type_name: str, **kwargs: Any) -> dict[str, Any]:
        captured["lookup_kwargs"] = kwargs
        return {
            "id": 101,
            "object_type_name": object_type_name,
            "ontology_id": 7,
            "source_binding": {"datasource_group_id": "ds_a"},
        }

    async def fake_read(object_type, object_key, *, member_datasource_ids, access):
        captured["access"] = access
        return {"object_key": object_key, "properties": []}

    monkeypatch.setattr(query_actions.ontology_service, "get_object_type_async", fake_object_type)
    monkeypatch.setattr(query_actions, "read_object_projection", fake_read)
    context = QueryActionContext(
        datasource_id="ds_a",
        user_id="u_1",
        operator_name="测试用户",
        ontology_id=7,
    )

    asyncio.run(
        query_actions.dispatch_ontology_query(
            operation="object_detail",
            params={"object_type": "customer", "object_key": "k1"},
            context=context,
        )
    )

    assert captured["lookup_kwargs"]["ontology_id"] == 7
    assert captured["access"].ontology_id == 7


def test_object_detail_rejects_missing_object_type(monkeypatch):
    async def fake_object_type(_object_type_name: str, **_kwargs) -> None:
        return None

    monkeypatch.setattr(query_actions.ontology_service, "get_object_type_async", fake_object_type)

    with pytest.raises(ValueError, match="对象类型不存在"):
        _dispatch("object_detail", {"object_type": "missing", "object_key": "k1"})


def test_object_dsl_detail_uses_find_query_mode(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_object_type(object_type_name: str, **_kwargs) -> dict[str, Any]:
        return {"object_type_name": object_type_name}

    async def fake_search(object_type, **kwargs):
        captured.update(object_type=object_type, **kwargs)
        return {"results": [], "total_count": 0}

    monkeypatch.setattr(query_actions.ontology_service, "get_object_type_async", fake_object_type)
    monkeypatch.setattr(query_actions, "search_objects_multi_projection", fake_search)

    outcome = _dispatch("object_dsl", {"object_type": "customer", "dsl": {"limit": 5, "keyword": "甲"}})

    assert outcome.query_mode == query_actions.ONTOLOGY_FIND_QUERY_MODE
    assert captured["object_type"] == "customer"
    assert captured["limit"] == 5
    assert captured["keyword"] == "甲"
    assert captured["member_datasource_ids"] is None
    assert outcome.payload["dsl"] == {"keyword": "甲", "limit": 5, "offset": 0}


def test_object_dsl_detail_converts_sort_field_to_projection_property(monkeypatch):
    """DSL 对外统一 field；投影层吃 property，转换发生在 action 边界。"""
    captured: dict[str, Any] = {}

    async def fake_object_type(object_type_name: str, **_kwargs) -> dict[str, Any]:
        return {"object_type_name": object_type_name}

    async def fake_search(object_type, **kwargs):
        captured.update(object_type=object_type, **kwargs)
        return {"results": [], "total_count": 0}

    monkeypatch.setattr(query_actions.ontology_service, "get_object_type_async", fake_object_type)
    monkeypatch.setattr(query_actions, "search_objects_multi_projection", fake_search)

    _dispatch(
        "object_dsl",
        {
            "object_type": "customer",
            "dsl": {"sort": [{"field": "amount", "direction": "desc"}, {"field": "city"}]},
        },
    )

    assert captured["sorts"] == [
        {"property": "amount", "direction": "desc"},
        {"property": "city", "direction": "asc"},
    ]


def test_object_dsl_aggregate_uses_aggregate_query_mode(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_object_type(object_type_name: str, **_kwargs) -> dict[str, Any]:
        return {"object_type_name": object_type_name}

    async def fake_aggregate(object_type, **kwargs):
        captured.update(object_type=object_type, **kwargs)
        return {"results": [], "total_count": 0}

    monkeypatch.setattr(query_actions.ontology_service, "get_object_type_async", fake_object_type)
    monkeypatch.setattr(query_actions, "aggregate_objects_multi_projection", fake_aggregate)

    outcome = _dispatch(
        "object_dsl",
        {
            "object_type": "customer",
            "dsl": {
                "limit": 10,
                "aggregate": {"group_by": ["city"], "metrics": [{"operation": "count"}]},
            },
        },
    )

    assert outcome.query_mode == query_actions.ONTOLOGY_AGGREGATE_QUERY_MODE
    assert captured["group_by"] == ["city"]
    assert captured["metrics"] == [{"operation": "count", "property": "", "alias": ""}]


def test_object_dsl_rejects_detail_limit_over_50(monkeypatch):
    async def fake_object_type(object_type_name: str, **_kwargs) -> dict[str, Any]:
        return {"object_type_name": object_type_name}

    monkeypatch.setattr(query_actions.ontology_service, "get_object_type_async", fake_object_type)

    with pytest.raises(ValueError, match="limit 最大 50"):
        _dispatch("object_dsl", {"object_type": "customer", "dsl": {"limit": 51}})


def test_targets_adds_usage_hint(monkeypatch):
    async def fake_targets(*, context):
        return QueryActionResult(
            action="list_execution_targets",
            payload={"success": True, "count": 0, "execution_targets": []},
        )

    monkeypatch.setattr(query_actions, "list_execution_targets", fake_targets)

    outcome = _dispatch("targets", {})

    assert outcome.payload["success"] is True
    assert outcome.payload["usage"].startswith("对象查询的 member_datasource_ids")
