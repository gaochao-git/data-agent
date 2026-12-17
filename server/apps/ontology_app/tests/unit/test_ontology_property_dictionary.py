"""本体属性字典工具的分支单测。"""

from __future__ import annotations

import pytest

from apps.ontology_app.services.ontology import property_dictionary


def test_property_source_payload_variants():
    binding = {
        "physical_table": " orders ",
        "column_mappings": {"order_id": "订单编号", "amount": ""},
        "column_types": {"订单编号": "varchar"},
    }
    prop = {"property_name": "order_id"}
    assert property_dictionary.property_source_payload(prop, binding) == {
        "table": "orders",
        "column": "订单编号",
        "type": "varchar",
    }
    assert property_dictionary.property_source_payload({"property_name": "amount"}, binding) is None
    assert property_dictionary.property_source_payload({"property_name": "missing"}, binding) is None
    assert property_dictionary.property_source_payload({"property_name": "order_id"}, {}) is None


def test_property_dictionary_snapshot_variants():
    source = {"table": "orders", "column": "订单编号"}
    assert property_dictionary.property_dictionary_snapshot(None, {}) is None
    assert property_dictionary.property_dictionary_snapshot(source, None) is None
    assert property_dictionary.property_dictionary_snapshot(source, {}) is None
    missing = property_dictionary.property_dictionary_snapshot(source, {("orders", "订单编号"): "bad"})
    assert missing is None
    empty = property_dictionary.property_dictionary_snapshot(source, {("orders", "订单编号"): {}})
    assert empty is None
    payload = {
        "enum_ref": " order_status ",
        "enum_values": [
            {"value": "1", "label": "已支付"},
            {"value": "", "label": "忽略"},
            "bad",
        ],
        "unit": " 元 ",
        "storage_format": "",
    }
    snapshot = property_dictionary.property_dictionary_snapshot(source, {("orders", "订单编号"): payload})
    assert snapshot == {
        "enum_ref": "order_status",
        "enum_values": [{"value": "1", "label": "已支付"}],
        "unit": "元",
    }


def test_property_dictionary_snapshot_only_storage_format():
    source = {"table": "orders", "column": "amount"}
    snapshot = property_dictionary.property_dictionary_snapshot(
        source, {("orders", "amount"): {"storage_format": "raw", "enum_values": []}}
    )
    assert snapshot == {"storage_format": "raw"}


@pytest.mark.parametrize("value", [None, {}, []])
def test_property_dictionary_snapshot_returns_none_for_empty_dicts(value):
    source = {"table": "orders", "column": "amount"}
    assert property_dictionary.property_dictionary_snapshot(source, {("orders", "amount"): value}) is None
