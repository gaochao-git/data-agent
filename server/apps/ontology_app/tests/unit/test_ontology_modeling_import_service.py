"""本体建模导入：动作推导、预览摘要与事务应用（不含物理映射与平台语义校验）。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from apps.ontology_app.services.ontology.modeling_import_service import (
    ModelingImportError,
    OntologyModelingImportService,
)


def _content() -> str:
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


def _existing(*, status: str = "draft") -> dict[str, Any]:
    return {
        "id": 11,
        "object_type_name": "sales_order",
        "display_name": "订单",
        "description": "销售订单",
        "status": status,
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


class _Ontology:
    def __init__(self, existing: dict[str, Any] | None = None):
        self.existing = existing
        self.calls: list[tuple[Any, ...]] = []

    async def list_ontologies_async(self):
        return [{"id": 7, "ontology_name": "ecommerce", "display_name": "电商本体", "description": "订单与客户"}]

    async def get_object_type_async(self, _name: str, **_kwargs):
        return self.existing

    async def list_relations_async(self, **_kwargs):
        return []

    async def upsert_ontology_async(self, name, payload, **kwargs):
        self.calls.append(("ontology", name, payload, kwargs))
        return {"id": 7, "ontology_name": name, **payload}

    async def upsert_object_type_async(self, name, payload, **kwargs):
        self.calls.append(("object", name, payload, kwargs))
        return {"object_type_name": name, **payload}

    async def upsert_relation_async(self, name, payload, **kwargs):
        self.calls.append(("relation", name, payload, kwargs))
        return payload


def _service(*, existing: dict[str, Any] | None = None) -> tuple[OntologyModelingImportService, _Ontology]:
    ontology = _Ontology(existing)
    return OntologyModelingImportService(ontology=ontology), ontology


def _preview(service: OntologyModelingImportService, content: str | None = None):
    return asyncio.run(service.preview_async(content or _content()))


def _patch_transaction(monkeypatch) -> dict[str, bool]:
    state = {"entered": False}

    @asynccontextmanager
    async def _scope():
        state["entered"] = True
        yield SimpleNamespace()

    monkeypatch.setattr(
        "apps.ontology_app.services.ontology.modeling_import_service.transaction_scope",
        _scope,
    )
    return state


def _patch_readback(monkeypatch, service: OntologyModelingImportService) -> None:
    async def _readback(_plan, **_kwargs):
        return {"objects": [{"object_type_name": "sales_order"}], "relations": []}

    monkeypatch.setattr(service, "_readback_async", _readback)


def test_preview_plans_business_ontology_without_physical_mapping():
    service, _ = _service()

    result = _preview(service)

    assert result["objects"][0]["action"] == "create"
    assert result["objects"][0]["object_type_name"] == "sales_order"
    assert result["objects"][0]["property_count"] == 2
    assert result["summary"]["object_count"] == 1
    assert result["summary"]["object_actions"] == {"create": 1, "update": 0}
    assert result["digest"]
    # 预览只做业务建模：既没有物理映射，也没有平台语义阻断
    assert "scope" not in result
    assert "blocking_issues" not in result
    assert "can_apply" not in result
    assert "physical_source" not in result["objects"][0]


def test_preview_does_not_validate_platform_semantics():
    """枚举引用、派生表达式等平台语义由写入层权威校验，预览阶段不重复实现。"""
    content = _content().replace(
        """      - property_name: customer_id
        display_name: 客户ID
        value_type: String""",
        """      - property_name: customer_id
        display_name: 客户ID
        value_type: enum
        enum_ref: not_exist_enum
      - property_name: amount
        display_name: 金额
        value_type: Decimal
        derivation:
          kind: expression
          expression: missing_column + 1""",
    )
    service, _ = _service()

    result = _preview(service, content)

    assert result["objects"][0]["property_count"] == 3
    assert result["digest"]


def test_apply_requires_matching_preview_digest(monkeypatch):
    service, _ = _service()
    state = _patch_transaction(monkeypatch)
    preview = _preview(service)

    with pytest.raises(ModelingImportError, match="发生变化"):
        asyncio.run(
            service.apply_async(
                _content().replace("订单与客户", "订单与客户与商品"),
                expected_digest=preview["digest"],
            )
        )
    assert state["entered"] is False


def test_apply_writes_object_semantics_only(monkeypatch):
    service, ontology = _service()
    state = _patch_transaction(monkeypatch)
    _patch_readback(monkeypatch, service)

    preview = _preview(service)
    result = asyncio.run(service.apply_async(_content(), expected_digest=preview["digest"]))

    assert result["objects"][0]["status"] == "applied"
    # 导入链路只写对象类型，不写任何物理来源绑定
    assert [call[0] for call in ontology.calls] == ["object"]
    payload = ontology.calls[0][2]
    assert payload["ontology_id"] == 7
    assert [prop["property_name"] for prop in payload["properties"]] == ["order_no", "customer_id"]
    assert "source_binding" not in payload
    assert state["entered"] is True


def test_existing_object_is_overwritten_by_whole_bundle(monkeypatch):
    """导入模式按本体整体决定：对象已存在就按整包覆盖更新，不再需要文件声明模式。"""
    service, ontology = _service(existing=_existing())
    _patch_transaction(monkeypatch)
    _patch_readback(monkeypatch, service)

    preview = _preview(service)
    asyncio.run(service.apply_async(_content(), expected_digest=preview["digest"]))

    assert preview["objects"][0]["action"] == "update"
    object_call = next(call for call in ontology.calls if call[0] == "object")
    assert object_call[3]["allow_overwrite"] is True


def test_import_to_new_ontology_ignores_same_name_object_in_other_ontology() -> None:
    """导入到新本体时不能认领其它本体的同名对象（否则会把新建误判成更新认证对象）。"""
    existing = _existing(status="certified")

    class _ScopedOntology(_Ontology):
        async def get_object_type_async(self, _name: str, *, ontology_id=None, **_kwargs):
            return existing if ontology_id == 7 else None

    service = OntologyModelingImportService(ontology=_ScopedOntology(existing))
    preview = _preview(service, _content().replace("ontology_name: ecommerce", "ontology_name: payment_portal"))

    assert preview["objects"][0]["action"] == "create"
    assert preview["objects"][0]["exists"] is False


_BACKING_CONTENT = """
format: chatdata.ontology-modeling
schema_version: 1
ontology:
  ontology_name: medical
  display_name: 医疗本体
objects:
  - object_type_name: doctor
    display_name: 医生
    identifier_properties: [id]
    properties:
      - property_name: id
        value_type: String
  - object_type_name: patient
    display_name: 患者
    identifier_properties: [id]
    properties:
      - property_name: id
        value_type: String
  - object_type_name: visit
    display_name: 就诊
    identifier_properties: [id]
    properties:
      - property_name: id
        value_type: String
relations:
  - relation_type_name: doctor_patients
    relation_kind: backing_object
    from_object_type_name: doctor
    to_object_type_name: patient
    backing_object_type_name: visit
    left_to_backing_link_type_name: visit_doctor
    backing_to_right_link_type_name: visit_patient
  - relation_type_name: visit_patient
    from_object_type_name: visit
    to_object_type_name: patient
    from_columns: [patient_id]
    to_columns: [id]
  - relation_type_name: visit_doctor
    from_object_type_name: visit
    to_object_type_name: doctor
    from_columns: [doctor_id]
    to_columns: [id]
"""


def test_backing_import_preview_exposes_relation_kind_and_plan():
    service, _ = _service()

    preview = _preview(service, _BACKING_CONTENT)

    kinds = {item["relation_type_name"]: item["relation_kind"] for item in preview["relations"]}
    assert kinds == {
        "doctor_patients": "backing_object",
        "visit_patient": "foreign_key",
        "visit_doctor": "foreign_key",
    }


def test_backing_apply_orders_foreign_key_links_before_backing_relation(monkeypatch):
    service, ontology = _service()
    _patch_transaction(monkeypatch)
    _patch_readback(monkeypatch, service)

    preview = _preview(service, _BACKING_CONTENT)
    result = asyncio.run(service.apply_async(_BACKING_CONTENT, expected_digest=preview["digest"]))

    relation_calls = [call for call in ontology.calls if call[0] == "relation"]
    assert [call[1] for call in relation_calls] == ["visit_patient", "visit_doctor", "doctor_patients"]
    backing_payload = relation_calls[-1][2]
    assert backing_payload["relation_kind"] == "backing_object"
    assert backing_payload["multiplicity"] == "many_to_many"
    assert backing_payload["backing_object_type_name"] == "visit"
    assert backing_payload["left_to_backing_link_type_name"] == "visit_doctor"
    assert backing_payload["backing_to_right_link_type_name"] == "visit_patient"
    assert backing_payload["ontology_id"] == 7
    assert [item["relation_type_name"] for item in result["relations"]] == [
        "visit_patient",
        "visit_doctor",
        "doctor_patients",
    ]
