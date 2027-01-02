"""本体建模文件导入：解析、预览和事务化应用。

导入只做业务建模（本体、对象、属性、关系），不解析数据源组、物理表或列映射；
物理映射由平台映射入口单独维护，导入链路不写 source_binding。
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
from collections.abc import Mapping
from typing import Any

from utils.logger import get_logger
from utils.session import transaction_scope

from .modeling_import_schema import (
    ImportObject,
    ImportProperty,
    ImportRelation,
    ModelingImportError,
    OntologyModelingDocument,
    parse_modeling_document,
)
from .ontology_service import OntologyService

logger = get_logger(__name__)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _resolved_action(item: Any, plans: dict[str, dict[str, Any]], name_attr: str) -> str:
    name = _text(getattr(item, name_attr, ""))
    return _text((plans.get(name) or {}).get("action"))


def _resolved_action_counts(
    items: list[Any],
    plans: dict[str, dict[str, Any]],
    name_attr: str,
) -> dict[str, int]:
    counts = {"create": 0, "update": 0}
    for item in items:
        counts[_resolved_action(item, plans, name_attr)] += 1
    return counts


def _import_action(existing: dict[str, Any] | None) -> str:
    """导入按本体整体覆盖：库里没有则新建，已有则更新，文件不再逐对象声明模式。"""
    return "create" if existing is None else "update"


class OntologyModelingImportService:
    """本体建模文件导入编排；数据库写入统一复用 OntologyService 门禁。"""

    def __init__(self, *, ontology: OntologyService | Any | None = None) -> None:
        self._ontology = ontology or OntologyService()

    async def preview_async(
        self,
        content: str,
        files: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """解析文件并返回完整预览；有阻断项时仍返回预览而不写库。"""
        document = parse_modeling_document(content, files)
        plan = await self._build_plan_async(document)
        return self._preview_payload(plan)

    async def apply_async(
        self,
        content: str,
        *,
        expected_digest: str,
        operator: str = "",
        operator_name: str = "",
        files: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """校验预览摘要后，在一个事务内应用。"""
        document = parse_modeling_document(content, files)
        plan = await self._build_plan_async(document)
        self._validate_apply_request(plan, expected_digest)
        async with transaction_scope():
            ontology_row = await self._apply_ontology_async(
                document,
                operator=operator,
                operator_name=operator_name,
            )
            ontology_id = int(ontology_row["id"])
            object_results = await self._apply_objects_async(
                plan,
                ontology_id=ontology_id,
                operator=operator,
                operator_name=operator_name,
            )
            relation_results = await self._apply_relations_async(
                plan,
                ontology_id=ontology_id,
                operator=operator,
                operator_name=operator_name,
            )
            readback = await self._readback_async(plan, ontology_id=ontology_id)
        return {
            "digest": plan["digest"],
            "ontology": {
                "ontology_name": document.ontology.ontology_name,
                "action": plan["ontology"]["action"],
            },
            "objects": object_results,
            "relations": relation_results,
            "readback": readback,
        }

    @staticmethod
    def _validate_apply_request(plan: dict[str, Any], expected_digest: str) -> None:
        normalized_digest = _text(expected_digest)
        if not normalized_digest:
            raise ModelingImportError("应用导入前必须提供 preview_digest")
        if not hmac.compare_digest(normalized_digest, plan["digest"]):
            raise ModelingImportError("建模文件在预览后发生变化，请重新预览并确认")

    async def _build_plan_async(
        self,
        document: OntologyModelingDocument,
    ) -> dict[str, Any]:
        """只解析文件并推导对象/关系动作。

        平台语义校验（枚举引用、派生表达式、关系列、属性删除、certified 冻结）统一由
        写入层 `OntologyService` 在落库时权威把关，这里不重复实现第二套口径：
        MCP 契约校验能通过的文件，预览就不会拦截。
        """
        ontology_plan = await self._resolve_ontology_async(document)
        object_plans = await self._build_object_plans_async(document, ontology_plan=ontology_plan)
        relation_plans = await self._build_relation_plans(
            document,
            ontology_plan=ontology_plan,
        )
        return {
            "document": document,
            "digest": self._preview_digest(
                document,
                ontology_plan=ontology_plan,
                object_plans=object_plans,
                relation_plans=relation_plans,
            ),
            "ontology": ontology_plan,
            "objects": object_plans,
            "relations": relation_plans,
        }

    @staticmethod
    def _preview_digest(
        document: OntologyModelingDocument,
        *,
        ontology_plan: dict[str, Any],
        object_plans: dict[str, dict[str, Any]],
        relation_plans: dict[str, dict[str, Any]],
    ) -> str:
        payload = {
            "document_digest": document.content_digest(),
            "ontology": {
                "action": ontology_plan.get("action"),
                "existing": ontology_plan.get("existing"),
            },
            "objects": OntologyModelingImportService._object_plan_digest_payload(object_plans),
            "relations": OntologyModelingImportService._relation_plan_digest_payload(relation_plans),
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _object_plan_digest_payload(object_plans: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return {
            name: {
                "action": plan.get("action"),
                "existing": plan.get("existing"),
            }
            for name, plan in sorted(object_plans.items())
        }

    @staticmethod
    def _relation_plan_digest_payload(relation_plans: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return {
            name: {
                "action": plan.get("action"),
                "existing": plan.get("existing"),
            }
            for name, plan in sorted(relation_plans.items())
        }

    async def _resolve_ontology_async(
        self,
        document: OntologyModelingDocument,
    ) -> dict[str, Any]:
        """按 ontology_name 推导动作：不存在则新建，存在则整包覆盖更新。"""
        ontologies = await self._ontology.list_ontologies_async()
        existing = next(
            (item for item in ontologies if _text(item.get("ontology_name")) == document.ontology.ontology_name),
            None,
        )
        if existing is None:
            return {"action": "create", "existing": None}
        return {"action": "update", "existing": existing}

    async def _build_object_plans_async(
        self,
        document: OntologyModelingDocument,
        *,
        ontology_plan: dict[str, Any],
    ) -> dict[str, dict[str, Any]]:
        plans: dict[str, dict[str, Any]] = {}
        for item in document.objects:
            plans[item.object_type_name] = await self._object_plan_async(
                item,
                ontology_plan=ontology_plan,
            )
        return plans

    async def _object_plan_async(
        self,
        item: ImportObject,
        *,
        ontology_plan: dict[str, Any],
    ) -> dict[str, Any]:
        """单个对象类型计划：只推导动作与写入载荷，不做平台侧语义校验。"""
        existing = await self._resolve_existing_object_async(item, ontology_plan)
        return self._build_object_plan(
            item,
            existing=existing,
            ontology_id=self._scoped_ontology_id(ontology_plan),
        )

    @staticmethod
    def _scoped_ontology_id(ontology_plan: dict[str, Any]) -> int | None:
        """导入作用域本体 id：本体新建时为 None（只建不认领既有对象/关系）。"""
        if _text(ontology_plan.get("action")) != "update":
            return None
        ontology_id = (ontology_plan.get("existing") or {}).get("id")
        return int(ontology_id) if ontology_id is not None else None

    async def _resolve_existing_object_async(
        self,
        item: ImportObject,
        ontology_plan: dict[str, Any],
    ) -> dict[str, Any] | None:
        """只在本体内认领同名既有对象。

        对象类型名只在本体内唯一：导入到新本体时既不可能有既有对象，也不能去认领
        其它本体的同名对象（那样会把「导入」误判成「更新认证对象」）；本体已存在时
        按 (本体, 对象名) 精确解析。
        """
        ontology_id = self._scoped_ontology_id(ontology_plan)
        if ontology_id is None:
            return None
        return await self._ontology.get_object_type_async(item.object_type_name, ontology_id=ontology_id)

    def _build_object_plan(
        self,
        item: ImportObject,
        *,
        existing: dict[str, Any] | None,
        ontology_id: Any,
    ) -> dict[str, Any]:
        properties = [self._property_payload(item, prop) for prop in item.properties]
        action = _import_action(existing)
        return {
            "action": action,
            "item": item,
            "existing": existing,
            "ontology_id": int(ontology_id) if ontology_id else None,
            "payload": {
                "display_name": item.display_name,
                "description": item.description,
                **({"ontology_id": int(ontology_id)} if ontology_id else {}),
                "properties": properties,
                "allow_overwrite": action == "update",
                "confirm_destructive": action == "update",
            },
        }

    @staticmethod
    def _property_payload(item: ImportObject, prop: ImportProperty) -> dict[str, Any]:
        return {
            "property_name": prop.property_name,
            "display_name": prop.display_name,
            "description": prop.description,
            "value_type": prop.value_type,
            "enum_ref": prop.enum_ref,
            "is_identifier": prop.property_name in item.identifier_properties,
            "is_title": prop.property_name == item.title_property,
            "derivation": prop.derivation.model_dump(mode="json") if prop.derivation else None,
        }

    async def _build_relation_plans(
        self,
        document: OntologyModelingDocument,
        *,
        ontology_plan: dict[str, Any],
    ) -> dict[str, dict[str, Any]]:
        ontology_id = self._scoped_ontology_id(ontology_plan)
        existing_relations = (
            {
                _text(item.get("relation_type_name")): item
                for item in await self._ontology.list_relations_async(ontology_id=ontology_id)
            }
            if ontology_id is not None
            else {}
        )
        return {
            item.relation_type_name: self._relation_plan(item, existing_relations.get(item.relation_type_name))
            for item in document.relations
        }

    @staticmethod
    def _relation_plan(item: ImportRelation, existing: dict[str, Any] | None) -> dict[str, Any]:
        action = _import_action(existing)
        backing_fields = (
            {
                "backing_object_type_name": item.backing_object_type_name,
                "left_to_backing_link_type_name": item.left_to_backing_link_type_name,
                "backing_to_right_link_type_name": item.backing_to_right_link_type_name,
            }
            if item.relation_kind == "backing_object"
            else {}
        )
        return {
            "action": action,
            "item": item,
            "existing": existing,
            "payload": {
                "relation_kind": item.relation_kind,
                "from_object_type_name": item.from_object_type_name,
                "to_object_type_name": item.to_object_type_name,
                "multiplicity": item.multiplicity,
                "from_columns": list(item.from_columns),
                "to_columns": list(item.to_columns),
                **backing_fields,
                "from_display_name": item.from_display_name,
                "to_display_name": item.to_display_name,
                "from_verbalize": item.from_verbalize,
                "to_verbalize": item.to_verbalize,
                "description": item.description,
                "allow_overwrite": action == "update",
                "confirm_destructive": action == "update",
            },
        }

    @staticmethod
    def _preview_objects(
        document: OntologyModelingDocument,
        object_plans: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        objects = []
        for item in document.objects:
            resolved = object_plans.get(item.object_type_name) or {}
            objects.append(
                {
                    "action": _resolved_action(item, object_plans, "object_type_name"),
                    "object_type_name": item.object_type_name,
                    "display_name": item.display_name,
                    "exists": resolved.get("existing") is not None,
                    "status": _text((resolved.get("existing") or {}).get("status")),
                    "property_count": len(item.properties),
                }
            )
        return objects

    @staticmethod
    def _preview_relations(
        document: OntologyModelingDocument,
        relation_plans: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        relations = []
        for item in document.relations:
            resolved = relation_plans.get(item.relation_type_name) or {}
            relations.append(
                {
                    "action": _resolved_action(item, relation_plans, "relation_type_name"),
                    "relation_type_name": item.relation_type_name,
                    "relation_kind": item.relation_kind,
                    "from_object_type_name": item.from_object_type_name,
                    "to_object_type_name": item.to_object_type_name,
                    "multiplicity": item.multiplicity,
                    "exists": resolved.get("existing") is not None,
                }
            )
        return relations

    def _preview_payload(self, plan: dict[str, Any]) -> dict[str, Any]:
        document: OntologyModelingDocument = plan["document"]
        object_actions = _resolved_action_counts(document.objects, plan["objects"], "object_type_name")
        relation_actions = _resolved_action_counts(
            document.relations,
            plan["relations"],
            "relation_type_name",
        )
        return {
            "digest": plan["digest"],
            "format": document.format,
            "schema_version": document.schema_version,
            "ontology": {
                "ontology_name": document.ontology.ontology_name,
                "display_name": document.ontology.display_name,
                "action": plan["ontology"]["action"],
                "exists": plan["ontology"]["existing"] is not None,
            },
            "summary": {
                "object_count": len(document.objects),
                "relation_count": len(document.relations),
                "object_actions": object_actions,
                "relation_actions": relation_actions,
            },
            "objects": self._preview_objects(document, plan["objects"]),
            "relations": self._preview_relations(document, plan["relations"]),
        }

    async def _apply_ontology_async(
        self,
        document: OntologyModelingDocument,
        *,
        operator: str,
        operator_name: str,
    ) -> dict[str, Any]:
        ontologies = await self._ontology.list_ontologies_async()
        existing = next(
            (item for item in ontologies if _text(item.get("ontology_name")) == document.ontology.ontology_name),
            None,
        )
        if existing is not None:
            return existing
        return await self._ontology.upsert_ontology_async(
            document.ontology.ontology_name,
            {
                "display_name": document.ontology.display_name,
                "description": document.ontology.description,
            },
            operator=operator,
            operator_name=operator_name,
            allow_overwrite=False,
        )

    async def _apply_objects_async(
        self,
        plan: dict[str, Any],
        *,
        ontology_id: int,
        operator: str,
        operator_name: str,
    ) -> list[dict[str, Any]]:
        results = []
        for item in plan["document"].objects:
            object_plan = plan["objects"][item.object_type_name]
            action = object_plan["action"]
            payload = copy.deepcopy(object_plan["payload"])
            payload["ontology_id"] = ontology_id
            await self._ontology.upsert_object_type_async(
                item.object_type_name,
                payload,
                operator=operator,
                operator_name=operator_name,
                allow_overwrite=action == "update",
            )
            results.append({"object_type_name": item.object_type_name, "status": "applied"})
        return results

    async def _apply_relations_async(
        self,
        plan: dict[str, Any],
        *,
        ontology_id: int,
        operator: str,
        operator_name: str,
    ) -> list[dict[str, Any]]:
        results = []
        # Backing object 依赖前置 FK 关系已落库：稳定排序保证前置关系先应用（同组保持文件原顺序）
        ordered = sorted(plan["document"].relations, key=lambda item: item.relation_kind == "backing_object")
        for item in ordered:
            relation_plan = plan["relations"][item.relation_type_name]
            action = relation_plan["action"]
            payload = copy.deepcopy(relation_plan["payload"])
            # 关系按 (本体, 名称) 定位；解析两端对象与落库都必须收敛到本次导入的本体，避免跨本体同名污染
            payload["ontology_id"] = ontology_id
            await self._ontology.upsert_relation_async(
                item.relation_type_name,
                payload,
                operator=operator,
                operator_name=operator_name,
                allow_overwrite=action == "update",
            )
            results.append({"relation_type_name": item.relation_type_name, "status": "applied"})
        return results

    async def _readback_async(self, plan: dict[str, Any], *, ontology_id: int) -> dict[str, Any]:
        objects = []
        for item in plan["document"].objects:
            detail = await self._ontology.get_object_type_async(item.object_type_name, ontology_id=ontology_id)
            if detail is None:
                raise ModelingImportError(f"导入后回读对象类型失败: {item.object_type_name}")
            objects.append(
                {
                    "object_type_name": item.object_type_name,
                    "property_count": len(detail.get("properties") or []),
                }
            )
        relation_names = {item.relation_type_name for item in plan["document"].relations}
        relations = [
            {
                "relation_type_name": _text(item.get("relation_type_name")),
                "from_object_type_name": _text(item.get("from_object_type_name")),
                "to_object_type_name": _text(item.get("to_object_type_name")),
            }
            for item in await self._ontology.list_relations_async(ontology_id=ontology_id)
            if _text(item.get("relation_type_name")) in relation_names
        ]
        return {"objects": objects, "relations": relations}


modeling_import_service = OntologyModelingImportService()


__all__ = [
    "ModelingImportError",
    "OntologyModelingImportService",
    "modeling_import_service",
]
