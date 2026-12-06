"""查询能力路由（语义/本体二选一）分支单测。"""

from __future__ import annotations

import asyncio

import pytest

from apps.chat_data_app.services.ontology import query_mode
from apps.chat_data_app.services.ontology.query_mode import (
    QueryMode,
    QueryModeDecision,
    clear_query_mode_cache,
    configured_query_mode,
    current_query_mode,
    decide_query_mode,
    load_domain_ontology_bundle_async,
    ontology_query_enabled,
    ontology_query_mode_active,
    publish_query_mode,
    reset_query_mode,
    resolve_query_mode_async,
    translate_binding_columns,
)


@pytest.fixture(autouse=True)
def _reset_mode_state(monkeypatch):
    query_mode._WARNED_INVALID_QUERY_MODES.clear()
    clear_query_mode_cache()
    monkeypatch.delenv("CHAT_DATA_QUERY_MODE", raising=False)
    reset_query_mode()
    yield
    query_mode._WARNED_INVALID_QUERY_MODES.clear()
    clear_query_mode_cache()
    reset_query_mode()


def test_configured_query_mode_defaults_and_variants(monkeypatch):
    assert configured_query_mode() is QueryMode.SEMANTIC
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "  ONTOLOGY  ")
    assert configured_query_mode() is QueryMode.ONTOLOGY
    assert ontology_query_enabled() is True
    warnings: list[str] = []
    monkeypatch.setattr(query_mode.logger, "warning", lambda message, *args: warnings.append(message))
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "hybrid")
    assert configured_query_mode() is QueryMode.SEMANTIC
    assert len(warnings) == 1
    # 非法值只告警一次
    assert configured_query_mode() is QueryMode.SEMANTIC
    assert len(warnings) == 1


def test_decision_properties_and_degraded():
    semantic = QueryModeDecision(QueryMode.SEMANTIC)
    ontology = QueryModeDecision(QueryMode.ONTOLOGY, "g1", 2)
    assert semantic.is_semantic and not semantic.is_ontology
    assert ontology.is_ontology and not ontology.is_semantic
    assert QueryModeDecision(QueryMode.SEMANTIC, degraded_reason="boom").is_degraded


def test_source_binding_view_filters_invalid_items():
    binding = {
        "datasource_group_id": " g1 ",
        "physical_table": " orders ",
        "column_mappings": {"order_id": " 订单编号 ", "": "ignored", "amount": " "},
    }
    table = {
        "source_kind": "TABLE",
        "columns": [
            {"name": "订单编号", "type": "varchar"},
            {"name": "", "type": "x"},
            {"name": "金额", "type": ""},
            "not-a-dict",
        ],
        "member_datasource_ids": ["m1", "", " m2 "],
    }
    view = query_mode._source_binding_view(binding, table)
    assert view["datasource_group_id"] == "g1"
    assert view["physical_table"] == "orders"
    assert view["source_kind"] == "TABLE"
    assert view["column_mappings"] == {"order_id": "订单编号", "amount": ""}
    assert view["columns"] == {"订单编号": "订单编号", "金额": "金额"}
    assert view["column_types"] == {"订单编号": "varchar"}
    assert view["members"] == [{"member_datasource_id": "m1"}, {"member_datasource_id": "m2"}]


def test_translate_binding_columns_variants():
    binding = {"column_mappings": {"order_id": "订单编号"}}
    assert translate_binding_columns(["order_id", "amount", ""], binding) == (
        ["订单编号", "amount"],
        True,
    )
    assert translate_binding_columns(None, None) == ([], False)
    assert translate_binding_columns(["order_id"], binding) == (["订单编号"], False)


def test_domain_object_types_filters_unbound_and_missing_tables():
    object_types = [
        {"id": 1, "object_type_name": "Order"},
        {"id": 2, "object_type_name": "Missing"},
        {"id": 3, "object_type_name": "OtherGroup"},
        {"id": 0, "object_type_name": "NoId"},
    ]
    bindings = {
        1: {"object_type_id": 1, "datasource_group_id": "g1", "physical_table": "orders"},
        2: {"object_type_id": 2, "datasource_group_id": "g1", "physical_table": "missing"},
        3: {"object_type_id": 3, "datasource_group_id": "g2", "physical_table": "orders"},
    }
    tables = [{"physical_table": "orders", "source_kind": "table", "columns": []}]
    kept = query_mode._domain_object_types(object_types, "g1", bindings, tables)
    assert [item["object_type_name"] for item in kept] == ["Order"]
    assert kept[0]["source_binding"]["physical_table"] == "orders"


def test_filter_bundle_keeps_domain_children():
    raw = {
        "properties": [
            {"object_type_id": 1, "property_name": "order_id"},
            {"object_type_id": 9, "property_name": "other"},
            "bad",
        ],
        "relation_types": [
            {"from_object_type_id": 1, "to_object_type_id": 1, "relation_type_name": "self"},
            {"from_object_type_id": 1, "to_object_type_id": 9},
            "bad",
        ],
    }
    bundle = query_mode._filter_bundle(raw, [{"id": 1}], "g1", [])
    assert [item["property_name"] for item in bundle["properties"]] == ["order_id"]
    assert [item["relation_type_name"] for item in bundle["relation_types"]] == ["self"]
    assert bundle["datasource_group_id"] == "g1"


def test_load_domain_bundle_empty_group_returns_empty():
    bundle = asyncio.run(load_domain_ontology_bundle_async("  "))
    assert bundle == {
        "datasource_group_id": "",
        "object_types": [],
        "properties": [],
        "relation_types": [],
        "_source_tables": [],
    }


def test_load_domain_bundle_builds_and_caches(monkeypatch):
    calls = {"catalog": 0}

    class FakeDao:
        async def load_injection_bundle_async(self):
            return {
                "object_types": [
                    {"id": 1, "object_type_name": "Order"},
                    {"id": 0, "object_type_name": "Ignored"},
                    "bad",
                ],
                "properties": [{"object_type_id": 1, "property_name": "order_id"}],
                "relation_types": [],
            }

        async def list_source_bindings_async(self, ids):
            assert ids == [1]
            return [
                {"object_type_id": 1, "datasource_group_id": "g1", "physical_table": "orders"},
                {"object_type_id": 0, "datasource_group_id": "g1", "physical_table": "orders"},
                {"object_type_id": 2, "datasource_group_id": "g2", "physical_table": "orders"},
            ]

    async def fake_catalog(group_id):
        calls["catalog"] += 1
        assert group_id == "g1"
        return [{"physical_table": "orders", "source_kind": "table", "columns": []}]

    monkeypatch.setattr(query_mode, "OntologyDao", FakeDao)
    monkeypatch.setattr(query_mode, "get_group_table_catalog_async", fake_catalog)
    bundle = asyncio.run(load_domain_ontology_bundle_async("g1"))
    assert [item["object_type_name"] for item in bundle["object_types"]] == ["Order"]
    # 第二次命中缓存，不再触库
    again = asyncio.run(load_domain_ontology_bundle_async("g1"))
    assert again is bundle
    assert calls["catalog"] == 1


def test_load_domain_bundle_skips_catalog_without_bindings(monkeypatch):
    class FakeDao:
        async def load_injection_bundle_async(self):
            return {"object_types": [{"id": 1}], "properties": [], "relation_types": []}

        async def list_source_bindings_async(self, ids):
            return []

    async def fail_catalog(_group_id):
        raise AssertionError("没有绑定不应读取表目录")

    monkeypatch.setattr(query_mode, "OntologyDao", FakeDao)
    monkeypatch.setattr(query_mode, "get_group_table_catalog_async", fail_catalog)
    bundle = asyncio.run(load_domain_ontology_bundle_async("g1"))
    assert bundle["object_types"] == []
    assert bundle["_source_tables"] == []


def test_cached_bundle_expiry(monkeypatch):
    calls = {"n": 0}

    class FakeDao:
        async def load_injection_bundle_async(self):
            calls["n"] += 1
            return {"object_types": [], "properties": [], "relation_types": []}

        async def list_source_bindings_async(self, ids):
            return []

    monkeypatch.setattr(query_mode, "OntologyDao", FakeDao)
    asyncio.run(load_domain_ontology_bundle_async("g1"))
    query_mode._BUNDLE_CACHE["g1"] = (0.0, {"stale": True})
    bundle = asyncio.run(load_domain_ontology_bundle_async("g1"))
    assert "stale" not in bundle
    assert calls["n"] == 2


def test_decide_query_mode_variants(monkeypatch):
    assert decide_query_mode("g1", object_type_count=1, ontology_enabled=False).reason == ("query_mode_semantic")
    assert decide_query_mode(None, object_type_count=1, ontology_enabled=True).reason == ("datasource_group_missing")
    no_object = decide_query_mode("g1", object_type_count=0, ontology_enabled=True)
    assert no_object.mode is QueryMode.SEMANTIC and no_object.reason == "no_domain_object_type"
    active = decide_query_mode("g1", object_type_count=3, ontology_enabled=True)
    assert active.mode is QueryMode.ONTOLOGY
    assert active.active_object_type_count == 3


def test_resolve_query_mode_async_paths(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "semantic")
    decision = asyncio.run(resolve_query_mode_async("g1"))
    assert decision.reason == "query_mode_semantic"

    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "ontology")
    decision = asyncio.run(resolve_query_mode_async(""))
    assert decision.reason == "datasource_group_missing"

    async def fake_bundle(_group_id):
        return {"object_types": [{"id": 1}, {"id": 2}]}

    monkeypatch.setattr(query_mode, "load_domain_ontology_bundle_async", fake_bundle)
    decision = asyncio.run(resolve_query_mode_async("g1"))
    assert decision.mode is QueryMode.ONTOLOGY
    assert decision.active_object_type_count == 2

    async def broken_bundle(_group_id):
        raise RuntimeError("db down")

    monkeypatch.setattr(query_mode, "load_domain_ontology_bundle_async", broken_bundle)
    degraded = asyncio.run(resolve_query_mode_async("g1"))
    assert degraded.mode is QueryMode.SEMANTIC
    assert degraded.reason == "probe_failed"
    assert degraded.is_degraded and "db down" in degraded.degraded_reason


def test_publish_and_reset_query_mode():
    assert current_query_mode().reason == "unresolved"
    assert ontology_query_mode_active() is False
    publish_query_mode(QueryModeDecision(QueryMode.ONTOLOGY, "g1", 1))
    assert ontology_query_mode_active() is True
    reset_query_mode()
    assert ontology_query_mode_active() is False
    assert current_query_mode().reason == "unresolved"
