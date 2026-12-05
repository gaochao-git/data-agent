"""本体物理来源一致性巡检。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from apps.chat_data_app.services.ontology.ontology_consistency import (
    RULES,
    check_ontology_model_consistency,
)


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
                "physical_columns": {"ORDER_ID": {}, "BUYER_ID": {}, "AMOUNT": {}},
                "physical_column_types": {
                    "ORDER_ID": "varchar(64)",
                    "BUYER_ID": "varchar(64)",
                    "AMOUNT": "decimal(18,2)",
                },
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
    return [item["code"] for item in check_ontology_model_consistency(bundle)]


def test_healthy_bundle_returns_empty():
    assert check_ontology_model_consistency(_bundle()) == []


def test_empty_bundle_returns_empty():
    assert check_ontology_model_consistency({}) == []


def test_missing_binding_reported_but_action_created_is_exempt():
    bundle = _bundle()
    bundle["mappings"] = bundle["mappings"][1:]
    assert "ONT_SOURCE_BINDING_MISSING" in _codes(bundle)

    bundle["object_types"][0]["write_mode"] = "action_created"
    assert "ONT_SOURCE_BINDING_MISSING" not in _codes(bundle)


def test_missing_source_and_kind_mismatch_are_reported():
    bundle = _bundle()
    bundle["mappings"][0]["physical_source_missing"] = True
    assert "ONT_SOURCE_TABLE_MISSING" in _codes(bundle)

    bundle = _bundle()
    bundle["mappings"][0]["resolved_source_kind"] = "view"
    assert "ONT_SOURCE_KIND_MISMATCH" in _codes(bundle)


def test_invalid_column_and_type_mismatch_are_reported():
    bundle = _bundle()
    bundle["mappings"][0]["column_mappings"]["buyer_id"] = "GHOST"
    bundle["mappings"][0]["column_mappings"]["order_key"] = "ORDER_ID"
    bundle["properties"][0]["value_type"] = "Integer"
    codes = _codes(bundle)
    assert "ONT_MAPPING_COLUMN_MISSING" in codes
    assert "ONT_TYPE_MISMATCH" in codes


def test_unmapped_property_is_info_and_derived_properties_are_ignored():
    bundle = _bundle()
    bundle["properties"].append(
        {
            "object_type_id": 1,
            "property_name": "unmapped",
            "value_type": "String",
        }
    )
    findings = check_ontology_model_consistency(bundle)
    assert [item["code"] for item in findings].count("ONT_PROP_UNMAPPED") == 1


def test_relation_column_and_identifier_rules():
    bundle = _bundle()
    bundle["properties"][2]["is_identifier"] = False
    bundle["relation_types"][0]["from_columns"] = ["ghost"]
    bundle["relation_types"][0]["to_columns"] = ["customer_id"]
    codes = _codes(bundle)
    assert "ONT_REL_COLUMN_INVALID" in codes
    assert "ONT_REL_TO_NOT_IDENTIFIER" in codes


def test_cross_source_relation_is_warning():
    bundle = _bundle()
    bundle["mappings"][1]["datasource_group_id"] = "group-2"
    findings = check_ontology_model_consistency(bundle)
    assert any(item["code"] == "ONT_REL_CROSS_SOURCE" for item in findings)


def test_relation_endpoint_type_mismatch():
    bundle = _bundle()
    bundle["properties"][1]["value_type"] = "Integer"
    findings = check_ontology_model_consistency(bundle)
    assert any(item["code"] == "ONT_REL_ENDPOINT_TYPE" for item in findings)


def test_findings_have_contract_shape_and_deterministic_sort():
    bundle = _bundle()
    bundle["mappings"] = []
    findings = check_ontology_model_consistency(bundle)
    assert findings
    for item in findings:
        assert set(item) == {"code", "severity", "category", "message", "targets"}
        assert item["category"] == "ontology"
        assert item["code"] in RULES
    assert findings == sorted(
        findings,
        key=lambda item: (item["targets"][0] if item["targets"] else "", item["code"], item["message"]),
    )


def test_rules_registry_has_no_semantic_model_rules():
    assert "ONT_REL_MODEL_PATH_MISSING" not in RULES
    assert "ONT_REL_CROSS_MODEL" not in RULES
    assert "ONT_MAPPING_DIM_MISSING" not in RULES


def test_pristine_bundle_copy_unchanged():
    bundle = _bundle()
    before = deepcopy(bundle)
    check_ontology_model_consistency(bundle)
    assert bundle == before
