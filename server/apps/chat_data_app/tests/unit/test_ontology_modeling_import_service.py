"""物理源本体建模导入：数据源组表/View 匹配、预览摘要与事务应用。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, cast

import pytest

from apps.chat_data_app.services.ontology.modeling_import_schema import parse_modeling_document
from apps.chat_data_app.services.ontology.modeling_import_service import (
    ModelingImportError,
    OntologyModelingImportService,
)

_DEFAULT = object()


def _content(
    *,
    action: str = "create",
    table: str = "orders",
    database: str = "fxcjg_ai",
    source_type: str = "mysql",
    datasource_group_name: str = "mysql-fxcjg_ai",
) -> str:
    return f"""
format: chatdata.ontology-modeling
schema_version: 1
datasource_group_name: {datasource_group_name}
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
  description: 订单与客户
objects:
  - import_mode: {action}
    object_type_name: sales_order
    display_name: 订单
    description: 销售订单
    physical_source:
      source_type: {source_type}
      database: {database}
      table: {table}
    identifier_properties: [order_no]
    title_property: order_no
    properties:
      - property_name: order_no
        display_name: 订单编号
        value_type: String
        physical_column: order_id
      - property_name: customer_id
        display_name: 客户ID
        value_type: String
        physical_column: user_id
relations: []
"""


def _group(
    *,
    table: str = "orders",
    table_type: str = "table",
    columns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "group_id": "group-1",
        "group_name": "mysql-fxcjg_ai",
        "source_type": "mysql",
        "source_config": {"database": "fxcjg_ai"},
        "ds_tables": [
            {
                "table_name": table,
                "table_type": table_type,
                "columns": columns
                if columns is not None
                else [
                    {"name": "order_id", "type": "varchar(64)"},
                    {"name": "user_id", "type": "varchar(64)"},
                ],
            }
        ],
    }


class _Manager:
    def __init__(self, group: dict[str, Any] | None):
        self.group = group
        self.requested_names: list[str] = []

    async def get_datasource_by_group_name_async(self, name: str):
        self.requested_names.append(name)
        return self.group if name == "mysql-fxcjg_ai" else None


class _Dao:
    def __init__(self, conflicts: list[dict[str, Any]] | None = None):
        self.conflicts = conflicts or []

    async def list_source_binding_conflicts_async(
        self,
        datasource_group_id: str,
        physical_table: str,
        *,
        exclude_object_type_id: int = 0,
    ):
        assert datasource_group_id == "group-1"
        assert physical_table == "orders"
        return list(self.conflicts)


def _existing(*, status: str = "draft") -> dict[str, Any]:
    return {
        "id": 11,
        "object_type_name": "sales_order",
        "display_name": "订单",
        "description": "销售订单",
        "status": status,
        "write_mode": "read_only",
        "ontology_id": 7,
        "source_binding": {
            "datasource_group_id": "group-1",
            "physical_table": "orders",
            "source_kind": "table",
            "column_mappings": {"order_no": "order_id", "customer_id": "user_id"},
        },
        "properties": [
            {
                "property_name": "order_no",
                "display_name": "订单编号",
                "description": "",
                "value_type": "String",
                "is_identifier": True,
                "is_title": True,
                "derivation": None,
            },
            {
                "property_name": "customer_id",
                "display_name": "客户ID",
                "description": "",
                "value_type": "String",
                "is_identifier": False,
                "is_title": False,
                "derivation": None,
            },
        ],
    }


class _Ontology:
    def __init__(self, existing: dict[str, Any] | None = None):
        self.existing = existing
        self.calls: list[tuple[Any, ...]] = []

    async def list_ontologies_async(self):
        return [{"id": 7, "ontology_name": "ecommerce", "display_name": "电商本体", "description": "订单与客户"}]

    async def get_object_type_async(self, _name: str):
        return self.existing

    async def list_relations_async(self):
        return []

    async def upsert_ontology_async(self, name, payload, **kwargs):
        self.calls.append(("ontology", name, payload, kwargs))
        return {"id": 7, "ontology_name": name, **payload}

    async def upsert_object_type_async(self, name, payload, **kwargs):
        self.calls.append(("object", name, payload, kwargs))
        return {"object_type_name": name, **payload}

    async def set_source_binding_async(self, name, payload, **kwargs):
        self.calls.append(("binding", name, payload, kwargs))
        return payload

    async def upsert_relation_async(self, name, payload, **kwargs):
        self.calls.append(("relation", name, payload, kwargs))
        return payload


def _service(
    *,
    group: dict[str, Any] | None | object = _DEFAULT,
    existing: dict[str, Any] | None = None,
    conflicts: list[dict[str, Any]] | None = None,
) -> tuple[OntologyModelingImportService, _Ontology, _Manager]:
    ontology = _Ontology(existing)
    group_value = _group() if group is _DEFAULT else group
    manager = _Manager(cast(dict[str, Any] | None, group_value))
    return (
        OntologyModelingImportService(
            ontology=ontology,
            datasource_manager=manager,
            ontology_dao=cast(Any, _Dao(conflicts)),
        ),
        ontology,
        manager,
    )


def _preview(service: OntologyModelingImportService, content: str | None = None):
    return asyncio.run(service.preview_async(content or _content()))


def _patch_transaction(monkeypatch) -> dict[str, bool]:
    state = {"entered": False}

    @asynccontextmanager
    async def _scope():
        state["entered"] = True
        yield SimpleNamespace()

    monkeypatch.setattr(
        "apps.chat_data_app.services.ontology.modeling_import_service.transaction_scope",
        _scope,
    )
    return state


def test_preview_matches_group_physical_table_and_is_applyable():
    service, _, manager = _service()

    result = _preview(service)

    assert manager.requested_names == ["mysql-fxcjg_ai"]
    assert result["can_apply"] is True
    assert result["scope"]["datasource_group_id"] == "group-1"
    assert result["objects"][0]["physical_table"] == "orders"
    assert result["objects"][0]["source_kind"] == "table"
    assert result["summary"]["physical_source_count"] == 1
    assert result["digest"]


def test_preview_supports_view_metadata():
    service, _, _ = _service(group=_group(table_type="view"))
    result = _preview(service)
    assert result["objects"][0]["source_kind"] == "view"


@pytest.mark.parametrize(
    ("content", "group", "code"),
    [
        (_content(table="missing"), _group(), "PHYSICAL_TABLE_NOT_FOUND"),
        (_content(source_type="hive"), _group(), "PHYSICAL_SOURCE_TYPE_MISMATCH"),
        (_content(database="other"), _group(), "PHYSICAL_DATABASE_MISMATCH"),
        (_content(), None, "DATASOURCE_GROUP_NOT_FOUND"),
    ],
)
def test_preview_blocks_unresolvable_physical_source(content, group, code):
    service, _, _ = _service(group=group)
    result = _preview(service, content)
    assert any(item["code"] == code for item in result["blocking_issues"])


def test_preview_blocks_column_and_type_mismatch():
    service, _, _ = _service(group=_group(columns=[{"name": "order_id", "type": "bigint"}]))
    result = _preview(service)
    codes = {item["code"] for item in result["blocking_issues"]}
    assert "PHYSICAL_COLUMN_NOT_FOUND" in codes
    assert "PROPERTY_TYPE_MISMATCH" in codes


def _enum_content(enum_ref: str = "order_status") -> str:
    return _content().replace(
        """      - property_name: customer_id
        display_name: 客户ID
        value_type: String
        physical_column: user_id""",
        f"""      - property_name: customer_id
        display_name: 客户ID
        value_type: enum
        enum_ref: {enum_ref}
        physical_column: user_id""",
    )


class _EnumService:
    def __init__(self, names: set[str]):
        self.names = names
        self.requested: list[tuple[str, str]] = []

    async def get_enum_async(self, name: str, domain: str = ""):
        self.requested.append((domain, name))
        return {"enum_name": name} if name in self.names else None


def _patch_enum_service(monkeypatch, stub: _EnumService) -> _EnumService:
    monkeypatch.setattr(
        "apps.chat_data_app.services.ontology.modeling_import_service.global_enum_service",
        stub,
    )
    return stub


def test_preview_resolves_enum_ref_without_type_mismatch(monkeypatch):
    stub = _patch_enum_service(monkeypatch, _EnumService({"order_status"}))
    service, _, _ = _service()

    result = _preview(service, _enum_content("trade:order_status"))

    assert result["blocking_issues"] == []
    assert stub.requested == [("trade", "order_status")]


def test_preview_blocks_missing_platform_enum(monkeypatch):
    _patch_enum_service(monkeypatch, _EnumService(set()))
    service, _, _ = _service()

    result = _preview(service, _enum_content())

    codes = {item["code"] for item in result["blocking_issues"]}
    assert "PROPERTY_ENUM_NOT_FOUND" in codes


def test_property_payload_carries_enum_ref():
    item = parse_modeling_document(_enum_content()).objects[0]

    payload = OntologyModelingImportService._property_payload(item, item.properties[1])

    assert payload["value_type"] == "enum"
    assert payload["enum_ref"] == "order_status"


def test_preview_reports_occupancy_and_invalid_derivation():
    content = _content().replace(
        """      - property_name: customer_id
        display_name: 客户ID
        value_type: String
        physical_column: user_id""",
        """      - property_name: customer_id
        display_name: 客户ID
        value_type: String
        derivation:
          kind: expression
          expression: missing_column + 1""",
    )
    service, _, _ = _service(conflicts=[{"object_type_id": 99, "object_type_name": "legacy"}])
    result = _preview(service, content)
    codes = {item["code"] for item in result["blocking_issues"]}
    assert "SOURCE_TABLE_ALREADY_OCCUPIED" in codes
    assert "DERIVATION_EXPRESSION_INVALID" in codes


def test_apply_requires_matching_preview_digest(monkeypatch):
    service, _, _ = _service()
    state = _patch_transaction(monkeypatch)
    preview = _preview(service)

    with pytest.raises(ModelingImportError, match="发生变化"):
        asyncio.run(
            service.apply_async(
                _content(datasource_group_name="another-group"),
                expected_digest=preview["digest"],
            )
        )
    assert state["entered"] is False


def test_apply_writes_object_and_physical_binding(monkeypatch):
    service, ontology, _ = _service()
    state = _patch_transaction(monkeypatch)

    async def _readback(_plan):
        return {"objects": [{"object_type_name": "sales_order"}], "relations": []}

    monkeypatch.setattr(service, "_readback_async", _readback)
    preview = _preview(service)
    result = asyncio.run(
        service.apply_async(
            _content(),
            expected_digest=preview["digest"],
        )
    )

    assert result["objects"][0]["status"] == "applied"
    assert [call[0] for call in ontology.calls] == ["object", "binding"]
    assert ontology.calls[1][2] == {
        "datasource_group_id": "group-1",
        "physical_table": "orders",
        "source_kind": "table",
        "column_mappings": {"order_no": "order_id", "customer_id": "user_id"},
    }
    assert state["entered"] is True


def test_auto_reuse_and_explicit_update(monkeypatch):
    service, ontology, _ = _service(existing=_existing())
    state = _patch_transaction(monkeypatch)

    async def _readback(_plan):
        return {"objects": [], "relations": []}

    monkeypatch.setattr(service, "_readback_async", _readback)
    preview = _preview(service, _content(action="auto"))
    asyncio.run(
        service.apply_async(
            _content(action="auto"),
            expected_digest=preview["digest"],
        )
    )
    assert preview["objects"][0]["action"] == "reuse"
    assert ontology.calls == []
    assert state["entered"] is True

    service, ontology, _ = _service(existing=_existing())
    monkeypatch.setattr(service, "_readback_async", _readback)
    preview = _preview(service, _content(action="update"))
    asyncio.run(
        service.apply_async(
            _content(action="update"),
            expected_digest=preview["digest"],
        )
    )
    object_call = next(call for call in ontology.calls if call[0] == "object")
    assert object_call[3]["allow_overwrite"] is True


def test_update_blocks_property_removal(monkeypatch):
    existing = _existing(status="certified")
    existing["properties"].append(
        {
            "property_name": "legacy",
            "display_name": "旧字段",
            "description": "",
            "value_type": "String",
            "is_identifier": False,
            "is_title": False,
            "derivation": None,
        }
    )
    service, _, _ = _service(existing=existing)

    preview = _preview(service, _content(action="update"))

    assert preview["can_apply"] is False
    assert any(item["code"] == "OBJECT_PROPERTY_REMOVAL_BLOCKED" for item in preview["blocking_issues"])


def _unbound_content(*, datasource_group_name: str = "", with_source: bool = False) -> str:
    """先建模、后绑定的主文件：可省略数据源组与对象 physical_source。"""
    lines = ["format: chatdata.ontology-modeling", "schema_version: 1"]
    if datasource_group_name:
        lines.append(f"datasource_group_name: {datasource_group_name}")
    lines.extend(
        [
            "ontology:",
            "  ontology_name: ecommerce",
            "  display_name: 电商本体",
            "  description: 订单与客户",
            "objects:",
            "  - import_mode: create",
            "    object_type_name: sales_order",
            "    display_name: 订单",
            "    description: 销售订单",
        ]
    )
    if with_source:
        lines.extend(
            [
                "    physical_source:",
                "      source_type: mysql",
                "      database: fxcjg_ai",
                "      table: orders",
            ]
        )
    lines.extend(
        [
            "    identifier_properties: [order_no]",
            "    title_property: order_no",
            "    properties:",
            "      - property_name: order_no",
            "        display_name: 订单编号",
            "        value_type: String",
            "        physical_column: order_id",
            "relations: []",
        ]
    )
    return "\n".join(lines)


def test_preview_allows_modeling_first_without_datasource_group():
    service, _, manager = _service()

    result = _preview(service, _unbound_content())

    assert manager.requested_names == []
    assert result["can_apply"] is True
    assert result["scope"]["bound"] is False
    assert result["objects"][0]["binding_status"] == "unbound"
    assert result["objects"][0]["physical_source"] is None
    assert result["summary"]["physical_source_count"] == 0
    assert [item["code"] for item in result["warnings"]] == ["DATASOURCE_GROUP_UNBOUND"]


def test_preview_warns_when_declared_physical_source_is_skipped():
    service, _, _ = _service()

    result = _preview(service, _unbound_content(with_source=True))

    assert result["can_apply"] is True
    assert result["objects"][0]["binding_status"] == "unbound"
    assert [item["code"] for item in result["warnings"]] == [
        "DATASOURCE_GROUP_UNBOUND",
        "PHYSICAL_SOURCE_SKIPPED",
    ]


def test_preview_leaves_object_unbound_inside_known_group():
    service, _, manager = _service()

    result = _preview(service, _unbound_content(datasource_group_name="mysql-fxcjg_ai"))

    assert manager.requested_names == ["mysql-fxcjg_ai"]
    assert result["scope"]["bound"] is True
    assert result["objects"][0]["binding_status"] == "unbound"
    assert [item["code"] for item in result["warnings"]] == ["OBJECT_SOURCE_UNBOUND"]
    assert result["can_apply"] is True


def test_preview_validates_derivation_references_on_unbound_object():
    content = _unbound_content().replace(
        "relations: []",
        """      - property_name: amount_copy
        display_name: 金额副本
        value_type: Decimal
        derivation:
          kind: expression
          expression: missing_column + 1
relations: []""",
    )
    service, _, _ = _service()

    result = _preview(service, content)

    assert result["can_apply"] is False
    assert any(item["code"] == "DERIVATION_EXPRESSION_INVALID" for item in result["blocking_issues"])


def test_apply_creates_unbound_object_without_source_binding(monkeypatch):
    service, ontology, _ = _service()
    _patch_transaction(monkeypatch)

    async def _readback(_plan):
        return {"objects": [{"object_type_name": "sales_order"}], "relations": []}

    monkeypatch.setattr(service, "_readback_async", _readback)
    preview = _preview(service, _unbound_content())
    result = asyncio.run(
        service.apply_async(
            _unbound_content(),
            expected_digest=preview["digest"],
        )
    )

    assert result["objects"][0]["status"] == "applied"
    assert [call[0] for call in ontology.calls] == ["object"]
    payload = ontology.calls[0][2]
    assert payload["ontology_id"] == 7
    assert [prop["property_name"] for prop in payload["properties"]] == ["order_no"]
