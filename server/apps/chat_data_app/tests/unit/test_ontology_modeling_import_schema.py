"""物理源本体建模文件契约测试。"""

from __future__ import annotations

import pytest

from apps.chat_data_app.services.ontology.modeling_import_schema import (
    MAX_DOCUMENT_CHARS,
    ModelingImportError,
    parse_modeling_document,
    validate_modeling_content,
)


def _document(*extra: str) -> str:
    lines = [
        "format: chatdata.ontology-modeling",
        "schema_version: 1",
        "datasource_group_name: mysql-fxcjg_ai",
        "ontology:",
        "  ontology_name: ecommerce",
        "  display_name: 电商本体",
        "  description: 订单与商品",
        "objects:",
        "  - action: create",
        "    object_type_name: sales_order",
        "    display_name: 订单",
        "    description: 销售订单",
        "    physical_source:",
        "      source_type: mysql",
        "      database: fxcjg_ai",
        "      table: orders",
        "    identifier_properties: [order_no]",
        "    title_property: order_no",
        "    properties:",
        "      - property_name: order_no",
        "        display_name: 订单编号",
        "        value_type: String",
        "        physical_column: order_id",
        "relations: []",
    ]
    lines.extend(extra)
    return "\n".join(lines) + "\n"


def test_parse_valid_physical_source_document_and_stable_digest():
    first = parse_modeling_document(_document())
    reordered = parse_modeling_document(
        """
objects:
  - properties:
      - physical_column: order_id
        value_type: String
        display_name: 订单编号
        property_name: order_no
    title_property: order_no
    identifier_properties: [order_no]
    physical_source:
      table: orders
      database: fxcjg_ai
      source_type: mysql
    description: 销售订单
    display_name: 订单
    object_type_name: sales_order
    action: create
relations: []
ontology:
  description: 订单与商品
  display_name: 电商本体
  ontology_name: ecommerce
schema_version: 1
datasource_group_name: mysql-fxcjg_ai
format: chatdata.ontology-modeling
"""
    )

    assert first.datasource_group_name == "mysql-fxcjg_ai"
    assert first.ontology.ontology_name == "ecommerce"
    assert first.objects[0].physical_source.table == "orders"
    assert first.objects[0].properties[0].physical_column == "order_id"
    assert first.content_digest() == reordered.content_digest()


def test_parse_auto_action_for_idempotent_import():
    document = parse_modeling_document(_document().replace("action: create", "action: auto"))

    assert document.objects[0].action == "auto"


def test_reject_duplicate_yaml_keys():
    with pytest.raises(ModelingImportError, match="重复键"):
        parse_modeling_document(_document("schema_version: 1"))


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (_document("connection_password: secret"), "connection_password"),
        (_document("scope: {}"), "scope"),
        (_document().replace("    physical_source:", "    table_name: orders\n    physical_source:"), "table_name"),
        (
            _document().replace(
                "        physical_column: order_id",
                "        dataset_column: order_id",
            ),
            "dataset_column",
        ),
    ],
)
def test_reject_deployment_or_dataset_fields(content: str, message: str):
    with pytest.raises(ModelingImportError, match=message):
        parse_modeling_document(content)


def test_reject_derived_property_with_physical_column():
    content = _document().replace(
        "        physical_column: order_id",
        "        physical_column: order_id\n"
        "        derivation:\n"
        "          kind: expression\n"
        "          expression: amount * 2",
    )
    with pytest.raises(ModelingImportError, match="不能指定 physical_column"):
        parse_modeling_document(content)


def test_reject_missing_physical_column_for_storage_property():
    content = _document().replace("        physical_column: order_id\n", "")
    with pytest.raises(ModelingImportError, match="必须指定 physical_column"):
        parse_modeling_document(content)


def test_reject_relation_to_undefined_object():
    content = _document(
        "relations:",
        "  - action: create",
        "    relation_type_name: order_belongs_to_customer",
        "    from_object_type_name: sales_order",
        "    to_object_type_name: customer",
        "    from_columns: [order_no]",
        "    to_columns: [customer_id]",
    ).replace("relations: []\n", "")
    with pytest.raises(ModelingImportError, match="文件内未定义的对象"):
        parse_modeling_document(content)


def test_reject_same_physical_table_for_two_objects():
    content = _document().replace(
        "relations: []",
        """  - action: create
    object_type_name: shipment
    display_name: 发货单
    physical_source:
      source_type: mysql
      database: fxcjg_ai
      table: orders
    identifier_properties: [shipment_no]
    properties:
      - property_name: shipment_no
        value_type: String
        physical_column: shipment_id
relations: []""",
    )
    with pytest.raises(ModelingImportError, match="一张物理表只能支撑一个对象类型"):
        parse_modeling_document(content)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("ontology_name: ecommerce", "ontology_name: ecommerce-x", "ontology_name"),
        (
            "      source_type: mysql",
            "      source_type: postgres",
            "source_type",
        ),
        ("property_name: order_no", "property_name: order-no", "property_name"),
        ("        physical_column: order_id", "        physical_column: ''", "physical_column"),
        ("object_type_name: sales_order", "object_type_name: sales-order", "object_type_name"),
        ("identifier_properties: [order_no]", "identifier_properties: [order-no]", "identifier_properties"),
        ("identifier_properties: [order_no]", "identifier_properties: [order_no, order_no]", "不能重复"),
        ("title_property: order_no", "title_property: order-no", "title_property"),
        ("datasource_group_name: mysql-fxcjg_ai", "datasource_group_name: ''", "datasource_group_name"),
    ],
)
def test_reject_invalid_contract_values(old: str, new: str, message: str):
    with pytest.raises(ModelingImportError, match=message):
        parse_modeling_document(_document().replace(old, new))


def test_reject_derived_property_as_identifier_and_decimal_identifier():
    derived_identifier = _document().replace(
        "        physical_column: order_id",
        "        derivation:\n          kind: expression\n          expression: '1'",
    )
    with pytest.raises(ModelingImportError, match="派生属性不能作为标识"):
        parse_modeling_document(derived_identifier)

    decimal_identifier = _document().replace("        value_type: String", "        value_type: Decimal")
    with pytest.raises(ModelingImportError, match="Decimal 属性不能作为标识"):
        parse_modeling_document(decimal_identifier)


def test_reject_missing_and_duplicate_property_references():
    missing_identifier = _document().replace("identifier_properties: [order_no]", "identifier_properties: [missing]")
    with pytest.raises(ModelingImportError, match="标识属性未定义"):
        parse_modeling_document(missing_identifier)

    missing_title = _document().replace("title_property: order_no", "title_property: missing")
    with pytest.raises(ModelingImportError, match="标题属性未定义"):
        parse_modeling_document(missing_title)

    duplicate_property = _document().replace(
        "relations: []",
        """      - property_name: order_no
        value_type: String
        physical_column: order_id
relations: []""",
    )
    with pytest.raises(ModelingImportError, match="属性名不能重复"):
        parse_modeling_document(duplicate_property)


@pytest.mark.parametrize(
    ("relation_lines", "message"),
    [
        (
            [
                "    relation_type_name: order-rel",
                "    from_object_type_name: sales_order",
                "    to_object_type_name: sales_order",
                "    from_columns: [order_no]",
                "    to_columns: [order_no]",
            ],
            "关系名称",
        ),
        (
            [
                "    relation_type_name: self_relation",
                "    from_object_type_name: sales_order",
                "    to_object_type_name: sales_order",
                "    from_columns: [order-no]",
                "    to_columns: [order_no]",
            ],
            "关联列",
        ),
        (
            [
                "    relation_type_name: self_relation",
                "    from_object_type_name: sales_order",
                "    to_object_type_name: sales_order",
                "    from_columns: [order_no, order_no]",
                "    to_columns: [order_no, order_no]",
            ],
            "同一侧关联列不能重复",
        ),
        (
            [
                "    relation_type_name: self_relation",
                "    from_object_type_name: sales_order",
                "    to_object_type_name: sales_order",
                "    from_columns: [order_no, customer_id]",
                "    to_columns: [order_no]",
            ],
            "必须等长",
        ),
    ],
)
def test_reject_invalid_relation_contract(relation_lines: list[str], message: str):
    content = _document().replace(
        "relations: []",
        "relations:\n  - action: create\n" + "\n".join(relation_lines),
    )
    with pytest.raises(ModelingImportError, match=message):
        parse_modeling_document(content)


def test_reject_duplicate_objects_and_relations():
    duplicate_object = _document().replace(
        "relations: []",
        """  - action: create
    object_type_name: sales_order
    display_name: 订单副本
    physical_source:
      source_type: mysql
      database: fxcjg_ai
      table: orders_copy
    identifier_properties: [order_no]
    properties:
      - property_name: order_no
        physical_column: order_id
relations: []""",
    )
    with pytest.raises(ModelingImportError, match="object_type_name 不能重复"):
        parse_modeling_document(duplicate_object)

    relation = [
        "  - action: create",
        "    relation_type_name: self_relation",
        "    from_object_type_name: sales_order",
        "    to_object_type_name: sales_order",
        "    from_columns: [order_no]",
        "    to_columns: [order_no]",
    ]
    duplicate_relation = _document().replace(
        "relations: []",
        "relations:\n" + "\n".join(relation) + "\n" + "\n".join(relation),
    )
    with pytest.raises(ModelingImportError, match="relation_type_name 不能重复"):
        parse_modeling_document(duplicate_relation)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "不能为空"),
        ("- one\n- two", "根节点必须是对象"),
        ("format: [", "YAML 解析失败"),
    ],
)
def test_reject_invalid_yaml_documents(content: str, message: str):
    with pytest.raises(ModelingImportError, match=message):
        parse_modeling_document(content)


def test_digest_changes_when_semantics_change_and_alias_matches_parser():
    first = parse_modeling_document(_document())
    changed = parse_modeling_document(_document().replace("销售订单", "零售订单"))

    assert first.content_digest() != changed.content_digest()
    assert validate_modeling_content(_document()).content_digest() == first.content_digest()


def test_reject_oversized_document():
    with pytest.raises(ModelingImportError, match="不能超过"):
        parse_modeling_document("x" * (MAX_DOCUMENT_CHARS + 1))
