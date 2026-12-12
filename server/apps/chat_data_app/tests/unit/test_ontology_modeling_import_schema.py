"""物理源本体建模文件契约测试。"""

from __future__ import annotations

import pytest

from apps.chat_data_app.services.ontology.modeling_import_schema import (
    MAX_DOCUMENT_CHARS,
    ModelingImportError,
    parse_modeling_document,
    parse_object_document,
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
        "  - object_type_name: sales_order",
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


def test_reject_removed_import_mode_and_action_fields():
    """导入模式按本体整体决定，文件里的 import_mode / action 都已移除。"""
    with pytest.raises(ModelingImportError, match="import_mode 已移除"):
        parse_modeling_document(
            _document().replace(
                "  - object_type_name: sales_order",
                "  - import_mode: auto\n    object_type_name: sales_order",
            )
        )
    with pytest.raises(ModelingImportError, match="action 已移除"):
        parse_modeling_document(
            _document().replace(
                "  - object_type_name: sales_order",
                "  - action: create\n    object_type_name: sales_order",
            )
        )
    with pytest.raises(ModelingImportError, match="import_mode 已移除"):
        parse_object_document(
            _object_file("sales_order", "orders").replace(
                "  object_type_name: sales_order",
                "  import_mode: create\n  object_type_name: sales_order",
            )
        )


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
        "  - relation_type_name: order_belongs_to_customer",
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
        """  - object_type_name: shipment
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
    ],
)
def test_reject_invalid_contract_values(old: str, new: str, message: str):
    with pytest.raises(ModelingImportError, match=message):
        parse_modeling_document(_document().replace(old, new))


def test_datasource_group_name_and_physical_source_are_optional():
    content = (
        _document()
        .replace("datasource_group_name: mysql-fxcjg_ai\n", "")
        .replace(
            """    physical_source:
      source_type: mysql
      database: fxcjg_ai
      table: orders
""",
            "",
        )
    )

    document = parse_modeling_document(content)

    assert document.datasource_group_name == ""
    assert document.objects[0].physical_source is None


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
        "relations:\n  - multiplicity: many_to_one\n" + "\n".join(relation_lines),
    )
    with pytest.raises(ModelingImportError, match=message):
        parse_modeling_document(content)


def test_reject_duplicate_objects_and_relations():
    duplicate_object = _document().replace(
        "relations: []",
        """  - object_type_name: sales_order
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
        "  - relation_type_name: self_relation",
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


def _bundle_main(refs: list[str], relation: str = "") -> str:
    lines = [
        "format: chatdata.ontology-modeling",
        "schema_version: 1",
        "datasource_group_name: mysql-fxcjg_ai",
        "ontology:",
        "  ontology_name: ecommerce",
        "  display_name: 电商本体",
        "objects:",
    ]
    lines.extend(f"  - ref: {ref}" for ref in refs)
    lines.append("relations:")
    lines.append(f"  {relation}" if relation else "  []")
    return "\n".join(lines) + "\n"


def _object_file(name: str, table: str, display_name: str = "订单") -> str:
    return (
        "format: chatdata.ontology-object\n"
        "schema_version: 1\n"
        "object:\n"
        f"  object_type_name: {name}\n"
        f"  display_name: {display_name}\n"
        "  physical_source:\n"
        "    source_type: mysql\n"
        "    database: fxcjg_ai\n"
        f"    table: {table}\n"
        "  identifier_properties: [id]\n"
        "  properties:\n"
        "    - property_name: id\n"
        "      value_type: String\n"
        "      physical_column: id\n"
    )


def test_parse_bundle_merges_referenced_object_files():
    main = _bundle_main(["objects/sales_order.yaml", "objects/customer.yaml"])

    document = parse_modeling_document(
        main,
        {
            "objects/sales_order.yaml": _object_file("sales_order", "orders", "订单"),
            "objects/customer.yaml": _object_file("customer", "customers", "客户"),
        },
    )

    assert [item.object_type_name for item in document.objects] == ["sales_order", "customer"]
    assert document.objects[1].physical_source.table == "customers"


def test_bundle_relations_resolve_objects_from_object_files():
    relation = """- relation_type_name: order_of_customer
    from_object_type_name: sales_order
    to_object_type_name: customer
    from_columns: [customer_id]
    to_columns: [id]"""
    main = _bundle_main(["objects/sales_order.yaml", "objects/customer.yaml"], relation)

    document = parse_modeling_document(
        main,
        {
            "objects/sales_order.yaml": _object_file("sales_order", "orders"),
            "objects/customer.yaml": _object_file("customer", "customers", "客户"),
        },
    )

    assert document.relations[0].relation_type_name == "order_of_customer"


def test_bundle_digest_tracks_object_file_changes():
    main = _bundle_main(["objects/sales_order.yaml"])
    files = {"objects/sales_order.yaml": _object_file("sales_order", "orders", "订单")}

    first = parse_modeling_document(main, files)
    same = parse_modeling_document(main, dict(files))
    changed = parse_modeling_document(
        main,
        {"objects/sales_order.yaml": _object_file("sales_order", "orders", "零售订单")},
    )

    assert first.content_digest() == same.content_digest()
    assert first.content_digest() != changed.content_digest()


def test_bundle_resolves_ref_by_unique_basename():
    main = _bundle_main(["objects/sales_order.yaml"])
    document = parse_modeling_document(
        main,
        {"sales_order.yaml": _object_file("sales_order", "orders")},
    )

    assert document.objects[0].object_type_name == "sales_order"


def test_bundle_requires_submitted_object_file():
    with pytest.raises(ModelingImportError, match="对象文件未提交"):
        parse_modeling_document(_bundle_main(["objects/sales_order.yaml"]), {})


@pytest.mark.parametrize(
    "ref",
    ["../escape.yaml", "/abs/object.yaml", "objects\\object.yaml", "objects//object.yaml", "objects/object.json"],
)
def test_bundle_rejects_unsafe_ref_path(ref: str):
    with pytest.raises(ModelingImportError, match="对象文件引用"):
        parse_modeling_document(
            _bundle_main([ref]), {"objects/sales_order.yaml": _object_file("sales_order", "orders")}
        )


def test_bundle_rejects_duplicate_ref():
    main = _bundle_main(["objects/sales_order.yaml", "objects/sales_order.yaml"])
    files = {"objects/sales_order.yaml": _object_file("sales_order", "orders")}

    with pytest.raises(ModelingImportError, match="重复引用"):
        parse_modeling_document(main, files)


def test_bundle_rejects_object_defined_twice():
    main = _bundle_main(["objects/first.yaml", "objects/second.yaml"])
    files = {
        "objects/first.yaml": _object_file("sales_order", "orders"),
        "objects/second.yaml": _object_file("sales_order", "orders_v2"),
    }

    with pytest.raises(ModelingImportError, match="object_type_name 不能重复"):
        parse_modeling_document(main, files)


def test_bundle_rejects_duplicate_physical_table_across_files():
    main = _bundle_main(["objects/first.yaml", "objects/second.yaml"])
    files = {
        "objects/first.yaml": _object_file("sales_order", "orders"),
        "objects/second.yaml": _object_file("customer", "orders", "客户"),
    }

    with pytest.raises(ModelingImportError, match="只能支撑一个对象"):
        parse_modeling_document(main, files)


def test_bundle_rejects_object_file_with_wrong_format():
    main = _bundle_main(["objects/sales_order.yaml"])
    files = {"objects/sales_order.yaml": _document()}

    with pytest.raises(ModelingImportError, match="不符合对象文件契约"):
        parse_modeling_document(main, files)


def test_bundle_rejects_object_file_as_main_content():
    with pytest.raises(ModelingImportError, match="主文件必须是"):
        parse_modeling_document(_object_file("sales_order", "orders"))


def test_parse_object_document_returns_single_object():
    obj = parse_object_document(_object_file("sales_order", "orders"), source="objects/sales_order.yaml")

    assert obj.object_type_name == "sales_order"
    assert obj.properties[0].physical_column == "id"


_ENUM_DOCUMENT = """format: chatdata.ontology-modeling
schema_version: 1
datasource_group_name: mysql-fxcjg_ai
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
objects:
  - object_type_name: sales_order
    display_name: 订单
    physical_source:
      source_type: mysql
      database: fxcjg_ai
      table: orders
    identifier_properties: [order_id]
    properties:
      - property_name: order_id
        value_type: String
        physical_column: order_id
      - property_name: status
{extra}
relations: []
"""


def _enum_document(extra: str) -> str:
    return _ENUM_DOCUMENT.format(extra=extra)


def test_enum_property_requires_platform_enum_reference():
    document = parse_modeling_document(
        _enum_document(
            "        value_type: enum\n        enum_ref: order_status\n        physical_column: status",
        )
    )

    status = document.objects[0].properties[1]
    assert status.value_type == "enum"
    assert status.enum_ref == "order_status"
    assert status.physical_column == "status"


def test_enum_property_accepts_business_domain_prefix():
    document = parse_modeling_document(
        _enum_document(
            "        value_type: enum\n        enum_ref: trade:order_status\n        physical_column: status",
        )
    )

    assert document.objects[0].properties[1].enum_ref == "trade:order_status"


def test_enum_property_without_enum_ref_is_rejected():
    with pytest.raises(ModelingImportError, match="必须指定 enum_ref"):
        parse_modeling_document(_enum_document("        value_type: enum\n        physical_column: status"))


def test_enum_ref_on_non_enum_property_is_rejected():
    with pytest.raises(ModelingImportError, match="value_type 必须是 enum"):
        parse_modeling_document(
            _enum_document(
                "        value_type: String\n        enum_ref: order_status\n        physical_column: status",
            )
        )


def test_derived_property_cannot_be_enum():
    with pytest.raises(ModelingImportError, match="不能是枚举属性"):
        parse_modeling_document(
            _enum_document(
                "        value_type: enum\n        enum_ref: order_status\n"
                "        derivation:\n          kind: expression\n          expression: status",
            )
        )


@pytest.mark.parametrize("enum_ref", ["order status", "trade::status", "trade:status:extra"])
def test_enum_ref_format_is_validated(enum_ref: str):
    with pytest.raises(ModelingImportError, match="enum_ref 仅允许"):
        parse_modeling_document(
            _enum_document(
                f"        value_type: enum\n        enum_ref: {enum_ref}\n        physical_column: status",
            )
        )
