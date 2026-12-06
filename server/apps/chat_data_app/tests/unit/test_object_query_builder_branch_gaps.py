"""object_query_builder 纯函数分支：标识表校验、where 树、聚合与关系查询边界。"""

from __future__ import annotations

import pytest

from apps.chat_data_app.services.ontology import object_query_builder as b
from apps.chat_data_app.services.ontology.object_errors import ObjectProjectionError


def _detail() -> dict:
    return {
        "object_type_name": "Order",
        "properties": [
            {"property_name": "order_id", "is_identifier": True, "value_type": "String", "is_title": True},
            {"property_name": "amount", "is_identifier": False, "value_type": "Decimal"},
        ],
        "mappings": [{"semantic_config_id": "cfg", "column_mappings": {"order_id": "订单编号", "amount": "金额"}}],
    }


def _config() -> dict:
    return {
        "dimensions": [
            {"name": "订单编号", "table": "orders", "column": "order_id"},
            {"name": "金额", "table": "orders", "column": "amount"},
        ]
    }


def _mismatched_config() -> dict:
    return {
        "dimensions": [
            {"name": "订单编号", "table": "other", "column": "order_id"},
            {"name": "金额", "table": "orders", "column": "amount"},
        ]
    }


def test_mapping_for_property_skips_non_dict_column_mappings():
    detail = {
        "mappings": [
            {"semantic_config_id": "bad", "column_mappings": "broken"},
            {"semantic_config_id": "good", "column_mappings": {"order_id": "订单编号"}},
        ]
    }

    assert b._mapping_for_property(detail, "order_id")["semantic_config_id"] == "good"


def test_mapping_for_property_honors_semantic_config_filter():
    detail = {
        "mappings": [
            {"semantic_config_id": "a", "column_mappings": {"order_id": "A"}},
            {"semantic_config_id": "b", "column_mappings": {"order_id": "B"}},
        ]
    }

    assert b._mapping_for_property(detail, "order_id", "b")["column_mappings"]["order_id"] == "B"
    with pytest.raises(ObjectProjectionError, match="未映射到语义模型"):
        b._mapping_for_property(detail, "order_id", "c")


def test_build_object_query_rejects_identifier_table_mismatch(monkeypatch):
    monkeypatch.setattr(b, "_projection_columns", lambda *_args, **_kwargs: ("orders", [("order_id", "order_id")]))

    with pytest.raises(ObjectProjectionError, match="标识属性与普通属性不在同一张表"):
        b.build_object_query(_detail(), _mismatched_config(), object_key="K")


def test_build_object_list_query_rejects_identifier_table_mismatch(monkeypatch):
    monkeypatch.setattr(b, "_projection_columns", lambda *_args, **_kwargs: ("orders", [("order_id", "order_id")]))

    with pytest.raises(ObjectProjectionError, match="标识属性与普通属性不在同一张表"):
        b.build_object_list_query(_detail(), _mismatched_config())


def test_build_object_search_query_rejects_identifier_table_mismatch(monkeypatch):
    monkeypatch.setattr(b, "_projection_columns", lambda *_args, **_kwargs: ("orders", [("order_id", "order_id")]))

    with pytest.raises(ObjectProjectionError, match="标识属性与普通属性不在同一张表"):
        b.build_object_search_query(_detail(), _mismatched_config())


def test_build_object_aggregate_query_rejects_identifier_table_mismatch(monkeypatch):
    monkeypatch.setattr(b, "_projection_columns", lambda *_args, **_kwargs: ("orders", [("order_id", "order_id")]))

    with pytest.raises(ObjectProjectionError, match="标识属性与普通属性不在同一张表"):
        b.build_object_aggregate_query(
            _detail(),
            _mismatched_config(),
            metrics=[{"operation": "count"}],
        )


def test_in_filter_quotes_string_values_and_rejects_bad_numeric_literal():
    query = b.build_object_search_query(
        _detail(),
        _config(),
        filters=[{"property": "order_id", "operator": "in", "values": ["A1", "B2"]}],
    )
    assert "`order_id` IN ('A1', 'B2')" in query["sql"]

    with pytest.raises(ObjectProjectionError, match="数值属性过滤值非法"):
        b.build_object_search_query(
            _detail(),
            _config(),
            filters=[{"property": "amount", "operator": "eq", "value": "abc"}],
        )


def test_where_group_returns_empty_when_children_compile_to_nothing(monkeypatch):
    monkeypatch.setattr(b, "_where_condition", lambda *_args, **_kwargs: "")

    text = b._where_group_condition(
        "and",
        {"children": [{"operator": "eq", "property": "amount"}]},
        {"amount": "amount"},
        None,
        depth=0,
        counter=[0],
    )

    assert text == ""


def test_where_tree_depth_and_node_limits():
    deep: dict = {"operator": "eq", "property": "amount", "value": "1"}
    for _ in range(4):
        deep = {"operator": "and", "children": [deep]}

    with pytest.raises(ObjectProjectionError, match="嵌套不能超过"):
        b.build_object_search_query(_detail(), _config(), where=deep)

    flat = {"operator": "and", "children": [{"operator": "eq", "property": "amount", "value": "1"} for _ in range(60)]}
    with pytest.raises(ObjectProjectionError, match="节点不能超过"):
        b.build_object_search_query(_detail(), _config(), where=flat)


def test_where_not_requires_single_child():
    with pytest.raises(ObjectProjectionError, match="必须且只能有一个子条件"):
        b.build_object_search_query(
            _detail(),
            _config(),
            where={"operator": "not", "children": []},
        )


def test_validate_metric_alias_rejects_non_identifier():
    assert b._validate_metric_alias({"alias": "  "}) == ""
    with pytest.raises(ObjectProjectionError, match="别名不合法"):
        b._validate_metric_alias({"alias": "bad-alias"})


def test_aggregate_metric_key_variants():
    assert b.aggregate_metric_key({"operation": "count", "alias": "cnt"}) == "cnt"
    assert b.aggregate_metric_key({"operation": "count", "relation_type_name": "rel"}) == "count_rel"
    assert b.aggregate_metric_key({"operation": "count"}) == "count"
    assert b.aggregate_metric_key({"operation": "sum", "property": "amount"}) == "sum_amount"


def test_relation_metric_requires_pre_aggregation_expression():
    with pytest.raises(ObjectProjectionError, match="缺少预聚合表达式"):
        b._relation_metric_aggregate_expression("count", "count_rel", "rel", None)


def test_relation_metric_supports_count_sum_min_max_only():
    derived = {b.relation_metric_source_key("m"): "SUM(x)"}

    assert b._relation_metric_aggregate_expression("count", "m", "rel", derived)[0] == "SUM(COALESCE(SUM(x), 0))"
    assert b._relation_metric_aggregate_expression("sum", "m", "rel", derived)[0] == "SUM(COALESCE(SUM(x), 0))"
    assert b._relation_metric_aggregate_expression("min", "m", "rel", derived)[0] == "MIN(SUM(x))"
    assert b._relation_metric_aggregate_expression("max", "m", "rel", derived)[0] == "MAX(SUM(x))"

    with pytest.raises(ObjectProjectionError, match="暂不支持 avg"):
        b._relation_metric_aggregate_expression("avg", "m", "rel", derived)
    with pytest.raises(ObjectProjectionError, match="聚合操作不支持"):
        b._relation_metric_aggregate_expression("median", "m", "rel", derived)


def test_relation_metric_without_pre_aggregation_raises_through_builder():
    with pytest.raises(ObjectProjectionError, match="缺少预聚合表达式"):
        b.build_object_aggregate_query(
            _detail(),
            _config(),
            metrics=[{"operation": "count", "relation_type_name": "rel"}],
        )


def test_aggregate_metric_helper_returns_aliased_expression():
    expression, key = b._aggregate_metric(
        {"operation": "max", "property": "amount"},
        {"amount": "amount"},
        {"amount": "Decimal"},
    )

    assert expression == "MAX(`amount`) AS `max_amount`"
    assert key == "max_amount"


def test_aggregate_metric_rejects_unsupported_operation_and_alias():
    with pytest.raises(ObjectProjectionError, match="不支持的聚合操作"):
        b.build_object_aggregate_query(
            _detail(),
            _config(),
            metrics=[{"operation": "median", "property": "amount"}],
        )
    with pytest.raises(ObjectProjectionError, match="别名不合法"):
        b.build_object_aggregate_query(
            _detail(),
            _config(),
            metrics=[{"operation": "count", "alias": "bad alias"}],
        )


def test_aggregate_numeric_operation_requires_numeric_property():
    detail = _detail()
    detail["properties"][1]["value_type"] = "String"

    with pytest.raises(ObjectProjectionError, match="仅支持数值属性"):
        b.build_object_aggregate_query(detail, _config(), metrics=[{"operation": "sum", "property": "amount"}])


def test_aggregate_order_having_accepts_group_and_metric_fields():
    query = b.build_object_aggregate_query(
        _detail(),
        _config(),
        group_by=["order_id"],
        metrics=[{"operation": "count"}],
        order_by=[{"field": "order_id", "direction": "desc"}, {"field": "count", "direction": "asc"}],
        having=[{"field": "count", "operator": "gt", "value": "2"}],
    )

    assert "ORDER BY `order_id` DESC, COUNT(*) ASC" in query["sql"]
    assert "HAVING COUNT(*) > 2.0" in query["sql"]


def test_aggregate_field_sql_requires_known_field():
    assert b._aggregate_field_sql("count", [], {}, {"count": "COUNT(*)"}) == "COUNT(*)"

    with pytest.raises(ObjectProjectionError, match="排序/过滤字段未定义"):
        b._aggregate_field_sql("missing", [], {}, {"count": "COUNT(*)"})


def test_having_number_literal_rejects_non_finite_and_non_numeric():
    assert b._aggregate_number_literal("3.5") == "3.5"

    with pytest.raises(ObjectProjectionError, match="只支持数值比较"):
        b._aggregate_number_literal("abc")
    with pytest.raises(ObjectProjectionError, match="只支持有限数值"):
        b._aggregate_number_literal("nan")
    with pytest.raises(ObjectProjectionError, match="只支持有限数值"):
        b._aggregate_number_literal("inf")


def test_having_rejects_unsupported_operator():
    with pytest.raises(ObjectProjectionError, match="不支持的 HAVING 操作符"):
        b.build_object_aggregate_query(
            _detail(),
            _config(),
            metrics=[{"operation": "count"}],
            having=[{"field": "count", "operator": "like", "value": "1"}],
        )


def test_aggregate_requires_at_least_one_metric():
    with pytest.raises(ObjectProjectionError, match="至少需要一个聚合指标"):
        b.build_object_aggregate_query(_detail(), _config(), metrics=[])


def test_aggregate_rejects_unmapped_group_property():
    with pytest.raises(ObjectProjectionError, match="分组属性未映射"):
        b.build_object_aggregate_query(
            _detail(),
            _config(),
            group_by=["missing"],
            metrics=[{"operation": "count"}],
        )


def test_aggregate_rejects_duplicate_metric_keys():
    with pytest.raises(ObjectProjectionError, match="聚合指标字段名重复"):
        b.build_object_aggregate_query(
            _detail(),
            _config(),
            metrics=[{"operation": "count"}, {"operation": "count"}],
        )


def test_related_key_query_requires_column_mappings(monkeypatch):
    monkeypatch.setattr(b, "_mapping_for_property", lambda *_args, **_kwargs: {"column_mappings": None})

    with pytest.raises(ObjectProjectionError, match="对象映射缺少 column_mappings"):
        b.build_related_key_query(
            _detail(),
            _config(),
            filter_property="order_id",
            filter_value="K",
        )


def test_related_key_query_requires_mapped_dimensions():
    detail = _detail()
    detail["mappings"][0]["column_mappings"]["order_id"] = "不存在的维度"

    with pytest.raises(ObjectProjectionError, match="缺少映射维度"):
        b.build_related_key_query(detail, _config(), filter_property="order_id", filter_value="K")


def test_related_key_query_adds_title_and_guards_cross_table():
    query = b.build_related_key_query(_detail(), _config(), filter_property="order_id", filter_value="A'1")

    assert "AS `related_key`" in query["sql"]
    assert "AS `related_title`" in query["sql"]
    assert "A\\'1" in query["sql"]
    assert query["title_property"] == "order_id"

    detail = _detail()
    detail["properties"][0]["is_title"] = False
    detail["properties"].append({"property_name": "title", "is_title": True})
    detail["mappings"][0]["column_mappings"]["title"] = "其他表标题"
    config = _config()
    config["dimensions"].append({"name": "其他表标题", "table": "other", "column": "title"})
    guarded = b.build_related_key_query(detail, config, filter_property="order_id", filter_value="K")
    assert "related_title" not in guarded["sql"]


def test_derived_property_rejected_in_aggregate_and_related_query():
    detail = _detail()
    detail["properties"].append({"property_name": "derived", "derivation": {"kind": "expression"}})

    with pytest.raises(ObjectProjectionError, match="派生属性不支持聚合分组/过滤"):
        b.build_object_aggregate_query(
            detail,
            _config(),
            group_by=["derived"],
            metrics=[{"operation": "count"}],
        )

    with pytest.raises(ObjectProjectionError, match="派生属性不支持关联查询"):
        b.build_related_key_query(detail, _config(), filter_property="derived", filter_value="K")


def test_object_key_length_and_empty_checks():
    with pytest.raises(ObjectProjectionError, match="object_key 不能为空"):
        b.build_object_query(_detail(), _config(), object_key="  ")
    with pytest.raises(ObjectProjectionError, match="object_key 不能为空"):
        b.build_object_query(_detail(), _config(), object_key="x" * 513)
