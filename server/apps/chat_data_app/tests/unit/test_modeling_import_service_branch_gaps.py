"""建模导入服务分支补齐：应用校验、组/本体解析、复用/更新冲突、关系计划与回读。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, cast

import pytest

from apps.chat_data_app.services.ontology.modeling_import_schema import (
    ModelingImportError,
    parse_modeling_document,
)
from apps.chat_data_app.services.ontology.modeling_import_service import (
    OntologyModelingImportService,
)

GRAPH = "apps.chat_data_app.services.ontology.modeling_import_service"
_DEFAULT = object()


ONTOLOGY_ROW = {
    "id": 7,
    "ontology_name": "ecommerce",
    "display_name": "电商本体",
    "description": "订单与客户",
}


def _single_content(
    *,
    action: str = "create",
    identifier: str = "[order_no]",
    title: str = "order_no",
    display_name: str = "订单",
    source_type: str = "mysql",
    database: str = "fxcjg_ai",
    table: str = "orders",
) -> str:
    return f"""
format: chatdata.ontology-modeling
schema_version: 1
datasource_group_name: mysql-fxcjg_ai
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
  description: 订单与客户
objects:
  - import_mode: {action}
    object_type_name: sales_order
    display_name: {display_name}
    description: 销售订单
    physical_source:
      source_type: {source_type}
      database: {database}
      table: {table}
    identifier_properties: {identifier}
    title_property: {title}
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


RELATION_BLOCK = """relations:
  - import_mode: {action}
    relation_type_name: order_belongs_to_customer
    from_object_type_name: sales_order
    to_object_type_name: customer
    multiplicity: {multiplicity}
    from_columns: [{from_columns}]
    to_columns: [{to_columns}]
"""


def _two_object_content(
    *,
    relation_action: str = "create",
    multiplicity: str = "many_to_one",
    from_columns: str = "customer_id",
    to_columns: str = "customer_id",
) -> str:
    relation = RELATION_BLOCK.format(
        action=relation_action,
        multiplicity=multiplicity,
        from_columns=from_columns,
        to_columns=to_columns,
    )
    return f"""
format: chatdata.ontology-modeling
schema_version: 1
datasource_group_name: mysql-fxcjg_ai
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
  description: 订单与客户
objects:
  - import_mode: create
    object_type_name: sales_order
    display_name: 订单
    description: 销售订单
    physical_source:
      source_type: mysql
      database: fxcjg_ai
      table: orders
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
  - import_mode: create
    object_type_name: customer
    display_name: 客户
    description: 客户主数据
    physical_source:
      source_type: mysql
      database: fxcjg_ai
      table: customers
    identifier_properties: [customer_id]
    title_property: customer_id
    properties:
      - property_name: customer_id
        display_name: 客户ID
        value_type: String
        physical_column: user_id
{relation}"""


def _group() -> dict[str, Any]:
    return {
        "group_id": "group-1",
        "group_name": "mysql-fxcjg_ai",
        "source_type": "mysql",
        "source_config": {"database": "fxcjg_ai"},
        "ds_tables": [
            {
                "table_name": "orders",
                "table_type": "table",
                "columns": [
                    {"name": "order_id", "type": "varchar(64)"},
                    {"name": "user_id", "type": "varchar(64)"},
                ],
            },
            {
                "table_name": "customers",
                "table_type": "table",
                "columns": [{"name": "user_id", "type": "varchar(64)"}],
            },
        ],
    }


class _Manager:
    def __init__(self, group: dict[str, Any] | None):
        self.group = group

    async def get_datasource_by_group_name_async(self, name: str):
        return self.group if name == "mysql-fxcjg_ai" else None


class _Dao:
    def __init__(self, conflicts: list[dict[str, Any]] | None = None):
        self.conflicts = conflicts or []

    async def list_source_binding_conflicts_async(self, *_args, **_kwargs):
        return list(self.conflicts)


class _Ontology:
    """可写的本体服务桩：对象/关系写回后供 readback 读取。"""

    def __init__(
        self,
        *,
        ontologies: list[dict[str, Any]] | None = None,
        objects: dict[str, dict[str, Any]] | None = None,
        relations: list[dict[str, Any]] | None = None,
    ):
        self.ontologies = [dict(row) for row in (ontologies if ontologies is not None else [ONTOLOGY_ROW])]
        self.objects = {name: dict(row) for name, row in (objects or {}).items()}
        self.relations = [dict(row) for row in (relations or [])]
        self.calls: list[tuple[Any, ...]] = []

    async def list_ontologies_async(self):
        return [dict(row) for row in self.ontologies]

    async def get_object_type_async(self, name: str):
        row = self.objects.get(name)
        return dict(row) if row else None

    async def list_relations_async(self):
        return [dict(row) for row in self.relations]

    async def upsert_ontology_async(self, name, payload, **kwargs):
        self.calls.append(("ontology", name, payload, kwargs))
        return {"id": 7, "ontology_name": name, **payload}

    async def upsert_object_type_async(self, name, payload, **kwargs):
        self.calls.append(("object", name, payload, kwargs))
        row = {
            "object_type_name": name,
            "status": "draft",
            "properties": list(payload.get("properties") or []),
            "source_binding": {},
        }
        self.objects[name] = row
        return row

    async def set_source_binding_async(self, name, payload, **kwargs):
        self.calls.append(("binding", name, payload, kwargs))
        self.objects.setdefault(name, {"object_type_name": name, "properties": []})["source_binding"] = payload
        return payload

    async def upsert_relation_async(self, name, payload, **kwargs):
        self.calls.append(("relation", name, payload, kwargs))
        row = {"relation_type_name": name, **payload}
        self.relations = [item for item in self.relations if item.get("relation_type_name") != name] + [row]
        return row


def _service(
    *,
    group: dict[str, Any] | None | object = _DEFAULT,
    ontologies: list[dict[str, Any]] | None = None,
    objects: dict[str, dict[str, Any]] | None = None,
    relations: list[dict[str, Any]] | None = None,
    conflicts: list[dict[str, Any]] | None = None,
) -> tuple[OntologyModelingImportService, _Ontology]:
    ontology = _Ontology(ontologies=ontologies, objects=objects, relations=relations)
    group_value = _group() if group is _DEFAULT else group
    manager = _Manager(cast(dict[str, Any] | None, group_value))
    service = OntologyModelingImportService(
        ontology=ontology,
        datasource_manager=manager,
        ontology_dao=cast(Any, _Dao(conflicts)),
    )
    return service, ontology


def _preview(service: OntologyModelingImportService, content: str) -> dict[str, Any]:
    return asyncio.run(service.preview_async(content))


def _patch_transaction(monkeypatch) -> dict[str, bool]:
    state = {"entered": False}

    @asynccontextmanager
    async def scope():
        state["entered"] = True
        yield None

    monkeypatch.setattr(f"{GRAPH}.transaction_scope", scope)
    return state


def _existing_object(*, status: str = "draft", **overrides) -> dict[str, Any]:
    row: dict[str, Any] = {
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
    row.update(overrides)
    return row


def _existing_relation(**overrides) -> dict[str, Any]:
    row = {
        "relation_type_name": "order_belongs_to_customer",
        "from_object_type_name": "sales_order",
        "to_object_type_name": "customer",
        "multiplicity": "many_to_one",
        "from_columns": ["customer_id"],
        "to_columns": ["customer_id"],
        "from_display_name": "",
        "to_display_name": "",
        "from_verbalize": "",
        "to_verbalize": "",
        "description": "",
    }
    row.update(overrides)
    return row


def _codes(result: dict[str, Any]) -> set[str]:
    return {item["code"] for item in result["blocking_issues"]}


# ---------- 应用请求校验 ----------


def test_validate_apply_request_requires_digest_and_reports_blockers():
    plan = {"digest": "abc", "blocking_issues": []}
    with pytest.raises(ModelingImportError, match="必须提供 preview_digest"):
        OntologyModelingImportService._validate_apply_request(plan, " ")
    plan = {
        "digest": "abc",
        "blocking_issues": [{"code": "X", "subject": "", "message": "坏表"}],
    }
    with pytest.raises(ModelingImportError, match="1 个阻断问题.*坏表"):
        OntologyModelingImportService._validate_apply_request(plan, "abc")


def test_resolve_group_without_name_marks_unbound_without_blocking():
    service, _ = _service()
    blocking: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    assert asyncio.run(service._resolve_group_async(" ", blocking, warnings)) is None

    assert blocking == []
    assert [item["code"] for item in warnings] == ["DATASOURCE_GROUP_UNBOUND"]


# ---------- 本体解析 ----------


def test_preview_creates_ontology_when_absent():
    service, _ = _service(ontologies=[])
    result = _preview(service, _single_content())
    assert result["ontology"] == {
        "ontology_name": "ecommerce",
        "display_name": "电商本体",
        "action": "create",
        "exists": False,
    }


def test_preview_blocks_ontology_metadata_conflict():
    conflicting = {**ONTOLOGY_ROW, "display_name": "另一个本体"}
    service, _ = _service(ontologies=[conflicting])
    result = _preview(service, _single_content())
    assert "ONTOLOGY_METADATA_CONFLICT" in _codes(result)


# ---------- 对象计划 ----------


def test_auto_object_without_group_falls_back_to_create():
    service, _ = _service(group=None)
    result = _preview(service, _single_content(action="auto"))
    assert result["objects"][0]["action"] == "create"
    assert result["blocking_issues"][0]["code"] == "DATASOURCE_GROUP_NOT_FOUND"


def test_create_conflict_and_missing_existing_are_blocked():
    service, _ = _service(objects={"sales_order": _existing_object()})
    result = _preview(service, _single_content(action="create"))
    assert "CREATE_CONFLICT" in _codes(result)

    service, _ = _service()
    result = _preview(service, _single_content(action="update"))
    assert "EXISTING_ENTITY_NOT_FOUND" in _codes(result)


def test_reuse_mismatch_reports_every_field():
    existing = _existing_object(
        display_name="旧名称",
        description="旧描述",
        write_mode="action_writable",
        ontology_id=999,
        source_binding={
            "datasource_group_id": "other-group",
            "physical_table": "other_table",
            "source_kind": "view",
            "column_mappings": {"order_no": "legacy"},
        },
        properties=[
            {
                "property_name": "order_no",
                "display_name": "旧编号",
                "description": "",
                "value_type": "String",
                "is_identifier": True,
                "is_title": True,
                "derivation": None,
            }
        ],
    )
    service, _ = _service(objects={"sales_order": existing})
    result = _preview(service, _single_content(action="reuse"))
    issues = [item for item in result["blocking_issues"] if item["code"] == "REUSE_OBJECT_MISMATCH"]
    assert len(issues) == 1
    for field in (
        "ontology_id",
        "display_name",
        "description",
        "write_mode",
        "datasource_group_id",
        "physical_table",
        "source_kind",
        "column_mappings",
        "properties",
    ):
        assert field in issues[0]["message"]


def test_certified_identifier_and_title_change_are_blocked():
    existing = _existing_object(status="certified")
    service, _ = _service(objects={"sales_order": existing})
    result = _preview(
        service,
        _single_content(action="update", identifier="[customer_id]", title="customer_id"),
    )
    codes = _codes(result)
    assert "CERTIFIED_IDENTIFIER_CHANGE_BLOCKED" in codes
    assert "CERTIFIED_TITLE_CHANGE_BLOCKED" in codes


# ---------- 关系计划 ----------


def test_preview_resolves_relation_auto_action():
    service, _ = _service()
    result = _preview(service, _two_object_content(relation_action="auto"))
    assert result["relations"][0]["action"] == "create"
    assert result["summary"]["relation_actions"]["create"] == 1

    service, _ = _service(ontologies=[ONTOLOGY_ROW], relations=[_existing_relation()])
    result = _preview(service, _two_object_content(relation_action="auto"))
    assert result["relations"][0]["action"] == "reuse"
    assert result["can_apply"] is True


def test_preview_blocks_reuse_relation_mismatch():
    service, _ = _service(ontologies=[ONTOLOGY_ROW], relations=[_existing_relation(multiplicity="one_to_one")])
    result = _preview(service, _two_object_content(relation_action="reuse"))
    assert "REUSE_RELATION_MISMATCH" in _codes(result)


def test_preview_warns_on_explicit_relation_update():
    service, _ = _service(ontologies=[ONTOLOGY_ROW], relations=[_existing_relation()])
    result = _preview(service, _two_object_content(relation_action="update"))
    assert [item["code"] for item in result["warnings"]] == ["RELATION_UPDATE_EXPLICIT"]


@pytest.mark.parametrize(
    ("multiplicity", "from_columns", "to_columns", "code"),
    [
        ("many_to_one", "missing_prop", "customer_id", "RELATION_FROM_COLUMNS_INVALID"),
        ("many_to_one", "customer_id", "order_no", "RELATION_TO_COLUMNS_INVALID"),
        ("one_to_one", "customer_id", "customer_id", "RELATION_FROM_COLUMNS_INVALID"),
    ],
)
def test_preview_blocks_invalid_relation_columns(multiplicity, from_columns, to_columns, code):
    service, _ = _service()
    result = _preview(
        service,
        _two_object_content(
            multiplicity=multiplicity,
            from_columns=from_columns,
            to_columns=to_columns,
        ),
    )
    assert code in _codes(result)


def test_validate_relation_columns_without_object_plans_reports_both_sides():
    service, _ = _service()
    document = parse_modeling_document(_two_object_content())
    blocking: list[dict[str, str]] = []
    service._validate_relation_columns(document.relations[0], {}, blocking)
    assert {item["code"] for item in blocking} == {
        "RELATION_FROM_COLUMNS_INVALID",
        "RELATION_TO_COLUMNS_INVALID",
    }


# ---------- 应用与回读 ----------


def test_apply_creates_ontology_objects_and_relations(monkeypatch):
    service, ontology = _service(ontologies=[])
    state = _patch_transaction(monkeypatch)
    content = _two_object_content()
    preview = _preview(service, content)

    result = asyncio.run(service.apply_async(content, expected_digest=preview["digest"]))

    assert state["entered"] is True
    assert result["ontology"] == {"ontology_name": "ecommerce", "action": "create"}
    assert [item["status"] for item in result["objects"]] == ["applied", "applied"]
    assert result["relations"] == [{"relation_type_name": "order_belongs_to_customer", "status": "applied"}]
    assert [call[0] for call in ontology.calls] == [
        "ontology",
        "object",
        "binding",
        "object",
        "binding",
        "relation",
    ]
    assert result["readback"]["objects"][0] == {
        "object_type_name": "sales_order",
        "physical_table": "orders",
        "source_kind": "table",
        "property_count": 2,
    }
    assert result["readback"]["relations"] == [
        {
            "relation_type_name": "order_belongs_to_customer",
            "from_object_type_name": "sales_order",
            "to_object_type_name": "customer",
        }
    ]


def test_apply_reuses_existing_relation(monkeypatch):
    service, ontology = _service(relations=[_existing_relation()])
    _patch_transaction(monkeypatch)
    content = _two_object_content(relation_action="reuse")
    preview = _preview(service, content)

    result = asyncio.run(service.apply_async(content, expected_digest=preview["digest"]))

    assert result["relations"] == [{"relation_type_name": "order_belongs_to_customer", "status": "reused"}]
    assert "relation" not in [call[0] for call in ontology.calls]


def test_apply_reuses_existing_object_without_writing(monkeypatch):
    service, ontology = _service(objects={"sales_order": _existing_object()})
    _patch_transaction(monkeypatch)
    content = _single_content(action="reuse")
    preview = _preview(service, content)

    result = asyncio.run(service.apply_async(content, expected_digest=preview["digest"]))

    assert result["objects"] == [{"object_type_name": "sales_order", "status": "reused"}]
    assert ontology.calls == []


def test_apply_fails_when_readback_object_missing(monkeypatch):
    service, ontology = _service()
    _patch_transaction(monkeypatch)
    content = _single_content()
    preview = _preview(service, content)

    async def _drop_object(_name):
        return None

    # 写后回读拿不到对象 → 明确报错
    ontology.get_object_type_async = _drop_object  # type: ignore[method-assign]
    with pytest.raises(ModelingImportError, match="回读对象类型失败"):
        asyncio.run(service.apply_async(content, expected_digest=preview["digest"]))


def test_validate_apply_request_rejects_stale_digest():
    plan = {"digest": "new", "blocking_issues": []}
    with pytest.raises(ModelingImportError, match="预览后发生变化"):
        OntologyModelingImportService._validate_apply_request(plan, "old")


# ---------- 物理源解析 ----------


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (_single_content(table="missing"), "PHYSICAL_TABLE_NOT_FOUND"),
        (_single_content(source_type="hive"), "PHYSICAL_SOURCE_TYPE_MISMATCH"),
        (_single_content(database="other_db"), "PHYSICAL_DATABASE_MISMATCH"),
    ],
)
def test_preview_blocks_unresolvable_physical_source(content, code):
    service, _ = _service()
    assert code in _codes(_preview(service, content))


def test_auto_object_with_existing_and_group_missing_plan_is_reuse():
    service, _ = _service(group=None, objects={"sales_order": _existing_object()})
    result = _preview(service, _single_content(action="auto"))
    assert result["objects"][0]["action"] == "reuse"


def test_auto_object_with_existing_and_table_is_reuse():
    service, _ = _service(objects={"sales_order": _existing_object()})
    result = _preview(service, _single_content(action="auto"))
    assert result["objects"][0]["action"] == "reuse"
    assert result["can_apply"] is True


def test_resolve_object_plan_action_without_payload_defaults_to_create():
    document = parse_modeling_document(_single_content(action="auto"))
    plan = {"item": document.objects[0], "action": "auto", "existing": None, "payload": None}
    OntologyModelingImportService._resolve_object_plan_action(plan)
    assert plan["action"] == "create"


def test_preview_blocks_missing_physical_column():
    content = _single_content().replace("physical_column: order_id", "physical_column: missing_col")
    service, _ = _service()
    assert "PHYSICAL_COLUMN_NOT_FOUND" in _codes(_preview(service, content))


def test_preview_blocks_physical_type_mismatch():
    group = _group()
    group["ds_tables"][0]["columns"][0] = {"name": "order_id", "type": "bigint"}
    service, _ = _service(group=group)
    assert "PROPERTY_TYPE_MISMATCH" in _codes(_preview(service, _single_content()))


def test_preview_blocks_invalid_expression_derivation():
    content = _single_content().replace(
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
    service, _ = _service()
    assert "DERIVATION_EXPRESSION_INVALID" in _codes(_preview(service, content))


def test_preview_reports_source_table_occupancy_owners():
    service, _ = _service(conflicts=[{"object_type_id": 9}, {"object_type_name": "legacy"}])
    result = _preview(service, _single_content())
    issue = next(item for item in result["blocking_issues"] if item["code"] == "SOURCE_TABLE_ALREADY_OCCUPIED")
    assert "legacy" in issue["message"]
    assert "9" in issue["message"]


# ---------- 对象更新红线 ----------


def test_update_blocks_property_removal():
    existing = _existing_object()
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
    service, _ = _service(objects={"sales_order": existing})
    result = _preview(service, _single_content(action="update"))
    assert "OBJECT_PROPERTY_REMOVAL_BLOCKED" in _codes(result)


@pytest.mark.parametrize("status", ["draft", "certified"])
def test_update_without_removal_or_certified_change_is_allowed(status):
    service, _ = _service(objects={"sales_order": _existing_object(status=status)})
    result = _preview(service, _single_content(action="update"))
    assert result["blocking_issues"] == []
    assert result["can_apply"] is True


def test_certified_title_only_change_is_blocked():
    service, _ = _service(objects={"sales_order": _existing_object(status="certified")})
    result = _preview(service, _single_content(action="update", title="customer_id"))
    codes = _codes(result)
    assert "CERTIFIED_TITLE_CHANGE_BLOCKED" in codes
    assert "CERTIFIED_IDENTIFIER_CHANGE_BLOCKED" not in codes
