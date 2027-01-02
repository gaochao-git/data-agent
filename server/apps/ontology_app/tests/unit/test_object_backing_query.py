"""Backing object 元数据解析、纯 SQL 构造与投影边界分支单测。"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from apps.ontology_app.services.ontology import object_backing_query as bq
from apps.ontology_app.services.ontology import object_projection as op
from apps.ontology_app.services.ontology.object_errors import ObjectProjectionError


def _relation() -> dict[str, Any]:
    return {
        "id": 144,
        "relation_type_name": "doctor_patients",
        "relation_kind": "backing_object",
        "status": "experimental",
        "from_object_type_id": 1,
        "to_object_type_id": 2,
        "from_object_type_name": "Doctor",
        "to_object_type_name": "Patient",
        "backing_object_type_id": 3,
        "backing_object_type_name": "Visit",
        "left_to_backing_link_type_id": 11,
        "backing_to_right_link_type_id": 12,
    }


def _link(**overrides) -> dict[str, Any]:
    base = {
        "relation_type_name": "visit_doctor",
        "relation_kind": "foreign_key",
        "multiplicity": "many_to_one",
        "from_object_type_id": 3,
        "to_object_type_id": 1,
        "from_columns": ["doctor_id"],
        "to_columns": ["id"],
    }
    base.update(overrides)
    return base


def test_relation_rows_by_id_cache_and_loader_branches(monkeypatch):
    cached_map = {9: {"id": 9}}
    assert asyncio.run(bq._relation_rows_by_id_async({"relations_by_id": cached_map})) is cached_map
    assert asyncio.run(
        bq._relation_rows_by_id_async({"relations_by_id": "invalid", "relations": [{"id": "5"}, {}, "bad"]})
    ) == {5: {"id": "5"}}
    assert asyncio.run(bq._relation_rows_by_id_async({"relations": [{"id": 7}]})) == {7: {"id": 7}}

    calls: list[Any] = []

    async def fake_list(ontology_id=None):
        calls.append(ontology_id)
        return [{"id": 3}, {"id": None}]

    monkeypatch.setattr(bq.ontology_service, "list_relations_async", fake_list)
    cache: dict[str, Any] = {}
    assert asyncio.run(bq._relation_rows_by_id_async(cache, ontology_id=42)) == {3: {"id": 3}}
    assert cache["relations_by_id"] == {3: {"id": 3}}
    # 缓存没有 relations 但传了 cache 时写回 relations 缓存
    fresh: dict[str, Any] = {}
    assert asyncio.run(bq._relation_rows_by_id_async(fresh, ontology_id=None)) == {3: {"id": 3}}
    assert fresh["relations"] == [{"id": 3}, {"id": None}]
    assert asyncio.run(bq._relation_rows_by_id_async(None)) == {3: {"id": 3}}
    assert calls == [42, None, None]


def test_backing_relation_side_edge_cases():
    assert bq._backing_relation_side({"relation_kind": "foreign_key"}, 1) is None
    assert bq._backing_relation_side({**_relation(), "backing_object_type_id": 0}, 1) is None
    assert bq._backing_relation_side({**_relation(), "to_object_type_id": 1}, 1) is None
    assert bq._backing_relation_side(_relation(), 99) is None

    forward = bq._backing_relation_side(_relation(), 1)
    assert forward is not None and forward["direction"] == "from"
    assert forward["related_object_type_id"] == 2 and forward["neighbor_link_type_id"] == 12
    reverse = bq._backing_relation_side(_relation(), 2)
    assert reverse is not None and reverse["direction"] == "to"
    assert reverse["related_object_type_id"] == 1 and reverse["current_link_type_id"] == 12
    assert reverse["current_object_type"] == "Patient" and reverse["related_object_type"] == "Doctor"


@pytest.mark.parametrize(
    ("link", "match"),
    [
        (None, "前置关系不存在"),
        (_link(relation_kind="backing_object"), "必须是 Foreign key 关系"),
        (_link(multiplicity="one_to_one"), "必须是多对一关系"),
        (_link(from_object_type_id=99), "方向必须为对象支撑"),
        (_link(to_object_type_id=99), "方向必须为对象支撑"),
        (_link(from_columns=["a", "b"]), "必须是单列关联"),
        (_link(to_columns=[]), "必须是单列关联"),
    ],
)
def test_backing_support_properties_rejections(link, match):
    with pytest.raises(ObjectProjectionError, match=match):
        bq._backing_support_properties(link, 3, 1, "左")


def test_backing_support_properties_ok_and_link_sql():
    assert bq._backing_support_properties(_link(), 3, 1, "左") == ("doctor_id", "id")
    context = {
        "neighbor_table": "patient",
        "neighbor_identifier_column": "id",
        "neighbor_title_column": "name",
        "backing_table": "visit",
        "backing_neighbor_column": "patient_id",
        "backing_current_column": "doctor_id",
    }
    sql = bq.build_backing_link_sql(context, "D'1", 20)
    assert "SELECT DISTINCT `patient`.`id` AS `related_key`, `patient`.`name` AS `related_title`" in sql
    assert "`visit`.`doctor_id` = 'D\\'1'" in sql
    assert "LIMIT 21" in sql


@pytest.mark.parametrize(
    ("operation", "value_type", "expected"),
    [
        ("count", "String", "COUNT(*)"),
        ("COUNT_DISTINCT", "String", "COUNT(DISTINCT `n`.`amount`)"),
        ("sum", "Decimal", "SUM(CAST(`n`.`amount` AS DECIMAL(38,6)))"),
        ("min", "Integer", "MIN(CAST(`n`.`amount` AS DECIMAL(38,6)))"),
        ("max", "Integer", "MAX(CAST(`n`.`amount` AS DECIMAL(38,6)))"),
        ("sum", "String", "SUM(`n`.`amount`)"),
        ("avg", "Decimal", "AVG(`n`.`amount`)"),
    ],
)
def test_build_backing_metric_aggregate_sql_branches(operation, value_type, expected):
    context = {
        "backing_current_column": "doctor_id",
        "backing_neighbor_column": "patient_id",
        "backing_table": "visit",
        "neighbor_table": "patient",
        "neighbor_identifier_column": "id",
    }
    join_sql, source = bq.build_backing_metric_aggregate_sql(
        context, operation, "amount", value_type, "doctor", "id", "rm0"
    )
    assert expected in join_sql
    assert source == "`rm0`.`value`"
    assert "SELECT DISTINCT `doctor_id` AS `join_key`, `patient_id` AS `neighbor_key` FROM `visit`" in join_sql


def test_derived_relation_side_rejects_backing():
    with pytest.raises(ObjectProjectionError, match="不支持关系型派生属性"):
        op._derived_relation_side({}, _relation(), 1)


def _query_context(table: str, mappings: dict[str, str], dims: dict[str, dict[str, str]], properties=None):
    return {
        "table": table,
        "filter_column": next(iter(dims.values()))["column"],
        "column_mappings": mappings,
        "dimensions": dims,
        "properties": properties or {},
        "targets": [{"member_datasource_id": "M1"}],
        "group_id": "g1",
    }


def test_backing_relation_context_error_and_title_fallback(monkeypatch):
    relations = [
        _relation(),
        {**_link(), "id": 11},
        {**_link(), "id": 12, "from_columns": ["patient_id"], "to_object_type_id": 2},
    ]

    async def fake_relations(ontology_id=None):
        return relations

    monkeypatch.setattr(bq.ontology_service, "list_relations_async", fake_relations)

    with pytest.raises(ObjectProjectionError, match="未连接当前对象类型"):
        asyncio.run(op._backing_relation_context_async(_relation(), 999, member_id="M1", user_id="u", username="u"))

    # 前置关系元数据缺失时抛错，在 _relation_link_entries 中被捕获并记录 warning
    relations.pop(1)
    warnings: list[str] = []
    assert (
        asyncio.run(
            op._relation_link_entries(
                _relation(), {"id": "1"}, current_id=1, member_id="M1", warnings=warnings, relation_cache={}
            )
        )
        is None
    )
    assert warnings and "doctor_patients 关系读取失败" in warnings[0]
    relations.append({**_link(), "id": 11})

    # 两条前置关系解析出的支撑表不一致
    async def fake_ctx_mismatch(_d, side, **_kwargs):
        if side["related_object_type"] == "Visit":
            return _query_context(
                "visit_a",
                {"doctor_id": "d_col", "patient_id": "pfk"},
                {
                    "d_col": {"table": "visit_a", "column": "d_col"},
                    "pfk": {"table": "visit_other", "column": "patient_fk"},
                },
            )
        return _query_context(
            "patient", {"id": "p_col", "patient_id": "p_col"}, {"p_col": {"table": "patient", "column": "id"}}
        )

    monkeypatch.setattr(op, "_derived_query_context", fake_ctx_mismatch)
    with pytest.raises(ObjectProjectionError, match="不在对象支撑同一张表"):
        asyncio.run(op._backing_relation_context_async(_relation(), 1, member_id="M1", user_id="u", username="u"))

    # 标题属性是派生属性时回退使用标识列
    async def fake_ctx_derived_title(_d, side, **_kwargs):
        if side["related_object_type"] == "Visit":
            return _query_context(
                "visit",
                {"doctor_id": "d_col", "patient_id": "pfk"},
                {"d_col": {"table": "visit", "column": "doctor_fk"}, "pfk": {"table": "visit", "column": "patient_fk"}},
            )
        return _query_context(
            "patient",
            {"id": "p_col", "pname": "p_name"},
            {
                "p_col": {"table": "patient", "column": "patient_pk"},
                "p_name": {"table": "patient", "column": "patient_title"},
            },
            properties={
                "id": {"property_name": "id"},
                "pname": {"property_name": "pname", "is_title": True, "derivation": {"kind": "expression"}},
            },
        )

    monkeypatch.setattr(op, "_derived_query_context", fake_ctx_derived_title)
    ctx = asyncio.run(op._backing_relation_context_async(_relation(), 1, member_id="M1", user_id="u", username="u"))
    assert ctx["neighbor_title_column"] == "patient_pk"
    assert ctx["backing_neighbor_column"] == "patient_fk"

    # 标题列映射到其他物理表时拒绝
    async def fake_ctx_cross_title(_d, side, **_kwargs):
        if side["related_object_type"] == "Visit":
            return _query_context(
                "visit",
                {"doctor_id": "d_col", "patient_id": "pfk"},
                {"d_col": {"table": "visit", "column": "doctor_fk"}, "pfk": {"table": "visit", "column": "patient_fk"}},
            )
        return _query_context(
            "patient",
            {"id": "p_col", "title": "p_title"},
            {
                "p_col": {"table": "patient", "column": "patient_pk"},
                "p_title": {"table": "other_table", "column": "title_col"},
            },
            properties={"title": {"property_name": "title", "is_title": True}},
        )

    monkeypatch.setattr(op, "_derived_query_context", fake_ctx_cross_title)
    with pytest.raises(ObjectProjectionError, match="对端标题属性不在对端主表"):
        asyncio.run(op._backing_relation_context_async(_relation(), 1, member_id="M1", user_id="u", username="u"))


def test_backing_metric_current_column_other_table_and_link_empty_value(monkeypatch):
    ctx = {
        "side": {"direction": "from", "related_object_type": "Patient"},
        "current_property": "doctor_code",
        "backing_table": "visit",
        "backing_current_column": "doctor_code",
        "backing_neighbor_column": "patient_id",
        "neighbor_table": "patient",
        "neighbor_identifier_property": "id",
        "neighbor_identifier_column": "id",
        "neighbor_title_column": "name",
        "neighbor_context": {
            "targets": [{"member_datasource_id": "M1"}],
            "group_id": "g1",
            "table": "patient",
            "column_mappings": {"amount": "amount_col"},
            "dimensions": {"amount_col": {"table": "patient", "column": "amount"}},
            "properties": {"amount": {"property_name": "amount", "value_type": "Decimal"}},
        },
    }

    async def fake_context(*_args, **_kwargs):
        return ctx

    monkeypatch.setattr(op, "_backing_relation_context_async", fake_context)
    # 当前端关联列不在主表 doctor 上（映射到 doctor_ext）触发报错
    with pytest.raises(ObjectProjectionError, match="当前端关联列与对象主表不一致"):
        asyncio.run(
            op._resolve_backing_relation_metric_async(
                _relation(),
                {"operation": "count"},
                index=0,
                main_table="doctor",
                main_column_mappings={"doctor_code": "code_col"},
                main_dimensions={"code_col": {"table": "doctor_ext", "column": "code_col"}},
                current_id=1,
                member_id="M1",
                user_id="u",
                username="u",
            )
        )

    # current_value 为 None 或空串时直接返回空列表
    assert asyncio.run(
        op._backing_relation_link_entries(_relation(), {"doctor_code": None}, current_id=1, member_id="M1")
    ) == (
        [],
        False,
    )
    assert asyncio.run(
        op._backing_relation_link_entries(_relation(), {"doctor_code": ""}, current_id=1, member_id="M1")
    ) == (
        [],
        False,
    )

    # 对端 related_key 为空字符串时跳过该条目
    async def fake_query_rows(*_args, **_kwargs):
        return [{"related_key": "", "related_title": "空键"}, {"related_key": "P2", "related_title": "有效"}]

    monkeypatch.setattr(op, "_query_rows", fake_query_rows)
    entries, has_more = asyncio.run(
        op._backing_relation_link_entries(_relation(), {"doctor_code": "D9"}, current_id=1, member_id="M1")
    )
    assert has_more is False
    assert len(entries) == 1 and entries[0]["related_object_key"] == "M1:Patient:P2"
