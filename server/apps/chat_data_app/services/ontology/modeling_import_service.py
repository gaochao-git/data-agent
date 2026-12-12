"""物理源本体建模导入：解析、数据源组校验、预览和事务化应用。"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
from collections.abc import Mapping
from typing import Any

from utils.logger import get_logger

from ...daos.dao_session import transaction_scope
from ...daos.meta_global_enum_dao import _split_enum_ref
from ...daos.ontology_dao import OntologyDao
from ..datasource.manager import get_datasource_manager
from ..meta.global_enum_service import MetaGlobalEnumNotFoundError, global_enum_service
from .derivation_expression import (
    DerivationExpressionError,
    validate_derivation_expression,
    validate_expression_binding,
)
from .modeling_import_schema import (
    ImportObject,
    ImportProperty,
    ImportRelation,
    ModelingImportError,
    OntologyModelingDocument,
    parse_modeling_document,
)
from .ontology_service import OntologyService, _physical_value_type

logger = get_logger(__name__)


def _issue(code: str, message: str, *, subject: str = "") -> dict[str, str]:
    return {"code": code, "subject": subject, "message": message}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _resolved_action(item: Any, plans: dict[str, dict[str, Any]], name_attr: str) -> str:
    name = _text(getattr(item, name_attr, ""))
    return _text((plans.get(name) or {}).get("action")) or _text(getattr(item, "import_mode", ""))


def _resolved_action_counts(
    items: list[Any],
    plans: dict[str, dict[str, Any]],
    name_attr: str,
) -> dict[str, int]:
    counts = {"create": 0, "update": 0, "reuse": 0}
    for item in items:
        counts[_resolved_action(item, plans, name_attr)] += 1
    return counts


def _column_type(column: dict[str, Any]) -> str:
    return _text(column.get("type")) or _text(column.get("hive_type")) or _text(column.get("mysql_type"))


def _source_kind(table: dict[str, Any]) -> str:
    value = _text(table.get("table_type")).lower()
    return value if value in {"table", "view"} else "table"


def _group_database(group: dict[str, Any]) -> str:
    source_config = group.get("source_config")
    if isinstance(source_config, dict) and _text(source_config.get("database")):
        return _text(source_config.get("database"))
    template_member_id = _text(group.get("template_datasource_id"))
    members = [item for item in group.get("member_sources") or [] if isinstance(item, dict)]
    template = next(
        (
            item
            for item in members
            if not template_member_id or _text(item.get("member_datasource_id")) == template_member_id
        ),
        None,
    )
    return _text((template or {}).get("database") or group.get("database"))


def _table_digest_payload(table: dict[str, Any] | None) -> dict[str, Any]:
    if not table:
        return {}
    return {
        "physical_table": _text(table.get("table_name")),
        "source_kind": _source_kind(table),
        "columns": sorted(
            (
                _text(column.get("name")),
                _column_type(column),
            )
            for column in table.get("columns") or []
            if isinstance(column, dict) and _text(column.get("name"))
        ),
    }


class OntologyModelingImportService:
    """本体建模文件导入编排；数据库写入统一复用 OntologyService 门禁。"""

    def __init__(
        self,
        *,
        ontology: OntologyService | Any | None = None,
        datasource_manager: Any | None = None,
        ontology_dao: OntologyDao | None = None,
    ) -> None:
        self._ontology = ontology or OntologyService()
        self._datasource_manager = datasource_manager
        self._dao = ontology_dao or OntologyDao()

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
                operator=operator,
                operator_name=operator_name,
            )
            readback = await self._readback_async(plan)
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
        blockers = plan["blocking_issues"]
        if blockers:
            details = "；".join(item["message"] for item in blockers[:8])
            raise ModelingImportError(f"建模文件存在 {len(blockers)} 个阻断问题，不能应用: {details}")

    async def _build_plan_async(
        self,
        document: OntologyModelingDocument,
    ) -> dict[str, Any]:
        blocking: list[dict[str, str]] = []
        warnings: list[dict[str, str]] = []
        group = await self._resolve_group_async(document.datasource_group_name, blocking, warnings)
        ontology_plan = await self._resolve_ontology_async(document, blocking)
        object_plans = await self._build_object_plans_async(
            document,
            group=group,
            ontology_plan=ontology_plan,
            blocking=blocking,
            warnings=warnings,
        )
        relation_plans = await self._build_relation_plans(
            document,
            object_plans=object_plans,
            blocking=blocking,
            warnings=warnings,
        )
        return {
            "document": document,
            "digest": self._preview_digest(
                document,
                document.datasource_group_name,
                group,
                ontology_plan=ontology_plan,
                object_plans=object_plans,
                relation_plans=relation_plans,
            ),
            "group": group,
            "datasource_group_name": _text(document.datasource_group_name),
            "ontology": ontology_plan,
            "objects": object_plans,
            "relations": relation_plans,
            "blocking_issues": blocking,
            "warnings": warnings,
        }

    async def _resolve_group_async(
        self,
        datasource_group_name: str,
        blocking: list[dict[str, str]],
        warnings: list[dict[str, str]],
    ) -> dict[str, Any] | None:
        """解析数据源组；未声明组名不阻断，按「先建模、后绑定」导入纯概念对象。"""
        manager = self._datasource_manager or get_datasource_manager()
        group_name = _text(datasource_group_name)
        if not group_name:
            warnings.append(
                _issue(
                    "DATASOURCE_GROUP_UNBOUND",
                    "建模文件未声明 datasource_group_name，本次导入不校验物理表，导入后需在对象编辑中绑定数据源组",
                )
            )
            return None
        group = await manager.get_datasource_by_group_name_async(group_name)
        if group is None:
            blocking.append(
                _issue(
                    "DATASOURCE_GROUP_NOT_FOUND",
                    f"数据源组不存在: {group_name}",
                    subject=group_name,
                )
            )
            return None
        return dict(group)

    @staticmethod
    def _preview_digest(
        document: OntologyModelingDocument,
        datasource_group_name: str,
        group: dict[str, Any] | None,
        *,
        ontology_plan: dict[str, Any],
        object_plans: dict[str, dict[str, Any]],
        relation_plans: dict[str, dict[str, Any]],
    ) -> str:
        payload = {
            "document_digest": document.content_digest(),
            "datasource_group_name": _text(datasource_group_name),
            "datasource_group_id": _text((group or {}).get("group_id") or (group or {}).get("id")),
            "datasource_group_update_time": (group or {}).get("update_time"),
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
                "table": _table_digest_payload(plan.get("table")),
                "column_mappings": plan.get("column_mappings") or {},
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
        blocking: list[dict[str, str]],
    ) -> dict[str, Any]:
        ontologies = await self._ontology.list_ontologies_async()
        existing = next(
            (item for item in ontologies if _text(item.get("ontology_name")) == document.ontology.ontology_name),
            None,
        )
        if existing is None:
            return {"action": "create", "existing": None}
        if (
            _text(existing.get("display_name")) != document.ontology.display_name
            or _text(existing.get("description")) != document.ontology.description
        ):
            blocking.append(
                _issue(
                    "ONTOLOGY_METADATA_CONFLICT",
                    f"本体 {document.ontology.ontology_name} 已存在且元数据不同；导入不会静默覆盖",
                    subject=document.ontology.ontology_name,
                )
            )
        return {"action": "reuse", "existing": existing}

    async def _build_object_plans_async(
        self,
        document: OntologyModelingDocument,
        *,
        group: dict[str, Any] | None,
        ontology_plan: dict[str, Any],
        blocking: list[dict[str, str]],
        warnings: list[dict[str, str]],
    ) -> dict[str, dict[str, Any]]:
        plans: dict[str, dict[str, Any]] = {}
        group_id = _text((group or {}).get("group_id") or (group or {}).get("id"))
        ontology_id = (ontology_plan.get("existing") or {}).get("id")
        for item in document.objects:
            plans[item.object_type_name] = await self._object_plan_async(
                item,
                group=group,
                group_id=group_id,
                ontology_id=ontology_id,
                blocking=blocking,
                warnings=warnings,
            )
        await self._validate_property_enums_async(plans, blocking=blocking)
        return plans

    async def _object_plan_async(
        self,
        item: ImportObject,
        *,
        group: dict[str, Any] | None,
        group_id: str,
        ontology_id: Any,
        blocking: list[dict[str, str]],
        warnings: list[dict[str, str]],
    ) -> dict[str, Any]:
        """单个对象类型计划：能解析物理表则校验绑定，否则按未绑定概念对象处理。"""
        existing = await self._ontology.get_object_type_async(item.object_type_name)
        if item.physical_source is None or group is None:
            self._append_unbound_warning(item, group, warnings)
            plan = self._build_object_plan(
                item,
                existing=existing,
                table=None,
                ontology_id=ontology_id,
                group_id="",
            )
            await self._validate_object_plan_async(plan, blocking=blocking)
            return plan
        table = self._match_table(item, group=group, blocking=blocking)
        if table is None:
            return self._empty_object_plan(item, existing, ontology_id=ontology_id, group_id=group_id)
        plan = self._build_object_plan(
            item,
            existing=existing,
            table=table,
            ontology_id=ontology_id,
            group_id=group_id,
        )
        await self._validate_object_plan_async(plan, blocking=blocking)
        return plan

    @staticmethod
    def _append_unbound_warning(
        item: ImportObject,
        group: dict[str, Any] | None,
        warnings: list[dict[str, str]],
    ) -> None:
        """补对象级未绑定提示；组名整体缺失时已由组解析统一提示，不重复刷屏。"""
        if item.physical_source is None:
            if group is not None:
                warnings.append(
                    _issue(
                        "OBJECT_SOURCE_UNBOUND",
                        f"对象 {item.object_type_name} 未声明 physical_source，导入后为未绑定数据源的概念对象",
                        subject=item.object_type_name,
                    )
                )
            return
        warnings.append(
            _issue(
                "PHYSICAL_SOURCE_SKIPPED",
                f"对象 {item.object_type_name} 声明了 physical_source，"
                "但建模文件未声明 datasource_group_name，已跳过物理校验",
                subject=item.object_type_name,
            )
        )

    @classmethod
    def _match_table(
        cls,
        item: ImportObject,
        *,
        group: dict[str, Any],
        blocking: list[dict[str, str]],
    ) -> dict[str, Any] | None:
        if not cls._validate_physical_source_group(item, group, blocking):
            return None
        source = item.physical_source
        assert source is not None  # 仅在对象声明了物理来源时匹配物理表
        table_name = source.table
        table = next(
            (
                candidate
                for candidate in group.get("ds_tables") or []
                if isinstance(candidate, dict) and _text(candidate.get("table_name")) == table_name
            ),
            None,
        )
        if table is None:
            blocking.append(
                _issue(
                    "PHYSICAL_TABLE_NOT_FOUND",
                    f"对象 {item.object_type_name} 的物理表或 View 不存在: {source.database}.{table_name}",
                    subject=item.object_type_name,
                )
            )
            return None
        return dict(table)

    @staticmethod
    def _validate_physical_source_group(
        item: ImportObject,
        group: dict[str, Any],
        blocking: list[dict[str, str]],
    ) -> bool:
        source = item.physical_source
        assert source is not None  # 仅在对象声明了物理来源时校验来源类型与库
        group_source_type = _text(group.get("source_type")).lower()
        if group_source_type and source.source_type != group_source_type:
            blocking.append(
                _issue(
                    "PHYSICAL_SOURCE_TYPE_MISMATCH",
                    f"对象 {item.object_type_name} 的物理源类型 {source.source_type} "
                    f"与数据源组类型 {group_source_type} 不一致",
                    subject=item.object_type_name,
                )
            )
            return False
        group_database = _group_database(group)
        if group_database and source.database != group_database:
            blocking.append(
                _issue(
                    "PHYSICAL_DATABASE_MISMATCH",
                    f"对象 {item.object_type_name} 的物理库 {source.database} 与数据源组代表库 {group_database} 不一致",
                    subject=item.object_type_name,
                )
            )
            return False
        return True

    @staticmethod
    def _empty_object_plan(
        item: ImportObject,
        existing: dict[str, Any] | None,
        *,
        ontology_id: Any,
        group_id: str,
    ) -> dict[str, Any]:
        action = "reuse" if item.import_mode == "auto" and existing is not None else item.import_mode
        if action == "auto":
            action = "create"
        return {
            "action": action,
            "item": item,
            "existing": existing,
            "ontology_id": int(ontology_id) if ontology_id else None,
            "group_id": group_id,
            "table": None,
            "payload": None,
            "column_mappings": {},
            "blocked": True,
        }

    @staticmethod
    def _validate_logical_derivations(
        plan: dict[str, Any],
        *,
        blocking: list[dict[str, str]],
    ) -> None:
        """无物理列映射时只校验表达式结构与属性引用，编译留到绑定数据源之后。"""
        item: ImportObject = plan["item"]
        allowed = {prop.property_name for prop in item.properties if prop.derivation is None}
        for prop in item.properties:
            if prop.derivation is None:
                continue
            try:
                validate_derivation_expression(prop.derivation.expression, allowed)
            except DerivationExpressionError as exc:
                blocking.append(
                    _issue(
                        "DERIVATION_EXPRESSION_INVALID",
                        f"对象 {item.object_type_name} 的派生属性表达式非法: {exc}",
                        subject=item.object_type_name,
                    )
                )

    def _build_object_plan(
        self,
        item: ImportObject,
        *,
        existing: dict[str, Any] | None,
        table: dict[str, Any] | None,
        ontology_id: Any,
        group_id: str,
    ) -> dict[str, Any]:
        """对象计划；`table` 为空表示未绑定物理来源，只创建概念对象不写 binding。"""
        properties = [self._property_payload(item, prop) for prop in item.properties]
        return {
            "action": item.import_mode,
            "item": item,
            "existing": existing,
            "ontology_id": int(ontology_id) if ontology_id else None,
            "group_id": group_id,
            "table": table,
            "payload": {
                "display_name": item.display_name,
                "description": item.description,
                "write_mode": item.write_mode,
                **({"ontology_id": int(ontology_id)} if ontology_id else {}),
                "properties": properties,
                "allow_overwrite": item.import_mode == "update",
                "confirm_destructive": item.import_mode == "update",
            },
            "column_mappings": {},
            "blocked": False,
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

    async def _validate_object_plan_async(
        self,
        plan: dict[str, Any],
        *,
        blocking: list[dict[str, str]],
    ) -> None:
        """已绑定对象校验物理列与表占用；未绑定对象只校验派生表达式结构。"""
        if plan["table"] is None:
            self._validate_logical_derivations(plan, blocking=blocking)
        else:
            self._validate_property_columns(plan, blocking=blocking)
        self._resolve_object_plan_action(plan)
        self._validate_action_existence(
            plan["item"],
            plan["existing"],
            "对象类型",
            blocking,
            action=plan["action"],
        )
        if plan["table"] is not None:
            await self._validate_table_occupancy_async(plan, blocking)
        if plan["existing"] is None:
            return
        if plan["action"] == "reuse":
            self._validate_object_reuse(plan, blocking)
        elif plan["action"] == "update":
            self._validate_object_update(plan, blocking)

    @staticmethod
    def _resolve_object_plan_action(plan: dict[str, Any]) -> None:
        item: ImportObject = plan["item"]
        action = item.import_mode
        if action == "auto":
            action = "create" if plan["existing"] is None else "reuse"
        plan["action"] = action
        payload = plan.get("payload")
        if payload is not None:
            payload["allow_overwrite"] = action == "update"
            payload["confirm_destructive"] = action == "update"

    @staticmethod
    def _validate_action_existence(
        item: ImportObject | ImportRelation,
        existing: dict[str, Any] | None,
        label: str,
        blocking: list[dict[str, str]],
        *,
        action: str | None = None,
    ) -> None:
        name = getattr(item, "object_type_name", "") or getattr(item, "relation_type_name", "")
        resolved_action = action or item.import_mode
        if resolved_action == "create" and existing is not None:
            blocking.append(
                _issue(
                    "CREATE_CONFLICT",
                    f"{label}已存在: {name}；如需修改请显式使用 import_mode: update",
                    subject=name,
                )
            )
        if resolved_action in ("update", "reuse") and existing is None:
            blocking.append(
                _issue(
                    "EXISTING_ENTITY_NOT_FOUND",
                    f"{label}不存在，不能使用 action: {resolved_action}: {name}",
                    subject=name,
                )
            )

    def _validate_property_columns(
        self,
        plan: dict[str, Any],
        *,
        blocking: list[dict[str, str]],
    ) -> None:
        item: ImportObject = plan["item"]
        table = plan["table"]
        columns = {
            _text(column.get("name")): column
            for column in table.get("columns") or []
            if isinstance(column, dict) and _text(column.get("name"))
        }
        plan["column_mappings"] = {}
        for prop in item.properties:
            if prop.physical_column is None:
                continue
            column = columns.get(prop.physical_column)
            if column is None:
                blocking.append(
                    _issue(
                        "PHYSICAL_COLUMN_NOT_FOUND",
                        f"对象 {item.object_type_name} 的属性 {prop.property_name} "
                        f"引用了不存在的物理列 {prop.physical_column}",
                        subject=item.object_type_name,
                    )
                )
                continue
            plan["column_mappings"][prop.property_name] = prop.physical_column
            physical_type = _column_type(column)
            expected_type = _physical_value_type(physical_type)
            # 枚举属性按平台全局枚举取语义，物理列是承载编码的普通列，不做类型对齐
            if expected_type and prop.value_type != "enum" and expected_type != prop.value_type:
                blocking.append(
                    _issue(
                        "PROPERTY_TYPE_MISMATCH",
                        f"对象 {item.object_type_name} 的属性 {prop.property_name} 类型为 {prop.value_type}，"
                        f"物理列 {prop.physical_column} 类型为 {physical_type}",
                        subject=item.object_type_name,
                    )
                )
        try:
            validate_expression_binding(plan["payload"]["properties"], plan["column_mappings"])
        except DerivationExpressionError as exc:
            blocking.append(
                _issue(
                    "DERIVATION_EXPRESSION_INVALID",
                    f"对象 {item.object_type_name} 的派生属性表达式非法: {exc}",
                    subject=item.object_type_name,
                )
            )

    async def _validate_property_enums_async(
        self,
        plans: dict[str, dict[str, Any]],
        *,
        blocking: list[dict[str, str]],
    ) -> None:
        """枚举属性只引用平台全局枚举：预览阶段确认枚举存在，同一枚举只查一次。"""
        resolved: dict[str, dict[str, Any] | None] = {}
        for plan in plans.values():
            if plan.get("payload") is None:
                continue
            item: ImportObject = plan["item"]
            for prop in item.properties:
                if prop.enum_ref is None:
                    continue
                if prop.enum_ref not in resolved:
                    resolved[prop.enum_ref] = await self._fetch_enum_async(prop.enum_ref)
                if resolved[prop.enum_ref] is None:
                    blocking.append(
                        _issue(
                            "PROPERTY_ENUM_NOT_FOUND",
                            f"对象 {item.object_type_name} 的属性 {prop.property_name} "
                            f"引用的全局枚举不存在: {prop.enum_ref}",
                            subject=item.object_type_name,
                        )
                    )

    @staticmethod
    async def _fetch_enum_async(enum_ref: str) -> dict[str, Any] | None:
        try:
            domain, name = _split_enum_ref(enum_ref)
            return await global_enum_service.get_enum_async(name, domain)
        except MetaGlobalEnumNotFoundError:
            return None

    async def _validate_table_occupancy_async(
        self,
        plan: dict[str, Any],
        blocking: list[dict[str, str]],
    ) -> None:
        item: ImportObject = plan["item"]
        source = item.physical_source
        assert source is not None  # 仅已绑定对象校验表占用
        table = plan["table"]
        existing = plan["existing"] or {}
        conflicts = await self._dao.list_source_binding_conflicts_async(
            _text(plan.get("group_id")),
            _text(table.get("table_name")),
            exclude_object_type_id=int(existing.get("id") or 0),
        )
        if not conflicts:
            return
        owners = "、".join(
            _text(conflict.get("object_type_name")) or _text(conflict.get("object_type_id")) for conflict in conflicts
        )
        blocking.append(
            _issue(
                "SOURCE_TABLE_ALREADY_OCCUPIED",
                f"物理来源 {source.database}.{_text(table.get('table_name'))} "
                f"已被对象类型 {owners} 占用；一张表只能支撑一个对象类型",
                subject=item.object_type_name,
            )
        )

    def _validate_object_reuse(
        self,
        plan: dict[str, Any],
        blocking: list[dict[str, str]],
    ) -> None:
        mismatches = self._object_reuse_mismatches(
            plan["item"],
            plan["existing"],
            plan["table"],
            plan["column_mappings"],
            plan.get("ontology_id"),
            group_id=_text(plan.get("group_id")),
        )
        if mismatches:
            blocking.append(
                _issue(
                    "REUSE_OBJECT_MISMATCH",
                    f"对象 {plan['item'].object_type_name} 标记为 reuse，但现有定义不一致: {', '.join(mismatches)}",
                    subject=plan["item"].object_type_name,
                )
            )

    @staticmethod
    def _object_reuse_mismatches(
        item: ImportObject,
        existing: dict[str, Any],
        table: dict[str, Any] | None,
        column_mappings: dict[str, str],
        expected_ontology_id: Any,
        *,
        group_id: str,
    ) -> list[str]:
        mismatches = []
        if not expected_ontology_id or int(existing.get("ontology_id") or 0) != int(expected_ontology_id):
            mismatches.append("ontology_id")
        for field, expected in (
            ("display_name", item.display_name),
            ("description", item.description),
            ("write_mode", item.write_mode),
        ):
            if _text(existing.get(field)) != _text(expected):
                mismatches.append(field)
        if _existing_property_signature(existing) != _import_property_signature(item):
            mismatches.append("properties")
        if table is None:  # 未绑定对象不对物理来源做强一致校验，绑定关系归对象编辑维护
            return mismatches
        binding = existing.get("source_binding") or {}
        if _text(binding.get("datasource_group_id")) != group_id:
            mismatches.append("datasource_group_id")
        if _text(binding.get("physical_table")) != _text(table.get("table_name")):
            mismatches.append("physical_table")
        if _text(binding.get("source_kind")) != _source_kind(table):
            mismatches.append("source_kind")
        if dict(binding.get("column_mappings") or {}) != column_mappings:
            mismatches.append("column_mappings")
        return mismatches

    @staticmethod
    def _validate_object_update(
        plan: dict[str, Any],
        blocking: list[dict[str, str]],
    ) -> None:
        item: ImportObject = plan["item"]
        existing = plan["existing"]
        existing_names = {_text(prop.get("property_name")) for prop in existing.get("properties") or []}
        incoming_names = {prop.property_name for prop in item.properties}
        removed = sorted(existing_names - incoming_names)
        if removed:
            blocking.append(
                _issue(
                    "OBJECT_PROPERTY_REMOVAL_BLOCKED",
                    f"对象 {item.object_type_name} 的 update 文件缺少既有属性 {', '.join(removed)}；"
                    "建模文件导入不允许静默删除属性",
                    subject=item.object_type_name,
                )
            )
        if _text(existing.get("status")) != "certified":
            return
        existing_identifiers = {
            _text(prop.get("property_name")) for prop in existing.get("properties") or [] if prop.get("is_identifier")
        }
        existing_titles = {
            _text(prop.get("property_name")) for prop in existing.get("properties") or [] if prop.get("is_title")
        }
        if existing_identifiers != set(item.identifier_properties):
            blocking.append(
                _issue(
                    "CERTIFIED_IDENTIFIER_CHANGE_BLOCKED",
                    f"已认证对象 {item.object_type_name} 的标识属性不能通过导入变更",
                    subject=item.object_type_name,
                )
            )
        if {value for value in existing_titles if value} != ({item.title_property} if item.title_property else set()):
            blocking.append(
                _issue(
                    "CERTIFIED_TITLE_CHANGE_BLOCKED",
                    f"已认证对象 {item.object_type_name} 的标题属性不能通过导入变更",
                    subject=item.object_type_name,
                )
            )

    async def _build_relation_plans(
        self,
        document: OntologyModelingDocument,
        *,
        object_plans: dict[str, dict[str, Any]],
        blocking: list[dict[str, str]],
        warnings: list[dict[str, str]],
    ) -> dict[str, dict[str, Any]]:
        existing_relations = {
            _text(item.get("relation_type_name")): item for item in await self._ontology.list_relations_async()
        }
        plans: dict[str, dict[str, Any]] = {}
        for item in document.relations:
            existing = existing_relations.get(item.relation_type_name)
            plan = self._relation_plan(item, existing)
            self._resolve_relation_plan_action(plan)
            self._validate_action_existence(
                item,
                existing,
                "关系类型",
                blocking,
                action=_text(plan.get("action")) or item.import_mode,
            )
            self._validate_relation_columns(item, object_plans, blocking)
            if plan["action"] == "reuse" and existing is not None:
                mismatches = self._relation_reuse_mismatches(item, existing)
                if mismatches:
                    blocking.append(
                        _issue(
                            "REUSE_RELATION_MISMATCH",
                            f"关系 {item.relation_type_name} 标记为 reuse，但现有定义不一致: {', '.join(mismatches)}",
                            subject=item.relation_type_name,
                        )
                    )
            if plan["action"] == "update" and existing is not None:
                warnings.append(
                    _issue(
                        "RELATION_UPDATE_EXPLICIT",
                        f"关系 {item.relation_type_name} 将按文件显式更新",
                        subject=item.relation_type_name,
                    )
                )
            plans[item.relation_type_name] = plan
        return plans

    @staticmethod
    def _relation_plan(item: ImportRelation, existing: dict[str, Any] | None) -> dict[str, Any]:
        return {
            "action": item.import_mode,
            "item": item,
            "existing": existing,
            "payload": {
                "from_object_type_name": item.from_object_type_name,
                "to_object_type_name": item.to_object_type_name,
                "multiplicity": item.multiplicity,
                "from_columns": list(item.from_columns),
                "to_columns": list(item.to_columns),
                "from_display_name": item.from_display_name,
                "to_display_name": item.to_display_name,
                "from_verbalize": item.from_verbalize,
                "to_verbalize": item.to_verbalize,
                "description": item.description,
                "allow_overwrite": item.import_mode == "update",
                "confirm_destructive": item.import_mode == "update",
            },
        }

    @staticmethod
    def _resolve_relation_plan_action(plan: dict[str, Any]) -> None:
        item: ImportRelation = plan["item"]
        action = item.import_mode
        if action == "auto":
            action = "create" if plan["existing"] is None else "reuse"
        plan["action"] = action
        plan["payload"]["allow_overwrite"] = action == "update"
        plan["payload"]["confirm_destructive"] = action == "update"

    @staticmethod
    def _validate_relation_columns(
        item: ImportRelation,
        object_plans: dict[str, dict[str, Any]],
        blocking: list[dict[str, str]],
    ) -> None:
        from_properties = _effective_properties(object_plans.get(item.from_object_type_name) or {})
        to_properties = _effective_properties(object_plans.get(item.to_object_type_name) or {})
        from_derived = {name for name, prop in from_properties.items() if prop.get("derivation")}
        to_derived = {name for name, prop in to_properties.items() if prop.get("derivation")}
        invalid_from = [name for name in item.from_columns if name not in from_properties or name in from_derived]
        if item.multiplicity == "one_to_one":
            invalid_from.extend(
                name
                for name in item.from_columns
                if name in from_properties and not bool(from_properties[name].get("is_identifier"))
            )
        invalid_to = [
            name
            for name in item.to_columns
            if name not in to_properties or name in to_derived or not bool(to_properties[name].get("is_identifier"))
        ]
        if invalid_from:
            blocking.append(
                _issue(
                    "RELATION_FROM_COLUMNS_INVALID",
                    f"关系 {item.relation_type_name} 的起始侧关联列非法: {', '.join(sorted(set(invalid_from)))}",
                    subject=item.relation_type_name,
                )
            )
        if invalid_to:
            blocking.append(
                _issue(
                    "RELATION_TO_COLUMNS_INVALID",
                    f"关系 {item.relation_type_name} 的目标侧关联列必须引用标识属性: "
                    f"{', '.join(sorted(set(invalid_to)))}",
                    subject=item.relation_type_name,
                )
            )

    @staticmethod
    def _relation_reuse_mismatches(item: ImportRelation, existing: dict[str, Any]) -> list[str]:
        expected = {
            "from_object_type_name": item.from_object_type_name,
            "to_object_type_name": item.to_object_type_name,
            "multiplicity": item.multiplicity,
            "from_columns": item.from_columns,
            "to_columns": item.to_columns,
            "from_display_name": item.from_display_name,
            "to_display_name": item.to_display_name,
            "from_verbalize": item.from_verbalize,
            "to_verbalize": item.to_verbalize,
            "description": item.description,
        }
        return [field for field, expected_value in expected.items() if existing.get(field) != expected_value]

    @staticmethod
    def _binding_status(plan: dict[str, Any]) -> str:
        """对象物理来源状态：已绑定 / 未绑定（先建模后绑定）/ 声明了但解析不到表。"""
        if plan.get("table") is not None:
            return "bound"
        if plan.get("payload") is None:
            return "unresolved"
        return "unbound"

    @staticmethod
    def _preview_objects(
        document: OntologyModelingDocument,
        object_plans: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        objects = []
        for item in document.objects:
            resolved = object_plans.get(item.object_type_name) or {}
            table = resolved.get("table") or {}
            objects.append(
                {
                    "action": _resolved_action(item, object_plans, "object_type_name"),
                    "declared_action": item.import_mode,
                    "object_type_name": item.object_type_name,
                    "display_name": item.display_name,
                    "physical_source": (
                        item.physical_source.model_dump(mode="json") if item.physical_source is not None else None
                    ),
                    "binding_status": OntologyModelingImportService._binding_status(resolved),
                    "physical_table": _text(table.get("table_name")),
                    "source_kind": _source_kind(table) if table else "",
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
                    "declared_action": item.import_mode,
                    "relation_type_name": item.relation_type_name,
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
            "scope": {
                "datasource_group_name": plan["datasource_group_name"],
                "datasource_group_id": _text((plan["group"] or {}).get("group_id") or (plan["group"] or {}).get("id")),
                "source_type": _text((plan["group"] or {}).get("source_type")),
                "database": _group_database(plan["group"] or {}),
                "bound": plan["group"] is not None,
            },
            "summary": {
                "object_count": len(document.objects),
                "relation_count": len(document.relations),
                "physical_source_count": len(
                    {
                        _text(item.physical_source.table)
                        for item in document.objects
                        if item.physical_source is not None and _text(item.physical_source.table)
                    }
                ),
                "object_actions": object_actions,
                "relation_actions": relation_actions,
                "blocking_issue_count": len(plan["blocking_issues"]),
                "warning_count": len(plan["warnings"]),
            },
            "objects": self._preview_objects(document, plan["objects"]),
            "relations": self._preview_relations(document, plan["relations"]),
            "blocking_issues": plan["blocking_issues"],
            "warnings": plan["warnings"],
            "can_apply": not plan["blocking_issues"],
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
            if action == "reuse":
                results.append({"object_type_name": item.object_type_name, "status": "reused"})
                continue
            payload = copy.deepcopy(object_plan["payload"])
            payload["ontology_id"] = ontology_id
            await self._ontology.upsert_object_type_async(
                item.object_type_name,
                payload,
                operator=operator,
                operator_name=operator_name,
                allow_overwrite=action == "update",
            )
            table = object_plan["table"]
            if table is not None:
                await self._ontology.set_source_binding_async(
                    item.object_type_name,
                    {
                        "datasource_group_id": _text(object_plan.get("group_id")),
                        "physical_table": _text(table.get("table_name")),
                        "source_kind": _source_kind(table),
                        "column_mappings": object_plan["column_mappings"],
                    },
                    operator=operator,
                    operator_name=operator_name,
                )
            results.append({"object_type_name": item.object_type_name, "status": "applied"})
        return results

    async def _apply_relations_async(
        self,
        plan: dict[str, Any],
        *,
        operator: str,
        operator_name: str,
    ) -> list[dict[str, Any]]:
        results = []
        for item in plan["document"].relations:
            relation_plan = plan["relations"][item.relation_type_name]
            action = relation_plan["action"]
            if action == "reuse":
                results.append({"relation_type_name": item.relation_type_name, "status": "reused"})
                continue
            await self._ontology.upsert_relation_async(
                item.relation_type_name,
                copy.deepcopy(relation_plan["payload"]),
                operator=operator,
                operator_name=operator_name,
                allow_overwrite=action == "update",
            )
            results.append({"relation_type_name": item.relation_type_name, "status": "applied"})
        return results

    async def _readback_async(self, plan: dict[str, Any]) -> dict[str, Any]:
        objects = []
        for item in plan["document"].objects:
            detail = await self._ontology.get_object_type_async(item.object_type_name)
            if detail is None:
                raise ModelingImportError(f"导入后回读对象类型失败: {item.object_type_name}")
            binding = detail.get("source_binding") or {}
            objects.append(
                {
                    "object_type_name": item.object_type_name,
                    "physical_table": _text(binding.get("physical_table")),
                    "source_kind": _text(binding.get("source_kind")),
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
            for item in await self._ontology.list_relations_async()
            if _text(item.get("relation_type_name")) in relation_names
        ]
        return {"objects": objects, "relations": relations}


def _existing_property_signature(existing: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        _text(item.get("property_name")): {
            "display_name": _text(item.get("display_name")),
            "description": _text(item.get("description")),
            "value_type": _text(item.get("value_type")),
            "enum_ref": _text(item.get("enum_ref")) or None,
            "is_identifier": bool(item.get("is_identifier")),
            "is_title": bool(item.get("is_title")),
            "derivation": item.get("derivation"),
        }
        for item in existing.get("properties") or []
    }


def _import_property_signature(item: ImportObject) -> dict[str, dict[str, Any]]:
    return {
        prop.property_name: {
            "display_name": prop.display_name,
            "description": prop.description,
            "value_type": prop.value_type,
            "enum_ref": prop.enum_ref,
            "is_identifier": prop.property_name in item.identifier_properties,
            "is_title": prop.property_name == item.title_property,
            "derivation": prop.derivation.model_dump(mode="json") if prop.derivation else None,
        }
        for prop in item.properties
    }


def _effective_properties(object_plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    item = object_plan.get("item")
    if isinstance(item, ImportObject):
        return {
            prop.property_name: {
                "derivation": prop.derivation,
                "is_identifier": prop.property_name in item.identifier_properties,
            }
            for prop in item.properties
        }
    existing = object_plan.get("existing") or {}
    return {
        _text(prop.get("property_name")): prop
        for prop in existing.get("properties") or []
        if _text(prop.get("property_name"))
    }


modeling_import_service = OntologyModelingImportService()


__all__ = [
    "ModelingImportError",
    "OntologyModelingImportService",
    "modeling_import_service",
]
