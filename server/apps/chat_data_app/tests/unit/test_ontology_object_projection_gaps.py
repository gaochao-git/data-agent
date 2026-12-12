"""对象实例投影：分层辅助函数与降级路径分支单测（补齐主文件未覆盖分支）。"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime

import pytest

from apps.chat_data_app.services.ontology import object_projection as op
from apps.chat_data_app.services.ontology.access_context import OntologyAccessContext
from apps.chat_data_app.services.ontology.object_projection import ObjectProjectionError


@pytest.fixture(autouse=True)
def _ontology_mode(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "ontology")


def _binding(**overrides):
    binding = {
        "datasource_group_id": "g1",
        "physical_table": "orders",
        "source_kind": "table",
        "column_mappings": {"order_id": "订单编号", "amount": "金额"},
    }
    binding.update(overrides)
    return binding


def _detail(**overrides):
    detail = {
        "id": 1,
        "object_type_name": "Order",
        "write_mode": "read_only",
        "properties": [
            {"property_name": "order_id", "is_identifier": True, "value_type": "String"},
            {"property_name": "amount", "value_type": "Decimal"},
        ],
        "mappings": [
            {"semantic_config_id": "physical_table", "column_mappings": {"order_id": "订单编号", "amount": "金额"}}
        ],
        "source_binding": _binding(),
    }
    detail.update(overrides)
    return detail


def _config():
    return {
        "dimensions": [
            {"name": "订单编号", "table": "orders", "column": "订单编号"},
            {"name": "金额", "table": "orders", "column": "金额"},
            {"name": "状态", "table": "orders", "column": "状态"},
        ]
    }


class _FakeManager:
    def __init__(self, targets):
        self.targets = targets
        self.calls = []

    async def list_authorized_execution_targets_async(self, group_id, *, user_id=None, username=None):
        self.calls.append((group_id, user_id, username))
        return [dict(item) for item in self.targets]


def test_parse_and_qualify_object_key():
    assert op._parse_object_key("m1:Order:ORD1", "Order") == ("m1", "ORD1")
    assert op._parse_object_key("Order:ORD1", "Order") == ("", "ORD1")
    assert op._parse_object_key("raw-key", "Order") == ("", "raw-key")
    assert op._parse_object_key("Order:a:b", "Order") == ("", "a:b")
    assert op._qualified_object_key("", "Order", "K") == "Order:K"
    assert op._qualified_object_key("m1", "Order", "K") == "m1:Order:K"


def test_append_link_warning_ignores_none():
    warnings: list[str] = []
    op._append_link_warning(warnings, "a")
    op._append_link_warning(None, "b")
    assert warnings == ["a"]


def test_assemble_object_optional_sections():
    query = {"object_type": "Order", "object_key": "K", "properties": ["order_id", "amount"]}
    row = {"order_id": "K", "amount": "1", "ignored": "x"}
    payload = op._assemble_object(
        _detail(),
        query,
        row,
        {"rel": [{"relation": "rel"}]},
        {"member_datasource_id": "m1", "member_name": "M1"},
        derived_values={"total": 2},
        links_meta={"relation_count": 1},
        warnings=["w"],
    )
    assert payload["object_key"] == "m1:Order:K"
    assert payload["properties"] == {"order_id": "K", "amount": "1", "total": 2}
    assert payload["links_meta"] == {"relation_count": 1}
    assert payload["warnings"] == ["w"]
    bare = op._assemble_object(_detail(), query, row, {})
    assert "links_meta" not in bare and "warnings" not in bare


def test_build_links_meta_flags_overflow():
    meta = op._build_links_meta(relation_count=op._MAX_RELATIONS + 1)
    assert meta["has_more_relations"] is True
    assert meta["relations"] == {}


def test_select_execution_target_filters_and_raises():
    targets = [{"member_datasource_id": "m1"}, {"id": "m2", "member_datasource_id": ""}]
    assert op._select_execution_target(targets, [" ", "m2"])["id"] == "m2"
    assert op._select_execution_target(targets, None)["member_datasource_id"] == "m1"
    with pytest.raises(ObjectProjectionError, match="没有可用的成员数据源"):
        op._select_execution_target(targets, ["absent"])


def test_source_dimensions_skips_empty_and_requires_mapping():
    dimensions, mappings = op._source_dimensions({"column_mappings": {"order_id": "订单编号", "amount": ""}}, "orders")
    assert dimensions == [{"name": "订单编号", "table": "orders", "column": "订单编号"}]
    assert mappings == {"order_id": "订单编号"}
    with pytest.raises(ObjectProjectionError, match="没有有效物理列映射"):
        op._source_dimensions({"column_mappings": {"amount": " "}}, "orders")


def test_source_mapping_context_guards(monkeypatch):
    with pytest.raises(ObjectProjectionError, match="未配置数据源绑定"):
        asyncio.run(op._source_mapping_context({"source_binding": "bad"}, None))

    with pytest.raises(ObjectProjectionError, match="缺少 datasource_group_id"):
        asyncio.run(op._source_mapping_context({"source_binding": {"datasource_group_id": "g1"}}, None))

    access = OntologyAccessContext(datasource_group_id="g2")
    with pytest.raises(ObjectProjectionError, match="不属于当前会话数据源组"):
        asyncio.run(
            op._source_mapping_context(
                {"source_binding": _binding()},
                None,
                access=access,
            )
        )

    async def missing_table(_group_id, _table):
        return None

    monkeypatch.setattr(op, "get_group_table_async", missing_table)
    with pytest.raises(ObjectProjectionError, match="物理表或 View 不存在"):
        asyncio.run(op._source_mapping_context({"source_binding": _binding()}, None))

    async def mismatched_table(_group_id, _table):
        return {"source_kind": "view"}

    monkeypatch.setattr(op, "get_group_table_async", mismatched_table)
    with pytest.raises(ObjectProjectionError, match="来源类型"):
        asyncio.run(op._source_mapping_context({"source_binding": _binding()}, None))


def test_source_mapping_context_success(monkeypatch):
    async def fake_table(_group_id, _table):
        return {"source_kind": "table"}

    manager = _FakeManager([{"member_datasource_id": "m1", "name": "M1"}])
    monkeypatch.setattr(op, "get_group_table_async", fake_table)
    monkeypatch.setattr(op, "get_datasource_manager", lambda: manager)
    config, query_detail, targets, group_id = asyncio.run(
        op._source_mapping_context(
            {"source_binding": _binding()},
            ["m1"],
            access=OntologyAccessContext(user_id="u1", username="U"),
        )
    )
    assert group_id == "g1"
    assert config == {
        "dimensions": [
            {"name": "订单编号", "table": "orders", "column": "订单编号"},
            {"name": "金额", "table": "orders", "column": "金额"},
        ]
    }
    assert query_detail["mappings"] == [
        {"semantic_config_id": "physical_table", "column_mappings": {"order_id": "订单编号", "amount": "金额"}}
    ]
    assert targets[0]["member_datasource_id"] == "m1"
    assert manager.calls == [("g1", "u1", "U")]


def test_ensure_object_type_in_group_variants(monkeypatch):
    asyncio.run(op.ensure_object_type_in_datasource_group("Order", " "))

    async def missing(_name, **_kwargs):
        return None

    monkeypatch.setattr(op.ontology_service, "get_object_type_async", missing)
    with pytest.raises(ObjectProjectionError, match="不存在"):
        asyncio.run(op.ensure_object_type_in_datasource_group("Order", "g1"))

    async def action_created(_name, **_kwargs):
        return {"write_mode": "action_created"}

    monkeypatch.setattr(op.ontology_service, "get_object_type_async", action_created)
    asyncio.run(op.ensure_object_type_in_datasource_group("Order", "g1"))

    async def no_binding(_name, **_kwargs):
        return {"write_mode": "read_only"}

    monkeypatch.setattr(op.ontology_service, "get_object_type_async", no_binding)
    with pytest.raises(ObjectProjectionError, match="未配置数据源绑定"):
        asyncio.run(op.ensure_object_type_in_datasource_group("Order", "g1"))

    async def other_group(_name, **_kwargs):
        return {"source_binding": _binding(datasource_group_id="g2")}

    monkeypatch.setattr(op.ontology_service, "get_object_type_async", other_group)
    with pytest.raises(ObjectProjectionError, match="不属于当前会话数据源组"):
        asyncio.run(op.ensure_object_type_in_datasource_group("Order", "g1"))


def test_projection_context_requires_source_binding():
    with pytest.raises(ObjectProjectionError, match="未配置数据源绑定"):
        asyncio.run(op._projection_context({"id": 1}, semantic_config_id=None, member_datasource_ids=None))


def test_member_scope_empty_targets():
    assert op._member_scope([]) == {"member_datasource_id": "", "member_name": "执行对象0"}


def test_relation_side_variants():
    relation = {
        "from_object_type_id": 1,
        "to_object_type_id": 2,
        "from_columns": ["order_id"],
        "to_columns": ["order_id"],
        "from_object_type_name": "Order",
        "to_object_type_name": "Customer",
    }
    assert op._relation_side(relation, 3) is None
    assert op._relation_side({**relation, "to_object_type_id": 1}, 1) is None
    assert op._relation_side({**relation, "from_columns": ["a", "b"]}, 1) is None
    from_side = op._relation_side(relation, 1)
    assert from_side == {
        "direction": "from",
        "current_property": "order_id",
        "related_filter_property": "order_id",
        "related_object_type": "Customer",
    }
    to_side = op._relation_side(relation, 2)
    assert to_side["direction"] == "to"
    assert to_side["related_object_type"] == "Order"


def test_coerce_timestamp_variants():
    assert op._coerce_timestamp(None) is None
    assert op._coerce_timestamp("") is None
    aware = datetime(2024, 1, 3, tzinfo=UTC)
    assert op._coerce_timestamp(aware) == datetime(2024, 1, 3)
    assert op._coerce_timestamp(date(2024, 1, 2)) == datetime(2024, 1, 2)
    assert op._coerce_timestamp("2024-01-03T04:05:06Z") == datetime(2024, 1, 3, 4, 5, 6)
    assert op._coerce_timestamp("2024-01-03 04:05") == datetime(2024, 1, 3, 4, 5)
    assert op._coerce_timestamp("2024-01-03") == datetime(2024, 1, 3)
    assert op._coerce_timestamp("2024-01-03 04:05:06.123456") == datetime(2024, 1, 3, 4, 5, 6, 123456)
    assert op._coerce_timestamp("not-a-time") is None


def test_merge_conflict_values_default_and_recent():
    assert op._merge_conflict_values({}, {"amount": "1"}, {"amount": {"value": "2"}}) == {"amount": "2"}
    detail = {"conflict_resolution": "apply_most_recent_value", "conflict_timestamp_property": "updated_at"}
    source = {"amount": "1", "updated_at": "2024-02-01 00:00:00"}
    edits = {
        "amount": {"value": "2", "applied_at": "2024-03-01 00:00:00"},
        "note": {"value": "n"},
        "edit_only": {"value": "e", "applied_at": "2000-01-01"},
    }
    merged = op._merge_conflict_values(detail, source, edits)
    assert merged["amount"] == "2"
    assert merged["note"] == "n"
    assert merged["edit_only"] == "e"

    older = {"amount": {"value": "2", "applied_at": "2024-01-01 00:00:00"}}
    assert op._merge_conflict_values(detail, source, older)["amount"] == "1"
    no_source_ts = op._merge_conflict_values(detail, {"amount": "1"}, older)
    assert no_source_ts["amount"] == "2"
    no_applied = op._merge_conflict_values(detail, source, {"amount": {"value": "9"}})
    assert no_applied["amount"] == "9"


def test_merge_object_edits_short_circuits(monkeypatch):
    monkeypatch.delenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED", raising=False)
    assert asyncio.run(op._merge_object_edits(_detail(), "k", {"a": 1})) == {"a": 1}

    monkeypatch.setenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED", "1")
    assert asyncio.run(op._merge_object_edits(_detail(id=0), "k", {"a": 1})) == {"a": 1}

    class EmptyDao:
        async def latest_object_edits_async(self, *_args, **_kwargs):
            return {}

    monkeypatch.setattr(op, "OntologyActionExecutionDao", EmptyDao)
    assert asyncio.run(op._merge_object_edits(_detail(), "k", {"a": 1})) == {"a": 1}

    class EditsDao:
        async def latest_object_edits_async(self, *_args, **_kwargs):
            return {"a": {"value": 2}}

    monkeypatch.setattr(op, "OntologyActionExecutionDao", EditsDao)
    action_detail = _detail(write_mode="action_created")
    assert asyncio.run(op._merge_object_edits(action_detail, "k", {"a": 1})) == {"a": 2}
    assert asyncio.run(op._merge_object_edits(_detail(), "k", {"a": 1})) == {"a": 2}


def test_resolve_read_object_key_variants():
    assert op._resolve_read_object_key("Order", "m1:Order:K", ["m1"]) == ("m1", "K", ["m1"])
    assert op._resolve_read_object_key("Order", "Order:K", None) == ("", "K", None)
    with pytest.raises(ObjectProjectionError, match="不一致"):
        op._resolve_read_object_key("Order", "m1:Order:K", ["m2"])


def test_identifier_property_name_of():
    detail = {"properties": ["bad", {"property_name": "order_id", "is_identifier": True}]}
    assert op._identifier_property_name_of(detail) == "order_id"
    assert op._identifier_property_name_of({"properties": None}) == ""


def test_visible_object_generation_paths(monkeypatch):
    monkeypatch.delenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED", raising=False)
    assert asyncio.run(op._visible_object_generation(_detail(), "Order", "K", "Order:K")) == 1

    monkeypatch.setenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED", "1")
    assert asyncio.run(op._visible_object_generation(_detail(id=0), "Order", "K", "Order:K")) == 1

    async def active(_type_id, _key):
        return {"generation": 3, "lifecycle_status": op.ACTIVE}

    monkeypatch.setattr(op, "_object_instance_state_async", active)
    assert asyncio.run(op._visible_object_generation(_detail(), "Order", "K", "Order:K")) == 3

    async def deleted(_type_id, _key):
        return {"generation": 1, "lifecycle_status": "deleted"}

    monkeypatch.setattr(op, "_object_instance_state_async", deleted)
    with pytest.raises(ObjectProjectionError, match="对象不存在"):
        asyncio.run(op._visible_object_generation(_detail(), "Order", "K", "Order:K"))


def test_object_instance_state_defaults(monkeypatch):
    class Dao:
        async def get_instance_async(self, *_args):
            return None

    monkeypatch.setattr(op, "OntologyObjectInstanceDao", Dao)
    assert asyncio.run(op._object_instance_state_async(1, "k")) == {
        "generation": 1,
        "lifecycle_status": op.ACTIVE,
        "last_execution_id": 0,
    }


def test_read_action_object_paths(monkeypatch):
    class MissingDao:
        async def get_object_async(self, *_args):
            return None

    monkeypatch.delenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED", raising=False)
    monkeypatch.setattr(op, "OntologyActionObjectDao", MissingDao)
    with pytest.raises(ObjectProjectionError, match="对象不存在"):
        asyncio.run(op._read_action_object(_detail(write_mode="action_created"), "m1:Case:K"))

    class FoundDao:
        async def get_object_async(self, object_type_id, key):
            assert (object_type_id, key) == (1, "K")
            return {"properties": {"status": "open"}, "create_by": "u1", "create_time": "2024-01-01"}

    monkeypatch.setattr(op, "OntologyActionObjectDao", FoundDao)
    payload = asyncio.run(op._read_action_object(_detail(write_mode="action_created"), "Order:K"))
    assert payload["object_key"] == "Order:K"
    assert payload["properties"] == {"status": "open"}
    assert payload["title_property"] == "order_id"
    assert payload["created_by"] == "u1"


def test_read_action_object_checks_instance_when_action_enabled(monkeypatch):
    class FoundDao:
        async def get_object_async(self, *_args):
            return {"properties": {}}

    async def deleted(_type_id, _key):
        return {"lifecycle_status": "deleted"}

    monkeypatch.setenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED", "1")
    monkeypatch.setattr(op, "OntologyActionObjectDao", FoundDao)
    monkeypatch.setattr(op, "_object_instance_state_async", deleted)
    with pytest.raises(ObjectProjectionError, match="对象不存在"):
        asyncio.run(op._read_action_object(_detail(write_mode="action_created"), "Order:K"))


def test_search_action_objects_variants(monkeypatch):
    class Dao:
        async def list_objects_async(self, type_id, *, keyword, limit, offset):
            assert (type_id, keyword, limit, offset) == (1, "kw", 5, 1)
            return [{"object_key": "k1", "properties": {"a": 1}}, {"object_key": "k2"}], 10

    monkeypatch.setattr(op, "OntologyActionObjectDao", Dao)
    detail = _detail(write_mode="action_created")
    payload = asyncio.run(op._search_action_objects(detail, keyword="kw", limit=5, offset=1))
    assert payload["has_more"] is True
    assert payload["total"] == 10
    assert payload["objects"][0]["object_type"] == "Order"
    assert payload["limit"] == 5
    with pytest.raises(ObjectProjectionError, match="暂不支持属性过滤"):
        asyncio.run(op._search_action_objects(detail, where={"operator": "eq"}))


def test_derived_value_sql_variants():
    assert op._build_derived_value_sql("t", "fk", "1", operator="count") == (
        "SELECT COUNT(*) AS `derived_value` FROM `t` WHERE `fk` = '1'"
    )
    distinct = op._build_derived_value_sql("t", "fk", "1", operator="count_distinct", target_column="v")
    assert "COUNT(DISTINCT `v`)" in distinct
    summed = op._build_derived_value_sql(
        "t", "fk", "1", operator="sum", target_column="v", numeric=True, extra_where="`x` = '2'"
    )
    assert "CAST(`v` AS DECIMAL(38,6))" in summed
    assert "AND `x` = '2'" in summed
    plain = op._build_derived_value_sql("t", "fk", "1", target_column="v")
    assert plain.endswith(" LIMIT 1")


def test_derived_aggregate_expression_numeric_flag():
    assert op._derived_aggregate_expression("sum", "v", numeric=True).startswith("SUM(CAST(")
    assert op._derived_aggregate_expression("max", "v", numeric=False) == "MAX(`v`)"


def test_derived_extra_where_variants():
    dimensions = {
        "order_id": {"table": "orders", "column": "order_id"},
        "status": {"table": "orders", "column": "status"},
        "other": {"table": "other", "column": "c"},
        "order_date": {"table": "orders", "column": "order_date"},
    }
    mappings = {"order_id": "order_id", "status": "status", "other": "other", "order_date": "order_date"}
    sql = op._derived_extra_where(
        {
            "filters": [{"property": "status", "operator": "eq", "value": "paid"}],
            "period": {"time_property": "order_date", "days": 30},
        },
        mappings,
        dimensions,
        "orders",
    )
    assert "`status` = 'paid'" in sql
    assert "`order_date` >=" in sql
    with pytest.raises(ObjectProjectionError, match="操作符不支持"):
        op._derived_extra_where(
            {"filters": [{"property": "status", "operator": "like"}]}, mappings, dimensions, "orders"
        )
    with pytest.raises(ObjectProjectionError, match="过滤属性与关联表不一致"):
        op._derived_extra_where({"filters": [{"property": "other", "operator": "eq"}]}, mappings, dimensions, "orders")
    with pytest.raises(ObjectProjectionError, match="时间窗属性与关联表不一致"):
        op._derived_extra_where({"period": {"time_property": "other"}}, mappings, dimensions, "orders")
    assert op._derived_extra_where({}, mappings, dimensions, "orders") == ""


def test_derived_physical_column_missing():
    with pytest.raises(ObjectProjectionError, match="无法解析物理列"):
        op._derived_physical_column("missing", {}, {})
    assert op._derived_physical_column("order_id", {"order_id": "订单编号"}, _dim_index()) == (
        "orders",
        "订单编号",
    )


def _dim_index():
    return {"订单编号": {"table": "orders", "column": "订单编号"}}


def test_expression_derived_expressions_variants():
    assert op._expression_derived_expressions({"properties": []}, _config()) == {}
    detail = _detail(
        properties=[
            {"property_name": "amount", "value_type": "Decimal"},
            {
                "property_name": "total",
                "derivation": {"kind": "expression", "expression": "amount + 1"},
            },
        ],
        mappings=[{"semantic_config_id": "physical_table", "column_mappings": {"amount": "金额"}}],
    )
    assert op._expression_derived_expressions(detail, _config()) == {"total": "`金额` + 1"}

    bad_mapping = _detail(
        properties=[{"property_name": "total", "derivation": {"kind": "expression", "expression": "amount + 1"}}],
        mappings=[{"semantic_config_id": "physical_table", "column_mappings": "x"}],
    )
    with pytest.raises(ObjectProjectionError, match="column_mappings|可投影"):
        op._expression_derived_expressions(bad_mapping, _config())

    bad_expr = _detail(
        properties=[
            {"property_name": "amount", "value_type": "Decimal"},
            {"property_name": "total", "derivation": {"kind": "expression", "expression": "?"}},
        ],
        mappings=[{"semantic_config_id": "physical_table", "column_mappings": {"amount": "金额"}}],
    )
    with pytest.raises(ObjectProjectionError, match="表达式编译失败"):
        op._expression_derived_expressions(bad_expr, _config())


def test_requested_relation_derived_names_variants():
    detail = {
        "properties": [
            {"property_name": "expr", "derivation": {"kind": "expression"}},
            {"property_name": "rel", "derivation": {"kind": "aggregate"}},
        ]
    }
    assert op._requested_relation_derived_names(detail, None) == set()
    assert op._requested_relation_derived_names(detail, ["expr", "rel"]) == {"rel"}
    with pytest.raises(ObjectProjectionError, match="最多 20 个"):
        op._requested_relation_derived_names(detail, [f"p{i}" for i in range(21)])
    with pytest.raises(ObjectProjectionError, match="不存在或不是派生属性"):
        op._requested_relation_derived_names(detail, ["missing"])


def test_derived_property_values_without_derivations():
    detail = {"properties": [{"property_name": "a"}, "bad"]}
    assert asyncio.run(op._derived_property_values(detail, {}, member_id="m1", user_id="u", username="U")) == {}


def test_derived_property_values_collects_errors(monkeypatch):
    async def fake_compute(prop, *_args, **_kwargs):
        if prop["property_name"] == "bad":
            raise RuntimeError("boom")
        return 42

    monkeypatch.setattr(op, "_compute_derived_value", fake_compute)
    detail = {
        "properties": [
            {"property_name": "good", "derivation": {"kind": "aggregate", "relation_type_name": "r"}},
            {"property_name": "bad", "derivation": {"kind": "aggregate", "relation_type_name": "r"}},
        ]
    }
    values = asyncio.run(op._derived_property_values(detail, {}, member_id="m1", user_id="u", username="U"))
    assert values == {"good": 42, "bad": None}


def test_derived_relation_side_guards():
    relation = {
        "from_object_type_id": 1,
        "to_object_type_id": 2,
        "from_columns": ["a"],
        "to_columns": ["b"],
    }
    with pytest.raises(ObjectProjectionError, match="单列关联"):
        op._derived_relation_side({"kind": "select"}, {**relation, "from_object_type_id": 2}, 1)
    with pytest.raises(ObjectProjectionError, match="聚合派生属性"):
        op._derived_relation_side({"kind": "aggregate"}, relation, 1)
    with pytest.raises(ObjectProjectionError, match="选取派生属性"):
        op._derived_relation_side({"kind": "select"}, relation, 2)
    assert op._derived_relation_side({"kind": "select"}, relation, 1)["direction"] == "from"


def test_where_property_names_tree():
    assert op._where_property_names(None) == set()
    where = {
        "operator": "and",
        "children": [
            {"operator": "eq", "property": "a"},
            {"operator": "not", "children": [{"property": "b"}]},
            {"operator": "eq"},
        ],
    }
    assert op._where_property_names(where) == {"a", "b"}


def test_relation_metric_derivation_guards():
    with pytest.raises(ObjectProjectionError, match="暂不支持 avg"):
        op._relation_metric_derivation({"operation": "avg", "relation_type_name": "r"})
    with pytest.raises(ObjectProjectionError, match="操作不支持"):
        op._relation_metric_derivation({"operation": "median", "relation_type_name": "r"})
    with pytest.raises(ObjectProjectionError, match="count 不接收 property"):
        op._relation_metric_derivation({"operation": "count", "property": "p"})
    with pytest.raises(ObjectProjectionError, match="必须提供 property"):
        op._relation_metric_derivation({"operation": "sum"})
    assert op._relation_metric_derivation({"operation": "sum", "property": "amount", "relation_type_name": "r"}) == {
        "kind": "aggregate",
        "relation_type_name": "r",
        "operator": "sum",
        "target_property": "amount",
    }


def test_relation_metric_property_guards():
    assert op._relation_metric_property({"operation": "count", "alias": "c"}, {})["value_type"] == "Integer"
    with pytest.raises(ObjectProjectionError, match="目标属性不存在"):
        op._relation_metric_property({"operation": "sum", "property": "missing"}, {"properties": {}})
    with pytest.raises(ObjectProjectionError, match="不能是派生属性"):
        op._relation_metric_property(
            {"operation": "sum", "property": "p"}, {"properties": {"p": {"derivation": {"kind": "select"}}}}
        )
    with pytest.raises(ObjectProjectionError, match="仅支持数值属性"):
        op._relation_metric_property(
            {"operation": "sum", "property": "p"}, {"properties": {"p": {"value_type": "String"}}}
        )
    prop = op._relation_metric_property(
        {"operation": "sum", "property": "p", "alias": "s", "relation_type_name": "r"},
        {"properties": {"p": {"value_type": "Decimal"}}},
    )
    assert prop["property_name"] == "s"
    assert prop["derivation"]["operator"] == "sum"


def test_derived_target_column_variants():
    dimensions = _dim_index()
    assert op._derived_target_column({}, {}, dimensions, "orders") == ""
    with pytest.raises(ObjectProjectionError, match="不在同一张表"):
        op._derived_target_column(
            {"target_property": "order_id"},
            {"order_id": "订单编号"},
            {"订单编号": {"table": "other", "column": "订单编号"}},
            "orders",
        )
    assert (
        op._derived_target_column({"target_property": "order_id"}, {"order_id": "订单编号"}, dimensions, "orders")
        == "订单编号"
    )


def test_assemble_list_item_uses_scope_and_derived():
    query = {
        "object_type": "Order",
        "identifier_property": "order_id",
        "properties": ["order_id", "amount"],
    }
    item = op._assemble_list_item(query, {"order_id": "K", "amount": "1"}, {"member_datasource_id": "m1"}, {"x": 2})
    assert item["object_key"] == "m1:Order:K"
    assert item["properties"] == {"order_id": "K", "amount": "1", "x": 2}


def test_member_result_builders():
    search = op._search_member_result(
        {
            "properties": ["order_id", "amount"],
            "objects": [{"object_key": "k", "properties": {"order_id": "k"}}, "bad"],
            "member_name": "M1",
            "sql": "select 1",
            "total": 5,
            "has_more": 1,
            "limit": 10,
            "offset": 0,
            "execution_time_ms": 3,
        },
        "fallback",
    )
    assert search["member_datasource_id"] == "fallback"
    assert search["columns"] == ["object_key", "order_id", "amount"]
    assert search["data"] == [{"object_key": "k", "order_id": "k"}]
    assert search["total_count"] == 1
    assert search["total_matched"] == 5
    failed = op._failed_member_result("m1", "boom")
    assert failed["status"] == "failed" and failed["error"] == "boom"
    aggregate = op._aggregate_member_result(
        {
            "group_by": ["g"],
            "metric_keys": ["c"],
            "groups": [{"keys": {"g": "x"}, "metrics": {"c": 1}}, "bad"],
            "sql": "select 1",
        },
        "m1",
    )
    assert aggregate["columns"] == ["g", "c"]
    assert aggregate["data"] == [{"g": "x", "c": 1}]


def test_run_member_projections_collects_failures():
    async def loader(member_id):
        if member_id == "missing":
            raise ObjectProjectionError("no member")
        if member_id == "boom":
            raise RuntimeError("unexpected")
        return {"member_datasource_id": member_id, "status": "succeeded"}

    results = asyncio.run(op._run_member_projections(["ok", "missing", "boom"], loader))
    assert [item["member_datasource_id"] for item in results] == ["ok", "missing", "boom"]
    assert results[0]["status"] == "succeeded"
    assert results[1]["error"] == "no member"
    assert results[2]["error"] == "对象查询失败"


def test_read_links_aggregates_and_warns(monkeypatch):
    relations = [
        {"id": 1, "relation_type_name": "r1", "status": "active"},
        {"id": 2, "relation_type_name": "r2", "status": "active"},
        {"id": 3, "relation_type_name": "r3", "status": "active"},
        {"id": 4, "relation_type_name": "", "status": "active"},
        {"id": 5, "relation_type_name": "r5", "status": "deprecated"},
    ]

    async def fake_relations():
        return relations

    async def fake_entries(relation, *_args, **_kwargs):
        name = relation["relation_type_name"]
        if name == "r1":
            return [{"relation": "r1"}], True
        if name == "r2":
            raise RuntimeError("boom")
        return None

    monkeypatch.setattr(op.ontology_service, "list_relations_async", fake_relations)
    monkeypatch.setattr(op, "_relation_side", lambda relation, _id: {"direction": "from"})
    monkeypatch.setattr(op, "_relation_link_entries", fake_entries)
    warnings: list[str] = []
    links, meta = asyncio.run(op._read_links({"id": 1}, {}, member_id="m1", warnings=warnings))
    assert links == {"r1": [{"relation": "r1"}]}
    assert meta["relation_count"] == 3
    assert meta["relations"]["r1"] == {"limit": op._MAX_LINKS_PER_RELATION, "has_more": True}
    assert any("超过" in warning for warning in warnings)
    assert any("r2 关系读取失败" in warning for warning in warnings)


def test_relation_link_entries_variants(monkeypatch):
    relation = {
        "relation_type_name": "r1",
        "status": "active",
        "from_object_type_id": 1,
        "to_object_type_id": 2,
        "from_columns": ["order_id"],
        "to_columns": ["order_id"],
        "to_object_type_name": "Customer",
    }
    assert (
        asyncio.run(op._relation_link_entries({**relation, "status": "deprecated"}, {}, current_id=1, member_id="m1"))
        is None
    )
    assert asyncio.run(op._relation_link_entries(relation, {"order_id": ""}, current_id=1, member_id="m1")) == (
        [],
        False,
    )

    async def fake_search(*_args, **_kwargs):
        return {
            "objects": [
                {"object_key": "m1:Customer:C1", "properties": {"name": "Alice"}},
                {"object_key": "", "properties": {}},
            ],
            "title_property": "name",
            "has_more": True,
        }

    monkeypatch.setattr(op, "search_object_projection", fake_search)
    entries, has_more = asyncio.run(
        op._relation_link_entries(relation, {"order_id": "K"}, current_id=1, member_id="m1")
    )
    assert entries == [
        {
            "relation": "r1",
            "direction": "from",
            "related_object_type": "Customer",
            "related_object_key": "m1:Customer:C1",
            "related_title": "Alice",
        }
    ]
    assert has_more is True

    async def failing_search(*_args, **_kwargs):
        raise ObjectProjectionError("bad")

    monkeypatch.setattr(op, "search_object_projection", failing_search)
    warnings: list[str] = []
    assert (
        asyncio.run(
            op._relation_link_entries(relation, {"order_id": "K"}, current_id=1, member_id="m1", warnings=warnings)
        )
        is None
    )
    assert warnings == ["r1 关系读取失败，已跳过"]


def test_annotate_list_objects_paths(monkeypatch):
    assert asyncio.run(op._annotate_list_objects_async({}, [])) == []
    monkeypatch.delenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED", raising=False)
    objects = [{"object_key": "k1"}]
    assert asyncio.run(op._annotate_list_objects_async({"id": 1}, objects)) is objects
    monkeypatch.setenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED", "1")
    assert asyncio.run(op._annotate_list_objects_async({"id": 0}, objects)) is objects

    class Dao:
        async def instances_async(self, *_args):
            return {"k1": {"lifecycle_status": "deleted"}}

    monkeypatch.setattr(op, "OntologyObjectInstanceDao", Dao)
    assert asyncio.run(op._annotate_list_objects_async({"id": 1}, [{"object_key": "k1"}])) == []


def test_search_objects_multi_projection_missing_type(monkeypatch):
    async def missing(_name, **_kwargs):
        return None

    monkeypatch.setattr(op.ontology_service, "get_object_type_async", missing)
    with pytest.raises(ObjectProjectionError, match="不存在"):
        asyncio.run(op.search_objects_multi_projection("Order"))


def test_search_objects_multi_projection_delegates(monkeypatch):
    async def detail(_name, **_kwargs):
        return _detail()

    async def fake_search(_name, **kwargs):
        member_id = (kwargs.get("member_datasource_ids") or ["m1"])[0]
        return {
            "member_datasource_id": member_id,
            "member_name": "M1",
            "properties": ["order_id"],
            "objects": [{"object_key": "k1", "properties": {"order_id": "k1"}}],
            "sql": "select 1",
            "total": 3,
            "has_more": False,
            "limit": 20,
            "offset": 0,
            "execution_time_ms": 1,
        }

    monkeypatch.setattr(op.ontology_service, "get_object_type_async", detail)
    monkeypatch.setattr(op, "search_object_projection", fake_search)
    payload = asyncio.run(op.search_objects_multi_projection("Order", member_datasource_ids=["m1", "m2"]))
    assert [item["member_datasource_id"] for item in payload["results"]] == ["m1", "m2"]
    assert payload["total_matched"] == 6
    fallback = asyncio.run(op.search_objects_multi_projection("Order"))
    assert fallback["results"][0]["member_datasource_id"] == "m1"


def test_aggregate_objects_multi_projection_paths(monkeypatch):
    async def missing(_name, **_kwargs):
        return None

    monkeypatch.setattr(op.ontology_service, "get_object_type_async", missing)
    with pytest.raises(ObjectProjectionError, match="不存在"):
        asyncio.run(op.aggregate_objects_multi_projection("Order"))

    async def detail(_name, **_kwargs):
        return _detail()

    async def fake_aggregate(_name, **_kwargs):
        return {
            "member_datasource_id": "m1",
            "member_name": "M1",
            "group_by": ["g"],
            "metric_keys": ["c"],
            "groups": [{"keys": {"g": "x"}, "metrics": {"c": 1}}],
            "sql": "select 1",
            "execution_time_ms": 2,
        }

    monkeypatch.setattr(op.ontology_service, "get_object_type_async", detail)
    monkeypatch.setattr(op, "aggregate_object_projection", fake_aggregate)
    payload = asyncio.run(op.aggregate_objects_multi_projection("Order", member_datasource_ids=["m1"]))
    assert payload["results"][0]["columns"] == ["g", "c"]
    fallback = asyncio.run(op.aggregate_objects_multi_projection("Order"))
    assert fallback["results"][0]["member_datasource_id"] == "m1"


def test_projection_entrypoints_require_detail(monkeypatch):
    async def missing(_name, **_kwargs):
        return None

    monkeypatch.setattr(op.ontology_service, "get_object_type_async", missing)
    with pytest.raises(ObjectProjectionError, match="不存在"):
        asyncio.run(op.aggregate_object_projection("Order"))
    with pytest.raises(ObjectProjectionError, match="不存在"):
        asyncio.run(op.list_object_projection("Order"))
