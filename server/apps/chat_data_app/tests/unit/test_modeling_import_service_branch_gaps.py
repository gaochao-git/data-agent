"""建模导入服务分支补齐：应用校验、本体解析、关系计划与回读。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, cast

import pytest

from apps.chat_data_app.services.ontology.modeling_import_schema import ModelingImportError
from apps.chat_data_app.services.ontology.modeling_import_service import (
    OntologyModelingImportService,
)

GRAPH = "apps.chat_data_app.services.ontology.modeling_import_service"


ONTOLOGY_ROW = {
    "id": 7,
    "ontology_name": "ecommerce",
    "display_name": "电商本体",
    "description": "订单与客户",
}


def _single_content() -> str:
    return """
format: chatdata.ontology-modeling
schema_version: 1
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
  description: 订单与客户
objects:
  - object_type_name: sales_order
    display_name: 订单
    description: 销售订单
    identifier_properties: [order_no]
    title_property: order_no
    properties:
      - property_name: order_no
        display_name: 订单编号
        value_type: String
      - property_name: customer_id
        display_name: 客户ID
        value_type: String
relations: []
"""


def _two_object_content() -> str:
    return """
format: chatdata.ontology-modeling
schema_version: 1
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
  description: 订单与客户
objects:
  - object_type_name: sales_order
    display_name: 订单
    description: 销售订单
    identifier_properties: [order_no]
    title_property: order_no
    properties:
      - property_name: order_no
        display_name: 订单编号
        value_type: String
      - property_name: customer_id
        display_name: 客户ID
        value_type: String
  - object_type_name: customer
    display_name: 客户
    description: 客户主数据
    identifier_properties: [customer_id]
    title_property: customer_id
    properties:
      - property_name: customer_id
        display_name: 客户ID
        value_type: String
relations:
  - relation_type_name: order_belongs_to_customer
    from_object_type_name: sales_order
    to_object_type_name: customer
    multiplicity: many_to_one
    from_columns: [customer_id]
    to_columns: [customer_id]
"""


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

    async def get_object_type_async(self, name: str, **_kwargs):
        row = self.objects.get(name)
        return dict(row) if row else None

    async def list_relations_async(self, **_kwargs):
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
        }
        self.objects[name] = row
        return row

    async def upsert_relation_async(self, name, payload, **kwargs):
        self.calls.append(("relation", name, payload, kwargs))
        row = {"relation_type_name": name, **payload}
        self.relations = [item for item in self.relations if item.get("relation_type_name") != name] + [row]
        return row


def _service(
    *,
    ontologies: list[dict[str, Any]] | None = None,
    objects: dict[str, dict[str, Any]] | None = None,
    relations: list[dict[str, Any]] | None = None,
) -> tuple[OntologyModelingImportService, _Ontology]:
    ontology = _Ontology(ontologies=ontologies, objects=objects, relations=relations)
    return OntologyModelingImportService(ontology=cast(Any, ontology)), ontology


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
    }
    row.update(overrides)
    return row


# ---------- 应用请求校验 ----------


def test_validate_apply_request_requires_digest():
    with pytest.raises(ModelingImportError, match="必须提供 preview_digest"):
        OntologyModelingImportService._validate_apply_request({"digest": "abc"}, " ")


def test_validate_apply_request_rejects_stale_digest():
    plan = {"digest": "new"}
    with pytest.raises(ModelingImportError, match="预览后发生变化"):
        OntologyModelingImportService._validate_apply_request(plan, "old")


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


def test_preview_updates_existing_ontology_even_if_metadata_differs():
    """本体元数据差异不再阻断：导入按本体整体覆盖，校验交给写入层。"""
    conflicting = {**ONTOLOGY_ROW, "display_name": "另一个本体"}
    service, _ = _service(ontologies=[conflicting])

    result = _preview(service, _single_content())

    assert result["ontology"]["action"] == "update"
    assert result["objects"][0]["action"] == "create"


# ---------- 对象与关系动作 ----------


def test_existing_object_plans_update_without_conflict():
    service, _ = _service(objects={"sales_order": _existing_object()})
    result = _preview(service, _single_content())
    assert result["objects"][0]["action"] == "update"
    assert result["summary"]["object_actions"] == {"create": 0, "update": 1}


def test_preview_resolves_relation_action_by_existence():
    service, _ = _service()
    result = _preview(service, _two_object_content())
    assert result["relations"][0]["action"] == "create"
    assert result["summary"]["relation_actions"]["create"] == 1

    service, _ = _service(ontologies=[ONTOLOGY_ROW], relations=[_existing_relation()])
    result = _preview(service, _two_object_content())
    assert result["relations"][0]["action"] == "update"
    assert result["summary"]["relation_actions"]["update"] == 1


def test_preview_does_not_block_relation_columns():
    """关系列的平台语义由写入层校验，预览不再拦截。"""
    content = _two_object_content().replace("from_columns: [customer_id]", "from_columns: [missing_prop]")
    service, _ = _service()

    result = _preview(service, content)

    assert result["relations"][0]["action"] == "create"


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
    # 只写本体/对象/关系，不再写物理来源绑定
    assert [call[0] for call in ontology.calls] == ["ontology", "object", "object", "relation"]
    assert result["readback"]["objects"][0] == {"object_type_name": "sales_order", "property_count": 2}
    assert result["readback"]["relations"] == [
        {
            "relation_type_name": "order_belongs_to_customer",
            "from_object_type_name": "sales_order",
            "to_object_type_name": "customer",
        }
    ]


def test_apply_updates_existing_relation(monkeypatch):
    """关系已存在时整包覆盖更新。"""
    service, ontology = _service(relations=[_existing_relation()])
    _patch_transaction(monkeypatch)
    content = _two_object_content()
    preview = _preview(service, content)

    result = asyncio.run(service.apply_async(content, expected_digest=preview["digest"]))

    assert result["relations"] == [{"relation_type_name": "order_belongs_to_customer", "status": "applied"}]
    relation_call = next(call for call in ontology.calls if call[0] == "relation")
    assert relation_call[3]["allow_overwrite"] is True


def test_apply_updates_existing_object(monkeypatch):
    service, ontology = _service(objects={"sales_order": _existing_object()})
    _patch_transaction(monkeypatch)
    content = _single_content()
    preview = _preview(service, content)

    result = asyncio.run(service.apply_async(content, expected_digest=preview["digest"]))

    assert result["objects"] == [{"object_type_name": "sales_order", "status": "applied"}]
    object_call = next(call for call in ontology.calls if call[0] == "object")
    assert object_call[3]["allow_overwrite"] is True


def test_apply_fails_when_readback_object_missing(monkeypatch):
    service, ontology = _service()
    _patch_transaction(monkeypatch)
    content = _single_content()
    preview = _preview(service, content)

    async def _drop_object(_name, **_kwargs):
        return None

    # 写后回读拿不到对象 → 明确报错
    ontology.get_object_type_async = _drop_object  # type: ignore[method-assign]
    with pytest.raises(ModelingImportError, match="回读对象类型失败"):
        asyncio.run(service.apply_async(content, expected_digest=preview["digest"]))
