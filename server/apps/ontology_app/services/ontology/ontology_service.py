"""本体服务：CRUD 编排、状态机与治理门禁（对齐 Palantir Ontology Manager）。

分层边界：DAO 只做持久化；本层负责业务规则——确定性校验器（ontology_validator）
红线检查、certified 冻结门禁、破坏性变更显式确认、状态机与关系类型级联、映射
「一源一对象类型」唯一归属检查与全局枚举引用存在性校验。
"""

from __future__ import annotations

import functools
import json
import os
from collections.abc import Callable
from typing import Any, cast
from urllib.parse import quote

from sqlalchemy.exc import IntegrityError

from utils.enum_ref import split_enum_ref
from utils.logger import get_logger
from utils.session import transaction_scope

from ...daos.ontology_dao import OntologyDao
from ..datasource.manager import get_datasource_manager
from ..datasource.table_catalog import get_group_table_async
from ..meta.global_enum_service import global_enum_service
from . import ontology_validator as validator
from .derivation_expression import (
    DerivationExpressionError,
    validate_derivation_expression,
    validate_expression_binding,
)
from .errors import (
    OntologyAlreadyExistsError,
    OntologyInvalidError,
    OntologyNotFoundError,
    OntologyStateInvalidError,
)
from .property_dictionary import property_dictionary_snapshot, property_source_payload

logger = get_logger(__name__)

STATUS_ORDER = {"draft": 0, "experimental": 1, "certified": 2}

# 关系类型状态手动迁移的封闭词表（deprecated 仅随对象类型级联）
RELATION_MANUAL_STATUSES = ("draft", "experimental", "certified")

# 对象类型复活时的状态重置：同名软删行重建视为新建对象类型，废弃字段必须清空。
_REVIVED_OBJECT_RESET = {
    "status": "draft",
    "successor_object_type_name": "",
}

ONTOLOGY_MCP_SERVER_BASE_URL_ENV = "ONTOLOGY_MCP_SERVER_BASE_URL"

# 本体 MCP 路径的唯一事实源：挂载（mcp/mount.py）与管理端展示地址都从这里取，
# 避免两端各写一份路径字面值后漂移。
ONTOLOGY_MCP_MOUNT_PREFIX = "/ontology"
ONTOLOGY_MCP_ROUTE_TEMPLATE = "/{ontology_name}/mcp"


def build_ontology_mcp_server_url(ontology_name: str) -> str:
    """组装管理端展示的本体 MCP Server 地址：{base}/ontology/{本体API名}/mcp。"""
    base_url = str(os.getenv(ONTOLOGY_MCP_SERVER_BASE_URL_ENV) or "").strip().rstrip("/")
    name = str(ontology_name or "").strip()
    if not base_url or not name:
        return ""
    route = ONTOLOGY_MCP_ROUTE_TEMPLATE.replace("{ontology_name}", quote(name, safe=""))
    return f"{base_url}{ONTOLOGY_MCP_MOUNT_PREFIX}{route}"


def _transactional(method: Callable[..., Any]) -> Callable[..., Any]:
    """公开写方法统一事务边界：多步 DAO 写要么全部成功、要么整体回滚。

    DAO 的 session_scope 复用 dao_session 的 ContextVar 环境会话，因此这里只需
    建立事务作用域，嵌套调用会复用同一会话（不在 DAO 层提交）。
    """

    @functools.wraps(method)
    async def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        async with transaction_scope():
            return await method(self, *args, **kwargs)

    return wrapper


def _text(value: Any) -> str:
    return str(value or "").strip()


def _status_rank(status: str) -> int:
    return STATUS_ORDER.get(status, 0)


def _derived_relation_status(from_status: str, to_status: str, *extra_statuses: str) -> str:
    """关系类型状态取参与对象类型的较低者；Backing object 把对象支撑状态一并纳入。"""
    statuses = [from_status, to_status, *(status for status in extra_statuses if status)]
    if "deprecated" in statuses:
        return "deprecated"
    order = min(_status_rank(status) for status in statuses)
    return {0: "draft", 1: "experimental", 2: "certified"}[order]


def _derivation_signature(derivation: dict[str, Any]) -> tuple[Any, ...]:
    """旧关系型定义比较口径：忽略缺省空字段，避免历史 JSON 与当前规范化结果误判为变更。"""
    raw_period = derivation.get("period")
    period: dict[str, Any] = raw_period if isinstance(raw_period, dict) else {}
    filters = tuple(
        (
            _text(item.get("property")),
            _text(item.get("operator")) or "eq",
            _text(item.get("value")),
            tuple(_text(value) for value in item.get("values") or []),
        )
        for item in derivation.get("filters") or []
        if isinstance(item, dict)
    )
    return (
        _text(derivation.get("kind")),
        _text(derivation.get("relation_type_name")),
        _text(derivation.get("operator")),
        _text(derivation.get("target_property")),
        filters,
        int(period.get("days") or 0),
        _text(period.get("time_property")),
    )


def _preserve_ontology_id(
    payload: dict[str, Any], existing: dict[str, Any] | None, existing_active: bool
) -> dict[str, Any]:
    """整体编辑未显式传 ontology_id 时保留原归属，避免旧客户端保存静默移出本体。"""
    if existing_active and "ontology_id" not in payload:
        return {**payload, "ontology_id": (existing or {}).get("ontology_id")}
    return payload


_PHYSICAL_VALUE_TYPE_MAP: dict[str, str] = {
    "string": "String",
    "varchar": "String",
    "char": "String",
    "text": "String",
    "int": "Integer",
    "integer": "Integer",
    "bigint": "Integer",
    "smallint": "Integer",
    "tinyint": "Integer",
    "long": "Integer",
    "decimal": "Decimal",
    "numeric": "Decimal",
    "double": "Decimal",
    "float": "Decimal",
    "real": "Decimal",
    "boolean": "Boolean",
    "bool": "Boolean",
    "date": "Date",
    "datetime": "DateTime",
    "timestamp": "DateTime",
}


def _physical_value_type(data_type: Any) -> str:
    """物理列类型 → 本体值类型；不认识的类型返回空串，避免误判。"""
    normalized = str(data_type or "").strip().lower().split("(", 1)[0].strip()
    return _PHYSICAL_VALUE_TYPE_MAP.get(normalized, "")


def _ensure_property_type_compatible(
    property_name: str,
    column_name: str,
    physical_type: str,
    property_type: str,
) -> None:
    """属性值类型与物理列类型必须兼容；未知类型跳过，避免误判。"""
    expected = _physical_value_type(physical_type)
    if not expected or not property_type:
        return
    if property_type != "enum" and property_type != expected:
        raise OntologyInvalidError(
            f"属性 {property_name} 类型 {property_type} 与物理列 {column_name} 类型 {physical_type} 不兼容"
        )
    if property_type == "enum" and expected != "String":
        raise OntologyInvalidError(
            f"枚举属性 {property_name} 只能映射 String 列，当前物理列 {column_name} 为 {physical_type}"
        )


def _validate_binding_item(
    property_name: str,
    column_name: str,
    *,
    derived_names: set[str],
    property_names: set[str],
    physical_columns: set[str],
    physical_column_types: dict[str, str],
    property_value_types: dict[str, str],
) -> None:
    """单条属性→列绑定校验，集中错误分支，保持入口函数低复杂度。"""
    if property_name in derived_names:
        raise OntologyInvalidError(f"派生属性不映射物理列（查询时计算）: {property_name}")
    if property_name not in property_names:
        raise OntologyInvalidError(f"对象属性不存在: {property_name}")
    if column_name not in physical_columns:
        raise OntologyInvalidError(f"物理列不存在: {column_name}")
    _ensure_property_type_compatible(
        property_name,
        column_name,
        physical_column_types.get(column_name, ""),
        property_value_types.get(property_name, ""),
    )


class OntologyService:
    """本体/对象类型/属性/关系类型业务规则与治理门禁。"""

    def __init__(self, dao: OntologyDao | None = None) -> None:
        # 允许注入 DAO（测试用），默认单例 DAO
        self._dao = dao or OntologyDao()

    # ---------- 本体 ----------

    async def list_ontologies_async(self) -> list[dict[str, Any]]:
        items = await self._dao.list_ontologies_async()
        return [
            {**item, "mcp_server_url": build_ontology_mcp_server_url(str(item.get("ontology_name") or ""))}
            for item in items
        ]

    async def get_ontology_async(self, ontology_name: str) -> dict[str, Any] | None:
        """按本体 API 名读取活跃本体（含管理端展示用 MCP 地址）。"""
        name = _text(ontology_name)
        if not name:
            return None
        row = await self._dao.get_ontology_row_async(name)
        if row is None:
            return None
        return {**row, "mcp_server_url": build_ontology_mcp_server_url(str(row.get("ontology_name") or ""))}

    async def list_ontology_datasource_group_ids_async(
        self,
        ontology_name: str,
        *,
        active_only: bool = True,
        exclude_object_type_id: int = 0,
    ) -> list[str]:
        """从本体下对象类型的物理源绑定反推数据源组；本体不存在时明确报错。"""
        name = _text(ontology_name)
        ontology = await self._dao.get_ontology_row_async(name) if name else None
        if ontology is None:
            raise OntologyNotFoundError(f"本体不存在: {name or ontology_name}")
        return await self._dao.list_datasource_group_ids_by_ontology_async(
            int(ontology["id"]),
            active_only=active_only,
            exclude_object_type_id=exclude_object_type_id,
        )

    @_transactional
    async def upsert_ontology_async(
        self,
        ontology_name: str,
        payload: dict[str, Any],
        *,
        operator: str = "",
        operator_name: str = "",
        allow_overwrite: bool = False,
    ) -> dict[str, Any]:
        """创建或编辑本体（纯语义容器，不绑数据源组）。

        软删行同名重建走复活（不要求 allow_overwrite）。对象类型的取数后端由其
        映射指向的语义模型决定（可跨组），本体层不做组锚点校验。
        """
        name = validator.validate_api_name(ontology_name, "本体API名", max_length=validator.ONTOLOGY_NAME_MAX_LENGTH)
        normalized = validator.validate_ontology_payload(payload)
        existing = await self._dao.get_ontology_row_async(name, include_deleted=True)
        existing_active = existing is not None and int(existing.get("delete_flag") or 0) == 0
        if existing_active and not allow_overwrite:
            raise OntologyAlreadyExistsError(f"本体已存在: {name}，请更换本体名或编辑现有本体")
        saved = await self._dao.upsert_ontology_async(
            name,
            normalized,
            allow_overwrite=allow_overwrite,
            create_by=operator,
            create_by_name=operator_name,
            update_by=operator,
            update_by_name=operator_name,
        )
        if saved is None:  # 理论不可达（并发建同名本体由唯一键兜底）
            raise OntologyAlreadyExistsError(f"本体已存在: {name}")
        detail = await self._dao.get_ontology_row_async(name)
        if detail is None:  # 理论不可达（upsert 刚成功）
            raise OntologyStateInvalidError(f"本体保存后读取失败: {name}")
        return detail

    @_transactional
    async def delete_ontology_async(self, ontology_name: str, *, operator: str = "", operator_name: str = "") -> None:
        """删除本体（软删）：不存在报 404，挂有活跃对象类型时拒绝。"""
        existing = await self._dao.get_ontology_row_async(ontology_name)
        if existing is None:
            raise OntologyNotFoundError(f"本体不存在: {ontology_name}")
        counts = await self._dao.count_objects_by_ontology_ids_async([int(existing["id"])])
        if counts.get(int(existing["id"]), 0) > 0:
            raise OntologyStateInvalidError(
                f"本体下仍有 {counts[int(existing['id'])]} 个对象类型，请先移出或删除对象类型后再删除本体"
            )
        await self._dao.soft_delete_ontology_async(ontology_name, update_by=operator, update_by_name=operator_name)

    # ---------- 对象类型查询 ----------

    async def list_object_types_async(
        self, keyword: str = "", status: str = "", ontology_id: int | None = None
    ) -> list[dict[str, Any]]:
        items = await self._dao.list_object_types_async(keyword, status, ontology_id)
        if not items:
            return items
        binding_lister = getattr(self._dao, "list_source_bindings_async", None)
        if not callable(binding_lister):
            return items
        bindings = await binding_lister([int(item.get("id") or 0) for item in items if int(item.get("id") or 0) > 0])
        bindings_by_object = {
            int(binding.get("object_type_id") or 0): binding
            for binding in bindings or []
            if int(binding.get("object_type_id") or 0) > 0
        }
        for item in items:
            binding = bindings_by_object.get(int(item.get("id") or 0))
            if binding:
                item["source_binding"] = dict(binding)
        return items

    async def get_object_type_async(
        self,
        object_type_name: str = "",
        *,
        object_type_id: int | None = None,
        ontology_id: int | None = None,
        datasource_group_id: str = "",
        include_property_dictionaries: bool = False,
    ) -> dict[str, Any] | None:
        """对象类型详情（含属性集与语义模型映射；软删行视为不存在）。

        对象类型名只在本体内唯一，跨本体可以同名，解析优先级：
        `object_type_id`（已消歧的精确读取）> `ontology_id`（限定本体内）>
        `datasource_group_id`（用物理源绑定组消歧）> 只按名字（多义时直接报错，不静默取一个）。
        """
        data = await self._resolve_object_type_row_async(
            object_type_name,
            object_type_id=object_type_id,
            ontology_id=ontology_id,
            datasource_group_id=datasource_group_id,
        )
        if data is None:
            return None
        binding_getter = getattr(self._dao, "get_source_binding_async", None)
        object_type_id = int(data["id"])
        # 事务内多个 DAO 调用共享同一会话，必须顺序执行：并发会导致「事务内禁止并发使用同一数据库会话」
        properties = await self._dao.list_properties_async(object_type_id)
        binding = await binding_getter(object_type_id) if callable(binding_getter) else None
        data["properties"] = properties
        if binding:
            table = await get_group_table_async(
                _text(binding.get("datasource_group_id")),
                _text(binding.get("physical_table")),
            )
            if table:
                binding["member_datasource_ids"] = list(table.get("member_datasource_ids") or [])
                binding["member_count"] = int(table.get("member_count") or 0)
                binding["column_types"] = dict(table.get("column_types") or {})
                table_kind = _text(table.get("source_kind"))
                if table_kind:
                    binding["source_kind"] = table_kind
                if include_property_dictionaries:
                    await self._attach_property_dictionaries_async(data["properties"], binding, table)
        data["source_binding"] = binding
        return data

    async def _resolve_object_type_row_async(
        self,
        object_type_name: str,
        *,
        object_type_id: int | None,
        ontology_id: int | None,
        datasource_group_id: str,
    ) -> dict[str, Any] | None:
        """对象类型行解析：按优先级取唯一候选，跨本体同名时用物理源绑定组消歧。"""
        if object_type_id is not None:
            return await self._dao.get_object_type_row_by_id_async(int(object_type_id))
        if ontology_id is not None:
            return await self._dao.get_object_type_row_async(object_type_name, ontology_id=ontology_id)
        if _text(datasource_group_id):
            return await self._resolve_single_object_type_row_async(object_type_name, datasource_group_id)
        return await self._dao.get_object_type_row_async(object_type_name)

    async def _resolve_single_object_type_row_async(
        self,
        object_type_name: str,
        datasource_group_id: str,
    ) -> dict[str, Any] | None:
        """按名字取唯一对象类型行；同名跨本体时用物理源绑定组消歧，仍多义则明确报错。"""
        candidates = await self._dao.list_object_type_rows_by_name_async(object_type_name)
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        name = _text(object_type_name)
        group_id = _text(datasource_group_id)
        if not group_id:
            raise OntologyInvalidError(f"对象名 {name} 在多个本体中存在，请指定 ontology_id 后再试")
        bindings = await self._dao.list_source_bindings_async([int(item["id"]) for item in candidates])
        matched = [item for item in bindings if _text(item.get("datasource_group_id")) == group_id]
        if not matched:
            raise OntologyNotFoundError(f"对象类型 {name} 在数据源组 {group_id} 没有绑定物理来源")
        if len(matched) > 1:
            raise OntologyInvalidError(f"对象类型 {name} 在数据源组 {group_id} 存在多个同名候选，请显式指定本体")
        target_id = int(matched[0]["object_type_id"])
        return next((item for item in candidates if int(item["id"]) == target_id), None)

    async def resolve_object_type_for_group_async(
        self,
        object_type_name: str,
        datasource_group_id: str,
    ) -> dict[str, Any]:
        """按「对象名 + 数据源组」解析对象类型，供只带数据源组的查询链路消歧。"""
        detail = await self.get_object_type_async(object_type_name, datasource_group_id=datasource_group_id)
        if detail is None:
            raise OntologyNotFoundError(f"对象类型不存在或不可用: {object_type_name}")
        return detail

    async def _attach_property_dictionaries_async(
        self,
        properties: list[dict[str, Any]],
        binding: dict[str, Any],
        table: dict[str, Any],
    ) -> None:
        """为管理端详情附加物化快照；字典读取失败只降级，不影响对象类型读取。"""
        group_id = _text(binding.get("datasource_group_id"))
        if not group_id:
            return
        binding_view = {
            **binding,
            "physical_table": _text(table.get("physical_table")),
            "column_types": dict(table.get("column_types") or {}),
        }
        try:
            raw_dicts = await get_datasource_manager().get_datasource_column_dicts_async(group_id)
        except Exception as exc:  # noqa: BLE001 - 字典是详情展示增强
            logger.warning("读取本体属性字典失败，跳过详情字典注入: datasource_group_id=%s error=%s", group_id, exc)
            return
        if not raw_dicts:
            return
        try:
            raw_for_resolve = cast(dict[Any, dict[str, Any] | None], raw_dicts)
            column_dicts = await global_enum_service.resolve_column_dicts_async(raw_for_resolve)
        except Exception as exc:  # noqa: BLE001 - 解析失败时保留未解析字典
            logger.warning("解析本体属性全局枚举失败，使用未解析字典: datasource_group_id=%s error=%s", group_id, exc)
            column_dicts = raw_dicts
        for prop in properties:
            if prop.get("derivation"):
                continue
            source = property_source_payload(prop, binding_view)
            if source is None:
                continue
            snapshot = property_dictionary_snapshot(source, column_dicts)
            if snapshot is not None:
                prop["dictionary"] = snapshot
                prop["dictionary_source"] = {
                    "datasource_id": group_id,
                    "table": source["table"],
                    "column": source["column"],
                }

    async def _ensure_source_table_not_reused_async(
        self,
        datasource_group_id: str,
        physical_table: str,
        object_type_id: int,
        ontology_id: int | None,
    ) -> None:
        """一源一对象类型校验：同一本体内一张物理表只能支撑一个对象类型（跨本体可各自绑定）。"""
        conflicts = await self._dao.list_source_binding_conflicts_async(
            datasource_group_id,
            physical_table,
            ontology_id=ontology_id,
            exclude_object_type_id=object_type_id,
        )
        if not conflicts:
            return
        owners = "、".join(item["object_type_name"] for item in conflicts if item.get("object_type_name"))
        raise OntologyInvalidError(
            f"物理来源 {datasource_group_id}/{physical_table} 已被本体内对象类型 {owners} 绑定；"
            "同一本体内的同一张物理表或 View 只能支撑一个对象类型（不同本体互不影响）"
        )

    async def _ensure_ontology_single_datasource_group_async(
        self,
        ontology_id: int | None,
        datasource_group_id: str,
        object_type_id: int,
        *,
        allow_legacy_unchanged: bool = True,
        error_cls: type[Exception] = OntologyInvalidError,
    ) -> None:
        """同一本体的对象类型只能使用一个数据源组；组范围从既有 source binding 反推。

        历史数据可能已经跨组：允许未改绑的旧对象继续编辑，避免存量配置无法保存；
        新增对象或改绑到其他组时按单一组规则拦截。
        """
        if ontology_id is None:
            return
        group_id = _text(datasource_group_id)
        other_groups = await self._dao.list_datasource_group_ids_by_ontology_async(
            int(ontology_id),
            active_only=False,
            exclude_object_type_id=int(object_type_id),
        )
        if not other_groups or set(other_groups) == {group_id}:
            return
        if allow_legacy_unchanged:
            existing = await self._dao.get_source_binding_async(int(object_type_id))
            if existing and _text(existing.get("datasource_group_id")) == group_id:
                return
        if len(other_groups) == 1:
            message = f"本体已使用数据源组 {other_groups[0]}，同一本体只能使用一个数据源组，不能绑定 {group_id}"
        else:
            message = f"本体现有多个历史数据源组（{'、'.join(other_groups)}），请先统一后再绑定 {group_id}"
        raise error_cls(message)

    @staticmethod
    def _validate_source_binding_columns(
        detail: dict[str, Any],
        table: dict[str, Any],
        column_mappings: Any,
    ) -> dict[str, str]:
        """校验对象属性 → 物理列映射，返回归一化映射。"""
        if not isinstance(column_mappings, dict):
            raise OntologyInvalidError("column_mappings 必须是对象")
        physical_columns = {str(item.get("name") or "") for item in table.get("columns") or []}
        derived_names = {
            str(item.get("property_name") or "")
            for item in detail.get("properties") or []
            if isinstance(item.get("derivation"), dict) and item.get("derivation")
        }
        property_names = {str(item.get("property_name") or "") for item in detail.get("properties") or []}
        physical_column_types = {
            str(item.get("name") or ""): str(item.get("type") or "") for item in table.get("columns") or []
        }
        property_value_types = {
            str(item.get("property_name") or ""): str(item.get("value_type") or "")
            for item in detail.get("properties") or []
        }
        for property_name, column_name in column_mappings.items():
            _validate_binding_item(
                str(property_name),
                str(column_name),
                derived_names=derived_names,
                property_names=property_names,
                physical_columns=physical_columns,
                physical_column_types=physical_column_types,
                property_value_types=property_value_types,
            )
        return {str(key): str(value) for key, value in column_mappings.items()}

    async def set_source_binding_async(
        self,
        object_type_name: str,
        payload: dict[str, Any],
        *,
        ontology_id: int | None = None,
        operator: str = "",
        operator_name: str = "",
    ) -> dict[str, Any]:
        """把对象类型直接绑定到数据源组内的物理表或 View。"""
        name = validator.validate_api_name(object_type_name, "对象类型API名")
        detail = await self.get_object_type_async(name, ontology_id=ontology_id)
        if detail is None:
            raise OntologyNotFoundError(f"对象类型不存在: {name}")
        group_id = _text(payload.get("datasource_group_id"))
        physical_table = _text(payload.get("physical_table"))
        source_kind = _text(payload.get("source_kind"))
        if not group_id:
            raise OntologyInvalidError("datasource_group_id 不能为空")
        if not physical_table:
            raise OntologyInvalidError("physical_table 不能为空")
        table = await get_group_table_async(group_id, physical_table)
        if table is None:
            raise OntologyInvalidError(f"数据源组 {group_id} 中不存在物理表或 View: {physical_table}")
        metadata_kind = _text(table.get("source_kind"))
        if source_kind != metadata_kind:
            raise OntologyInvalidError(
                f"source_kind 与数据源元数据不一致: 请求 {source_kind or '空'}，实际 {metadata_kind}"
            )
        await self._ensure_ontology_single_datasource_group_async(
            detail.get("ontology_id"),
            group_id,
            int(detail["id"]),
        )
        await self._ensure_source_table_not_reused_async(
            group_id, physical_table, int(detail["id"]), detail.get("ontology_id")
        )
        column_mappings = self._validate_source_binding_columns(detail, table, payload.get("column_mappings") or {})
        self._validate_expression_binding_mapping(detail.get("properties") or [], column_mappings)
        if _text(detail.get("status")) == "certified":
            identifier_names = {
                _text(item.get("property_name")) for item in detail.get("properties") or [] if item.get("is_identifier")
            }
            missing = sorted(identifier_names - set(column_mappings))
            if missing:
                raise OntologyInvalidError(
                    f"certified 对象类型的数据源绑定必须覆盖全部标识属性，缺少: {', '.join(missing)}"
                )
        try:
            return await self._dao.upsert_source_binding_async(
                int(detail["id"]),
                ontology_id=detail.get("ontology_id"),
                datasource_group_id=group_id,
                physical_table=physical_table,
                source_kind=metadata_kind,
                column_mappings={str(key): str(value) for key, value in column_mappings.items()},
                operator=operator,
                operator_name=operator_name,
            )
        except IntegrityError as exc:
            raise OntologyAlreadyExistsError(
                f"物理来源已绑定其他对象类型: {group_id}/{physical_table}（一张表只能绑定一个对象类型）"
            ) from exc

    # ---------- 对象类型创建/编辑 ----------

    @_transactional
    async def upsert_object_type_async(
        self,
        object_type_name: str,
        payload: dict[str, Any],
        *,
        operator: str = "",
        operator_name: str = "",
        allow_overwrite: bool = False,
    ) -> dict[str, Any]:
        """创建或整体编辑对象类型（元数据 + 属性集 + 映射表映射原子提交）。

        - 新建：allow_overwrite 可为 False（无行即插入）；同名软删行走复活并重置状态；
        - 编辑既有活跃对象类型：allow_overwrite 必须为 True；
        - certified 门禁：主键组合/标题键冻结、既有属性禁删禁改名；
        - 破坏性变更（映射变更、主键组合变化）需 payload.confirm_destructive；
        - 「一源一对象类型」：service 先查占用给友好报错，映射表唯一索引 DB 兜底。
        """
        name = validator.validate_api_name(object_type_name, "对象类型API名")
        existing = await self._dao.get_object_type_row_async(
            name, ontology_id=payload.get("ontology_id"), include_deleted=True
        )
        existing_active = existing is not None and int(existing.get("delete_flag") or 0) == 0
        payload = _preserve_ontology_id(payload, existing, existing_active)
        meta_payload = validator.validate_object_type_payload(payload)
        # 本体存在性校验（本体不绑组，挂靠只做归属导航，无组锚点校验）
        await self._resolve_object_type_ontology(meta_payload.get("ontology_id"))
        properties = validator.validate_property_items(payload.get("properties"))
        if existing is not None and not existing_active:
            meta_payload.update(_REVIVED_OBJECT_RESET)
        allow_property_delete = await self._prepare_existing_object_type_edit(
            name, existing, existing_active, properties, payload, allow_overwrite
        )
        await self._validate_enum_refs(properties)
        await self._validate_derivation_items(existing if existing_active else None, properties)
        await self._ensure_derived_not_physically_mapped(existing, existing_active, properties)
        if existing is not None and existing_active:
            await self._validate_existing_expression_bindings(existing, properties)
        saved = await self._dao.upsert_object_type_full_async(
            name,
            meta_payload,
            properties,
            allow_property_delete=allow_property_delete,
            create_by=operator,
            create_by_name=operator_name,
            update_by=operator,
            update_by_name=operator_name,
        )
        if saved is None:
            raise OntologyAlreadyExistsError(f"对象类型已存在: {name}")
        detail = await self.get_object_type_async(name, ontology_id=meta_payload.get("ontology_id"))
        if detail is None:  # 理论不可达（upsert 刚成功）：退回保存视图，避免写成功却报错
            logger.warning("对象类型保存后读取详情失败，返回保存视图: %s", name)
            return saved
        return detail

    async def _prepare_existing_object_type_edit(
        self,
        name: str,
        existing: dict[str, Any] | None,
        existing_active: bool,
        properties: list[dict[str, Any]],
        payload: dict[str, Any],
        allow_overwrite: bool,
    ) -> bool:
        """恢复历史派生定义并执行既有对象类型编辑门禁，返回是否允许删除属性。"""
        if existing is None or not existing_active:
            return True
        await self._restore_omitted_derivations(existing, properties)
        if not allow_overwrite:
            raise OntologyAlreadyExistsError(f"对象类型已存在: {name}，请更换对象类型名或编辑现有对象类型")
        return await self._prepare_object_type_edit(existing, properties, payload)

    async def _resolve_object_type_ontology(self, ontology_id: Any) -> dict[str, Any] | None:
        """解析对象类型挂靠的本体行（本体不存在直接拒绝）。"""
        if ontology_id is None:
            return None
        ontology_row = await self._dao.get_ontology_row_by_id_async(int(ontology_id))
        if ontology_row is None:
            raise OntologyInvalidError(f"本体不存在: ontology_id={ontology_id}")
        return ontology_row

    async def _prepare_object_type_edit(
        self,
        existing: dict[str, Any],
        properties: list[dict[str, Any]],
        payload: dict[str, Any],
    ) -> bool:
        """活跃对象类型编辑前置：废弃终态拒绝、编辑门禁，返回(排除对象类型ID, 是否允许删属性)。"""
        if _text(existing.get("status")) == "deprecated":
            raise OntologyStateInvalidError(
                f"对象类型已废弃且不可逆，禁止编辑: {_text(existing.get('object_type_name'))}（如需继续请基于替代对象类型重建）"
            )
        await self._enforce_edit_guards(existing, properties, payload)
        return _text(existing.get("status")) != "certified"

    async def _enforce_edit_guards(
        self,
        existing: dict[str, Any],
        properties: list[dict[str, Any]],
        payload: dict[str, Any],
    ) -> None:
        """编辑既有对象类型时的冻结与破坏性变更门禁。"""
        status = _text(existing.get("status"))
        old_properties = await self._dao.list_properties_async(int(existing["id"]))
        old_identifiers = sorted(item["property_name"] for item in old_properties if item["is_identifier"])
        new_identifiers = sorted(item["property_name"] for item in properties if item["is_identifier"])
        old_titles = sorted(item["property_name"] for item in old_properties if item["is_title"])
        new_titles = sorted(item["property_name"] for item in properties if item["is_title"])
        await self._enforce_derivation_edit_guard(existing, old_properties, properties)
        if status == "certified":
            self._enforce_certified_freeze(
                existing, old_properties, old_identifiers, new_identifiers, old_titles, new_titles, properties
            )
        else:
            await self._enforce_relation_column_guard(
                existing, old_properties, properties, old_identifiers, new_identifiers
            )
            if old_identifiers != new_identifiers or old_titles != new_titles:
                self._require_destructive_confirm(payload, "主键或标题键变更")

    async def _enforce_relation_column_guard(
        self,
        existing: dict[str, Any],
        old_properties: list[dict[str, Any]],
        new_properties: list[dict[str, Any]],
        old_identifiers: list[str],
        new_identifiers: list[str],
    ) -> None:
        """属性变更门禁：不允许让既有关系类型关联列悬空（删属性/改名/主键组合变化）。"""
        object_type_id = int(existing["id"])
        removed_names = {item["property_name"] for item in old_properties} - {
            item["property_name"] for item in new_properties
        }
        identifier_changed = old_identifiers != new_identifiers
        new_identifier_set = set(new_identifiers)
        relation_types = await self._dao.list_relations_for_object_type_async(object_type_id)
        for relation in relation_types:
            self._require_relation_columns_valid(
                relation, object_type_id, removed_names, identifier_changed, new_identifier_set
            )

    async def _enforce_derivation_edit_guard(
        self,
        existing: dict[str, Any],
        old_properties: list[dict[str, Any]],
        new_properties: list[dict[str, Any]],
    ) -> None:
        """属性变更门禁：不让既有派生属性悬空。

        - 删除/改名目标属性：若仍被任一派生属性 target_property 引用，拒绝；
        - 普通属性改为派生属性：若仍被关系类型关联列引用（无物理列），拒绝。
        """
        old_by_name = {_text(item.get("property_name")): item for item in old_properties}
        new_by_name = {_text(item.get("property_name")): item for item in new_properties}
        removed_names = set(old_by_name) - set(new_by_name)
        if removed_names:
            references = await self._dao.list_derivation_properties_async()
            dangling = sorted(
                {
                    f"{_text(item.get('property_name'))} -> {_text((item.get('derivation') or {}).get('target_property'))}"
                    for item in references
                    if _text((item.get("derivation") or {}).get("target_property")) in removed_names
                }
            )
            if dangling:
                raise OntologyInvalidError(
                    f"删除/改名属性会悬空派生属性引用，请先删除或调整派生属性: {'；'.join(dangling)}"
                )
        newly_derived = {
            name
            for name, item in new_by_name.items()
            if item.get("derivation") and not (old_by_name.get(name) or {}).get("derivation")
        }
        if not newly_derived:
            return
        relations = await self._dao.list_relations_for_object_type_async(int(existing["id"]))
        used = sorted(
            {
                column
                for relation in relations
                for column in (relation.get("from_columns") or []) + (relation.get("to_columns") or [])
                if _text(column) in newly_derived
            }
        )
        if used:
            raise OntologyInvalidError(
                f"属性改为派生后不能再被关系类型关联列引用（无物理列），请先调整关系类型: {', '.join(used)}"
            )

    def _require_relation_columns_valid(
        self,
        relation: dict[str, Any],
        object_type_id: int,
        removed_names: set[str],
        identifier_changed: bool,
        new_identifier_set: set[str],
    ) -> None:
        """单条关系类型的关联列检查：被移除属性或主键组合变化导致悬空即拒绝。"""
        relation_type_name = _text(relation.get("relation_type_name"))
        problems: list[str] = []
        if int(relation.get("from_object_type_id") or 0) == object_type_id:
            problems.extend(self._relation_column_problems(relation.get("from_columns") or [], removed_names))
        if int(relation.get("to_object_type_id") or 0) == object_type_id:
            problems.extend(
                self._relation_column_problems(
                    relation.get("to_columns") or [], removed_names, identifier_changed, new_identifier_set
                )
            )
        if problems:
            raise OntologyInvalidError(
                f"属性变更会破坏关系类型 {relation_type_name} 的关联列：{'；'.join(problems)}，请先调整或删除该关系类型后重试"
            )

    @staticmethod
    def _relation_column_problems(
        columns: list[str],
        removed_names: set[str],
        identifier_changed: bool = False,
        new_identifier_set: set[str] | None = None,
    ) -> list[str]:
        """单侧关联列问题：引用被移除属性，或目标侧列不再是新主键组合中的标识属性。"""
        dangling = sorted({column for column in columns if column in removed_names})
        if dangling:
            return [f"引用了被移除的属性 {', '.join(dangling)}"]
        if not identifier_changed or new_identifier_set is None:
            return []
        invalid = sorted({column for column in columns if column not in new_identifier_set})
        if invalid:
            return [f"不再是标识属性（主键变更）: {', '.join(invalid)}"]
        return []

    def _enforce_certified_freeze(
        self,
        existing: dict[str, Any],
        old_properties: list[dict[str, Any]],
        old_identifiers: list[str],
        new_identifiers: list[str],
        old_titles: list[str],
        new_titles: list[str],
        new_properties: list[dict[str, Any]],
    ) -> None:
        """certified 冻结：主键/标题键不可变，既有属性禁删（API 名由 URL 定位天然冻结）。"""
        if old_identifiers != new_identifiers or old_titles != new_titles:
            raise OntologyStateInvalidError("certified 对象类型的主键与标题键冻结，请先降级为 experimental 再变更")
        old_names = {item["property_name"] for item in old_properties}
        new_names = {item["property_name"] for item in new_properties}
        removed = old_names - new_names
        if removed:
            raise OntologyStateInvalidError(
                f"certified 对象类型禁止删除属性: {', '.join(sorted(removed))}，请先降级为 experimental"
            )

    @_transactional
    async def delete_object_type_async(
        self,
        object_type_name: str,
        operator: str = "",
        operator_name: str = "",
        *,
        ontology_id: int | None = None,
    ) -> None:
        """删除对象类型（软删）：certified 拒绝；同时软删其绑定、属性与参与的关系类型。"""
        existing = await self._resolve_object_type_for_write_async(object_type_name, ontology_id)
        if existing is None:
            raise OntologyNotFoundError(f"对象类型不存在: {object_type_name}")
        if _text(existing.get("status")) == "certified":
            raise OntologyStateInvalidError("certified 对象类型禁止删除，请先降级或标记 deprecated")
        relation_types = await self._dao.list_relations_for_object_type_async(int(existing["id"]))
        backing_links = [
            item for item in relation_types if int(item.get("backing_object_type_id") or 0) == int(existing["id"])
        ]
        if backing_links:
            names = "、".join(sorted({_text(item.get("relation_type_name")) for item in backing_links}))
            raise OntologyStateInvalidError(
                f"对象类型 {object_type_name} 是 Backing object 关系（{names}）的对象支撑，"
                "删除将连带删除这些关系；请先删除对应 Backing object 关系后再删除该对象类型"
            )
        for relation in relation_types:
            await self._ensure_relation_not_referenced_by_derivation(
                _text(relation.get("relation_type_name")), "随对象类型删除"
            )
            # 按主键删除：级联不能按名字操作，否则会误删其他本体的同名关系（含未挂本体的历史行）
            await self._dao.soft_delete_relation_by_id_async(int(relation["id"]), operator, operator_name)
        await self._dao.replace_properties_async(int(existing["id"]), [], allow_delete=True)
        # 绑定必须一起软删：否则已删对象继续占用「同一本体一张表只能绑一个对象类型」的名额
        await self._dao.soft_delete_source_binding_by_object_type_async(int(existing["id"]), operator, operator_name)
        await self._dao.soft_delete_object_type_async(
            object_type_name, operator, operator_name, ontology_id=existing.get("ontology_id")
        )

    # ---------- 对象类型状态机 ----------

    @_transactional
    async def set_object_type_status_async(
        self,
        object_type_name: str,
        target_status: str,
        payload: dict[str, Any],
        *,
        ontology_id: int | None = None,
        operator: str = "",
        operator_name: str = "",
    ) -> dict[str, Any]:
        """对象类型状态迁移（升级/降级/废弃），关系类型状态按对象类型级联（降级自动，升级手动）。

        certified 降级到 experimental/draft 会解除冻结保护（主键/标题键/属性恢复可编辑），
        按破坏性变更处理，需 ``confirm_destructive=true``；certified→deprecated 已有必填
        废弃原因兜底，不在确认范围。
        """
        target = _text(target_status)
        existing = await self._resolve_object_type_for_write_async(object_type_name, ontology_id)
        if existing is None:
            raise OntologyNotFoundError(f"对象类型不存在: {object_type_name}")
        current = _text(existing.get("status"))
        if target not in validator.OBJECT_STATUSES:
            raise OntologyStateInvalidError(f"目标状态必须是 {'/'.join(validator.OBJECT_STATUSES)} 之一")
        if current == "deprecated":
            raise OntologyStateInvalidError("deprecated 为终态且不可逆")
        if target == current:
            return existing
        if target == "deprecated":
            return await self._deprecate_object_type(existing, payload, operator=operator, operator_name=operator_name)
        if current == "certified" and target in ("draft", "experimental"):
            self._require_destructive_confirm(payload, "certified 对象类型降级（解除主键/标题键/属性冻结保护）")
        if target == "certified":
            await self._require_certifiable(object_type_name, ontology_id=existing.get("ontology_id"))
        await self._dao.upsert_object_type_async(
            object_type_name,
            {"status": target},
            allow_overwrite=True,
            ontology_id=existing.get("ontology_id"),
            update_by=operator,
            update_by_name=operator_name,
        )
        await self._cascade_relation_statuses(int(existing["id"]), operator, operator_name)
        refreshed = await self._dao.get_object_type_row_scoped_async(object_type_name, existing.get("ontology_id"))
        return refreshed or existing

    @_transactional
    async def set_object_type_ontology_async(
        self,
        object_type_name: str,
        ontology_id: int | None,
        *,
        source_ontology_id: int | None = None,
        operator: str = "",
        operator_name: str = "",
    ) -> dict[str, Any]:
        """对象类型本体归属变更（拖拽换本体窄写路径；ontology_id=None 表示移出本体）。

        归属变更不动对象类型名/属性/映射，无破坏性；deprecated 对象类型也允许挪归属。
        活跃绑定的归属本体同步改写（唯一键含 ontology_id），换前先校验目标本体内该表未被占用。
        对象类型名只在本体内唯一：``source_ontology_id`` 用于定位当前归属本体
        （前端从拖拽节点带下来）；缺省且同名多行时直接报错，不静默取第一行。
        参与活跃关系类型的对象类型禁止换本体：关系归属取自起始端本体，
        单边迁移会造出「关系在 A、端点对象在 B」的破向上，需先处理关系。
        """
        existing = await self._resolve_object_type_for_write_async(object_type_name, source_ontology_id)
        if existing is None:
            raise OntologyNotFoundError(f"对象类型不存在: {object_type_name}")
        normalized_ontology_id: int | None = None
        if ontology_id is not None:
            ontology = await self._dao.get_ontology_row_by_id_async(int(ontology_id))
            if ontology is None:
                raise OntologyNotFoundError(f"目标本体不存在: ontology_id={ontology_id}")
            normalized_ontology_id = int(ontology["id"])
        if existing.get("ontology_id") == normalized_ontology_id:
            return existing
        relations = await self._dao.list_relations_for_object_type_async(int(existing["id"]))
        if relations:
            raise OntologyStateInvalidError(
                f"对象类型 {object_type_name} 参与 {len(relations)} 个活跃关系类型，"
                f"请先删除关系类型再更换本体（关系类型归属取自起始对象类型所在本体）"
            )
        conflict = await self._dao.get_object_type_row_scoped_async(object_type_name, normalized_ontology_id)
        if conflict is not None:
            raise OntologyAlreadyExistsError(
                f"目标本体下已存在同名对象类型: {object_type_name}，请先重命名或删除目标本体下的同名对象"
            )
        await self._ensure_binding_movable_to_ontology_async(int(existing["id"]), normalized_ontology_id)
        await self._dao.upsert_object_type_async(
            object_type_name,
            {"ontology_id": normalized_ontology_id},
            allow_overwrite=True,
            ontology_id=existing.get("ontology_id"),
            update_by=operator,
            update_by_name=operator_name,
        )
        # 绑定归属跟着对象类型走：否则旧本体的唯一键名额继续被占用，新本体内同表也绑不上
        await self._dao.update_source_binding_ontology_async(
            int(existing["id"]), normalized_ontology_id, operator, operator_name
        )
        refreshed = await self._dao.get_object_type_row_scoped_async(object_type_name, normalized_ontology_id)
        return refreshed or existing

    async def _ensure_binding_movable_to_ontology_async(self, object_type_id: int, ontology_id: int | None) -> None:
        """换本体前的绑定冲突校验：目标本体内该表已被别的对象类型占用时直接拒绝。

        不依赖唯一键兜底：唯一键只会在写库时抛 IntegrityError，前端拿不到可读原因，
        且事务回滚前已经动了对象类型行。
        """
        binding = await self._dao.get_source_binding_async(object_type_id)
        if not isinstance(binding, dict):
            return
        await self._ensure_ontology_single_datasource_group_async(
            ontology_id,
            _text(binding.get("datasource_group_id")),
            object_type_id,
            allow_legacy_unchanged=False,
            error_cls=OntologyStateInvalidError,
        )
        conflicts = await self._dao.list_source_binding_conflicts_async(
            _text(binding.get("datasource_group_id")),
            _text(binding.get("physical_table")),
            ontology_id=ontology_id,
            exclude_object_type_id=object_type_id,
        )
        if not conflicts:
            return
        owner = _text(conflicts[0].get("object_type_name")) or str(conflicts[0].get("object_type_id"))
        raise OntologyStateInvalidError(f"目标本体下该物理表已被 {owner} 绑定，请先解除其绑定再更换本体")

    async def _resolve_object_type_for_write_async(
        self, object_type_name: str, ontology_id: int | None
    ) -> dict[str, Any] | None:
        """窄写路径（删除/状态/换本体）的行定位：给了本体就精确读，未给且同名多行时报错。"""
        if ontology_id is not None:
            return await self._dao.get_object_type_row_async(object_type_name, ontology_id=ontology_id)
        candidates = await self._dao.list_object_type_rows_by_name_async(object_type_name)
        if len(candidates) > 1:
            raise OntologyInvalidError(
                f"对象类型 {object_type_name} 在多个本体下同名，请从对应本体节点发起操作（ontology_id）"
            )
        return candidates[0] if candidates else None

    async def _deprecate_object_type(
        self, existing: dict[str, Any], payload: dict[str, Any], *, operator: str, operator_name: str
    ) -> dict[str, Any]:
        """废弃为终态：不要求原因；替代对象类型给出时必须存在且非自身。"""
        successor = _text(payload.get("successor_object_type_name"))
        if successor:
            if successor == _text(existing.get("object_type_name")):
                raise OntologyStateInvalidError("替代对象类型不能是对象类型自身")
            active_names = await self._dao.list_object_type_names_async()
            if successor not in active_names:
                raise OntologyNotFoundError(f"替代对象类型不存在: {successor}")
        await self._dao.upsert_object_type_async(
            _text(existing.get("object_type_name")),
            {
                "status": "deprecated",
                "successor_object_type_name": successor,
            },
            allow_overwrite=True,
            ontology_id=existing.get("ontology_id"),
            update_by=operator,
            update_by_name=operator_name,
        )
        await self._cascade_relation_statuses(int(existing["id"]), operator, operator_name)
        return (
            await self._dao.get_object_type_row_scoped_async(
                _text(existing.get("object_type_name")), existing.get("ontology_id")
            )
        ) or existing

    async def _require_certifiable(self, object_type_name: str, *, ontology_id: int | None = None) -> None:
        """升 certified 前置：有标识属性 + 每一条映射都真实覆盖全部标识属性。

        本体物化根基对齐项目路线：Palantir 物化物理表，我们物化语义模型——
        映射只指向语义模型，认证对象类型必然能在语义层拿到口径；空映射或主键未落
        模型意味着语义层拿不到实体标识，认证必然产生不可解析对象类型。
        """
        detail = await self.get_object_type_async(object_type_name, ontology_id=ontology_id)
        if detail is None:
            raise OntologyNotFoundError(f"对象类型不存在: {object_type_name}")
        properties = detail.get("properties") or []
        identifier_names = {item["property_name"] for item in properties if item.get("is_identifier")}
        if not identifier_names:
            raise OntologyInvalidError("认证前对象类型必须至少定义一个标识属性（is_identifier）作为主键")
        source_binding = detail.get("source_binding")
        if not isinstance(source_binding, dict):
            raise OntologyInvalidError("认证前对象类型必须配置数据源绑定")
        column_mappings = source_binding.get("column_mappings") or {}
        missing = sorted(identifier_names - set(column_mappings))
        if missing:
            raise OntologyInvalidError(f"认证前数据源绑定必须覆盖全部标识属性，缺少: {', '.join(missing)}")
        group_id = _text(source_binding.get("datasource_group_id"))
        # 发布态再校一次单数据源组：绑定保存时拦截的是新增/改绑，历史跨组数据不应被
        # 带进 certified 物化范围（allow_legacy_unchanged=False 表示不豁免存量对象）。
        await self._ensure_ontology_single_datasource_group_async(
            detail.get("ontology_id") or ontology_id,
            group_id,
            int(detail.get("id") or 0),
            allow_legacy_unchanged=False,
            error_cls=OntologyInvalidError,
        )
        physical_table = _text(source_binding.get("physical_table"))
        table = await get_group_table_async(group_id, physical_table)
        if table is None:
            raise OntologyInvalidError(f"认证前物理来源不存在: {group_id}/{physical_table}")
        if _text(source_binding.get("source_kind")) != _text(table.get("source_kind")):
            raise OntologyInvalidError("认证前物理来源类型与数据源元数据不一致")
        self._validate_source_binding_columns(detail, table, column_mappings)

    async def _cascade_relation_statuses(self, object_type_id: int, operator: str, operator_name: str) -> None:
        """对象类型状态变化后级联关系类型状态：仅自动降级，升级需手动确认。

        按对象类型主键级联，不按名字回查：跨本体同名对象互不影响。
        """
        relation_types = await self._dao.list_relations_for_object_type_async(int(object_type_id))
        object_type_status_map = await self._dao.get_objects_by_ids_async(
            [int(r["from_object_type_id"]) for r in relation_types]
            + [int(r["to_object_type_id"]) for r in relation_types]
            + [int(r["backing_object_type_id"]) for r in relation_types if r.get("backing_object_type_id")]
        )
        downgrades: dict[str, list[int]] = {}
        for relation in relation_types:
            from_status = _text(object_type_status_map.get(int(relation["from_object_type_id"]), {}).get("status"))
            to_status = _text(object_type_status_map.get(int(relation["to_object_type_id"]), {}).get("status"))
            backing_id = int(relation.get("backing_object_type_id") or 0)
            backing_status = _text(object_type_status_map.get(backing_id, {}).get("status")) if backing_id else ""
            if not from_status or not to_status or (backing_id and not backing_status):
                continue
            derived = _derived_relation_status(from_status, to_status, backing_status)
            current = _text(relation.get("status"))
            if _status_rank(derived) < _status_rank(current) or derived == "deprecated":
                downgrades.setdefault(derived, []).append(int(relation["id"]))
        for derived, ids in downgrades.items():
            await self._dao.set_relations_status_async(ids, derived, operator, operator_name)

    # ---------- 关系类型 ----------

    async def list_relations_async(
        self,
        keyword: str = "",
        from_object_type_name: str = "",
        to_object_type_name: str = "",
        ontology_id: int | None = None,
    ) -> list[dict[str, Any]]:
        relation_types = await self._dao.list_relations_async(keyword, ontology_id=ontology_id)
        relation_types = await self._attach_object_type_names(relation_types)
        from_name = _text(from_object_type_name)
        to_name = _text(to_object_type_name)
        if from_name:
            relation_types = [r for r in relation_types if _text(r.get("from_object_type_name")) == from_name]
        if to_name:
            relation_types = [r for r in relation_types if _text(r.get("to_object_type_name")) == to_name]
        return relation_types

    @_transactional
    async def upsert_relation_async(
        self,
        relation_type_name: str,
        payload: dict[str, Any],
        *,
        operator: str = "",
        operator_name: str = "",
        allow_overwrite: bool = False,
    ) -> dict[str, Any]:
        """创建/编辑关系类型。from/to/关联列/基数变更视为破坏性，需显式确认。

        状态口径：新建与软删行复活一律按两侧对象类型状态派生（关系类型不得高于任一端）；
        活跃编辑只降不升（min(旧状态, 派生状态)），避免结构变更后关系类型状态虚高。
        """
        name = validator.validate_api_name(relation_type_name, "关系类型API名")
        fields = validator.validate_relation_payload(payload)
        relation_kind = _text(fields.get("relation_kind")) or "foreign_key"
        fields["relation_kind"] = relation_kind
        requested_ontology_id = payload.get("ontology_id")
        from_object_type = await self._resolve_active_object_type(
            payload.get("from_object_type_name"), ontology_id=requested_ontology_id
        )
        # 目标端跟随起始端本体定位：名字只在本体内唯一，未指定本体的写路径不允许落到别的本体
        to_object_type = await self._resolve_active_object_type(
            payload.get("to_object_type_name"),
            ontology_id=(
                requested_ontology_id if requested_ontology_id is not None else from_object_type.get("ontology_id")
            ),
        )
        self._ensure_relation_same_ontology(from_object_type, to_object_type)
        self._reject_relations_on_deprecated(from_object_type, to_object_type)
        backing_object_type, backing_ref_fields = await self._resolve_relation_resources_async(
            name, fields, relation_kind, from_object_type, to_object_type
        )
        relation_fields = {**fields, **backing_ref_fields}
        existing = await self._dao.get_relation_row_scoped_async(
            name, from_object_type.get("ontology_id"), include_deleted=True
        )
        existing_active = existing is not None and int(existing.get("delete_flag") or 0) == 0
        if existing is not None and existing_active:
            if not allow_overwrite:
                raise OntologyAlreadyExistsError(f"关系类型已存在: {name}，请更换关系类型名或编辑现有关系类型")
            if self._relation_structural_changed(existing, from_object_type, to_object_type, relation_fields):
                await self._ensure_relation_not_used_as_backing_support(int(existing["id"]), name, "变更结构")
                await self._ensure_relation_not_referenced_by_derivation(name, "变更结构（关联列/连接对象/基数）")
                self._require_destructive_confirm(payload, "关系类型的连接对象类型、关联列或基数变更")
        row_payload: dict[str, Any] = {
            "ontology_id": from_object_type.get("ontology_id"),
            "relation_kind": relation_kind,
            "from_object_type_id": int(from_object_type["id"]),
            "to_object_type_id": int(to_object_type["id"]),
            **backing_ref_fields,
            "from_columns_json": (
                json.dumps(fields["from_columns"], ensure_ascii=False) if relation_kind == "foreign_key" else None
            ),
            "to_columns_json": (
                json.dumps(fields["to_columns"], ensure_ascii=False) if relation_kind == "foreign_key" else None
            ),
            "status": self._resolve_relation_status(
                existing, existing_active, from_object_type, to_object_type, backing_object_type
            ),
            **{
                key: value
                for key, value in fields.items()
                if key
                not in (
                    "relation_kind",
                    "from_columns",
                    "to_columns",
                    "backing_object_type_name",
                    "left_to_backing_link_type_name",
                    "backing_to_right_link_type_name",
                )
            },
        }
        saved = await self._dao.upsert_relation_async(
            name,
            row_payload,
            allow_overwrite=True,
            create_by=operator,
            create_by_name=operator_name,
            update_by=operator,
            update_by_name=operator_name,
        )
        if saved is None:  # 理论不可达（并发建同名关系类型由唯一键兜底）
            raise OntologyAlreadyExistsError(f"关系类型已存在: {name}")
        row = await self._dao.get_relation_row_scoped_async(name, from_object_type.get("ontology_id"))
        if row is None:  # 理论不可达（upsert 刚成功）
            raise OntologyStateInvalidError(f"关系类型保存后读取失败: {name}")
        return (await self._attach_object_type_names([row]))[0]

    def _resolve_relation_status(
        self,
        existing: dict[str, Any] | None,
        existing_active: bool,
        from_object_type: dict[str, Any],
        to_object_type: dict[str, Any],
        backing_object_type: dict[str, Any] | None = None,
    ) -> str:
        """关系类型状态：新建/复活取参与对象较低者；活跃编辑只降不升。"""
        derived = _derived_relation_status(
            _text(from_object_type.get("status")),
            _text(to_object_type.get("status")),
            _text(backing_object_type.get("status")) if backing_object_type else "",
        )
        if existing is None or not existing_active:
            return derived
        old_status = _text(existing.get("status")) or "draft"
        return old_status if _status_rank(old_status) <= _status_rank(derived) else derived

    def _relation_structural_changed(
        self,
        existing: dict[str, Any],
        from_object_type: dict[str, Any],
        to_object_type: dict[str, Any],
        fields: dict[str, Any],
    ) -> bool:
        """关系类型结构性字段（方式/对象/关联列/前置关系/基数）是否发生变化。"""
        return (
            int(existing.get("from_object_type_id") or 0) != int(from_object_type["id"])
            or int(existing.get("to_object_type_id") or 0) != int(to_object_type["id"])
            or (_text(existing.get("relation_kind")) or "foreign_key")
            != (_text(fields.get("relation_kind")) or "foreign_key")
            or int(existing.get("backing_object_type_id") or 0) != int(fields.get("backing_object_type_id") or 0)
            or int(existing.get("left_to_backing_link_type_id") or 0)
            != int(fields.get("left_to_backing_link_type_id") or 0)
            or int(existing.get("backing_to_right_link_type_id") or 0)
            != int(fields.get("backing_to_right_link_type_id") or 0)
            or list(existing.get("from_columns") or []) != list(fields.get("from_columns") or [])
            or list(existing.get("to_columns") or []) != list(fields.get("to_columns") or [])
            or _text(existing.get("multiplicity")) != _text(fields.get("multiplicity"))
        )

    @_transactional
    async def delete_relation_async(
        self,
        relation_type_name: str,
        operator: str = "",
        operator_name: str = "",
        *,
        ontology_id: int | None = None,
    ) -> None:
        existing = await self._resolve_relation_row_async(relation_type_name, ontology_id)
        if existing is None:
            raise OntologyNotFoundError(f"关系类型不存在: {relation_type_name}")
        await self._ensure_relation_not_used_as_backing_support(int(existing["id"]), relation_type_name, "删除")
        await self._ensure_relation_not_referenced_by_derivation(relation_type_name, "删除")
        await self._dao.soft_delete_relation_by_id_async(int(existing["id"]), operator, operator_name)

    @_transactional
    async def set_relation_status_async(
        self,
        relation_type_name: str,
        target_status: str,
        *,
        ontology_id: int | None = None,
        operator: str = "",
        operator_name: str = "",
    ) -> dict[str, Any]:
        """关系类型状态手动迁移（升级/降级），补齐「升级需手动」的操作入口。

        规则：
        - 目标状态只允许 draft/experimental/certified（deprecated 仅随对象类型级联）；
        - 上限 = 两侧对象类型状态的较低者（关系类型不得高于任一端，先升对象类型再升关系类型）；
        - 任一端对象类型已废弃时拒绝手动迁移（关系类型状态随对象类型级联，语义只可能是废弃）。
        """
        target = _text(target_status)
        existing = await self._resolve_relation_row_async(relation_type_name, ontology_id)
        if existing is None:
            raise OntologyNotFoundError(f"关系类型不存在: {relation_type_name}")
        current = _text(existing.get("status"))
        if target not in RELATION_MANUAL_STATUSES:
            raise OntologyStateInvalidError(
                f"目标状态必须是 {'/'.join(RELATION_MANUAL_STATUSES)} 之一（deprecated 仅随对象类型级联，不可手动迁移）"
            )
        if current == "deprecated":
            raise OntologyStateInvalidError("deprecated 为终态且不可逆")
        if target == current:
            return existing
        from_status, to_status, backing_status = await self._relation_object_type_statuses_async(existing)
        if target == "draft":
            await self._ensure_relation_not_used_as_backing_support(
                int(existing["id"]), relation_type_name, "降级为 draft"
            )
            await self._ensure_relation_not_referenced_by_derivation(relation_type_name, "降级为 draft")
        support_statuses = (
            await self._backing_support_statuses_async(existing)
            if _text(existing.get("relation_kind")) == "backing_object"
            else []
        )
        bound = _derived_relation_status(from_status, to_status, backing_status, *support_statuses)
        if _status_rank(target) > _status_rank(bound):
            bound_label = "两端、对象支撑及前置关系状态" if support_statuses else "两侧对象类型"
            hint = "请先升级对象类型与前置关系状态" if support_statuses else "请先升级对象类型状态"
            raise OntologyStateInvalidError(f"关系类型状态不得高于{bound_label}的较低者（当前上限: {bound}），{hint}")
        await self._dao.set_relations_status_async([int(existing["id"])], target, operator, operator_name)
        return (
            await self._dao.get_relation_row_scoped_async(relation_type_name, existing.get("ontology_id")) or existing
        )

    async def _relation_object_type_statuses_async(self, relation: dict[str, Any]) -> tuple[str, str, str]:
        """读取关系手动状态迁移涉及的对象类型状态；对象支撑也参与上下限计算。"""
        backing_id = int(relation.get("backing_object_type_id") or 0)
        object_type_map = await self._dao.get_objects_by_ids_async(
            [int(relation["from_object_type_id"]), int(relation["to_object_type_id"])]
            + ([backing_id] if backing_id else [])
        )
        from_status = _text(object_type_map.get(int(relation["from_object_type_id"]), {}).get("status"))
        to_status = _text(object_type_map.get(int(relation["to_object_type_id"]), {}).get("status"))
        backing_status = _text(object_type_map.get(backing_id, {}).get("status")) if backing_id else ""
        if "deprecated" in (from_status, to_status, backing_status):
            raise OntologyStateInvalidError("连接对象类型已废弃，关系类型状态随对象类型级联，不可手动迁移")
        if not from_status or not to_status or (backing_id and not backing_status):
            raise OntologyStateInvalidError("关系类型连接的对象类型或对象支撑不存在或已被删除，无法迁移关系类型状态")
        return from_status, to_status, backing_status

    async def _backing_support_statuses_async(self, relation: dict[str, Any]) -> list[str]:
        """读取 backing 关系两条前置关系的当前状态，纳入手动状态迁移上限。"""
        link_ids = [
            int(link_id)
            for link_id in (
                relation.get("left_to_backing_link_type_id"),
                relation.get("backing_to_right_link_type_id"),
            )
            if link_id
        ]
        if not link_ids:
            return []
        rows = await self._dao.list_relation_rows_by_ids_async(link_ids)
        return [status for item in rows if (status := _text(item.get("status")))]

    # ---------- 内部校验 ----------

    def _require_destructive_confirm(self, payload: dict[str, Any], action: str) -> None:
        if not payload.get("confirm_destructive"):
            raise OntologyStateInvalidError(f"{action}属于破坏性变更，需显式确认（confirm_destructive=true）")

    async def _resolve_relation_row_async(
        self, relation_type_name: str, ontology_id: int | None
    ) -> dict[str, Any] | None:
        """按 (本体, 关系类型名) 定位活跃关系行；未给本体且同名多行时报错，不静默取第一行。"""
        if ontology_id is not None:
            return await self._dao.get_relation_row_scoped_async(relation_type_name, ontology_id)
        candidates = await self._dao.list_relation_rows_by_name_async(relation_type_name)
        if len(candidates) > 1:
            raise OntologyInvalidError(
                f"关系类型 {relation_type_name} 在多个本体下同名，请指定本体（ontology_id）后再操作"
            )
        return candidates[0] if candidates else None

    async def _resolve_active_object_type(
        self, object_type_name: Any, *, ontology_id: int | None = None
    ) -> dict[str, Any]:
        """按 (本体, 对象类型名) 取活跃对象类型；未给本体且同名多行时报错，不静默取第一行。"""
        name = validator.validate_api_name(object_type_name, "关系类型连接对象类型API名")
        if ontology_id is not None:
            detail = await self._dao.get_object_type_row_async(name, ontology_id=ontology_id)
        else:
            candidates = await self._dao.list_object_type_rows_by_name_async(name)
            if len(candidates) > 1:
                raise OntologyInvalidError(f"对象类型 {name} 在多个本体下同名，请指定本体（ontology_id）后再建立关系")
            detail = candidates[0] if candidates else None
        if detail is None:
            raise OntologyNotFoundError(f"关系类型连接对象类型不存在: {name}")
        return detail

    @staticmethod
    def _ensure_relation_same_ontology(from_object_type: dict[str, Any], to_object_type: dict[str, Any]) -> None:
        """对象类型名只在本体内唯一：关系两端必须落在同一本体，禁止跨本体连线。"""
        from_ontology = from_object_type.get("ontology_id")
        to_ontology = to_object_type.get("ontology_id")
        same = (from_ontology is None and to_ontology is None) or (
            from_ontology is not None and to_ontology is not None and int(from_ontology) == int(to_ontology)
        )
        if not same:
            raise OntologyInvalidError(
                f"关系类型两端对象类型必须属于同一本体: "
                f"{from_object_type.get('object_type_name')} / {to_object_type.get('object_type_name')}"
            )

    def _reject_relations_on_deprecated(self, from_object_type: dict[str, Any], to_object_type: dict[str, Any]) -> None:
        for obj in (from_object_type, to_object_type):
            if _text(obj.get("status")) == "deprecated":
                raise OntologyStateInvalidError(f"废弃对象类型禁止新建或变更关系类型: {obj.get('object_type_name')}")

    async def _resolve_relation_resources_async(
        self,
        relation_type_name: str,
        fields: dict[str, Any],
        relation_kind: str,
        from_object_type: dict[str, Any],
        to_object_type: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, dict[str, int | None]]:
        """按关系实现方式解析并校验关联资源，返回 Backing 对象与三条新增引用。"""
        if relation_kind == "backing_object":
            return await self._resolve_backing_relation_resources_async(
                relation_type_name, fields, from_object_type, to_object_type
            )
        await self._validate_relation_from_columns(from_object_type, fields["from_columns"], fields["multiplicity"])
        await self._validate_relation_columns(to_object_type, fields["to_columns"])
        return None, {
            "backing_object_type_id": None,
            "left_to_backing_link_type_id": None,
            "backing_to_right_link_type_id": None,
        }

    async def _resolve_backing_relation_resources_async(
        self,
        relation_type_name: str,
        fields: dict[str, Any],
        from_object_type: dict[str, Any],
        to_object_type: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, int | None]]:
        """解析 Backing object 对象及两条前置关系，并校验方向、类型与引用完整性。"""
        ontology_id = from_object_type.get("ontology_id")
        backing_object_type = await self._resolve_active_object_type(
            fields.get("backing_object_type_name"), ontology_id=ontology_id
        )
        self._ensure_relation_same_ontology(from_object_type, backing_object_type)
        self._reject_relations_on_deprecated(from_object_type, backing_object_type)
        if (
            len(
                {
                    int(from_object_type["id"]),
                    int(to_object_type["id"]),
                    int(backing_object_type["id"]),
                }
            )
            != 3
        ):
            raise OntologyInvalidError("Backing object 关系的左对象类型、右对象类型与对象支撑必须是三个不同对象类型")
        left_name = _text(fields.get("left_to_backing_link_type_name"))
        right_name = _text(fields.get("backing_to_right_link_type_name"))
        if not left_name or not right_name:
            raise OntologyInvalidError("Backing object 关系必须指定两条前置关系")
        if left_name == right_name or relation_type_name in (left_name, right_name):
            raise OntologyInvalidError("Backing object 关系与两条前置关系必须使用不同的关系类型")
        left_link = await self._resolve_relation_row_async(left_name, ontology_id)
        right_link = await self._resolve_relation_row_async(right_name, ontology_id)
        if left_link is None:
            raise OntologyNotFoundError(f"左对象类型与对象支撑间的前置关系不存在: {left_name}")
        if right_link is None:
            raise OntologyNotFoundError(f"对象支撑与右对象类型间的前置关系不存在: {right_name}")
        self._validate_backing_support_link(left_link, backing_object_type, from_object_type, "左对象类型")
        self._validate_backing_support_link(right_link, backing_object_type, to_object_type, "右对象类型")
        return backing_object_type, {
            "backing_object_type_id": int(backing_object_type["id"]),
            "left_to_backing_link_type_id": int(left_link["id"]),
            "backing_to_right_link_type_id": int(right_link["id"]),
        }

    @staticmethod
    def _validate_backing_support_link(
        link: dict[str, Any],
        backing_object_type: dict[str, Any],
        endpoint_object_type: dict[str, Any],
        side_label: str,
    ) -> None:
        name = _text(link.get("relation_type_name"))
        if _text(link.get("status")) == "deprecated":
            raise OntologyStateInvalidError(f"{side_label}前置关系已废弃: {name}")
        if (_text(link.get("relation_kind")) or "foreign_key") != "foreign_key":
            raise OntologyInvalidError(f"{side_label}前置关系必须是 Foreign key 关系: {name}")
        if _text(link.get("multiplicity")) != "many_to_one":
            raise OntologyInvalidError(f"{side_label}前置关系必须是多对一关系: {name}")
        if int(link.get("from_object_type_id") or 0) != int(backing_object_type["id"]) or int(
            link.get("to_object_type_id") or 0
        ) != int(endpoint_object_type["id"]):
            raise OntologyInvalidError(
                f"{side_label}前置关系 {name} 必须是「{backing_object_type.get('object_type_name')} → "
                f"{endpoint_object_type.get('object_type_name')}」的多对一关系"
            )
        if len(link.get("from_columns") or []) != 1 or len(link.get("to_columns") or []) != 1:
            raise OntologyInvalidError(f"{side_label}前置关系必须是单列关联: {name}")

    async def _ensure_relation_not_used_as_backing_support(
        self, relation_type_id: int, relation_type_name: str, action: str
    ) -> None:
        """被活跃 Backing object 关系引用的前置关系禁止删除或改结构，避免引用悬空。"""
        references = await self._dao.list_backing_relations_referencing_link_async(int(relation_type_id))
        if not references:
            return
        names = "、".join(
            sorted({_text(item.get("relation_type_name")) for item in references if item.get("relation_type_name")})
        )
        raise OntologyStateInvalidError(
            f"关系类型 {relation_type_name} 是 Backing object 关系（{names}）的前置关系，"
            f"不能{action}；请先调整或删除这些关系"
        )

    async def _ensure_relation_not_referenced_by_derivation(self, relation_type_name: str, action: str) -> None:
        """关系被派生属性引用时拒绝删除/降级/改结构，避免派生定义悬空。"""
        references = [
            item
            for item in await self._dao.list_derivation_properties_async()
            if _text((item.get("derivation") or {}).get("relation_type_name")) == _text(relation_type_name)
        ]
        if not references:
            return
        names = "、".join(
            sorted({_text(item.get("property_name")) for item in references if item.get("property_name")})
        )
        raise OntologyStateInvalidError(
            f"关系类型 {relation_type_name} 被派生属性引用（{names}），不能{action}；请先删除或调整派生属性"
        )

    async def _validate_relation_columns(self, to_object_type: dict[str, Any], to_columns: list[str]) -> None:
        """目标侧关联列必须引用对方标识属性（FK→PK 红线）。"""
        properties = await self._dao.list_properties_async(int(to_object_type["id"]))
        derived_names = {item["property_name"] for item in properties if item.get("derivation")}
        derived_used = [column for column in to_columns if column in derived_names]
        if derived_used:
            raise OntologyInvalidError(
                f"关系类型关联列不能引用派生属性（查询时计算、无物理列）: {', '.join(derived_used)}"
            )
        identifier_names = {item["property_name"] for item in properties if item["is_identifier"]}
        invalid = [column for column in to_columns if column not in identifier_names]
        if invalid:
            raise OntologyInvalidError(
                f"目标侧关联列必须引用对象类型 {to_object_type.get('object_type_name')} 的标识属性，非法列: {', '.join(invalid)}"
            )

    async def _validate_relation_from_columns(
        self, from_object_type: dict[str, Any], from_columns: list[str], multiplicity: str
    ) -> None:
        """起始侧关联列校验：必须是 from 对象类型已定义属性；one_to_one 还必须是标识属性。

        many_to_one 的 from 侧是「多」端，FK 列不要求唯一；one_to_one 要求两侧都唯一，
        from 侧列若不引用 from 对象类型标识属性（唯一列）就无法在元数据层保证一对一，
        因此按 to 侧同口径收紧（数据侧唯一性仍由标识属性语义保证）。
        """
        properties = await self._dao.list_properties_async(int(from_object_type["id"]))
        property_names = {item["property_name"] for item in properties}
        derived_names = {item["property_name"] for item in properties if item.get("derivation")}
        derived_used = [column for column in from_columns if column in derived_names]
        if derived_used:
            raise OntologyInvalidError(
                f"关系类型关联列不能引用派生属性（查询时计算、无物理列）: {', '.join(derived_used)}"
            )
        invalid = [column for column in from_columns if column not in property_names]
        if invalid:
            raise OntologyInvalidError(
                f"起始侧关联列必须引用对象类型 {from_object_type.get('object_type_name')} 已定义的属性，非法列: {', '.join(invalid)}"
            )
        if multiplicity != "one_to_one":
            return
        identifier_names = {item["property_name"] for item in properties if item["is_identifier"]}
        non_identifier = [column for column in from_columns if column not in identifier_names]
        if non_identifier:
            raise OntologyInvalidError(
                f"one_to_one 关系类型起始侧关联列必须引用起始对象类型 {from_object_type.get('object_type_name')} 的标识属性"
                f"（保证一对一唯一性），非法列: {', '.join(non_identifier)}"
            )

    async def _validate_enum_refs(self, properties: list[dict[str, Any]]) -> None:
        """value_type=enum 的属性：全局枚举引用必须真实存在（格式非法直接拒绝）。"""
        for item in properties:
            enum_ref = _text(item.get("enum_ref"))
            if not enum_ref:
                continue
            domain, name = split_enum_ref(enum_ref)
            found = await global_enum_service.get_enum_async(name, domain)
            if found is None:
                raise OntologyInvalidError(f"属性 {item['property_name']} 引用的全局枚举不存在: {enum_ref}")

    async def _restore_omitted_derivations(self, existing: dict[str, Any], properties: list[dict[str, Any]]) -> None:
        """未显式传 derivation 的既有派生属性保留原定义（显式 null 才清除）。

        前端旧版本/第三方调用可能不带 derivation 字段；按属性名回填原定义，
        避免「编辑对象类型保存一次就把派生属性静默降级成普通属性」的数据丢失。
        """
        old_properties = await self._dao.list_properties_async(int(existing["id"]))
        old_derivations = {
            _text(item.get("property_name")): item.get("derivation")
            for item in old_properties
            if isinstance(item.get("derivation"), dict) and item.get("derivation")
        }
        if not old_derivations:
            return
        for item in properties:
            if item.get("derivation_provided"):
                continue
            inherited = old_derivations.get(_text(item.get("property_name")))
            if inherited:
                item["derivation"] = inherited
                item["derivation_provided"] = True

    async def _ensure_derived_not_physically_mapped(
        self, existing: dict[str, Any] | None, existing_active: bool, properties: list[dict[str, Any]]
    ) -> None:
        """普通属性改成派生属性时，既有物理列映射必须已移除该属性。"""
        if existing is None or not existing_active:
            return
        derived_names = {
            _text(item.get("property_name"))
            for item in properties
            if isinstance(item.get("derivation"), dict) and item.get("derivation")
        }
        if not derived_names:
            return
        binding = await self._dao.get_source_binding_async(int(existing["id"]))
        if not binding:
            return
        mapped = {_text(key) for key in (binding.get("column_mappings") or {}) if _text(key)}
        conflicts = sorted(derived_names & mapped)
        if conflicts:
            raise OntologyInvalidError(f"派生属性不能保留物理列映射，请先从数据源绑定移除: {', '.join(conflicts)}")

    @staticmethod
    def _validate_expression_binding_mapping(
        properties: list[dict[str, Any]],
        column_mappings: dict[str, str],
    ) -> None:
        """表达式派生只能引用当前对象已绑定物理列的普通属性。"""
        try:
            validate_expression_binding(properties, column_mappings)
        except DerivationExpressionError as err:
            raise OntologyInvalidError(f"派生属性表达式与物理列映射不兼容: {err}") from err

    async def _validate_existing_expression_bindings(
        self,
        existing: dict[str, Any],
        properties: list[dict[str, Any]],
    ) -> None:
        """对象整体编辑时，若已有绑定则立即校验新表达式，避免保存后才在查询时失败。"""
        binding = await self._dao.get_source_binding_async(int(existing["id"]))
        if not binding:
            return
        column_mappings = {
            str(name): str(logical_name) for name, logical_name in (binding.get("column_mappings") or {}).items()
        }
        self._validate_expression_binding_mapping(properties, column_mappings)

    async def _validate_derivation_items(
        self, existing: dict[str, Any] | None, properties: list[dict[str, Any]]
    ) -> None:
        """派生属性语义校验。

        新表达式只引用当前对象普通属性；旧的 aggregate/select 仅当与既有定义
        完全一致时允许继续保存，新定义统一转 object_dsl.aggregate。
        """
        derived_items = [item for item in properties if isinstance(item.get("derivation"), dict) and item["derivation"]]
        if not derived_items:
            return
        old_by_name: dict[str, dict[str, Any]] = {}
        if existing is not None:
            old_by_name = {
                _text(item.get("property_name")): item
                for item in await self._dao.list_properties_async(int(existing["id"]))
            }
        relation_index: dict[str, dict[str, Any]] = {}
        if any(_text(item["derivation"].get("kind")) in validator.LEGACY_DERIVATION_KINDS for item in derived_items):
            relation_index = {_text(r.get("relation_type_name")): r for r in await self._dao.list_relations_async("")}
        other_properties: dict[int, dict[str, dict[str, Any]]] = {}
        for item in derived_items:
            derivation = item["derivation"]
            label = f"派生属性 {item['property_name']}"
            if _text(derivation.get("kind")) == "expression":
                self._validate_expression_derivation_item(properties, item, label)
                continue
            self._ensure_legacy_derivation_unchanged(old_by_name, item, derivation, label)
            assert existing is not None
            current_id = int(existing["id"])
            relation = self._derivation_relation(relation_index, derivation, label)
            other_id = self._derivation_other_object_type(relation, derivation, current_id, label)
            target = await self._derivation_target_property(other_id, derivation, other_properties, label)
            await self._validate_derivation_filters(other_id, derivation, other_properties, label)
            self._apply_derivation_value_type(item, derivation, target)

    @staticmethod
    def _validate_expression_derivation_item(
        properties: list[dict[str, Any]],
        item: dict[str, Any],
        label: str,
    ) -> None:
        """表达式派生只能引用同一对象内的普通存储属性。"""
        allowed_properties = {
            _text(prop.get("property_name"))
            for prop in properties
            if _text(prop.get("property_name"))
            and _text(prop.get("property_name")) != _text(item.get("property_name"))
            and not prop.get("derivation")
        }
        try:
            validate_derivation_expression(_text(item["derivation"].get("expression")), allowed_properties)
        except DerivationExpressionError as err:
            raise OntologyInvalidError(f"{label}: {err}") from err

    @staticmethod
    def _ensure_legacy_derivation_unchanged(
        old_by_name: dict[str, dict[str, Any]],
        item: dict[str, Any],
        derivation: dict[str, Any],
        label: str,
    ) -> None:
        """旧关系型派生只允许原样回传；新建或修改会形成第二套关系聚合语义。"""
        old_derivation = (old_by_name.get(_text(item.get("property_name"))) or {}).get("derivation")
        if isinstance(old_derivation, dict) and _derivation_signature(old_derivation) == _derivation_signature(
            derivation
        ):
            return
        raise OntologyInvalidError(
            f"{label} 是旧关系型派生，已停止新增和修改；请在 object_dsl.aggregate.metrics 中使用 relation_type_name"
        )

    @staticmethod
    def _derivation_relation(
        relation_index: dict[str, dict[str, Any]], derivation: dict[str, Any], label: str
    ) -> dict[str, Any]:
        relation = relation_index.get(derivation["relation_type_name"])
        if relation is None:
            raise OntologyInvalidError(f"{label} 引用的关系类型不存在: {derivation['relation_type_name']}")
        if _text(relation.get("status")) == "deprecated":
            raise OntologyInvalidError(f"{label} 引用的关系类型已废弃: {derivation['relation_type_name']}")
        if len(relation.get("from_columns") or []) != 1 or len(relation.get("to_columns") or []) != 1:
            raise OntologyInvalidError(f"{label} 仅支持单列关联的关系类型（多列关联 MVP 不支持）")
        return relation

    @staticmethod
    def _derivation_other_object_type(
        relation: dict[str, Any], derivation: dict[str, Any], current_id: int, label: str
    ) -> int:
        from_id = int(relation["from_object_type_id"])
        to_id = int(relation["to_object_type_id"])
        if derivation["kind"] == "aggregate":
            if to_id != current_id:
                raise OntologyInvalidError(
                    f"{label} 要求对象类型在关系 {derivation['relation_type_name']} 的 to 侧（被外键引用侧）"
                )
            other_id = from_id
        else:
            if from_id != current_id:
                raise OntologyInvalidError(
                    f"{label} 要求对象类型在关系 {derivation['relation_type_name']} 的 from 侧（外键在本表）"
                )
            other_id = to_id
        if other_id == current_id:
            raise OntologyInvalidError(f"{label} 暂不支持自关联关系")
        return other_id

    async def _validate_derivation_filters(
        self,
        other_id: int,
        derivation: dict[str, Any],
        cache: dict[int, dict[str, dict[str, Any]]],
        label: str,
    ) -> None:
        """过滤属性/时间窗属性必须存在于对端对象类型，且不能是派生属性。"""
        if other_id not in cache:
            cache[other_id] = {prop["property_name"]: prop for prop in await self._dao.list_properties_async(other_id)}
        properties = cache[other_id]
        for condition in derivation.get("filters") or []:
            name = _text(condition.get("property"))
            target = properties.get(name)
            if target is None:
                raise OntologyInvalidError(f"{label} 的过滤属性不存在于对端对象类型: {name}")
            if target.get("derivation"):
                raise OntologyInvalidError(f"{label} 的过滤属性不能是派生属性: {name}")
        period = derivation.get("period")
        if isinstance(period, dict):
            name = _text(period.get("time_property"))
            target = properties.get(name)
            if target is None:
                raise OntologyInvalidError(f"{label} 的时间窗属性不存在于对端对象类型: {name}")
            if target.get("derivation"):
                raise OntologyInvalidError(f"{label} 的时间窗属性不能是派生属性: {name}")
            if _text(target.get("value_type")) not in {"Date", "DateTime"}:
                raise OntologyInvalidError(f"{label} 的时间窗属性必须是 Date/DateTime: {name}")

    async def _derivation_target_property(
        self,
        other_id: int,
        derivation: dict[str, Any],
        cache: dict[int, dict[str, dict[str, Any]]],
        label: str,
    ) -> dict[str, Any] | None:
        if other_id not in cache:
            cache[other_id] = {prop["property_name"]: prop for prop in await self._dao.list_properties_async(other_id)}
        target_property = _text(derivation.get("target_property"))
        target = cache[other_id].get(target_property) if target_property else None
        operator = _text(derivation.get("operator"))
        needs_target = (operator and operator != "count") or derivation["kind"] == "select"
        if not needs_target:
            return target
        if target is None:
            raise OntologyInvalidError(f"{label} 的目标属性不存在于对端对象类型: {target_property}")
        if target.get("derivation"):
            raise OntologyInvalidError(f"{label} 的目标属性不能是派生属性: {target_property}")
        if target["value_type"] not in validator.BUILTIN_VALUE_TYPES:
            raise OntologyInvalidError(f"{label} 的目标属性值类型 {target['value_type']} 不支持（仅内建类型可派生）")
        if operator in ("sum", "avg") and target["value_type"] not in {"Integer", "Decimal"}:
            raise OntologyInvalidError(
                f"{label} 的 {operator} 目标属性必须是数值类型（Integer/Decimal），当前为 {target['value_type']}"
            )
        return target

    @staticmethod
    def _apply_derivation_value_type(
        item: dict[str, Any], derivation: dict[str, Any], target: dict[str, Any] | None
    ) -> None:
        operator = _text(derivation.get("operator"))
        if operator in ("count", "count_distinct"):
            item["value_type"] = "Integer"
        elif operator in ("sum", "avg"):
            item["value_type"] = "Decimal"
        elif target is not None:
            item["value_type"] = target["value_type"]

    async def _attach_object_type_names(self, relation_types: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not relation_types:
            return relation_types
        object_type_map = await self._dao.get_objects_by_ids_async(
            [int(r["from_object_type_id"]) for r in relation_types]
            + [int(r["to_object_type_id"]) for r in relation_types]
            + [int(r["backing_object_type_id"]) for r in relation_types if r.get("backing_object_type_id")]
        )
        support_link_ids = [
            int(link_id)
            for relation in relation_types
            for link_id in (
                relation.get("left_to_backing_link_type_id"),
                relation.get("backing_to_right_link_type_id"),
            )
            if link_id
        ]
        support_link_map = (
            {int(item["id"]): item for item in await self._dao.list_relation_rows_by_ids_async(support_link_ids)}
            if support_link_ids
            else {}
        )
        for relation in relation_types:
            from_obj = object_type_map.get(int(relation["from_object_type_id"])) or {}
            to_obj = object_type_map.get(int(relation["to_object_type_id"])) or {}
            relation["from_object_type_name"] = _text(from_obj.get("object_type_name"))
            relation["to_object_type_name"] = _text(to_obj.get("object_type_name"))
            # 对象类型名只在本体内唯一：两端所属本体按 id 回填，消费侧据此归组/判跨本体，
            # 不能用名字反查（跨本体同名会误判）
            relation["from_object_type_ontology_id"] = from_obj.get("ontology_id")
            relation["to_object_type_ontology_id"] = to_obj.get("ontology_id")
            backing_id = int(relation.get("backing_object_type_id") or 0)
            backing_obj = object_type_map.get(backing_id) or {}
            relation["backing_object_type_name"] = _text(backing_obj.get("object_type_name"))
            left_link_id = int(relation.get("left_to_backing_link_type_id") or 0)
            right_link_id = int(relation.get("backing_to_right_link_type_id") or 0)
            relation["left_to_backing_link_type_name"] = _text(
                (support_link_map.get(left_link_id) or {}).get("relation_type_name")
            )
            relation["backing_to_right_link_type_name"] = _text(
                (support_link_map.get(right_link_id) or {}).get("relation_type_name")
            )
        return relation_types
