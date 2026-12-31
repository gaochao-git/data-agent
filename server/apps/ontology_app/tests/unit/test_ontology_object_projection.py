"""对象实例只读投影：查询构造与对象契约单测。"""

from __future__ import annotations

import asyncio

import pytest

from apps.ontology_app.services.ontology.access_context import OntologyAccessContext
from apps.ontology_app.services.ontology.object_projection import (
    ObjectProjectionError,
    build_object_aggregate_query,
    build_object_list_query,
    build_object_query,
    build_object_search_query,
    build_related_key_query,
)


@pytest.fixture(autouse=True)
def _ontology_query_mode(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "ontology")


def _detail(**overrides):
    detail = {
        "object_type_name": "Order",
        "properties": [
            {"property_name": "order_id", "is_identifier": True},
            {"property_name": "amount", "is_identifier": False, "value_type": "Decimal"},
        ],
        "mappings": [
            {"semantic_config_id": "cfg-order", "column_mappings": {"order_id": "订单编号", "amount": "金额"}}
        ],
    }
    detail.update(overrides)
    return detail


def _config(**overrides):
    config = {
        "dimensions": [
            {"name": "订单编号", "table": "orders", "column": "order_id"},
            {"name": "金额", "table": "orders", "column": "amount"},
        ]
    }
    config.update(overrides)
    return config


def test_build_object_query_uses_mapping_and_escapes_key():
    query = build_object_query(_detail(), _config(), object_key="A'1")
    assert query["table"] == "orders"
    assert query["object_type"] == "Order"
    assert query["properties"] == ["order_id", "amount"]
    assert "FROM `orders`" in query["sql"]
    assert "WHERE `order_id` = 'A\\'1'" in query["sql"]
    assert "LIMIT 1" in query["sql"]


def test_build_object_list_query_paginates_and_searches_title_or_key():
    detail = _detail()
    detail["properties"][0]["is_title"] = True
    query = build_object_list_query(
        detail,
        _config(),
        keyword="ORD'1",
        limit=200,
        offset=20,
    )
    assert query["limit"] == 100
    assert query["offset"] == 20
    assert query["title_property"] == "order_id"
    assert "LIKE '%ORD" in query["sql"]
    assert "ORDER BY `order_id`" in query["sql"]
    assert "LIMIT 101 OFFSET 20" in query["sql"]


def test_build_object_list_query_clamps_and_falls_back_to_identifier():
    query = build_object_list_query(_detail(), _config(), limit=0, offset=-5)
    assert query["limit"] == 1
    assert query["offset"] == 0
    assert query["title_property"] == "order_id"
    assert "WHERE" not in query["sql"]
    with pytest.raises(ObjectProjectionError, match="200"):
        build_object_list_query(_detail(), _config(), keyword="x" * 201)


def test_build_object_list_query_falls_back_to_identifier_search_column():
    detail = _detail()
    detail["properties"].append({"property_name": "title", "is_title": True})
    query = build_object_list_query(detail, _config(), keyword="A")
    assert query["title_property"] == "title"
    assert "`order_id` LIKE" in query["sql"]


def test_build_object_query_rejects_composite_identifier():
    detail = _detail()
    detail["properties"][1]["is_identifier"] = True
    with pytest.raises(ObjectProjectionError, match="单个标识属性"):
        build_object_query(detail, _config(), object_key="A001")


def test_build_object_query_rejects_cross_table_properties():
    config = _config()
    config["dimensions"][1]["table"] = "order_items"
    with pytest.raises(ObjectProjectionError, match="同一张表"):
        build_object_query(_detail(), config, object_key="A001")


def test_build_object_query_requires_semantic_model_choice_when_multiple():
    detail = _detail()
    detail["mappings"].append(
        {"semantic_config_id": "cfg-other", "column_mappings": {"order_id": "编号", "amount": "金额"}}
    )
    with pytest.raises(ObjectProjectionError, match="指定 semantic_config_id"):
        build_object_query(detail, _config(), object_key="A001")


def test_build_object_search_query_applies_filters_sort_and_count():
    query = build_object_search_query(
        _detail(),
        _config(),
        keyword="A",
        filters=[{"property": "amount", "operator": "gte", "value": "10"}],
        sorts=[{"property": "amount", "direction": "desc"}],
        limit=10,
        offset=5,
    )
    assert "`amount` >= 10" in query["sql"]
    assert "ORDER BY `orders`.`amount` DESC" in query["sql"]
    assert "LIMIT 11 OFFSET 5" in query["sql"]
    assert query["count_sql"] == (
        "SELECT COUNT(*) AS `total_count` FROM `orders` WHERE (`order_id` LIKE '%A%') AND `orders`.`amount` >= 10"
    )
    assert "ORDER BY" not in query["count_sql"]
    assert "LIMIT" not in query["count_sql"]


def test_build_object_search_query_supports_in_and_contains():
    query = build_object_search_query(
        _detail(),
        _config(),
        filters=[
            {"property": "amount", "operator": "in", "values": ["10", "20"]},
            {"property": "order_id", "operator": "contains", "value": "A0"},
        ],
    )
    assert "`amount` IN (10, 20)" in query["sql"]
    assert "`order_id` LIKE '%A0%'" in query["sql"]


def test_build_object_search_query_supports_all_comparison_operators():
    for operator, symbol in {
        "eq": "=",
        "ne": "<>",
        "gt": ">",
        "gte": ">=",
        "lt": "<",
        "lte": "<=",
    }.items():
        query = build_object_search_query(
            _detail(),
            _config(),
            filters=[{"property": "amount", "operator": operator, "value": "10"}],
        )
        assert f"`amount` {symbol} 10" in query["sql"]
    empty_in = build_object_search_query(
        _detail(),
        _config(),
        filters=[{"property": "amount", "operator": "in", "values": []}],
    )
    assert "1 = 0" in empty_in["sql"]
    compat_in = build_object_search_query(
        _detail(),
        _config(),
        filters=[{"property": "amount", "operator": "in", "value": "10, 20"}],
    )
    assert "`amount` IN (10, 20)" in compat_in["sql"]


def test_build_object_search_query_rejects_unmapped_filter_and_sort():
    with pytest.raises(ObjectProjectionError, match="属性未映射"):
        build_object_search_query(
            _detail(), _config(), filters=[{"property": "missing", "operator": "eq", "value": "1"}]
        )
    with pytest.raises(ObjectProjectionError, match="属性未映射"):
        build_object_search_query(_detail(), _config(), sorts=[{"property": "missing", "direction": "asc"}])


def test_build_object_search_query_rejects_sort_without_property():
    """投影层排序键固定是 property；缺失时给出明确错误而不是「属性未映射: ?」。"""
    with pytest.raises(ObjectProjectionError, match="排序项缺少属性名"):
        build_object_search_query(_detail(), _config(), sorts=[{"field": "amount", "direction": "desc"}])


def test_build_object_search_query_rejects_long_keyword_and_bad_operator():
    with pytest.raises(ObjectProjectionError, match="200"):
        build_object_search_query(_detail(), _config(), keyword="x" * 201)
    with pytest.raises(ObjectProjectionError, match="不支持"):
        build_object_search_query(
            _detail(),
            _config(),
            filters=[{"property": "amount", "operator": "bogus", "value": "1"}],
        )


def test_search_object_projection_handles_empty_rows(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_get_object_type(_name, **_kwargs):
        return _detail()

    async def fake_context(_detail, **_kwargs):
        return _detail, _config(), [{"member_datasource_id": "m1"}], "g1"

    async def fake_query_rows(_targets, sql, **_kwargs):
        return [{"total_count": 0}] if "COUNT(*)" in sql else []

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    result = asyncio.run(object_projection.search_object_projection("Order"))
    assert result["total"] == 0
    assert result["objects"] == []


def test_build_object_aggregate_query_groups_and_aggregates_mapped_properties():
    query = build_object_aggregate_query(
        _detail(),
        _config(),
        group_by=["amount"],
        metrics=[
            {"operation": "count"},
            {"operation": "sum", "property": "amount"},
            {"operation": "count_distinct", "property": "order_id"},
        ],
        filters=[{"property": "amount", "operator": "gte", "value": "10"}],
        limit=500,
    )
    assert "COUNT(*) AS `count`" in query["sql"]
    assert "SUM(`amount`) AS `sum_amount`" in query["sql"]
    assert "COUNT(DISTINCT `order_id`) AS `count_distinct_order_id`" in query["sql"]
    assert "WHERE `amount` >= 10" in query["sql"]
    assert "GROUP BY `amount`" in query["sql"]
    assert "LIMIT 200" in query["sql"]
    assert query["metric_keys"] == ["count", "sum_amount", "count_distinct_order_id"]


def test_build_object_aggregate_query_orders_by_metric_and_applies_having():
    """TopN：ORDER BY 用聚合表达式本身（不是别名），HAVING 只收数值。"""
    query = build_object_aggregate_query(
        _detail(),
        _config(),
        group_by=["order_id"],
        metrics=[
            {"operation": "sum", "property": "amount", "alias": "total_amount"},
            {"operation": "count"},
        ],
        order_by=[{"field": "total_amount", "direction": "desc"}],
        having=[{"field": "count", "operator": "gte", "value": 2}],
        limit=10,
    )
    assert "SUM(`amount`) AS `total_amount`" in query["sql"]
    assert "GROUP BY `order_id` HAVING COUNT(*) >= 2.0" in query["sql"]
    assert "ORDER BY SUM(`amount`) DESC LIMIT 10" in query["sql"]
    assert query["metric_keys"] == ["total_amount", "count"]


def test_build_object_aggregate_query_rejects_unknown_order_field():
    with pytest.raises(ObjectProjectionError, match="排序/过滤字段未定义"):
        build_object_aggregate_query(
            _detail(),
            _config(),
            group_by=["order_id"],
            metrics=[{"operation": "count"}],
            order_by=[{"field": "amount"}],
        )


def test_build_object_aggregate_query_rejects_non_numeric_having():
    with pytest.raises(ObjectProjectionError, match="数值"):
        build_object_aggregate_query(
            _detail(),
            _config(),
            group_by=["order_id"],
            metrics=[{"operation": "count"}],
            having=[{"field": "count", "operator": "gt", "value": "5 OR 1=1"}],
        )


def test_build_object_aggregate_query_rejects_duplicate_metric_alias():
    with pytest.raises(ObjectProjectionError, match="重复"):
        build_object_aggregate_query(
            _detail(),
            _config(),
            metrics=[{"operation": "count"}, {"operation": "count"}],
        )


def test_build_object_aggregate_query_without_group_by_and_search_fallback():
    detail = _detail()
    detail["properties"].append({"property_name": "title", "is_identifier": False, "is_title": True})
    query = build_object_aggregate_query(
        detail,
        _config(),
        metrics=[{"operation": "count"}],
        keyword="A",
    )
    assert "GROUP BY" not in query["sql"]
    assert "ORDER BY" not in query["sql"]
    assert "`order_id` LIKE '%A%'" in query["sql"]


def test_build_object_aggregate_query_requires_mapping_columns_and_same_table():
    detail = _detail()
    detail["mappings"][0]["column_mappings"] = None
    with pytest.raises(ObjectProjectionError, match="column_mappings"):
        build_object_aggregate_query(detail, _config(), metrics=[{"operation": "count"}])
    broken = _detail()
    broken["properties"].append({"property_name": "other", "is_identifier": False})
    broken["mappings"][0]["column_mappings"]["other"] = "other"
    config = _config()
    config["dimensions"].append({"name": "other", "table": "other_table", "column": "other"})
    with pytest.raises(ObjectProjectionError, match="同一张表"):
        build_object_aggregate_query(broken, config, metrics=[{"operation": "count"}])


def test_build_object_aggregate_query_rejects_bad_metrics_and_group_by():
    with pytest.raises(ObjectProjectionError, match="数值属性"):
        build_object_aggregate_query(
            _detail(),
            _config(),
            group_by=["amount"],
            metrics=[{"operation": "sum", "property": "order_id"}],
        )
    with pytest.raises(ObjectProjectionError, match="分组属性未映射"):
        build_object_aggregate_query(
            _detail(),
            _config(),
            group_by=["missing"],
            metrics=[{"operation": "count"}],
        )
    with pytest.raises(ObjectProjectionError, match="至少需要一个聚合指标"):
        build_object_aggregate_query(_detail(), _config(), metrics=[])
    with pytest.raises(ObjectProjectionError, match="不支持的聚合操作"):
        build_object_aggregate_query(
            _detail(),
            _config(),
            metrics=[{"operation": "median", "property": "amount"}],
        )


def test_aggregate_object_projection_assembles_groups(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_get_object_type(_name, **_kwargs):
        return _detail()

    async def fake_context(_detail, **_kwargs):
        return _detail, _config(), [{"member_datasource_id": "m1"}], "g1"

    async def fake_query_rows(_targets, _sql, **_kwargs):
        return [
            {"amount": 10, "count": 2},
            {"amount": 20, "count": 1},
        ]

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    result = asyncio.run(
        object_projection.aggregate_object_projection(
            "Order",
            group_by=["amount"],
            metrics=[{"operation": "count"}],
        )
    )
    assert result["group_by"] == ["amount"]
    assert result["metric_keys"] == ["count"]
    assert result["groups"] == [
        {"keys": {"amount": 10}, "metrics": {"count": 2}},
        {"keys": {"amount": 20}, "metrics": {"count": 1}},
    ]


def test_aggregate_expression_metric_compiles_without_relation_join(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    detail = _detail()
    detail["properties"].append(
        {
            "property_name": "discounted_amount",
            "value_type": "Decimal",
            "derivation": {"kind": "expression", "expression": "amount * 0.8"},
        }
    )
    calls: list[str] = []

    async def fake_get_object_type(_name, **_kwargs):
        return detail

    async def fake_context(*_args, **_kwargs):
        return detail, _config(), [{"member_datasource_id": "m1"}], "g1"

    async def fake_query_rows(_targets, sql, **_kwargs):
        calls.append(sql)
        return [{"count": 2, "sum_discounted_amount": 16}]

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)

    result = asyncio.run(
        object_projection.aggregate_object_projection(
            "Order",
            metrics=[{"operation": "sum", "property": "discounted_amount"}],
        )
    )
    assert result["groups"] == [{"keys": {}, "metrics": {"sum_discounted_amount": 16}}]
    assert "SUM(`amount` * 0.8) AS `sum_discounted_amount`" in calls[0]
    assert "LEFT JOIN" not in calls[0]


def test_expression_derivation_compiles_into_detail_and_list_select():
    from apps.ontology_app.services.ontology import object_projection

    detail = _detail()
    detail["properties"].append(
        {
            "property_name": "discounted_amount",
            "value_type": "Decimal",
            "derivation": {"kind": "expression", "expression": "amount * 0.8"},
        }
    )
    derived_select = object_projection._expression_derived_expressions(detail, _config())
    assert derived_select == {"discounted_amount": "`amount` * 0.8"}

    query = build_object_query(detail, _config(), object_key="O1", derived_select=derived_select)
    assert "`amount` * 0.8 AS `discounted_amount`" in query["sql"]
    assert query["properties"] == ["order_id", "amount", "discounted_amount"]
    assert query["source_properties"] == ["order_id", "amount"]

    listed = build_object_list_query(detail, _config(), derived_select=derived_select)
    assert "`amount` * 0.8 AS `discounted_amount`" in listed["sql"]
    assert listed["properties"] == ["order_id", "amount", "discounted_amount"]


def test_relation_metric_compiles_to_preaggregate_join_and_outer_sum(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    detail = {
        "id": 2,
        "object_type_name": "Customer",
        "properties": [{"property_name": "customer_id", "is_identifier": True}],
        "mappings": [{"semantic_config_id": "cfg", "column_mappings": {"customer_id": "customer_id"}}],
    }
    config = {"dimensions": [{"name": "customer_id", "table": "customers", "column": "customer_id"}]}

    async def fake_relation(_derivation, _cache=None, **_kwargs):
        return {"relation_type_name": "order_belongs_to_customer"}

    def fake_side(_derivation, _relation, _current_id):
        return {"direction": "to", "related_object_type": "Order", "current_property": "customer_id"}

    async def fake_context(_derivation, _side, **_kwargs):
        return {
            "table": "orders",
            "filter_column": "customer_id",
            "target_column": "amount",
            "column_mappings": {"amount": "amount", "customer_id": "customer_id"},
            "dimensions": {
                "amount": {"table": "orders", "column": "amount"},
                "customer_id": {"table": "orders", "column": "customer_id"},
            },
            "properties": {"amount": {"property_name": "amount", "value_type": "Decimal"}},
        }

    monkeypatch.setattr(object_projection, "_load_derived_relation", fake_relation)
    monkeypatch.setattr(object_projection, "_derived_relation_side", fake_side)
    monkeypatch.setattr(object_projection, "_derived_query_context", fake_context)

    metric = {
        "operation": "sum",
        "property": "amount",
        "relation_type_name": "order_belongs_to_customer",
        "alias": "order_amount",
    }
    joins, expressions = asyncio.run(
        object_projection._resolve_relation_metric_expressions_async(
            detail,
            config,
            [metric],
            member_id="M1",
            user_id="",
            username="",
            semantic_config_id="cfg",
        )
    )
    assert "COUNT(" not in joins[0]
    assert "SUM(CAST(`amount` AS DECIMAL(38,6))) AS `value`" in joins[0]
    assert "GROUP BY `customer_id`" in joins[0]
    assert expressions == {
        "__relation_metric__::order_amount": "`rm0`.`value`",
    }

    query = build_object_aggregate_query(
        detail,
        config,
        group_by=["customer_id"],
        metrics=[metric],
        semantic_config_id="cfg",
        derived_joins=joins,
        derived_expressions=expressions,
    )
    assert "SUM(COALESCE(`rm0`.`value`, 0)) AS `order_amount`" in query["sql"]
    assert query["metric_keys"] == ["order_amount"]


def test_backing_relation_metric_compiles_to_deduped_preaggregate_join(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    detail = {
        "id": 127,
        "object_type_name": "Doctor",
        "properties": [{"property_name": "docker_id", "is_identifier": True}],
        "mappings": [{"semantic_config_id": "cfg", "column_mappings": {"docker_id": "docter_id"}}],
    }
    config = {"dimensions": [{"name": "docter_id", "table": "docter", "column": "docter_id"}]}
    relation = {
        "id": 144,
        "relation_type_name": "outpatient1",
        "relation_kind": "backing_object",
        "from_object_type_id": 127,
        "to_object_type_id": 126,
        "from_object_type_name": "Doctor",
        "to_object_type_name": "Patient",
        "backing_object_type_id": 128,
        "backing_object_type_name": "Visit",
        "left_to_backing_link_type_id": 141,
        "backing_to_right_link_type_id": 140,
        "from_columns": [],
        "to_columns": [],
        "multiplicity": "many_to_many",
    }
    backing_context = {
        "side": {"direction": "from", "related_object_type": "Patient"},
        "current_property": "docker_id",
        "backing_table": "visit",
        "backing_current_column": "doctor_id",
        "backing_neighbor_column": "patient_id",
        "neighbor_table": "patient",
        "neighbor_identifier_column": "id",
        "neighbor_context": {
            "table": "patient",
            "column_mappings": {"people_id": "patient_id", "people_name": "name", "amount": "amount"},
            "dimensions": {
                "patient_id": {"table": "patient", "column": "id"},
                "name": {"table": "patient", "column": "name"},
                "amount": {"table": "patient", "column": "amount"},
            },
            "properties": {
                "people_id": {"property_name": "people_id", "value_type": "Integer"},
                "people_name": {"property_name": "people_name", "value_type": "String"},
                "amount": {"property_name": "amount", "value_type": "Decimal"},
            },
        },
    }

    async def fake_relation(_derivation, _cache=None, **_kwargs):
        return relation

    async def fake_backing_context(*_args, **_kwargs):
        return backing_context

    monkeypatch.setattr(object_projection, "_load_derived_relation", fake_relation)
    monkeypatch.setattr(object_projection, "_backing_relation_context_async", fake_backing_context)

    metric = {
        "operation": "count_distinct",
        "relation_type_name": "outpatient1",
        "property": "people_id",
        "alias": "patient_count",
    }
    joins, expressions = asyncio.run(
        object_projection._resolve_relation_metric_expressions_async(
            detail,
            config,
            [metric],
            member_id="M1",
            user_id="",
            username="",
            semantic_config_id="cfg",
        )
    )
    assert len(joins) == 1
    assert "SELECT DISTINCT `doctor_id` AS `join_key`, `patient_id` AS `neighbor_key` FROM `visit`" in joins[0]
    assert "INNER JOIN `patient` AS `n` ON `n`.`id` = `j`.`neighbor_key`" in joins[0]
    assert "COUNT(DISTINCT `n`.`id`) AS `value`" in joins[0]
    assert "ON `rm0`.`join_key` = `docter`.`docter_id`" in joins[0]
    assert expressions == {"__relation_metric__::patient_count": "`rm0`.`value`"}

    query = build_object_aggregate_query(
        detail,
        config,
        metrics=[metric],
        semantic_config_id="cfg",
        derived_joins=joins,
        derived_expressions=expressions,
    )
    assert "SUM(COALESCE(`rm0`.`value`, 0)) AS `patient_count`" in query["sql"]
    assert query["metric_keys"] == ["patient_count"]

    count_metric = {
        "operation": "count",
        "relation_type_name": "outpatient1",
        "alias": "patient_relation_count",
    }
    count_joins, count_expressions = asyncio.run(
        object_projection._resolve_relation_metric_expressions_async(
            detail,
            config,
            [count_metric],
            member_id="M1",
            user_id="",
            username="",
            semantic_config_id="cfg",
        )
    )
    assert "COUNT(*) AS `value`" in count_joins[0]
    assert count_expressions == {"__relation_metric__::patient_relation_count": "`rm0`.`value`"}

    sum_metric = {
        "operation": "sum",
        "relation_type_name": "outpatient1",
        "property": "amount",
        "alias": "amount_sum",
    }
    sum_joins, _ = asyncio.run(
        object_projection._resolve_relation_metric_expressions_async(
            detail,
            config,
            [sum_metric],
            member_id="M1",
            user_id="",
            username="",
            semantic_config_id="cfg",
        )
    )
    assert "SUM(CAST(`n`.`amount` AS DECIMAL(38,6))) AS `value`" in sum_joins[0]


def test_backing_relation_side_and_link_entries(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    relation = {
        "id": 144,
        "relation_type_name": "outpatient1",
        "relation_kind": "backing_object",
        "status": "certified",
        "from_object_type_id": 127,
        "to_object_type_id": 126,
        "from_object_type_name": "Doctor",
        "to_object_type_name": "Patient",
        "backing_object_type_id": 128,
        "backing_object_type_name": "Visit",
        "left_to_backing_link_type_id": 141,
        "backing_to_right_link_type_id": 140,
        "from_columns": [],
        "to_columns": [],
        "multiplicity": "many_to_many",
    }
    forward = object_projection._backing_relation_side(relation, 127)
    reverse = object_projection._backing_relation_side(relation, 126)
    assert forward is not None and reverse is not None
    assert forward["direction"] == "from"
    assert forward["related_object_type"] == "Patient"
    assert forward["current_link_type_id"] == 141
    assert reverse["direction"] == "to"
    assert reverse["related_object_type"] == "Doctor"
    assert reverse["current_link_type_id"] == 140

    context = {
        "side": {"direction": "from", "related_object_type": "Patient"},
        "current_property": "docker_id",
        "backing_table": "visit",
        "backing_current_column": "doctor_id",
        "backing_neighbor_column": "patient_id",
        "neighbor_table": "patient",
        "neighbor_identifier_column": "id",
        "neighbor_title_column": "name",
        "neighbor_context": {"targets": [{"member_datasource_id": "M1"}], "group_id": "g1"},
    }

    async def fake_context(*_args, **_kwargs):
        return context

    captured: dict[str, object] = {}

    async def fake_query_rows(_targets, sql, **kwargs):
        captured["sql"] = sql
        captured["kwargs"] = kwargs
        return [
            {"related_key": "P1", "related_title": "张三"},
            {"related_key": "P2", "related_title": ""},
        ]

    monkeypatch.setattr(object_projection, "_backing_relation_context_async", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    entries, has_more = asyncio.run(
        object_projection._relation_link_entries(relation, {"docker_id": "D1"}, current_id=127, member_id="M1")
    )
    assert has_more is False
    assert entries == [
        {
            "relation": "outpatient1",
            "direction": "from",
            "related_object_type": "Patient",
            "related_object_key": "M1:Patient:P1",
            "related_title": "张三",
        },
        {
            "relation": "outpatient1",
            "direction": "from",
            "related_object_type": "Patient",
            "related_object_key": "M1:Patient:P2",
        },
    ]
    sql = str(captured["sql"])
    assert "FROM `visit` INNER JOIN `patient`" in sql
    assert "`patient`.`id` = `visit`.`patient_id`" in sql
    assert "`visit`.`doctor_id` = 'D1'" in sql
    assert "LIMIT 21" in sql


def test_backing_relation_context_resolves_support_columns(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    relation = {
        "id": 144,
        "relation_type_name": "outpatient1",
        "relation_kind": "backing_object",
        "from_object_type_id": 127,
        "to_object_type_id": 126,
        "from_object_type_name": "Doctor",
        "to_object_type_name": "Patient",
        "backing_object_type_id": 128,
        "backing_object_type_name": "Visit",
        "left_to_backing_link_type_id": 141,
        "backing_to_right_link_type_id": 140,
        "from_columns": [],
        "to_columns": [],
    }
    relations = [
        relation,
        {
            "id": 141,
            "relation_type_name": "visit_doctor",
            "relation_kind": "foreign_key",
            "multiplicity": "many_to_one",
            "from_object_type_id": 128,
            "to_object_type_id": 127,
            "from_columns": ["docter_id"],
            "to_columns": ["docker_id"],
        },
        {
            "id": 140,
            "relation_type_name": "visit_patient",
            "relation_kind": "foreign_key",
            "multiplicity": "many_to_one",
            "from_object_type_id": 128,
            "to_object_type_id": 126,
            "from_columns": ["people_id"],
            "to_columns": ["people_id"],
        },
    ]

    async def fake_relations():
        return relations

    async def fake_context(_derivation, side, **_kwargs):
        if side["related_object_type"] == "Visit":
            return {
                "table": "outpatient",
                "filter_column": side["related_filter_property"],
                "column_mappings": {"docter_id": "docter_id", "people_id": "people_id"},
                "dimensions": {
                    "docter_id": {"table": "outpatient", "column": "docter_id"},
                    "people_id": {"table": "outpatient", "column": "people_id"},
                },
                "properties": {},
            }
        return {
            "table": "people",
            "filter_column": "id",
            "column_mappings": {"people_id": "id", "people_name": "name"},
            "dimensions": {
                "id": {"table": "people", "column": "id"},
                "name": {"table": "people", "column": "name"},
            },
            "properties": {
                "people_id": {"property_name": "people_id", "is_identifier": True},
                "people_name": {"property_name": "people_name", "is_title": True},
            },
        }

    monkeypatch.setattr(object_projection.ontology_service, "list_relations_async", fake_relations)
    monkeypatch.setattr(object_projection, "_derived_query_context", fake_context)
    context = asyncio.run(
        object_projection._backing_relation_context_async(
            relation, 127, member_id="M1", user_id="u1", username="用户1", cache={}
        )
    )
    assert context["current_property"] == "docker_id"
    assert context["backing_table"] == "outpatient"
    assert context["backing_current_column"] == "docter_id"
    assert context["backing_neighbor_column"] == "people_id"
    assert context["neighbor_table"] == "people"
    assert context["neighbor_identifier_property"] == "people_id"
    assert context["neighbor_identifier_column"] == "id"
    assert context["neighbor_title_column"] == "name"


def test_read_links_propagates_required_datasource_group(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_relations():
        return [
            {
                "id": 12,
                "relation_type_name": "order_belongs_to_customer",
                "from_object_type_id": 1,
                "to_object_type_id": 2,
                "from_object_type_name": "Order",
                "to_object_type_name": "Customer",
                "from_columns": ["customer_id"],
                "to_columns": ["customer_id"],
                "status": "active",
            }
        ]

    captured: dict[str, object] = {}

    async def fake_search(object_type, **kwargs):
        captured["object_type"] = object_type
        captured.update(kwargs)
        return {"objects": [], "has_more": False}

    monkeypatch.setattr(object_projection.ontology_service, "list_relations_async", fake_relations)
    monkeypatch.setattr(object_projection, "search_object_projection", fake_search)

    links, meta = asyncio.run(
        object_projection._read_links(
            {"id": 1},
            {"customer_id": "C1"},
            member_id="M1",
            access=OntologyAccessContext(
                user_id="u1",
                username="用户1",
                datasource_group_id="group-1",
                ontology_id=42,
            ),
        )
    )

    assert links == {}
    assert meta["relation_count"] == 1
    assert captured["object_type"] == "Customer"
    assert captured["member_datasource_ids"] == ["M1"]
    assert captured["access"].user_id == "u1"
    assert captured["access"].username == "用户1"
    assert captured["access"].datasource_group_id == "group-1"
    assert captured["access"].ontology_id == 42


def test_read_object_projection_keeps_ontology_scope_for_links(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_detail(_object_type_name, access=None):
        return {
            "id": 1,
            "object_type_name": "Order",
            "ontology_id": 42,
            "properties": [],
        }

    async def fake_projection_context(_detail, **_kwargs):
        return {}, {}, [{"member_datasource_id": "m1"}], "group-1"

    async def fake_query_rows(*_args, **_kwargs):
        return [{"order_id": "A001"}]

    async def fake_derived(*_args, **_kwargs):
        return {}

    captured: dict = {}

    async def fake_read_links(_detail, _row, **kwargs):
        captured.update(kwargs)
        return {}, {}

    monkeypatch.setattr(object_projection, "_get_object_type_for_read", fake_detail)
    monkeypatch.setattr(object_projection, "_projection_context", fake_projection_context)
    monkeypatch.setattr(object_projection, "_expression_derived_expressions", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        object_projection,
        "build_object_query",
        lambda *_args, **_kwargs: {"sql": "SELECT 1", "limit": 1},
    )
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    monkeypatch.setattr(object_projection, "_derived_property_values", fake_derived)
    monkeypatch.setattr(object_projection, "_read_links", fake_read_links)
    monkeypatch.setattr(object_projection, "_assemble_object", lambda *_args, **_kwargs: {"object_key": "Order:A001"})

    result = asyncio.run(
        object_projection.read_object_projection(
            "Order",
            "A001",
            access=OntologyAccessContext(user_id="u1", username="用户1", ontology_id=42),
        )
    )

    assert result["object_key"] == "Order:A001"
    assert captured["access"].ontology_id == 42


def test_read_links_includes_backing_relation(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    relation = {
        "relation_type_name": "outpatient1",
        "relation_kind": "backing_object",
        "status": "certified",
        "from_object_type_id": 127,
        "to_object_type_id": 126,
        "backing_object_type_id": 128,
        "left_to_backing_link_type_id": 141,
        "backing_to_right_link_type_id": 140,
        "from_columns": [],
        "to_columns": [],
    }

    async def fake_relations():
        return [relation]

    async def fake_entries(_relation, *_args, **kwargs):
        assert kwargs["relation_cache"]["relations"] == [relation]
        return [{"relation": "outpatient1"}], False

    monkeypatch.setattr(object_projection.ontology_service, "list_relations_async", fake_relations)
    monkeypatch.setattr(object_projection, "_relation_link_entries", fake_entries)
    links, meta = asyncio.run(object_projection._read_links({"id": 127}, {}, member_id="M1"))
    assert links == {"outpatient1": [{"relation": "outpatient1"}]}
    assert meta["relation_count"] == 1
    assert meta["relations"]["outpatient1"] == {
        "limit": object_projection._MAX_LINKS_PER_RELATION,
        "has_more": False,
    }


def test_aggregate_object_projection_merges_relation_metric_joins(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    calls = {}

    async def fake_get_object_type(_name, **_kwargs):
        return {
            "id": 2,
            "object_type_name": "Customer",
            "properties": [{"property_name": "customer_id", "is_identifier": True}],
            "mappings": [{"semantic_config_id": "cfg", "column_mappings": {"customer_id": "customer_id"}}],
        }

    async def fake_context(_detail, **_kwargs):
        return (
            _detail,
            {"dimensions": [{"name": "customer_id", "table": "customers", "column": "customer_id"}]},
            [{"member_datasource_id": "m1"}],
            "g1",
        )

    async def no_legacy_derivations(*_args, **_kwargs):
        return [], {}

    async def fake_relation_metrics(_detail, _config, metrics, **_kwargs):
        calls["metrics"] = metrics
        return (
            [
                " LEFT JOIN (SELECT `customer_id` AS `join_key`, COUNT(*) AS `value` "
                "FROM `orders` GROUP BY `customer_id`) AS `rm0` "
                "ON `rm0`.`join_key` = `customers`.`customer_id`"
            ],
            {"__relation_metric__::order_count": "`rm0`.`value`"},
        )

    async def fake_query_rows(_targets, sql, **_kwargs):
        calls["sql"] = sql
        return [{"customer_id": "C1", "order_count": 2}]

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_resolve_derived_filter_sort_async", no_legacy_derivations)
    monkeypatch.setattr(object_projection, "_resolve_relation_metric_expressions_async", fake_relation_metrics)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)

    metric = {
        "operation": "count",
        "relation_type_name": "order_belongs_to_customer",
        "alias": "order_count",
    }
    result = asyncio.run(
        object_projection.aggregate_object_projection(
            "Customer",
            group_by=["customer_id"],
            metrics=[metric],
        )
    )
    assert calls["metrics"] == [metric]
    assert "LEFT JOIN" in calls["sql"]
    assert "SUM(COALESCE(`rm0`.`value`, 0)) AS `order_count`" in calls["sql"]
    assert result["groups"] == [
        {"keys": {"customer_id": "C1"}, "metrics": {"order_count": 2}},
    ]


def test_build_object_search_query_requires_mapping_columns():
    detail = _detail()
    detail["mappings"][0]["column_mappings"] = None
    with pytest.raises(ObjectProjectionError, match="column_mappings"):
        build_object_search_query(detail, _config())


def test_search_object_projection_returns_rows_and_total(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_get_object_type(_name, **_kwargs):
        return _detail()

    async def fake_context(_detail, **_kwargs):
        return _detail, _config(), [{"member_datasource_id": "m1"}], "g1"

    async def fake_query_rows(_targets, sql, **_kwargs):
        if "COUNT(*)" in sql:
            return [{"total_count": 7}]
        return [
            {"order_id": "A001", "amount": 10},
            {"order_id": "A002", "amount": 20},
            {"order_id": "A003", "amount": 30},
        ]

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    result = asyncio.run(object_projection.search_object_projection("Order", limit=2))
    assert result["total"] == 7
    assert result["has_more"] is True
    assert [item["object_key"] for item in result["objects"]] == ["m1:Order:A001", "m1:Order:A002"]


def test_search_object_projection_can_skip_total_count(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_get_object_type(_name, **_kwargs):
        return _detail()

    async def fake_context(_detail, **_kwargs):
        return _detail, _config(), [{"member_datasource_id": "m1"}], "g1"

    sqls: list[str] = []

    async def fake_query_rows(_targets, sql, **_kwargs):
        sqls.append(sql)
        return [{"order_id": "A001", "amount": 10}, {"order_id": "A002", "amount": 20}]

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)

    result = asyncio.run(object_projection.search_object_projection("Order", limit=1, include_total=False))

    assert len(sqls) == 1
    assert "COUNT(*)" not in sqls[0]
    assert result["total"] is None
    assert result["has_more"] is True


def test_build_related_key_query_rejects_missing_dimension():
    with pytest.raises(ObjectProjectionError, match="缺少映射维度"):
        build_related_key_query(
            _detail(),
            {"dimensions": [{"name": "订单编号", "table": "orders", "column": "order_id"}]},
            filter_property="amount",
            filter_value="1",
        )


def test_build_related_key_query_selects_related_identifier():
    detail = _detail()
    query = build_related_key_query(
        detail,
        _config(),
        filter_property="order_id",
        filter_value="ORD'1",
    )
    assert "FROM `orders`" in query["sql"]
    assert "AS `related_key`" in query["sql"]
    assert "WHERE `order_id` = 'ORD\\'1'" in query["sql"]
    assert query["related_object_type"] == "Order"


def test_build_related_key_query_includes_title_column():
    detail = _detail()
    detail["properties"][0]["is_title"] = True
    query = build_related_key_query(
        detail,
        _config(),
        filter_property="order_id",
        filter_value="ORD1",
    )
    assert "AS `related_title`" in query["sql"]
    assert query["title_property"] == "order_id"


def test_build_related_key_query_skips_unmapped_title():
    detail = _detail()
    detail["properties"].append({"property_name": "title", "is_title": True})
    query = build_related_key_query(
        detail,
        _config(),
        filter_property="order_id",
        filter_value="ORD1",
    )
    assert "related_title" not in query["sql"]
    assert query["title_property"] == ""


def test_build_related_key_query_rejects_cross_table_filter():
    detail = _detail()
    detail["properties"].append({"property_name": "customer_id", "is_identifier": False})
    detail["mappings"][0]["column_mappings"]["customer_id"] = "客户ID"
    config = _config()
    config["dimensions"].append({"name": "客户ID", "table": "other_table", "column": "customer_id"})
    with pytest.raises(ObjectProjectionError, match="同一张表"):
        build_related_key_query(
            detail,
            config,
            filter_property="customer_id",
            filter_value="C001",
        )


def test_query_rows_raises_when_execution_fails(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_execute(_spec, _target):
        return {"status": "failed", "error": "boom"}

    monkeypatch.setattr(object_projection, "execute_member_raw_async", fake_execute)
    with pytest.raises(ObjectProjectionError, match="boom"):
        asyncio.run(
            object_projection._query_rows(
                [{"member_datasource_id": "m1"}],
                "SELECT 1",
                group_id="g1",
                user_id="u",
                username="n",
                limit=1,
            )
        )


def test_list_object_projection_returns_page_and_has_more(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_get_object_type(_name, **_kwargs):
        return _detail()

    async def fake_context(_detail, **_kwargs):
        return _detail, _config(), [{"member_datasource_id": "m1"}], "g1"

    async def fake_query_rows(*_args, **_kwargs):
        return [
            {"order_id": "A001", "amount": 10},
            {"order_id": "A002", "amount": 20},
            {"order_id": "A003", "amount": 30},
        ]

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    result = asyncio.run(object_projection.list_object_projection("Order", limit=2, offset=0))
    assert result["has_more"] is True
    assert [item["object_key"] for item in result["objects"]] == ["m1:Order:A001", "m1:Order:A002"]
    assert result["title_property"] == "order_id"


def test_list_object_projection_without_extra_row_has_no_more(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_get_object_type(_name, **_kwargs):
        return _detail()

    async def fake_context(_detail, **_kwargs):
        return _detail, _config(), [{"member_datasource_id": "m1"}], "g1"

    async def fake_query_rows(*_args, **_kwargs):
        return [{"order_id": "A001", "amount": 10}, {"order_id": "A002", "amount": 20}]

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    result = asyncio.run(object_projection.list_object_projection("Order", limit=2))
    assert result["has_more"] is False


def test_build_derived_value_sql_variants():
    from apps.ontology_app.services.ontology.object_projection import _build_derived_value_sql

    assert _build_derived_value_sql("orders", "customer_id", "C1", operator="count") == (
        "SELECT COUNT(*) AS `derived_value` FROM `orders` WHERE `customer_id` = 'C1'"
    )
    assert _build_derived_value_sql("orders", "customer_id", "C1", operator="sum", target_column="amount") == (
        "SELECT SUM(`amount`) AS `derived_value` FROM `orders` WHERE `customer_id` = 'C1'"
    )
    numeric_sql = _build_derived_value_sql(
        "orders", "customer_id", "C1", operator="max", target_column="amount", numeric=True
    )
    assert "MAX(CAST(`amount` AS DECIMAL(38,6)))" in numeric_sql
    assert _build_derived_value_sql("users", "user_id", "C1", target_column="name") == (
        "SELECT `name` AS `derived_value` FROM `users` WHERE `user_id` = 'C1' LIMIT 1"
    )
    escaped = _build_derived_value_sql("orders", "customer_id", "C'1", operator="count")
    assert escaped.endswith("WHERE `customer_id` = 'C\\'1'")


def test_derived_property_values_compute_and_best_effort(monkeypatch):
    """派生属性计算：正常算出聚合值；单条失败（关系缺失）置空不影响整体（对齐 links 最佳努力）。"""
    from apps.ontology_app.services.ontology import object_projection

    relation = {
        "relation_type_name": "r1",
        "from_object_type_id": 1,
        "to_object_type_id": 2,
        "from_columns": ["customer_id"],
        "to_columns": ["customer_id"],
        "from_object_type_name": "Order",
        "to_object_type_name": "Customer",
        "status": "certified",
    }
    order_detail = {
        "id": 1,
        "object_type_name": "Order",
        "properties": [
            {"property_name": "order_id", "is_identifier": True},
            {"property_name": "customer_id"},
        ],
    }
    customer_detail = {
        "id": 2,
        "object_type_name": "Customer",
        "properties": [
            {"property_name": "customer_id", "is_identifier": True},
            {
                "property_name": "order_count",
                "derivation": {"kind": "aggregate", "relation_type_name": "r1", "operator": "count"},
            },
            {
                "property_name": "ghost_count",
                "derivation": {"kind": "aggregate", "relation_type_name": "ghost", "operator": "count"},
            },
        ],
    }

    class _FakeService:
        async def list_relations_async(self):
            return [relation]

        async def get_object_type_async(self, name):
            return order_detail if name == "Order" else None

    async def fake_mapping_context(detail, member_ids, *, access):
        assert access == OntologyAccessContext()
        config = {
            "dimensions": [
                {"name": "order_id", "table": "orders", "column": "order_id"},
                {"name": "customer_id", "table": "orders", "column": "customer_id"},
            ]
        }
        query_detail = {
            "mappings": [
                {
                    "semantic_config_id": "physical_table",
                    "column_mappings": {"order_id": "order_id", "customer_id": "customer_id"},
                }
            ]
        }
        return config, query_detail, [{"member_datasource_id": "M1"}], "g1"

    executed = []

    async def fake_query_rows(targets, sql, *, group_id, user_id, username, limit):
        executed.append(sql)
        return [{"derived_value": 7}]

    monkeypatch.setattr(object_projection, "ontology_service", _FakeService())
    monkeypatch.setattr(object_projection, "_source_mapping_context", fake_mapping_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)

    values = asyncio.run(
        object_projection._derived_property_values(
            customer_detail, {"customer_id": "C1"}, member_id="M1", user_id="", username=""
        )
    )
    assert values == {"order_count": 7, "ghost_count": None}
    assert len(executed) == 1
    assert "COUNT(*)" in executed[0]
    assert "`customer_id` = 'C1'" in executed[0]


def _derived_detail():
    detail = _detail()
    detail["properties"].append(
        {
            "property_name": "order_count",
            "is_identifier": False,
            "value_type": "Integer",
            "derivation": {"kind": "aggregate", "relation_type_name": "order_belongs_to_customer", "operator": "count"},
        }
    )
    return detail


def test_search_query_supports_derived_filter_and_sort():
    joins = [
        " LEFT JOIN (SELECT `customer_id` AS `join_key`, COUNT(*) AS `value` FROM `orders` GROUP BY `customer_id`) AS `d0` ON `d0`.`join_key` = `orders`.`order_id`"
    ]
    expressions = {"order_count": "`d0`.`value`"}
    filtered = build_object_search_query(
        _derived_detail(),
        _config(),
        filters=[{"property": "order_count", "operator": "gt", "value": "1"}],
        derived_joins=joins,
        derived_expressions=expressions,
    )
    assert joins[0] in filtered["sql"]
    assert "`d0`.`value` > 1" in filtered["sql"]
    sorted_query = build_object_search_query(
        _derived_detail(),
        _config(),
        sorts=[{"property": "order_count", "direction": "desc"}],
        derived_joins=joins,
        derived_expressions=expressions,
    )
    assert "ORDER BY `d0`.`value` DESC" in sorted_query["sql"]


def test_aggregate_query_rejects_derived_group_by_and_filter():
    with pytest.raises(ObjectProjectionError, match="派生属性不支持聚合分组/过滤"):
        build_object_aggregate_query(
            _derived_detail(),
            _config(),
            group_by=["order_count"],
            metrics=[{"name": "cnt", "operation": "count"}],
        )
    with pytest.raises(ObjectProjectionError, match="派生属性不支持聚合分组/过滤"):
        build_object_aggregate_query(
            _derived_detail(),
            _config(),
            metrics=[{"name": "cnt", "operation": "count"}],
            filters=[{"property": "order_count", "operator": "eq", "value": "1"}],
        )


def test_related_key_query_rejects_derived_filter_property():
    with pytest.raises(ObjectProjectionError, match="派生属性不支持关联查询"):
        build_related_key_query(_derived_detail(), _config(), filter_property="order_count", filter_value="1")


def test_search_projection_skips_legacy_derived_joins_by_default(monkeypatch):
    """未引用历史关系型派生时，列表页保持单层 SELECT，不生成预聚合子查询。"""
    from apps.ontology_app.services.ontology import object_projection

    detail = _derived_detail()

    async def fake_get_object_type(_name, **_kwargs):
        return detail

    async def fake_context(*_args, **_kwargs):
        return detail, _config(), [{"member_datasource_id": "M1"}], "g1"

    calls = []

    async def fake_query_rows(_targets, sql, **_kwargs):
        calls.append(sql)
        if "COUNT(*)" in sql:
            return [{"total_count": 1}]
        return [{"order_id": "O1", "amount": 10}]

    async def no_derived_sql(*_args, **kwargs):
        assert kwargs["include_property_names"] == []
        return [], {}

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    monkeypatch.setattr(object_projection, "_resolve_derived_filter_sort_async", no_derived_sql)
    monkeypatch.setattr(
        object_projection, "_member_scope", lambda _targets: {"member_datasource_id": "M1", "member_name": "测试"}
    )

    result = asyncio.run(object_projection.search_object_projection("Order", limit=10))
    assert result["objects"][0]["properties"] == {"order_id": "O1", "amount": 10}
    assert "order_count" not in result["properties"]
    assert result["total"] == 1
    assert len(calls) == 2
    assert all("LEFT JOIN" not in sql and "FROM (" not in sql for sql in calls)


def test_search_projection_includes_requested_legacy_derived_values(monkeypatch):
    """旧关系型派生仍可显式请求，兼容入口不会被删除。"""
    from apps.ontology_app.services.ontology import object_projection

    detail = _derived_detail()

    async def fake_get_object_type(_name, **_kwargs):
        return detail

    async def fake_context(*_args, **_kwargs):
        return detail, _config(), [{"member_datasource_id": "M1"}], "g1"

    async def fake_query_rows(_targets, sql, **_kwargs):
        if "COUNT(*)" in sql:
            return [{"total_count": 1}]
        return [{"order_id": "O1", "amount": 10, "order_count": 3}]

    async def fake_derived_sql(*_args, **kwargs):
        assert kwargs["include_property_names"] == ["order_count"]
        return [" LEFT JOIN `orders` AS `d0` ON `d0`.`customer_id` = `orders`.`order_id`"], {
            "order_count": "COALESCE(`d0`.`value`, 0)"
        }

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    monkeypatch.setattr(object_projection, "_resolve_derived_filter_sort_async", fake_derived_sql)
    monkeypatch.setattr(
        object_projection, "_member_scope", lambda _targets: {"member_datasource_id": "M1", "member_name": "测试"}
    )

    result = asyncio.run(
        object_projection.search_object_projection(
            "Order",
            include_derived_properties=["order_count"],
        )
    )
    assert result["objects"][0]["properties"]["order_count"] == 3
    assert "order_count" in result["properties"]


def test_search_projection_rejects_unknown_requested_derived_property(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def fake_get_object_type(_name, **_kwargs):
        return _derived_detail()

    async def fake_context(*_args, **_kwargs):
        return _derived_detail(), _config(), [{"member_datasource_id": "M1"}], "g1"

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)

    with pytest.raises(ObjectProjectionError, match="不存在或不是派生属性"):
        asyncio.run(
            object_projection.search_object_projection(
                "Order",
                include_derived_properties=["missing"],
            )
        )


def test_search_projection_returns_expression_derived_without_join(monkeypatch):
    """行内表达式派生默认随普通属性返回，不引入关系 JOIN。"""
    from apps.ontology_app.services.ontology import object_projection

    detail = _detail()
    detail["properties"].append(
        {
            "property_name": "discounted_amount",
            "value_type": "Decimal",
            "derivation": {"kind": "expression", "expression": "amount * 0.8"},
        }
    )

    async def fake_get_object_type(_name, **_kwargs):
        return detail

    async def fake_context(*_args, **_kwargs):
        return detail, _config(), [{"member_datasource_id": "M1"}], "g1"

    calls = []

    async def fake_query_rows(_targets, sql, **_kwargs):
        calls.append(sql)
        if "COUNT(*)" in sql:
            return [{"total_count": 1}]
        return [{"order_id": "O1", "amount": 10, "discounted_amount": 8}]

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", fake_get_object_type)
    monkeypatch.setattr(object_projection, "_projection_context", fake_context)
    monkeypatch.setattr(object_projection, "_query_rows", fake_query_rows)
    monkeypatch.setattr(
        object_projection, "_member_scope", lambda _targets: {"member_datasource_id": "M1", "member_name": "测试"}
    )

    result = asyncio.run(object_projection.search_object_projection("Order"))
    assert result["objects"][0]["properties"]["discounted_amount"] == 8
    assert result["total"] == 1
    page_sql = next(sql for sql in calls if "COUNT(*)" not in sql)
    assert "`amount` * 0.8 AS `discounted_amount`" in page_sql
    assert "LEFT JOIN" not in page_sql


def test_projection_column_and_identifier_guards():
    from apps.ontology_app.services.ontology import object_projection

    with pytest.raises(ObjectProjectionError, match="没有可投影"):
        object_projection._projection_columns([], {}, {})
    with pytest.raises(ObjectProjectionError, match="跨表"):
        object_projection._projection_columns(
            [
                {"property_name": "a"},
                {"property_name": "b"},
            ],
            {"a": "A", "b": "B"},
            {
                "A": {"table": "t1", "column": "a"},
                "B": {"table": "t2", "column": "b"},
            },
        )
    with pytest.raises(ObjectProjectionError, match="标识属性"):
        object_projection._identifier_property([{"property_name": "a"}], {"a": "A"})
    with pytest.raises(ObjectProjectionError, match="标识属性"):
        object_projection._identifier_property(
            [{"property_name": "a", "is_identifier": True}, {"property_name": "b", "is_identifier": True}],
            {"a": "A", "b": "B"},
        )


def test_projection_entrypoints_reject_missing_object_type(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def no_detail(_name, **_kwargs):
        return None

    monkeypatch.setattr(object_projection.ontology_service, "get_object_type_async", no_detail)
    with pytest.raises(ObjectProjectionError, match="不存在"):
        asyncio.run(object_projection.search_object_projection("Ghost"))
    with pytest.raises(ObjectProjectionError, match="不存在"):
        asyncio.run(object_projection.aggregate_object_projection("Ghost"))
    with pytest.raises(ObjectProjectionError, match="不存在"):
        asyncio.run(object_projection.list_object_projection("Ghost"))


def test_projection_mapping_and_guard_branches():
    from apps.ontology_app.services.ontology import object_projection

    with pytest.raises(ObjectProjectionError, match="非法表/列"):
        object_projection._quote_identifier("bad;col")
    with pytest.raises(ObjectProjectionError, match="未绑定语义模型"):
        object_projection._mapping_for_projection({}, None)
    with pytest.raises(ObjectProjectionError, match="未绑定语义模型: cfg-x"):
        object_projection._mapping_for_projection({"mappings": [{"semantic_config_id": "cfg-a"}]}, "cfg-x")
    with pytest.raises(ObjectProjectionError, match="多个语义模型"):
        object_projection._mapping_for_projection(
            {"mappings": [{"semantic_config_id": "cfg-a"}, {"semantic_config_id": "cfg-b"}]}, None
        )
    with pytest.raises(ObjectProjectionError, match="关系属性未映射"):
        object_projection._mapping_for_property({"mappings": []}, "missing")
    assert object_projection._dimension_index({"dimensions": [None]}) == {}
    with pytest.raises(ObjectProjectionError, match="映射维度不存在"):
        object_projection._projection_columns([{"property_name": "a"}], {"a": "A"}, {})
    with pytest.raises(ObjectProjectionError, match="object_key"):
        object_projection.build_object_query(_detail(), _config(), object_key="")
    with pytest.raises(ObjectProjectionError, match="column_mappings"):
        object_projection.build_object_query(
            {"object_type_name": "Order", "mappings": [{"semantic_config_id": "x"}], "properties": []},
            _config(),
            object_key="1",
        )
    with pytest.raises(ObjectProjectionError, match="标识属性未映射"):
        object_projection._identifier_property([{"property_name": "a", "is_identifier": True}], {})


def test_resolve_derived_filter_sort_builds_join(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    async def relation(_derivation, **_kwargs):
        return {"relation_type_name": "order_belongs_to_customer"}

    def side(_derivation, _relation, _current_id):
        return {"direction": "to", "related_object_type": "Order", "current_property": "order_id"}

    async def context(_derivation, _side, **_kwargs):
        return {
            "table": "orders",
            "filter_column": "customer_id",
            "target_column": "amount",
            "column_mappings": {"order_id": "order_id", "amount": "amount", "customer_id": "customer_id"},
            "dimensions": {
                "order_id": {"table": "orders", "column": "order_id"},
                "amount": {"table": "orders", "column": "amount"},
                "customer_id": {"table": "orders", "column": "customer_id"},
            },
        }

    monkeypatch.setattr(object_projection, "_load_derived_relation", relation)
    monkeypatch.setattr(object_projection, "_derived_relation_side", side)
    monkeypatch.setattr(object_projection, "_derived_query_context", context)
    joins, expressions = asyncio.run(
        object_projection._resolve_derived_filter_sort_async(
            _derived_detail(),
            _config(),
            [{"property": "order_count", "operator": "gt", "value": "1"}],
            [],
            member_id="M1",
            user_id="",
            username="",
        )
    )
    assert "LEFT JOIN" in joins[0]
    assert "COUNT(*)" in joins[0]
    assert expressions == {"order_count": "COALESCE(`d0`.`value`, 0)"}

    monkeypatch.setattr(
        object_projection,
        "_derived_join_for_property",
        lambda *_args, **_kwargs: _async_pair(" SELECT 1", "`d0`.`x`"),
    )
    joins, expressions = asyncio.run(
        object_projection._resolve_derived_filter_sort_async(
            _derived_detail(), _config(), [], [{"property": "order_count"}], member_id="M1", user_id="", username=""
        )
    )
    assert joins == [" SELECT 1"]
    assert expressions == {"order_count": "`d0`.`x`"}


async def _async_pair(first, second):
    return first, second


def test_resolve_derived_filter_sort_edge_paths(monkeypatch):
    from apps.ontology_app.services.ontology import object_projection

    assert asyncio.run(
        object_projection._resolve_derived_filter_sort_async(
            _detail(), _config(), [], [], member_id="M1", user_id="", username=""
        )
    ) == ([], {})

    async def relation(_derivation, **_kwargs):
        return {"relation_type_name": "customer_has_orders"}

    def side(_derivation, _relation, _current_id):
        return {"direction": "from", "related_object_type": "Customer", "current_property": "customer_id"}

    async def context(_derivation, _side, **_kwargs):
        return {
            "table": "customers",
            "filter_column": "order_id",
            "target_column": "name",
            "column_mappings": {"name": "name", "order_id": "order_id"},
            "dimensions": {
                "name": {"table": "customers", "column": "name"},
                "order_id": {"table": "customers", "column": "order_id"},
            },
        }

    monkeypatch.setattr(object_projection, "_load_derived_relation", relation)
    monkeypatch.setattr(object_projection, "_derived_relation_side", side)
    monkeypatch.setattr(object_projection, "_derived_query_context", context)
    detail = _derived_detail()
    detail["properties"].insert(0, {"property_name": "customer_id"})
    detail["mappings"][0]["column_mappings"]["customer_id"] = "customer_id"
    config = _config()
    config["dimensions"].append({"name": "customer_id", "table": "orders", "column": "customer_id"})
    detail["properties"][-1]["derivation"] = {
        "kind": "select",
        "relation_type_name": "customer_has_orders",
        "target_property": "name",
    }
    joins, expressions = asyncio.run(
        object_projection._resolve_derived_filter_sort_async(
            detail,
            config,
            [{"property": "order_count", "operator": "eq", "value": "1"}],
            [],
            member_id="M1",
            user_id="",
            username="",
        )
    )
    assert "LEFT JOIN `customers` AS `d0`" in joins[0]
    assert "`d0`.`order_id` = `orders`.`customer_id`" in joins[0]
    assert expressions["order_count"] == "`d0`.`name`"


def test_resolve_derived_filter_sort_requires_mapping():
    from apps.ontology_app.services.ontology import object_projection

    detail = _derived_detail()
    detail["mappings"] = []
    with pytest.raises(ObjectProjectionError, match="未绑定语义模型"):
        asyncio.run(
            object_projection._resolve_derived_filter_sort_async(
                detail,
                _config(),
                [{"property": "order_count", "operator": "eq", "value": "1"}],
                [],
                member_id="M1",
                user_id="",
                username="",
            )
        )


def test_aggregate_and_related_query_guard_branches():
    with pytest.raises(ObjectProjectionError, match="聚合属性未映射"):
        build_object_aggregate_query(
            _detail(),
            _config(),
            metrics=[{"name": "sum", "operation": "sum", "property": "missing"}],
        )
    with pytest.raises(ObjectProjectionError, match="关系属性或标识属性缺少映射维度"):
        build_related_key_query(
            _detail(),
            {"dimensions": []},
            filter_property="order_id",
            filter_value="1",
        )


def test_mapping_for_projection_selects_explicit_config():
    from apps.ontology_app.services.ontology import object_projection

    selected = {"semantic_config_id": "cfg-a", "column_mappings": {"a": "A"}}
    assert (
        object_projection._mapping_for_projection({"mappings": [selected, {"semantic_config_id": "cfg-b"}]}, "cfg-a")
        == selected
    )


def test_where_tree_compiles_and_or_not_and_leaves():
    from apps.ontology_app.services.ontology import object_projection

    columns = {"amount": "amount", "order_id": "order_id"}
    where = {
        "operator": "and",
        "children": [
            {"operator": "eq", "property": "amount", "value": "10"},
            {"operator": "not", "children": [{"operator": "is_null", "property": "order_id"}]},
        ],
    }
    sql = object_projection._where_condition(where, columns, None, value_types={"amount": "Integer"})
    assert "`amount` = 10" in sql
    assert "NOT (`order_id` IS NULL)" in sql
    assert (
        object_projection._where_condition({"operator": "in", "property": "amount", "values": []}, columns, None)
        == "1 = 0"
    )
    assert object_projection._where_condition(None, columns, None) == ""


def test_where_tree_limits_and_errors():
    from apps.ontology_app.services.ontology import object_projection

    with pytest.raises(ObjectProjectionError, match="not 必须"):
        object_projection._where_condition({"operator": "not", "children": []}, {}, None)
    with pytest.raises(ObjectProjectionError, match="至少需要"):
        object_projection._where_condition({"operator": "and", "children": []}, {}, None)
    with pytest.raises(ObjectProjectionError, match="不支持"):
        object_projection._where_condition({"operator": "nope"}, {}, None)
    deep = {"operator": "eq", "property": "amount", "value": "1"}
    for _ in range(4):
        deep = {"operator": "not", "children": [deep]}
    with pytest.raises(ObjectProjectionError, match="嵌套"):
        object_projection._where_condition(deep, {"amount": "amount"}, None)
    many = {"operator": "and", "children": [{"operator": "eq", "property": "amount", "value": "1"}] * 51}
    with pytest.raises(ObjectProjectionError, match="节点"):
        object_projection._where_condition(many, {"amount": "amount"}, None)


def test_search_query_uses_where_and_derived_expression():
    query = build_object_search_query(
        _derived_detail(),
        _config(),
        where={"operator": "eq", "property": "order_count", "value": "1"},
        derived_joins=[" LEFT JOIN `orders` AS `d0` ON `d0`.`customer_id` = `orders`.`order_id`"],
        derived_expressions={"order_count": "`d0`.`value`"},
    )
    assert "`d0`.`value` = 1" in query["sql"]
    assert "COUNT(" not in query["sql"]
    assert "LEFT JOIN `orders` AS `d0`" in query["count_sql"]
    assert "`d0`.`value` = 1" in query["count_sql"]


def test_where_property_names_and_derived_target_guards():
    from apps.ontology_app.services.ontology import object_projection

    assert object_projection._where_property_names(None) == set()
    assert object_projection._where_property_names(
        {"operator": "and", "children": [{"operator": "eq", "property": "a"}, {"operator": "or"}]}
    ) == {"a"}
    assert object_projection._where_property_names({"operator": "eq", "property": ""}) == set()
    assert object_projection._derived_target_column({"target_property": "", "operator": "count"}, {}, {}, "t") == ""
    with pytest.raises(ObjectProjectionError, match="不在同一张表"):
        object_projection._derived_target_column(
            {"target_property": "name"},
            {"name": "Name"},
            {"Name": {"table": "other", "column": "name"}},
            "t",
        )


def test_projection_index_and_mapping_filter_branches():
    from apps.ontology_app.services.ontology import object_projection

    assert object_projection._dimension_index({"dimensions": [{}, {"name": ""}]}) == {}
    detail = {
        "mappings": [
            {"semantic_config_id": "a", "column_mappings": {"x": "X"}},
            {"semantic_config_id": "b", "column_mappings": {"x": "X"}},
        ]
    }
    assert object_projection._mapping_for_property(detail, "x", semantic_config_id="b")["semantic_config_id"] == "b"


def test_list_and_related_queries_require_column_mappings():
    from apps.ontology_app.services.ontology import object_projection

    with pytest.raises(ObjectProjectionError, match="column_mappings"):
        object_projection.build_object_list_query(
            {"object_type_name": "Order", "properties": [], "mappings": [{"semantic_config_id": "m"}]},
            _config(),
        )


def test_aggregate_query_supports_derived_metric_expression():
    query = build_object_aggregate_query(
        _detail(),
        _config(),
        group_by=["order_id"],
        metrics=[{"name": "sum_order_amount", "operation": "sum", "property": "order_amount"}],
        derived_joins=[" LEFT JOIN `orders` AS `d0` ON `d0`.`order_id` = `orders`.`order_id`"],
        derived_expressions={"order_amount": "`d0`.`amount`"},
    )
    assert "SUM(`d0`.`amount`) AS `sum_order_amount`" in query["sql"]
    assert "LEFT JOIN `orders` AS `d0`" in query["sql"]
