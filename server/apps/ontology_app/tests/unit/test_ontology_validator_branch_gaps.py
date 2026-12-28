"""本体校验器分支补齐：对象/本体/属性/派生/映射/关系的红线与边界值。"""

from __future__ import annotations

import pytest

from apps.ontology_app.services.ontology import ontology_validator as validator
from apps.ontology_app.services.ontology.errors import (
    OntologyInvalidError,
    OntologyNameInvalidError,
)


def _identifier() -> dict:
    return {
        "property_name": "customer_id",
        "display_name": "客户ID",
        "value_type": "String",
        "is_identifier": True,
    }


def _property(name: str = "order_count", **overrides) -> dict:
    payload = {
        "property_name": name,
        "display_name": "订单数",
        "value_type": "String",
        "is_identifier": False,
        "is_title": False,
    }
    payload.update(overrides)
    return payload


def _items(*properties: dict) -> list[dict]:
    return [_identifier(), *properties]


def _aggregate(**overrides) -> dict:
    derivation = {
        "kind": "aggregate",
        "relation_type_name": "order_belongs_to_customer",
        "operator": "count",
        "target_property": "",
    }
    derivation.update(overrides)
    return _property("order_count", derivation=derivation)


def _select(**overrides) -> dict:
    derivation = {
        "kind": "select",
        "relation_type_name": "order_belongs_to_customer",
        "operator": "",
        "target_property": "order_no",
    }
    derivation.update(overrides)
    return _property("order_count", derivation=derivation)


# ---------- 对象类型 / 本体元数据 ----------


def test_validate_api_name_rejects_empty_and_overlong():
    with pytest.raises(OntologyNameInvalidError, match="长度 1-128"):
        validator.validate_api_name("", "属性API名")
    with pytest.raises(OntologyNameInvalidError, match="长度 1-10"):
        validator.validate_api_name("x" * 11, "本体", max_length=10)
    assert validator.validate_api_name("  ok_name  ", "属性API名") == "ok_name"


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"display_name": ""}, "展示名必填"),
        ({"display_name": "x" * 129}, "展示名必填"),
        ({"display_name": "订单", "description": "x" * 1025}, "描述不超过"),
        ({"display_name": "订单", "ontology_id": "1"}, "本体ID必须为整数或空"),
    ],
)
def test_validate_object_type_payload_rejects_invalid_fields(payload, match):
    with pytest.raises(OntologyInvalidError, match=match):
        validator.validate_object_type_payload(payload)


def test_validate_object_type_payload_defaults_and_normalizes():
    result = validator.validate_object_type_payload(
        {
            "display_name": " 订单 ",
            "description": " 描述 ",
            "ontology_id": 3,
        }
    )
    assert result == {
        "display_name": "订单",
        "description": "描述",
        "ontology_id": 3,
    }


def test_validate_ontology_payload_rejects_overlong_fields():
    with pytest.raises(OntologyInvalidError, match="展示名不超过 128"):
        validator.validate_ontology_payload({"display_name": "x" * 129})
    with pytest.raises(OntologyInvalidError, match="描述不超过 255"):
        validator.validate_ontology_payload({"description": "x" * 256})
    assert validator.validate_ontology_payload({"display_name": " 电商 "}) == {
        "display_name": "电商",
        "description": "",
    }


# ---------- 属性列表 ----------


@pytest.mark.parametrize("raw_items", [None, {}, "x", []])
def test_validate_property_items_requires_non_empty_list(raw_items):
    with pytest.raises(OntologyInvalidError, match="至少需要一个属性"):
        validator.validate_property_items(raw_items)


def test_validate_property_items_requires_identifier():
    with pytest.raises(OntologyInvalidError, match="必须且只能有一个标识属性"):
        validator.validate_property_items([_property("order_no", is_identifier=False)])


def test_validate_property_items_rejects_multiple_identifiers():
    """主键唯一：两个标识属性视为联合主键，直接拒绝。"""
    with pytest.raises(OntologyInvalidError, match="不支持联合主键"):
        validator.validate_property_items([_identifier(), _property("b", is_identifier=True)])


def test_validate_property_items_rejects_multiple_titles():
    with pytest.raises(OntologyInvalidError, match="至多一个标题属性"):
        validator.validate_property_items(
            _items(
                _property("a", is_title=True),
                _property("b", is_title=True),
            )
        )


def test_validate_property_item_rejects_non_dict_and_duplicate():
    with pytest.raises(OntologyInvalidError, match="属性条目格式非法"):
        validator.validate_property_items([_identifier(), "not-a-dict"])
    with pytest.raises(OntologyInvalidError, match="属性API名重复"):
        validator.validate_property_items([_identifier(), dict(_identifier())])


def test_validate_property_item_rejects_invalid_value_type_and_enum_ref():
    with pytest.raises(OntologyInvalidError, match="值类型必须是"):
        validator.validate_property_items(_items(_property(value_type="Float")))
    with pytest.raises(OntologyInvalidError, match="不能携带 enum_ref"):
        validator.validate_property_items(_items(_property(value_type="String", enum_ref="order_status")))


def test_validate_property_item_rejects_decimal_identifier():
    identifier = {**_identifier(), "value_type": "Decimal"}
    with pytest.raises(OntologyInvalidError, match="禁止作为标识属性"):
        validator.validate_property_items([identifier])


def test_validate_property_item_normalizes_render_hints():
    items = validator.validate_property_items(_items(_property(render_hints={"searchable": True, "sortable": False})))
    assert items[1]["render_hints"] == {"searchable": True, "sortable": False}


def test_derivation_requires_dict_and_known_kind():
    with pytest.raises(OntologyInvalidError, match="derivation 必须是对象"):
        validator.validate_property_items(_items(_property(derivation="bad")))
    with pytest.raises(OntologyInvalidError, match="kind 必须是"):
        validator.validate_property_items(_items(_property(derivation={"kind": "formula"})))


def test_expression_derivation_rejects_relation_fields_and_filters():
    with pytest.raises(OntologyInvalidError, match="不能携带关系型推导字段"):
        validator.validate_property_items(
            _items(_property(derivation={"kind": "expression", "expression": "a + 1", "operator": "sum"}))
        )
    with pytest.raises(OntologyInvalidError, match="不能携带 filters 或 period"):
        validator.validate_property_items(
            _items(_property(derivation={"kind": "expression", "expression": "a + 1", "filters": [{"x": 1}]}))
        )


def test_expression_derivation_rejects_overlong_and_invalid_expression():
    with pytest.raises(OntologyInvalidError, match="不能超过 4000"):
        validator.validate_property_items(
            _items(_property(derivation={"kind": "expression", "expression": "a" * 4001}))
        )
    with pytest.raises(OntologyInvalidError, match="表达式派生属性"):
        validator.validate_property_items(
            _items(_property(derivation={"kind": "expression", "expression": "select 1"}))
        )


def test_expression_derivation_requires_builtin_value_type():
    with pytest.raises(OntologyInvalidError, match="值类型必须是"):
        validator.validate_property_items(
            _items(_property("derived", value_type="enum", derivation={"kind": "expression", "expression": "a + 1"}))
        )


def test_aggregate_derivation_operator_and_target_rules():
    with pytest.raises(OntologyInvalidError, match="operator 必须是"):
        validator.validate_property_items(_items(_aggregate(operator="median")))
    with pytest.raises(OntologyInvalidError, match="不需要 target_property"):
        validator.validate_property_items(_items(_aggregate(operator="count", target_property="order_no")))
    with pytest.raises(OntologyInvalidError, match="必须提供 target_property"):
        validator.validate_property_items(_items(_aggregate(operator="sum", target_property="")))


def test_derivation_filters_reject_non_aggregate_and_bad_shapes():
    with pytest.raises(OntologyInvalidError, match="filters 仅支持 aggregate"):
        validator.validate_property_items(_items(_select(filters=[{"property": "x"}])))
    with pytest.raises(OntologyInvalidError, match="不超过 5 条"):
        validator.validate_property_items(_items(_aggregate(filters="bad")))
    with pytest.raises(OntologyInvalidError, match="不超过 5 条"):
        validator.validate_property_items(_items(_aggregate(filters=[{"property": "order_no"}] * 6)))


def test_derivation_filter_entries_and_operators():
    with pytest.raises(OntologyInvalidError, match="filter 条目必须是对象"):
        validator.validate_property_items(_items(_aggregate(filters=["bad"])))
    with pytest.raises(OntologyInvalidError, match="过滤操作符不支持"):
        validator.validate_property_items(_items(_aggregate(filters=[{"property": "order_no", "operator": "like"}])))
    with pytest.raises(OntologyInvalidError, match="in 过滤必须提供 values"):
        validator.validate_property_items(
            _items(_aggregate(filters=[{"property": "order_no", "operator": "in", "values": ["", " "]}]))
        )


def test_derivation_filter_normalizes_values():
    item = validator.validate_property_items(
        _items(
            _aggregate(
                filters=[
                    {
                        "property": "order_no",
                        "operator": "in",
                        "values": ["a", " ", "b"],
                        "value": 1,
                    }
                ]
            )
        )
    )[1]
    assert item["derivation"]["filters"] == [
        {"property": "order_no", "operator": "in", "value": "1", "values": ["a", "b"]}
    ]


def test_derivation_period_rejects_bad_shapes():
    with pytest.raises(OntologyInvalidError, match="period 仅支持 aggregate"):
        validator.validate_property_items(_items(_select(period={"days": 30, "time_property": "created_at"})))
    with pytest.raises(OntologyInvalidError, match="period 必须是对象"):
        validator.validate_property_items(_items(_aggregate(period="bad")))
    with pytest.raises(OntologyInvalidError, match="period.days 必须是整数"):
        validator.validate_property_items(_items(_aggregate(period={"days": "abc"})))
    with pytest.raises(OntologyInvalidError, match=r"period.days 必须在 1\.\.3650"):
        validator.validate_property_items(_items(_aggregate(period={"days": 0})))


def test_derivation_period_normalizes_days():
    item = validator.validate_property_items(_items(_aggregate(period={"days": "30", "time_property": "created_at"})))[
        1
    ]
    assert item["derivation"]["period"] == {"days": 30, "time_property": "created_at"}


def test_select_derivation_rejects_operator_and_missing_target():
    with pytest.raises(OntologyInvalidError, match="不支持 operator"):
        validator.validate_property_items(_items(_select(operator="sum")))
    with pytest.raises(OntologyInvalidError, match="必须提供 target_property"):
        validator.validate_property_items(_items(_select(target_property="")))


def test_render_hints_reject_bad_shapes():
    with pytest.raises(OntologyInvalidError, match="render_hints 必须是对象"):
        validator.validate_property_items(_items(_property(render_hints="bad")))
    with pytest.raises(OntologyInvalidError, match="不支持字段"):
        validator.validate_property_items(_items(_property(render_hints={"unknown": True})))
    with pytest.raises(OntologyInvalidError, match="必须是布尔值"):
        validator.validate_property_items(_items(_property(render_hints={"searchable": "yes"})))


def test_derived_item_rejects_identifier_title_enum_and_hints():
    expression = {"kind": "expression", "expression": "a + 1"}
    with pytest.raises(OntologyInvalidError, match="不能作为标识或标题属性"):
        validator.validate_property_items(_items(_property("d", is_title=True, derivation=expression)))
    with pytest.raises(OntologyInvalidError, match="不能携带 enum_ref"):
        validator.validate_property_items(_items(_property("d", enum_ref="x", derivation=expression)))
    with pytest.raises(OntologyInvalidError, match="不能携带 render_hints"):
        validator.validate_property_items(
            _items(_property("d", render_hints={"searchable": True}, derivation=expression))
        )


# ---------- 映射 ----------


def test_validate_mappings_none_and_non_list():
    assert validator.validate_mappings(None, {"a"}, "Order") == []
    with pytest.raises(OntologyInvalidError, match="映射必须是数组"):
        validator.validate_mappings({}, {"a"}, "Order")


def test_validate_mappings_rejects_bad_items():
    with pytest.raises(OntologyInvalidError, match="映射条目格式非法"):
        validator.validate_mappings(["bad"], {"a"}, "Order")
    with pytest.raises(OntologyInvalidError, match="必须提供 semantic_config_id"):
        validator.validate_mappings([{"semantic_config_id": " "}], {"a"}, "Order")
    with pytest.raises(OntologyInvalidError, match="重复映射"):
        validator.validate_mappings(
            [{"semantic_config_id": "cfg", "column_mappings": {}}] * 2,
            {"a"},
            "Order",
        )


def test_validate_mappings_rejects_column_mapping_errors():
    with pytest.raises(OntologyInvalidError, match="column_mappings 必须是"):
        validator.validate_mappings(
            [{"semantic_config_id": "cfg", "column_mappings": ["bad"]}],
            {"a"},
            "Order",
        )
    with pytest.raises(OntologyInvalidError, match="引用了未定义属性"):
        validator.validate_mappings(
            [{"semantic_config_id": "cfg", "column_mappings": {"missing": "dim"}}],
            {"a"},
            "Order",
        )
    with pytest.raises(OntologyInvalidError, match="映射维度名不能为空"):
        validator.validate_mappings(
            [{"semantic_config_id": "cfg", "column_mappings": {"a": " "}}],
            {"a"},
            "Order",
        )


def test_validate_mappings_normalizes_valid_item():
    result = validator.validate_mappings(
        [{"semantic_config_id": " cfg ", "column_mappings": {" a ": " 维度 "}}],
        {"a"},
        "Order",
    )
    assert result == [{"binding_type": "semantic", "semantic_config_id": "cfg", "column_mappings": {"a": "维度"}}]


# ---------- 关系类型 ----------


def test_validate_relation_payload_rejects_bad_multiplicity_and_columns():
    with pytest.raises(OntologyInvalidError, match="基数必须是"):
        validator.validate_relation_payload(
            {"multiplicity": "many_to_many", "from_columns": ["a"], "to_columns": ["b"]}
        )
    with pytest.raises(OntologyInvalidError, match="起始侧关联列不能为空"):
        validator.validate_relation_payload({"from_columns": [], "to_columns": ["b"]})
    with pytest.raises(OntologyInvalidError, match="目标侧关联列不能为空"):
        validator.validate_relation_payload({"from_columns": ["a"], "to_columns": "bad"})
    with pytest.raises(OntologyInvalidError, match="等长且顺序一一对应"):
        validator.validate_relation_payload({"from_columns": ["a"], "to_columns": ["b", "c"]})


def test_validate_relation_payload_rejects_overlong_text_fields():
    for key, limit in (
        ("from_display_name", 128),
        ("to_display_name", 128),
        ("from_verbalize", 255),
        ("to_verbalize", 255),
        ("description", 255),
    ):
        with pytest.raises(OntologyInvalidError, match=f"不超过 {limit}"):
            validator.validate_relation_payload({"from_columns": ["a"], "to_columns": ["b"], key: "x" * (limit + 1)})


def test_validate_relation_payload_normalizes_valid_payload():
    result = validator.validate_relation_payload(
        {
            "multiplicity": "one_to_one",
            "from_columns": [" a "],
            "to_columns": [" b "],
            "from_display_name": " 正向 ",
            "description": " 描述 ",
        }
    )
    assert result == {
        "relation_kind": "foreign_key",
        "multiplicity": "one_to_one",
        "from_columns": ["a"],
        "to_columns": ["b"],
        "backing_object_type_name": "",
        "left_to_backing_link_type_name": "",
        "backing_to_right_link_type_name": "",
        "from_display_name": "正向",
        "to_display_name": "",
        "from_verbalize": "",
        "to_verbalize": "",
        "description": "描述",
    }


def test_validate_backing_relation_payload():
    result = validator.validate_relation_payload(
        {
            "relation_kind": "backing_object",
            "multiplicity": "many_to_many",
            "from_columns": [],
            "to_columns": [],
            "backing_object_type_name": " outpatient ",
            "left_to_backing_link_type_name": " outpatient_to_docter ",
            "backing_to_right_link_type_name": " outpatient_to_people ",
            "from_display_name": " 接诊患者 ",
        }
    )
    assert result["relation_kind"] == "backing_object"
    assert result["multiplicity"] == "many_to_many"
    assert result["from_columns"] == []
    assert result["to_columns"] == []
    assert result["backing_object_type_name"] == "outpatient"
    assert result["left_to_backing_link_type_name"] == "outpatient_to_docter"
    assert result["backing_to_right_link_type_name"] == "outpatient_to_people"
    assert result["from_display_name"] == "接诊患者"
    with pytest.raises(OntologyInvalidError, match="基数固定为"):
        validator.validate_relation_payload(
            {
                "relation_kind": "backing_object",
                "multiplicity": "many_to_one",
                "backing_object_type_name": "outpatient",
                "left_to_backing_link_type_name": "a",
                "backing_to_right_link_type_name": "b",
            }
        )
    with pytest.raises(OntologyInvalidError, match="不能提交 from_columns"):
        validator.validate_relation_payload(
            {
                "relation_kind": "backing_object",
                "from_columns": ["a"],
                "backing_object_type_name": "outpatient",
                "left_to_backing_link_type_name": "a",
                "backing_to_right_link_type_name": "b",
            }
        )
    with pytest.raises(OntologyInvalidError, match="不能为空"):
        validator.validate_relation_payload(
            {
                "relation_kind": "backing_object",
                "backing_object_type_name": "",
                "left_to_backing_link_type_name": "a",
                "backing_to_right_link_type_name": "b",
            }
        )
