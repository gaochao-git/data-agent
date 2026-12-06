"""本体一致性巡检辅助分支：类型分类、异常绑定与关系端点边界。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from apps.chat_data_app.services.ontology import ontology_consistency as oc


def _bundle() -> dict[str, Any]:
    return {
        "object_types": [
            {"id": 1, "object_type_name": "order", "write_mode": "read_only"},
            {"id": 2, "object_type_name": "customer", "write_mode": "read_only"},
        ],
        "properties": [
            {"object_type_id": 1, "property_name": "order_id", "value_type": "String", "is_identifier": True},
            {"object_type_id": 1, "property_name": "buyer_id", "value_type": "String"},
            {"object_type_id": 2, "property_name": "customer_id", "value_type": "String", "is_identifier": True},
        ],
        "relation_types": [
            {
                "relation_type_name": "order_belongs_to_customer",
                "from_object_type_id": 1,
                "to_object_type_id": 2,
                "from_columns": ["buyer_id"],
                "to_columns": ["customer_id"],
            }
        ],
        "mappings": [
            {
                "object_type_id": 1,
                "datasource_group_id": "group-1",
                "physical_table": "orders",
                "source_kind": "table",
                "resolved_source_kind": "table",
                "column_mappings": {"order_id": "ORDER_ID", "buyer_id": "BUYER_ID"},
                "physical_columns": {"ORDER_ID": {}, "BUYER_ID": {}},
                "physical_column_types": {"ORDER_ID": "varchar(64)", "BUYER_ID": "varchar(64)"},
            },
            {
                "object_type_id": 2,
                "datasource_group_id": "group-1",
                "physical_table": "customers",
                "source_kind": "view",
                "resolved_source_kind": "view",
                "column_mappings": {"customer_id": "CUSTOMER_ID"},
                "physical_columns": {"CUSTOMER_ID": {}},
                "physical_column_types": {"CUSTOMER_ID": "varchar(64)"},
            },
        ],
    }


def _codes(bundle: dict[str, Any]) -> list[str]:
    return [item["code"] for item in oc.check_ontology_model_consistency(bundle)]


def test_type_category_prop_covers_all_categories():
    assert oc._type_category_prop("Integer") == "numeric"
    assert oc._type_category_prop("Decimal") == "numeric"
    assert oc._type_category_prop("Date") == "temporal"
    assert oc._type_category_prop("DateTime") == "temporal"
    assert oc._type_category_prop("String") == "string"
    assert oc._type_category_prop("enum") == "string"
    assert oc._type_category_prop("Boolean") == "boolean"
    assert oc._type_category_prop("Unknown") == ""


def test_non_dict_bundle_returns_empty():
    assert oc.check_ontology_model_consistency("not-a-dict") == []  # type: ignore[arg-type]


def test_mapping_with_non_dict_column_mappings_is_ignored():
    bundle = deepcopy(_bundle())
    bundle["mappings"][0]["column_mappings"] = "broken"
    bundle["mappings"][0]["physical_columns"] = {}
    bundle["properties"] = [prop for prop in bundle["properties"] if prop["object_type_id"] != 1]
    bundle["relation_types"] = []

    findings = oc.check_ontology_model_consistency(bundle)
    assert [item["code"] for item in findings] == []


def test_unmapped_properties_skips_binding_without_column_mappings():
    bundle = deepcopy(_bundle())
    bundle["mappings"][0]["column_mappings"] = {}
    bundle["properties"].append({"object_type_id": 1, "property_name": "orphan", "value_type": "String"})

    assert "ONT_PROP_UNMAPPED" not in _codes(bundle)


def test_mapped_attrs_ignores_non_dict_column_mappings():
    mapped = oc._mapped_attrs_by_object_type(
        [
            {"object_type_id": 1, "column_mappings": "broken"},
            {"object_type_id": 2, "column_mappings": {"customer_id": "CUSTOMER_ID"}},
        ]
    )

    assert mapped == {2: {"customer_id"}}


def test_relation_skips_blank_columns_and_missing_side_names():
    bundle = deepcopy(_bundle())
    bundle["relation_types"][0]["from_columns"] = ["", "buyer_id"]
    bundle["relation_types"][0]["to_object_type_id"] = 99
    bundle["relation_types"][0]["to_columns"] = ["missing"]

    findings = oc.check_ontology_model_consistency(bundle)
    assert all(item["code"] not in {"ONT_REL_COLUMN_INVALID", "ONT_REL_TO_NOT_IDENTIFIER"} for item in findings)


def test_relation_without_name_is_skipped_by_relations_and_cross_source():
    bundle = deepcopy(_bundle())
    bundle["relation_types"][0]["relation_type_name"] = ""
    bundle["mappings"][1]["datasource_group_id"] = "group-2"

    codes = _codes(bundle)
    assert "ONT_REL_CROSS_SOURCE" not in codes
    assert "ONT_REL_ENDPOINT_TYPE" not in codes


def test_relation_endpoint_type_requires_both_endpoint_names():
    bundle = deepcopy(_bundle())
    bundle["relation_types"][0]["from_object_type_id"] = 99
    type_issues = oc._relation_endpoint_type_issues(
        bundle["relation_types"][0],
        oc._group_by_object_type_id(bundle["properties"]),
        {1: "order", 2: "customer"},
    )

    assert type_issues == []


def test_unmapped_relation_column_reported_as_invalid():
    bundle = deepcopy(_bundle())
    bundle["mappings"][0]["column_mappings"] = "broken"
    bundle["relation_types"][0]["from_columns"] = ["buyer_id"]

    findings = oc.check_ontology_model_consistency(bundle)
    assert any(item["code"] == "ONT_REL_COLUMN_INVALID" for item in findings)


def test_side_column_issues_ignores_blank_attributes():
    invalid, not_identifier = oc._side_column_issues(
        "to",
        "customer",
        ["", "  "],
        {"customer_id": True},
        {"customer_id"},
    )

    assert invalid == []
    assert not_identifier == []
