"""本体只读查询 action 与参数契约的单元测试（不触库）。"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

import pytest

from apps.chat_data_app.schema import validate_query_action_payload
from apps.chat_data_app.services.ontology import query_actions
from apps.chat_data_app.services.ontology.query_models import (
    ONTOLOGY_HELP_DOC_ROOT,
    ObjectQueryDSL,
    _type_label,
    dsl_for_display,
    metric_for_projection,
    validate_dsl_mode,
    validate_query_params,
)
from apps.chat_data_app.services.query.actions import QueryActionContext, QueryActionResult

CONTEXT = QueryActionContext(datasource_id="ds_a", user_id="u_1", operator_name="测试用户")
MINIMAL_BUNDLE = {
    "object_types": [
        {"id": 1, "object_type_name": "customer", "display_name": "客户", "source_binding": {}},
    ],
    "properties": [],
    "relation_types": [],
}


@pytest.fixture(autouse=True)
def _ontology_mode(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "ontology")


def _dispatch(operation: str, params: dict[str, Any] | None = None) -> query_actions.OntologyQueryOutcome:
    return asyncio.run(query_actions.dispatch_ontology_query(operation=operation, params=params, context=CONTEXT))


def _patch_bundle(monkeypatch) -> None:
    async def fake_bundle(_group_id: str) -> dict[str, Any]:
        return MINIMAL_BUNDLE

    monkeypatch.setattr(query_actions, "load_domain_ontology_bundle_async", fake_bundle)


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


def test_validate_query_params_catalog_limits_object_types():
    with pytest.raises(ValueError, match="at most 10"):
        validate_query_params("catalog", {"object_types": [f"t{index}" for index in range(11)]})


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
    payload = validate_query_action_payload("ontology_query", {"operation": "targets", "params": {}})

    assert payload.operation == "targets"
    assert payload.intent == ""


def test_schema_rejects_unknown_ontology_operation():
    with pytest.raises(ValueError, match="action_payload 校验失败"):
        validate_query_action_payload("ontology_query", {"operation": "drop_table"})


# ============ operation 分派 ============


def test_help_lists_operations_with_independent_doc_root():
    outcome = _dispatch("help", {})

    operations = {item["operation"]: item for item in outcome.payload["operations"]}
    assert outcome.query_mode is None
    assert set(operations) == {
        "object_dsl",
        "object_detail",
        "relations",
        "catalog",
        "targets",
        "list_action_types",
    }
    assert operations["object_dsl"]["doc"] == f"{ONTOLOGY_HELP_DOC_ROOT}/query.md"
    assert "object_type" in operations["object_dsl"]["params"]
    assert ONTOLOGY_HELP_DOC_ROOT == "/mnt/skills/chatdata-ontology/references"


def test_catalog_does_not_depend_on_global_query_mode(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "semantic")
    _patch_bundle(monkeypatch)

    outcome = _dispatch("catalog", {})

    assert outcome.payload["count"] == 1


def test_object_detail_does_not_depend_on_global_query_mode(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "semantic")

    async def fake_object_type(_name: str) -> dict[str, Any]:
        return {"object_type_name": "customer"}

    async def fake_read(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"object_key": "k1", "properties": []}

    monkeypatch.setattr(query_actions, "_ensure_object_type", fake_object_type)
    monkeypatch.setattr(query_actions, "read_object_projection", fake_read)

    outcome = _dispatch("object_detail", {"object_type": "customer", "object_key": "k1"})

    assert outcome.payload["object_key"] == "k1"


def test_catalog_lists_object_types(monkeypatch):
    _patch_bundle(monkeypatch)

    outcome = _dispatch("catalog", {})

    assert outcome.payload["count"] == 1
    assert outcome.payload["object_types"][0]["object_type"] == "customer"
    assert outcome.payload["usage"]


def test_catalog_locates_requested_object_types(monkeypatch):
    _patch_bundle(monkeypatch)

    outcome = _dispatch("catalog", {"object_types": ["customer"]})

    assert outcome.payload["object_types"][0]["object_type"] == "customer"
    assert outcome.payload["not_found"] == []


def test_relations_returns_center_and_hops(monkeypatch):
    _patch_bundle(monkeypatch)

    outcome = _dispatch("relations", {"object_type": "customer"})

    assert outcome.payload["center"] == {"object_type": "customer", "display_name": "客户"}
    assert outcome.payload["hops"] == []


def test_object_detail_reads_one_object(monkeypatch):
    async def fake_object_type(object_type_name: str) -> dict[str, Any]:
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


def test_object_detail_rejects_missing_object_type(monkeypatch):
    async def fake_object_type(_object_type_name: str) -> None:
        return None

    monkeypatch.setattr(query_actions.ontology_service, "get_object_type_async", fake_object_type)

    with pytest.raises(ValueError, match="对象类型不存在"):
        _dispatch("object_detail", {"object_type": "missing", "object_key": "k1"})


def test_object_dsl_detail_uses_find_query_mode(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_object_type(object_type_name: str) -> dict[str, Any]:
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


def test_object_dsl_aggregate_uses_aggregate_query_mode(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_object_type(object_type_name: str) -> dict[str, Any]:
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
    async def fake_object_type(object_type_name: str) -> dict[str, Any]:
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


def test_list_action_types_filters_to_known_object_types(monkeypatch):
    class _FakeActionTypeService:
        async def list_action_types_async(self):
            return [
                {"action_type_name": "a1", "object_type_name": "customer"},
                {"action_type_name": "a2", "object_type_name": "unknown"},
                {"action_type_name": "a3", "object_type_name": ""},
            ]

    class _FakeManager:
        async def get_datasource_meta_async(self, _datasource_id):
            return {"source_type": "mysql"}

    monkeypatch.setattr(query_actions, "OntologyActionTypeService", _FakeActionTypeService)
    monkeypatch.setattr(query_actions, "get_datasource_manager", lambda: _FakeManager())
    _patch_bundle(monkeypatch)

    outcome = _dispatch("list_action_types", {})

    assert [item["action_type_name"] for item in outcome.payload["action_types"]] == ["a1", "a3"]
    assert outcome.payload["source_type"] == "mysql"
