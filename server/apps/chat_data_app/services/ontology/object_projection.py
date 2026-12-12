"""对象实例只读投影：按对象类型映射查询数据库并组装对象契约。

当前阶段只做「数据库投影」，不建对象存储、不做写入：
- 对象类型仍是逻辑定义，事实来源仍是物理表/语义模型；
- 本模块只负责按对象主键查一行、按映射转成 object instance；
- 后续对象存储/图数据库只替换投影实现，对象契约保持不变。

对齐 Palantir Link Type 文档（object-link-types/link-types-overview、create-link-type）：
- Link Type 双向，单条关系类型同时支持 from/to 两方向；
- 当前只实现 foreign key → primary key 型 link（一跳，双向遍历）；
- Link 由关系两侧属性值匹配产生，查询时投影，不落 link 表；
- one-to-many / many-to-one 用方向表达，many-to-many / join table / backing object 暂不支持。

MVP 约束：
- 当前对象单映射配置、单标识属性；
- 属性必须同表；关联只支持单列外键/主键；
- 一跳 links，最多展开 20 条关系，单关系最多返回 20 条；`links_meta`
  明确关系数与每关系是否截断；跨模型关系按对端对象自己的映射查询。
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pymysql.converters import escape_string

from utils.logger import get_logger
from utils.query_result import build_query_result_payload

from ...daos.ontology_action_execution_dao import OntologyActionExecutionDao
from ...daos.ontology_action_object_dao import OntologyActionObjectDao
from ...daos.ontology_object_instance_dao import ACTIVE, OntologyObjectInstanceDao
from ..datasource.manager import get_datasource_manager
from ..datasource.table_catalog import get_group_table_async
from ..datasource.target_context import get_execution_target_member_id, get_execution_target_name
from ..query import QueryOrchestrator, QuerySource, QuerySpec
from . import ontology_service
from .access_context import OntologyAccessContext
from .derivation_expression import DerivationExpressionError, compile_derivation_expression
from .object_errors import ObjectProjectionError
from .object_query_builder import (  # noqa: F401 - 兼容投影层内部/测试对纯函数的直接引用
    _aggregate_group_properties,
    _aggregate_group_sql,
    _aggregate_metric,
    _aggregate_projection_context,
    _aggregate_select_parts,
    _build_select_sql,
    _derived_property_names,
    _dimension_index,
    _filter_condition,
    _identifier_property,
    _in_condition,
    _keyword_condition,
    _mapping_for_projection,
    _mapping_for_property,
    _mappings,
    _numeric_literal,
    _object_search_conditions,
    _object_search_order_by,
    _projection_columns,
    _quote_identifier,
    _reject_derived_property_operations,
    _search_property_sql,
    _title_property_name,
    _where_condition,
    _where_group_condition,
    _where_leaf_condition,
    aggregate_metric_key,
    build_object_aggregate_query,
    build_object_list_query,
    build_object_query,
    build_object_search_query,
    build_related_key_query,
    relation_metric_source_key,
)
from .query_mode import ontology_query_enabled

logger = get_logger(__name__)

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_MAX_KEY_LENGTH = 512
_MAX_LINKS_PER_RELATION = 20
# 对象查询包含派生属性 JOIN；Hive 上 4 个派生子查询可能超过 10s，给独立超时窗口。
_OBJECT_QUERY_TIMEOUT_SECONDS = 30
_TRUTHY = {"1", "true", "yes", "on"}


def ontology_object_read_enabled() -> bool:
    """本体对象实例读取是否启用；跟随部署级本体查询模式。"""
    return ontology_query_enabled()


def ontology_action_enabled() -> bool:
    """本体 Action 写能力：必须处于本体模式且显式打开 Action 开关。"""
    return (
        ontology_query_enabled()
        and str(os.getenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED") or "").strip().lower() in _TRUTHY
    )


_MAX_RELATIONS = 20


def _append_link_warning(warnings: list[str] | None, message: str) -> None:
    if warnings is not None:
        warnings.append(message)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _access_values(access: OntologyAccessContext | None) -> tuple[str, str, str]:
    context = access or OntologyAccessContext()
    return context.user_id, context.username, context.datasource_group_id


_FILTER_OPERATORS = {"eq", "ne", "contains", "gt", "gte", "lt", "lte", "in"}
_MAX_FILTERS = 10
_MAX_SORTS = 5


_FILTER_SQL_SYMBOLS = {
    "eq": "=",
    "ne": "<>",
    "gt": ">",
    "gte": ">=",
    "lt": "<",
    "lte": "<=",
}


_WHERE_GROUP_OPERATORS = {"and", "or", "not"}
_WHERE_LEAF_OPERATORS = {"eq", "ne", "contains", "gt", "gte", "lt", "lte", "in", "is_null", "is_not_null"}
_MAX_WHERE_DEPTH = 3
_MAX_WHERE_NODES = 50


_AGGREGATE_OPERATIONS = {"count", "count_distinct", "sum", "avg", "min", "max"}
_AGGREGATE_NUMERIC_OPERATIONS = {"sum", "avg"}
_MAX_AGGREGATE_METRICS = 5
_MAX_AGGREGATE_GROUP_BY = 5
_MAX_AGGREGATE_LIMIT = 200


def _qualified_object_key(member_id: str, object_type: str, local_key: str) -> str:
    """对象身份：member + object_type + local_key；不同机构同本地键不是同一对象。"""
    member = _text(member_id)
    return f"{member}:{object_type}:{local_key}" if member else f"{object_type}:{local_key}"


def _parse_object_key(object_key: str, object_type: str) -> tuple[str, str]:
    """兼容查询结果回传的 [member:]object_type:local_key，返回(member, local_key)。"""
    parts = str(object_key or "").split(":")
    if len(parts) >= 3 and parts[1] == object_type:
        return parts[0], ":".join(parts[2:])
    if len(parts) >= 2 and parts[0] == object_type:
        return "", ":".join(parts[1:])
    return "", str(object_key or "")


def _assemble_object(
    detail: dict[str, Any],
    query: dict[str, Any],
    row: dict[str, Any],
    links: dict[str, list[dict[str, Any]]],
    member_scope: dict[str, str] | None = None,
    derived_values: dict[str, Any] | None = None,
    links_meta: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    # 派生属性值查询时合并进 properties（对齐 Palantir：derived 就是属性，不单独分组）
    properties = {name: row.get(name) for name in query["properties"]}
    properties.update(derived_values or {})
    object_type = query["object_type"]
    scope = member_scope or {}
    payload = {
        "object_type": object_type,
        "object_key": _qualified_object_key(scope.get("member_datasource_id", ""), object_type, query["object_key"]),
        "properties": properties,
        "links": links,
        **scope,
    }
    if links_meta is not None:
        payload["links_meta"] = links_meta
    if warnings:
        payload["warnings"] = list(warnings)
    return payload


def _build_links_meta(
    *,
    relation_count: int,
    relation_pages: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """一跳关系总数与分页状态；`links` 保持原映射结构。"""
    return {
        "relation_count": relation_count,
        "relation_limit": _MAX_RELATIONS,
        "has_more_relations": relation_count > _MAX_RELATIONS,
        "relations": relation_pages or {},
    }


def _select_execution_target(targets: list[dict[str, Any]], requested_ids: list[str] | None) -> dict[str, Any]:
    requested = [str(item).strip() for item in requested_ids or [] if str(item).strip()]
    if requested:
        targets = [
            item for item in targets if str(item.get("member_datasource_id") or item.get("id") or "") in requested
        ]
    if not targets:
        raise ObjectProjectionError("当前用户没有可用的成员数据源")
    return targets[0]


def _source_dimensions(binding: dict[str, Any], table: str) -> tuple[list[dict[str, Any]], dict[str, str]]:
    raw_mappings = binding.get("column_mappings")
    column_mappings: dict[str, Any] = raw_mappings if isinstance(raw_mappings, dict) else {}
    dimensions: list[dict[str, Any]] = []
    mapping_columns: dict[str, str] = {}
    for property_name, physical_name in column_mappings.items():
        physical = _text(physical_name)
        if not physical:
            continue
        dimensions.append({"name": physical, "table": table, "column": physical})
        mapping_columns[str(property_name)] = physical
    if not dimensions:
        raise ObjectProjectionError("对象数据源绑定没有有效物理列映射")
    return dimensions, mapping_columns


async def _source_mapping_context(
    detail: dict[str, Any],
    member_datasource_ids: list[str] | None,
    *,
    access: OntologyAccessContext | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], str]:
    """数据源绑定 → 单一 member 的物理表/列查询上下文。"""
    user_id, username, required_datasource_group_id = _access_values(access)
    binding = detail.get("source_binding")
    if not isinstance(binding, dict):
        raise ObjectProjectionError("对象类型未配置数据源绑定")
    group_id = _text(binding.get("datasource_group_id"))
    physical_table = _text(binding.get("physical_table"))
    if not group_id or not physical_table:
        raise ObjectProjectionError("数据源绑定缺少 datasource_group_id/physical_table")
    required_group_id = _text(required_datasource_group_id)
    if required_group_id and group_id != required_group_id:
        raise ObjectProjectionError("对象类型不属于当前会话数据源组")
    table = await get_group_table_async(group_id, physical_table)
    if table is None:
        raise ObjectProjectionError(f"对象绑定的物理表或 View 不存在: {group_id}/{physical_table}")
    source_kind = _text(binding.get("source_kind"))
    if source_kind != _text(table.get("source_kind")):
        raise ObjectProjectionError("对象绑定来源类型与数据源元数据不一致")
    targets = await get_datasource_manager().list_authorized_execution_targets_async(
        group_id, user_id=user_id or None, username=username or None
    )
    selected_target = _select_execution_target(targets, member_datasource_ids)
    dimensions, mapping_columns = _source_dimensions(binding, physical_table)
    config = {"dimensions": dimensions}
    query_detail = {
        **detail,
        "mappings": [{"semantic_config_id": "physical_table", "column_mappings": mapping_columns}],
    }
    return config, query_detail, [selected_target], group_id


async def ensure_object_type_in_datasource_group(
    object_type_name: str,
    required_datasource_group_id: str,
) -> None:
    """Reject source-backed object types outside the current conversation group."""
    required_group_id = _text(required_datasource_group_id)
    if not required_group_id:
        return
    detail = await ontology_service.get_object_type_async(
        object_type_name, datasource_group_id=required_datasource_group_id
    )
    if detail is None:
        raise ObjectProjectionError(f"本体对象类型不存在: {object_type_name}")
    if (_text(detail.get("write_mode")) or "read_only") == "action_created":
        return
    binding = detail.get("source_binding")
    if not isinstance(binding, dict):
        raise ObjectProjectionError("对象类型未配置数据源绑定")
    if _text(binding.get("datasource_group_id")) != required_group_id:
        raise ObjectProjectionError("对象类型不属于当前会话数据源组")


async def _projection_context(
    detail: dict[str, Any],
    *,
    semantic_config_id: str | None,
    member_datasource_ids: list[str] | None,
    access: OntologyAccessContext | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], str]:
    """返回 (查询详情, 配置, execution targets, group_id)。

    当前唯一取数路径是物理表 source binding；``semantic_config_id`` 仅保留为
    旧客户端兼容参数，不再回退到语义模型映射。
    """
    if not isinstance(detail.get("source_binding"), dict):
        raise ObjectProjectionError("对象类型未配置数据源绑定")
    config, query_detail, targets, group_id = await _source_mapping_context(
        detail,
        member_datasource_ids,
        access=access,
    )
    return query_detail, config, targets, group_id


async def _query_rows(
    targets: list[dict[str, Any]],
    sql: str,
    *,
    group_id: str,
    user_id: str,
    username: str,
    limit: int,
) -> list[dict[str, Any]]:
    spec = QuerySpec(
        source=QuerySource.ONTOLOGY,
        datasource_group_id=group_id,
        sql=sql,
        limit=limit,
        timeout=_OBJECT_QUERY_TIMEOUT_SECONDS,
        user_id=user_id or "",
        username=username or "",
        query_mode="ontology",
    )
    result = await QueryOrchestrator().execute_member_raw_async(spec, targets[0])
    if result.get("status") != "succeeded":
        raise ObjectProjectionError(f"对象查询失败: {result.get('error') or '未知错误'}")
    return [row for row in result.get("data") or [] if isinstance(row, dict)]


def _member_scope(targets: list[dict[str, Any]]) -> dict[str, str]:
    """对象投影当前执行的首个成员数据源（后续多机构查询再扩展）。"""
    target = targets[0] if targets else {}
    return {
        "member_datasource_id": get_execution_target_member_id(target),
        "member_name": get_execution_target_name(target, 0),
    }


def _relation_side(relation: dict[str, Any], current_object_type_id: int) -> dict[str, str] | None:
    """判定当前对象在关系类型中的一侧；自关联/多列关联 MVP 跳过。"""
    from_id = int(relation.get("from_object_type_id") or 0)
    to_id = int(relation.get("to_object_type_id") or 0)
    if from_id == to_id or current_object_type_id not in {from_id, to_id}:
        return None
    from_columns = [_text(column) for column in relation.get("from_columns") or [] if _text(column)]
    to_columns = [_text(column) for column in relation.get("to_columns") or [] if _text(column)]
    if len(from_columns) != 1 or len(to_columns) != 1:
        return None
    if from_id == current_object_type_id:
        return {
            "direction": "from",
            "current_property": from_columns[0],
            "related_filter_property": to_columns[0],
            "related_object_type": _text(relation.get("to_object_type_name")),
        }
    return {
        "direction": "to",
        "current_property": to_columns[0],
        "related_filter_property": from_columns[0],
        "related_object_type": _text(relation.get("from_object_type_name")),
    }


async def _relation_link_entries(
    relation: dict[str, Any],
    row: dict[str, Any],
    *,
    current_id: int,
    member_id: str,
    access: OntologyAccessContext | None = None,
    warnings: list[str] | None = None,
) -> tuple[list[dict[str, Any]], bool] | None:
    """单条关系类型的一跳 link；同 member 内查询，不跨机构。"""
    relation_name = _text(relation.get("relation_type_name"))
    status = _text(relation.get("status"))
    side = _relation_side(relation, current_id)
    if not relation_name or not side or status == "deprecated":
        return None
    current_value = row.get(side["current_property"])
    if current_value is None or _text(current_value) == "":
        return [], False
    try:
        result = await search_object_projection(
            side["related_object_type"],
            member_datasource_ids=[member_id] if member_id else None,
            filters=[
                {
                    "property": side["related_filter_property"],
                    "operator": "eq",
                    "value": str(current_value),
                }
            ],
            limit=_MAX_LINKS_PER_RELATION,
            include_total=False,
            access=access,
        )
    except ObjectProjectionError as err:
        logger.warning("关系一跳查询跳过: relation=%s error=%s", relation_name, err)
        _append_link_warning(warnings, f"{relation_name} 关系读取失败，已跳过")
        return None
    entries: list[dict[str, Any]] = []
    for obj in result.get("objects") or []:
        key = _text(obj.get("object_key"))
        if not key:
            continue
        entry = {
            "relation": relation_name,
            "direction": side["direction"],
            "related_object_type": side["related_object_type"],
            "related_object_key": key,
        }
        title = _text((obj.get("properties") or {}).get(result.get("title_property") or ""))
        if title:
            entry["related_title"] = title
        entries.append(entry)
    return entries, bool(result.get("has_more"))


async def _read_links(
    detail: dict[str, Any],
    row: dict[str, Any],
    *,
    member_id: str,
    access: OntologyAccessContext | None = None,
    warnings: list[str] | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """查询一跳 links：只读、最佳努力，单条关系失败只跳过并记录。"""
    current_id = int(detail.get("id") or 0)
    relations = await ontology_service.list_relations_async()
    participating = [
        relation
        for relation in relations
        if _text(relation.get("relation_type_name"))
        and _text(relation.get("status")) != "deprecated"
        and _relation_side(relation, current_id) is not None
    ]
    candidates = participating[:_MAX_RELATIONS]
    if len(participating) > len(candidates):
        _append_link_warning(
            warnings,
            f"对象关系共 {len(participating)} 条，超过上限 {_MAX_RELATIONS}，仅展开前 {_MAX_RELATIONS} 条",
        )
    # 各关系一跳查询相互独立；并发执行避免每点一行都串行等 N 次数据源。
    results = await asyncio.gather(
        *[
            _relation_link_entries(
                relation,
                row,
                current_id=current_id,
                member_id=member_id,
                access=access,
                warnings=warnings,
            )
            for relation in candidates
        ],
        return_exceptions=True,
    )
    links: dict[str, list[dict[str, Any]]] = {}
    relation_pages: dict[str, dict[str, Any]] = {}
    for relation, result in zip(candidates, results, strict=False):
        if isinstance(result, BaseException):
            logger.warning("读取对象关系失败，已跳过: %s: %s", relation.get("relation_type_name"), result)
            _append_link_warning(warnings, f"{relation.get('relation_type_name')} 关系读取失败，已跳过")
            continue
        if result is None:
            continue
        relation_name = _text(relation.get("relation_type_name"))
        entries, has_more = result
        relation_pages[relation_name] = {
            "limit": _MAX_LINKS_PER_RELATION,
            "has_more": has_more,
        }
        if entries:
            links[relation_name] = entries
        if has_more:
            _append_link_warning(
                warnings,
                f"{relation_name} 关系超过 {_MAX_LINKS_PER_RELATION} 个对端对象，仅返回前 {_MAX_LINKS_PER_RELATION} 个",
            )
    return links, _build_links_meta(relation_count=len(participating), relation_pages=relation_pages)


async def _object_instance_state_async(object_type_id: int, object_key: str) -> dict[str, Any]:
    """对象实例可见性与代际；无实例行时视为 active/generation=1（兼容既有数据）。"""
    instance = await OntologyObjectInstanceDao().get_instance_async(object_type_id, object_key)
    if instance is None:
        return {"generation": 1, "lifecycle_status": ACTIVE, "last_execution_id": 0}
    return instance


def _coerce_timestamp(value: Any) -> datetime | None:
    """把源行 timestamp 属性值归一成 naive UTC datetime；无法解析返回 None。"""
    if value is None or value == "":
        return None
    parsed: datetime | None = None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day)
    else:
        text = str(value).strip().replace("T", " ").removesuffix("Z")
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _merge_conflict_values(
    detail: dict[str, Any],
    source_values: dict[str, Any],
    edits: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """按对象类型的冲突策略把覆盖值合并到源行上（对齐官方两档命名）。

    - `apply_user_edits`（默认）：覆盖值恒胜；
    - `apply_most_recent_value`：仅当覆盖的 `applied_at` 晚于**输入数据源**该行的
      timestamp 属性值才采用覆盖值；源行时间戳为空 → 覆盖值生效；未绑定物理列的
      属性（等价官方 edit-only property）始终生效（how-edits-applied.md:167-187）。
    """
    resolution = _text(detail.get("conflict_resolution")) or "apply_user_edits"
    if resolution != "apply_most_recent_value":
        return {**source_values, **{name: entry["value"] for name, entry in edits.items()}}
    timestamp_property = _text(detail.get("conflict_timestamp_property"))
    source_applied = _coerce_timestamp(source_values.get(timestamp_property)) if timestamp_property else None
    merged = dict(source_values)
    for name, entry in edits.items():
        if name not in source_values:  # 编辑层专有属性（无源列）：恒生效
            merged[name] = entry["value"]
            continue
        applied_at = _coerce_timestamp(entry.get("applied_at") or entry.get("create_time"))
        if source_applied is None or applied_at is None:
            merged[name] = entry["value"]
            continue
        if applied_at > source_applied:
            merged[name] = entry["value"]
    return merged


async def _merge_object_edits(
    detail: dict[str, Any],
    object_key: str,
    values: dict[str, Any],
    *,
    generation: int = 1,
) -> dict[str, Any]:
    """把当前实例代际的 Action 覆盖值合并到属性集上（旧代际不参与，故重建不继承）。"""
    if not ontology_action_enabled():
        return values
    object_type_id = int(detail.get("id") or 0)
    if not object_type_id:
        return values
    edits = await OntologyActionExecutionDao().latest_object_edits_async(
        object_type_id, object_key, int(generation or 1)
    )
    if not edits:
        return values
    if _text(detail.get("write_mode")) == "action_created":
        # 动作对象没有输入数据源，全部属性等价 edit-only，覆盖值恒生效
        return {**values, **{name: entry["value"] for name, entry in edits.items()}}
    return _merge_conflict_values(detail, values, edits)


async def _apply_object_edits(
    detail: dict[str, Any],
    object_key: str,
    row: dict[str, Any],
    *,
    generation: int = 1,
) -> dict[str, Any]:
    """执行开关打开时，把 Action 覆盖值合并到数据库行上。"""
    return await _merge_object_edits(detail, object_key, row, generation=generation)


async def _get_object_type_for_read(
    object_type_name: str, access: OntologyAccessContext | None = None
) -> dict[str, Any]:
    detail = await ontology_service.get_object_type_async(
        object_type_name, datasource_group_id=_text(access.datasource_group_id) if access is not None else ""
    )
    if detail is None:
        raise ObjectProjectionError(f"本体对象类型不存在: {object_type_name}")
    return detail


def _resolve_read_object_key(
    object_type_name: str,
    object_key: str,
    member_datasource_ids: list[str] | None,
) -> tuple[str, str, list[str] | None]:
    key_member, local_key = _parse_object_key(object_key, object_type_name)
    explicit_members = [str(item).strip() for item in member_datasource_ids or [] if str(item).strip()]
    if key_member and explicit_members and (len(explicit_members) != 1 or explicit_members[0] != key_member):
        raise ObjectProjectionError("object_key 中的机构与显式 member_datasource_id 不一致")
    requested_members = explicit_members or ([key_member] if key_member else None)
    return key_member, local_key, requested_members


async def _visible_object_generation(
    detail: dict[str, Any],
    object_type_name: str,
    local_key: str,
    qualified_key: str,
) -> int:
    if not ontology_action_enabled():
        return 1
    object_type_id = int(detail.get("id") or 0)
    if not object_type_id:
        return 1
    instance = await _object_instance_state_async(object_type_id, qualified_key)
    if _text(instance.get("lifecycle_status")) != ACTIVE:
        # 删除不是编辑：删除后对象不可见，与数据源是否还有该行无关
        raise ObjectProjectionError(f"对象不存在: {object_type_name}:{local_key}")
    return int(instance.get("generation") or 1)


async def read_object_projection(
    object_type_name: str,
    object_key: str,
    *,
    semantic_config_id: str | None = None,
    member_datasource_ids: list[str] | None = None,
    with_source_values: bool = False,
    access: OntologyAccessContext | None = None,
) -> dict[str, Any]:
    """按对象类型 + 主键读取一个对象实例和一跳 links（只读数据库投影）。

    `with_source_values=True` 时额外返回 `source_properties`（**未合并覆盖值**的源行），
    供 Action 基线指纹与撤销快照使用：冲突检测必须比源数据，不能比已覆盖后的值。
    """
    detail = await _get_object_type_for_read(object_type_name, access)
    if (_text(detail.get("write_mode")) or "read_only") == "action_created":
        return await _read_action_object(detail, object_key)
    key_member, local_key, requested_members = _resolve_read_object_key(
        object_type_name, object_key, member_datasource_ids
    )
    query_detail, config, targets, group_id = await _projection_context(
        detail,
        semantic_config_id=semantic_config_id,
        member_datasource_ids=requested_members,
        access=access,
    )
    user_id, username, required_datasource_group_id = _access_values(access)
    derived_select = _expression_derived_expressions(
        query_detail,
        config,
        semantic_config_id=semantic_config_id,
    )
    query = build_object_query(
        query_detail,
        config,
        object_key=local_key,
        semantic_config_id=semantic_config_id,
        derived_select=derived_select,
    )
    rows = await _query_rows(
        targets,
        query["sql"],
        group_id=group_id,
        user_id=user_id,
        username=username,
        limit=1,
    )
    if not rows:
        raise ObjectProjectionError(f"对象不存在: {object_type_name}:{local_key}")
    scope = _member_scope(targets)
    qualified_key = _qualified_object_key(
        key_member or _text(scope.get("member_datasource_id")), object_type_name, local_key
    )
    generation = await _visible_object_generation(detail, object_type_name, local_key, qualified_key)
    row = await _apply_object_edits(detail, qualified_key, rows[0], generation=generation)
    derived = await _derived_property_values(
        detail, row, member_id=scope["member_datasource_id"], user_id=user_id, username=username
    )
    link_warnings: list[str] = []
    links, links_meta = await _read_links(
        detail,
        row,
        member_id=scope["member_datasource_id"],
        access=OntologyAccessContext(
            user_id=user_id,
            username=username,
            datasource_group_id=required_datasource_group_id or group_id,
        ),
        warnings=link_warnings,
    )
    payload = _assemble_object(
        detail,
        query,
        row,
        links,
        scope,
        derived_values=derived,
        links_meta=links_meta,
        warnings=link_warnings,
    )
    if with_source_values:
        payload["source_properties"] = {name: rows[0].get(name) for name in query["source_properties"]}
        payload["object_generation"] = generation
    return payload


async def _read_action_object(detail: dict[str, Any], object_key: str) -> dict[str, Any]:
    """动作对象读取：行存业务库动作对象表（无源投影），属性集原样展开。"""
    key_member, local_key = _parse_object_key(object_key, _text(detail.get("object_type_name")))
    object_type_id = int(detail.get("id") or 0)
    stored = await OntologyActionObjectDao().get_object_async(object_type_id, local_key)
    if stored is None:
        raise ObjectProjectionError(f"对象不存在: {detail.get('object_type_name')}:{local_key}")
    qualified_key = _qualified_object_key(key_member, _text(detail.get("object_type_name")), local_key)
    generation = 1
    if ontology_action_enabled() and object_type_id:
        instance = await _object_instance_state_async(object_type_id, qualified_key)
        if _text(instance.get("lifecycle_status")) != ACTIVE:
            raise ObjectProjectionError(f"对象不存在: {detail.get('object_type_name')}:{local_key}")
        generation = int(instance.get("generation") or 1)
    properties = await _merge_object_edits(detail, qualified_key, stored.get("properties") or {}, generation=generation)
    return {
        "object_type": _text(detail.get("object_type_name")),
        "object_key": qualified_key,
        "properties": properties,
        "object_generation": generation,
        "links": [],
        "links_meta": _build_links_meta(relation_count=0),
        "title_property": _title_property_name(
            [prop for prop in detail.get("properties") or [] if isinstance(prop, dict)],
            _identifier_property_name_of(detail),
        ),
        "write_mode": "action_created",
        "created_by": _text(stored.get("create_by")),
        "create_time": _text(stored.get("create_time")),
    }


async def _search_action_objects(
    detail: dict[str, Any],
    *,
    keyword: str = "",
    filters: list[dict[str, Any]] | None = None,
    sorts: list[dict[str, Any]] | None = None,
    where: dict[str, Any] | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """动作对象列表：业务库动作对象表关键词查询（MVP 不做属性过滤/排序下推）。"""
    if filters or sorts or where:
        raise ObjectProjectionError("动作对象列表暂不支持属性过滤/排序/where，仅支持 keyword 与分页")
    objects, total = await OntologyActionObjectDao().list_objects_async(
        int(detail.get("id") or 0), keyword=keyword, limit=limit, offset=offset
    )
    return {
        "objects": [
            {
                "object_type": _text(detail.get("object_type_name")),
                "object_key": _text(item.get("object_key")),
                "properties": item.get("properties") or {},
            }
            for item in objects
        ],
        "has_more": offset + len(objects) < total,
        "limit": max(1, min(int(limit), 100)),
        "offset": int(offset),
        "total": total,
        "title_property": "",
        "write_mode": "action_created",
    }


def _identifier_property_name_of(detail: dict[str, Any]) -> str:
    for prop in detail.get("properties") or []:
        if isinstance(prop, dict) and bool(prop.get("is_identifier")):
            return _text(prop.get("property_name"))
    return ""


_DERIVED_AGGREGATE_SQL = {"sum": "SUM", "avg": "AVG", "min": "MIN", "max": "MAX"}
_DERIVED_FILTER_OPERATORS = {"eq", "ne", "contains", "gt", "gte", "lt", "lte", "in"}
_RELATION_METRIC_OPERATIONS = {"count", "count_distinct", "sum", "min", "max"}


def _derived_aggregate_expression(operator: str, target_column: str, *, numeric: bool) -> str:
    """聚合表达式：数值目标先 CAST，避免 Hive 对字符串列按字典序 MAX/MIN。"""
    column = _quote_identifier(target_column)
    if numeric and operator in {"sum", "avg", "min", "max"}:
        column = f"CAST({column} AS DECIMAL(38,6))"
    return f"{_DERIVED_AGGREGATE_SQL[operator]}({column})"


def _build_derived_value_sql(
    table: str,
    filter_column: str,
    filter_value: Any,
    *,
    operator: str = "",
    target_column: str = "",
    extra_where: str = "",
    numeric: bool = False,
) -> str:
    """派生属性取值 SQL（纯函数，供单测复用）：聚合（多行→单值）或选取（单行单列）。

    值经 escape_string 转义、标识符白名单引用，与对象投影其它查询同口径。
    """
    if operator == "count":
        expression = "COUNT(*)"
    elif operator == "count_distinct":
        expression = f"COUNT(DISTINCT {_quote_identifier(target_column)})"
    elif operator:
        expression = _derived_aggregate_expression(operator, target_column, numeric=numeric)
    else:
        expression = _quote_identifier(target_column)
    limit = "" if operator else " LIMIT 1"
    conditions = [f"{_quote_identifier(filter_column)} = '{escape_string(str(filter_value))}'"]
    if extra_where:
        conditions.append(extra_where)
    return (
        f"SELECT {expression} AS `derived_value` FROM {_quote_identifier(table)} "
        f"WHERE {' AND '.join(conditions)}{limit}"
    )


def _derived_extra_where(
    derivation: dict[str, Any],
    column_mappings: dict[str, Any],
    dimensions: dict[str, dict[str, str]],
    table: str,
) -> str:
    """派生聚合的对端过滤 + 时间窗（列白名单、值转义）。"""
    conditions: list[str] = []
    for item in derivation.get("filters") or []:
        property_name = _text(item.get("property"))
        operator = _text(item.get("operator")) or "eq"
        if operator not in _DERIVED_FILTER_OPERATORS:
            raise ObjectProjectionError(f"派生属性过滤操作符不支持: {operator}")
        target_table, column = _derived_physical_column(property_name, column_mappings, dimensions)
        if target_table != table:
            raise ObjectProjectionError("派生属性过滤属性与关联表不一致，MVP 不支持")
        conditions.append(_filter_condition(_quote_identifier(column), operator, item, _text(item.get("value"))))
    period = derivation.get("period")
    if isinstance(period, dict):
        property_name = _text(period.get("time_property"))
        target_table, column = _derived_physical_column(property_name, column_mappings, dimensions)
        if target_table != table:
            raise ObjectProjectionError("派生属性时间窗属性与关联表不一致，MVP 不支持")
        days = max(1, min(int(period.get("days") or 1), 3650))
        threshold = (date.today() - timedelta(days=days)).isoformat()
        conditions.append(f"{_quote_identifier(column)} >= '{threshold}'")
    return " AND ".join(conditions)


def _derived_physical_column(
    property_name: str,
    column_mappings: dict[str, Any],
    dimensions: dict[str, dict[str, str]],
) -> tuple[str, str]:
    """属性 → (物理表, 物理列)；未映射或解析失败抛 ObjectProjectionError。"""
    dimension = dimensions.get(_text(column_mappings.get(property_name)))
    if not dimension or not dimension.get("table") or not dimension.get("column"):
        raise ObjectProjectionError(f"派生属性目标属性无法解析物理列: {property_name}")
    return dimension["table"], dimension["column"]


def _expression_derived_expressions(
    detail: dict[str, Any],
    config: dict[str, Any],
    *,
    semantic_config_id: str | None = None,
    property_names: set[str] | None = None,
) -> dict[str, str]:
    """编译当前对象行内表达式派生；不访问数据库、不生成 JOIN。"""
    expression_props = {
        _text(prop.get("property_name")): prop
        for prop in detail.get("properties") or []
        if isinstance(prop, dict)
        and (property_names is None or _text(prop.get("property_name")) in property_names)
        and isinstance(prop.get("derivation"), dict)
        and _text(prop["derivation"].get("kind")) == "expression"
    }
    if not expression_props:
        return {}
    mapping = _mapping_for_projection(detail, semantic_config_id)
    column_mappings = mapping.get("column_mappings")
    if not isinstance(column_mappings, dict):
        raise ObjectProjectionError("对象映射缺少 column_mappings")
    properties = [prop for prop in detail.get("properties") or [] if isinstance(prop, dict)]
    _table, columns = _projection_columns(properties, column_mappings, _dimension_index(config))
    property_to_physical = dict(columns)
    expressions: dict[str, str] = {}
    for name, prop in expression_props.items():
        try:
            expressions[name] = compile_derivation_expression(
                _text(prop["derivation"].get("expression")),
                property_to_physical,
            )
        except DerivationExpressionError as err:
            raise ObjectProjectionError(f"派生属性 {name} 表达式编译失败: {err}") from err
    return expressions


def _expression_derived_names(detail: dict[str, Any]) -> set[str]:
    """当前对象行内表达式派生名；这类属性可以随普通属性一起返回。"""
    return {
        _text(prop.get("property_name"))
        for prop in detail.get("properties") or []
        if isinstance(prop, dict)
        and _text(prop.get("property_name"))
        and isinstance(prop.get("derivation"), dict)
        and _text(prop["derivation"].get("kind")) == "expression"
    }


def _requested_relation_derived_names(detail: dict[str, Any], property_names: list[str] | None) -> set[str]:
    """校验显式请求的派生属性，返回其中无需默认计算的关系型派生名。"""
    requested = {_text(name) for name in property_names or [] if _text(name)}
    if not requested:
        return set()
    if len(requested) > 20:
        raise ObjectProjectionError("include_derived_properties 最多 20 个")
    derived = {
        _text(prop.get("property_name")): prop
        for prop in detail.get("properties") or []
        if isinstance(prop, dict) and isinstance(prop.get("derivation"), dict) and prop["derivation"]
    }
    invalid = sorted(requested - set(derived))
    if invalid:
        raise ObjectProjectionError(f"请求的派生属性不存在或不是派生属性: {', '.join(invalid)}")
    return {
        name for name in requested if _text((derived.get(name) or {}).get("derivation", {}).get("kind")) != "expression"
    }


async def _derived_property_values(
    detail: dict[str, Any],
    row: dict[str, Any],
    *,
    member_id: str,
    user_id: str,
    username: str,
) -> dict[str, Any]:
    """派生属性值：查询时计算、不落存储（对齐 Palantir derived property）。

    与一跳 links 同语义的最佳努力：单条失败置空并告警，不影响对象读取。
    """
    derived_props = [
        prop
        for prop in detail.get("properties") or []
        if isinstance(prop, dict)
        and isinstance(prop.get("derivation"), dict)
        and prop["derivation"]
        and _text(prop["derivation"].get("kind")) != "expression"
    ]
    if not derived_props:
        return {}
    current_id = int(detail.get("id") or 0)
    cache: dict[Any, Any] = {}
    results = await asyncio.gather(
        *[
            _compute_derived_value(
                prop,
                row,
                current_id=current_id,
                member_id=member_id,
                user_id=user_id,
                username=username,
                cache=cache,
            )
            for prop in derived_props
        ],
        return_exceptions=True,
    )
    values: dict[str, Any] = {}
    for prop, result in zip(derived_props, results, strict=False):
        if isinstance(result, BaseException):
            logger.warning(
                "派生属性计算失败，置空: %s.%s: %s",
                detail.get("object_type_name"),
                prop.get("property_name"),
                result,
            )
        values[_text(prop.get("property_name"))] = None if isinstance(result, BaseException) else result
    return values


async def _compute_derived_value(
    prop: dict[str, Any],
    row: dict[str, Any],
    *,
    current_id: int,
    member_id: str,
    user_id: str,
    username: str,
    cache: dict[Any, Any] | None = None,
) -> Any:
    """单条派生属性计算：沿关系遍历到对端对象类型的物理表取值。"""
    derivation = prop["derivation"]
    relation = await _load_derived_relation(derivation, cache)
    side = _derived_relation_side(derivation, relation, current_id)
    context = await _derived_query_context(
        derivation, side, member_id=member_id, user_id=user_id, username=username, cache=cache
    )
    extra_where = _derived_extra_where(derivation, context["column_mappings"], context["dimensions"], context["table"])
    current_value = row.get(side["current_property"])
    if current_value is None or _text(current_value) == "":
        return None
    sql = _build_derived_value_sql(
        context["table"],
        context["filter_column"],
        current_value,
        operator=_text(derivation.get("operator")),
        target_column=context["target_column"],
        extra_where=extra_where,
        numeric=_text(prop.get("value_type")) in {"Integer", "Decimal"},
    )
    rows = await _query_rows(
        context["targets"], sql, group_id=context["group_id"], user_id=user_id, username=username, limit=1
    )
    return rows[0].get("derived_value") if rows else None


async def _load_derived_relation(derivation: dict[str, Any], cache: dict[Any, Any] | None = None) -> dict[str, Any]:
    relation_name = _text(derivation.get("relation_type_name"))
    # list_relations 返回的行带两端对象类型名（原始 DAO 行只有 id）；与一跳 links 同口径
    relations = (cache or {}).get("relations") if cache is not None else None
    if relations is None:
        relations = await ontology_service.list_relations_async()
        if cache is not None:
            cache["relations"] = relations
    relation = next((item for item in relations if _text(item.get("relation_type_name")) == relation_name), None)
    if relation is None:
        raise ObjectProjectionError(f"派生属性引用的关系类型不存在: {relation_name}")
    return relation


def _derived_relation_side(derivation: dict[str, Any], relation: dict[str, Any], current_id: int) -> dict[str, str]:
    side = _relation_side(relation, current_id)
    if side is None:
        raise ObjectProjectionError("派生属性仅支持单列关联的非自关联关系（MVP）")
    kind = _text(derivation.get("kind"))
    if kind == "aggregate" and side["direction"] != "to":
        raise ObjectProjectionError("聚合派生属性要求当前对象类型在关系 to 侧")
    if kind == "select" and side["direction"] != "from":
        raise ObjectProjectionError("选取派生属性要求当前对象类型在关系 from 侧")
    return side


async def _derived_query_context(
    derivation: dict[str, Any],
    side: dict[str, str],
    *,
    member_id: str,
    user_id: str,
    username: str,
    cache: dict[Any, Any] | None = None,
) -> dict[str, Any]:
    base_key = (
        "derived_context",
        side["related_object_type"],
        side["current_property"],
        side["related_filter_property"],
        member_id,
    )
    base = cache.get(base_key) if cache is not None else None
    if base is None:
        related_detail = await ontology_service.get_object_type_async(side["related_object_type"])
        if related_detail is None:
            raise ObjectProjectionError(f"派生属性对端对象类型不存在: {side['related_object_type']}")
        config, query_detail, targets, group_id = await _source_mapping_context(
            related_detail,
            [member_id] if member_id else None,
            access=OntologyAccessContext(user_id=user_id, username=username),
        )
        dimensions = _dimension_index(config)
        column_mappings = (query_detail.get("mappings") or [{}])[0].get("column_mappings") or {}
        if not isinstance(column_mappings, dict):
            raise ObjectProjectionError("对端对象类型映射缺少 column_mappings")
        table, filter_column = _derived_physical_column(side["related_filter_property"], column_mappings, dimensions)
        base = {
            "targets": targets,
            "group_id": group_id,
            "table": table,
            "filter_column": filter_column,
            "column_mappings": column_mappings,
            "dimensions": dimensions,
            "properties": {
                _text(prop.get("property_name")): prop
                for prop in related_detail.get("properties") or []
                if isinstance(prop, dict) and _text(prop.get("property_name"))
            },
        }
        if cache is not None:
            cache[base_key] = base
    return {
        **base,
        "target_column": _derived_target_column(derivation, base["column_mappings"], base["dimensions"], base["table"]),
    }


async def _derived_join_for_property(
    prop: dict[str, Any],
    *,
    index: int,
    main_table: str,
    main_column_mappings: dict[str, Any],
    main_dimensions: dict[str, dict[str, str]],
    relation_cache: dict[str, dict[str, Any]],
    current_id: int,
    member_id: str,
    user_id: str,
    username: str,
    alias_prefix: str = "d",
    coalesce_empty_aggregate: bool = True,
) -> tuple[str, str]:
    """单条派生属性 → (LEFT JOIN SQL, 过滤/排序表达式)。"""
    derivation = prop["derivation"]
    relation_name = _text(derivation.get("relation_type_name"))
    relation = relation_cache.get(relation_name)
    if relation is None:
        relation = await _load_derived_relation(derivation)
        relation_cache[relation_name] = relation
    side = _derived_relation_side(derivation, relation, current_id)
    current_table, current_column = _derived_physical_column(
        side["current_property"], main_column_mappings, main_dimensions
    )
    if current_table != main_table:
        raise ObjectProjectionError("派生属性关联列与对象主表不一致，MVP 不支持")
    join_key = f"{_quote_identifier(main_table)}.{_quote_identifier(current_column)}"
    context = await _derived_query_context(derivation, side, member_id=member_id, user_id=user_id, username=username)
    alias = f"{alias_prefix}{index}"
    target_table = _quote_identifier(context["table"])
    filter_column = _quote_identifier(context["filter_column"])
    if _text(derivation.get("kind")) == "aggregate":
        operator = _text(derivation.get("operator"))
        if operator == "count":
            aggregate = "COUNT(*)"
        elif operator == "count_distinct":
            aggregate = f"COUNT(DISTINCT {_quote_identifier(context['target_column'])})"
        else:
            aggregate = _derived_aggregate_expression(
                operator,
                context["target_column"],
                numeric=_text(prop.get("value_type")) in {"Integer", "Decimal"},
            )
        extra_where = _derived_extra_where(
            derivation, context["column_mappings"], context["dimensions"], context["table"]
        )
        where_sql = f" WHERE {extra_where}" if extra_where else ""
        join = (
            f" LEFT JOIN (SELECT {filter_column} AS `join_key`, {aggregate} AS `value` "
            f"FROM {target_table}{where_sql} GROUP BY {filter_column}) AS `{alias}` "
            f"ON `{alias}`.`join_key` = {join_key}"
        )
        expression = f"`{alias}`.`value`"
        if coalesce_empty_aggregate and operator in {"count", "count_distinct", "sum"}:
            # 无对端行时 COUNT/SUM 语义为 0，而不是 NULL；同时避免 Hive DESC 把 NULL 排在最前。
            expression = f"COALESCE({expression}, 0)"
        return join, expression
    join = f" LEFT JOIN {target_table} AS `{alias}` ON `{alias}`.{filter_column} = {join_key}"
    return join, f"`{alias}`.{_quote_identifier(context['target_column'])}"


def _where_property_names(where: dict[str, Any] | None) -> set[str]:
    """收集 where 树引用的属性名。"""
    if not isinstance(where, dict):
        return set()
    if _text(where.get("operator")).lower() in _WHERE_GROUP_OPERATORS:
        names: set[str] = set()
        for child in where.get("children") or []:
            names.update(_where_property_names(child))
        return names
    name = _text(where.get("property"))
    return {name} if name else set()


async def _resolve_derived_filter_sort_async(
    detail: dict[str, Any],
    config: dict[str, Any],
    filters: list[dict[str, Any]],
    sorts: list[dict[str, Any]],
    *,
    member_id: str,
    user_id: str,
    username: str,
    semantic_config_id: str | None = None,
    where: dict[str, Any] | None = None,
    include_property_names: list[str] | None = None,
) -> tuple[list[str], dict[str, str]]:
    """只编译明确引用的派生属性：行内表达式无 JOIN，历史关系型派生才生成 JOIN。"""
    property_names = {_text((item or {}).get("property")) for item in [*filters, *sorts] if isinstance(item, dict)}
    property_names |= _where_property_names(where)
    property_names |= {_text(name) for name in include_property_names or [] if _text(name)}
    derived = {
        _text(prop.get("property_name")): prop
        for prop in detail.get("properties") or []
        if isinstance(prop, dict) and isinstance(prop.get("derivation"), dict) and prop["derivation"]
    }
    names = sorted(name for name in property_names if name in derived)
    if not names:
        return [], {}
    mapping = _mapping_for_projection(detail, semantic_config_id)
    column_mappings = mapping.get("column_mappings")
    if not isinstance(column_mappings, dict):
        raise ObjectProjectionError("对象映射缺少 column_mappings")
    properties = [prop for prop in detail.get("properties") or [] if isinstance(prop, dict)]
    dimensions = _dimension_index(config)
    table, _columns = _projection_columns(properties, column_mappings, dimensions)
    current_id = int(detail.get("id") or 0)
    joins: list[str] = []
    expressions: dict[str, str] = {}
    expression_values = _expression_derived_expressions(
        detail,
        config,
        semantic_config_id=semantic_config_id,
        property_names=set(names),
    )
    relation_cache: dict[str, dict[str, Any]] = {}
    for index, name in enumerate(names):
        if name in expression_values:
            expressions[name] = expression_values[name]
            continue
        join, expression = await _derived_join_for_property(
            derived[name],
            index=index,
            main_table=table,
            main_column_mappings=column_mappings,
            main_dimensions=dimensions,
            relation_cache=relation_cache,
            current_id=current_id,
            member_id=member_id,
            user_id=user_id,
            username=username,
        )
        joins.append(join)
        expressions[name] = expression
    return joins, expressions


def _relation_metric_derivation(metric: dict[str, Any]) -> dict[str, Any]:
    """对象集关系聚合指标 → 旧关系推导结构（仅用于复用预聚合 JOIN 编译器）。"""
    operation = _text(metric.get("operation")).lower()
    relation_type_name = _text(metric.get("relation_type_name"))
    property_name = _text(metric.get("property"))
    if operation == "avg":
        raise ObjectProjectionError("关系聚合暂不支持 avg；需要统一口径、时间窗和复用时请使用 Metric")
    if operation not in _RELATION_METRIC_OPERATIONS:
        raise ObjectProjectionError(f"关系聚合操作不支持: {operation or '?'}")
    if operation == "count" and property_name:
        raise ObjectProjectionError("关系 count 不接收 property")
    if operation != "count" and not property_name:
        raise ObjectProjectionError(f"关系聚合 {operation or '?'} 必须提供 property")
    return {
        "kind": "aggregate",
        "relation_type_name": relation_type_name,
        "operator": operation,
        "target_property": property_name,
    }


def _relation_metric_property(metric: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """校验关系指标的目标字段并返回带推导值类型的合成属性。"""
    operation = _text(metric.get("operation")).lower()
    property_name = _text(metric.get("property"))
    if operation == "count":
        value_type = "Integer"
    else:
        target = (context.get("properties") or {}).get(property_name)
        if target is None:
            raise ObjectProjectionError(f"关系聚合目标属性不存在: {property_name or '?'}")
        if target.get("derivation"):
            raise ObjectProjectionError(f"关系聚合目标属性不能是派生属性: {property_name}")
        value_type = _text(target.get("value_type"))
        if operation == "sum" and value_type not in {"Integer", "Decimal"}:
            raise ObjectProjectionError(f"关系 sum 仅支持数值属性: {property_name}")
    return {
        "property_name": _text(metric.get("alias")),
        "value_type": value_type,
        "derivation": _relation_metric_derivation(metric),
    }


async def _resolve_relation_metric_expressions_async(
    detail: dict[str, Any],
    config: dict[str, Any],
    metrics: list[dict[str, Any]],
    *,
    member_id: str,
    user_id: str,
    username: str,
    semantic_config_id: str | None = None,
) -> tuple[list[str], dict[str, str]]:
    """把关系聚合指标编译成按当前对象主键预聚合的 LEFT JOIN 表达式。"""
    relation_metrics = [metric for metric in metrics if _text(metric.get("relation_type_name"))]
    if not relation_metrics:
        return [], {}
    mapping = _mapping_for_projection(detail, semantic_config_id)
    column_mappings = mapping.get("column_mappings")
    if not isinstance(column_mappings, dict):
        raise ObjectProjectionError("对象映射缺少 column_mappings")
    properties = [prop for prop in detail.get("properties") or [] if isinstance(prop, dict)]
    dimensions = _dimension_index(config)
    main_table, _columns = _projection_columns(properties, column_mappings, dimensions)
    current_id = int(detail.get("id") or 0)
    joins: list[str] = []
    expressions: dict[str, str] = {}
    relation_cache: dict[str, dict[str, Any]] = {}
    for index, metric in enumerate(relation_metrics):
        alias = aggregate_metric_key(metric)
        derivation = _relation_metric_derivation(metric)
        relation = await _load_derived_relation(derivation, relation_cache)
        side = _derived_relation_side(derivation, relation, current_id)
        context = await _derived_query_context(
            derivation,
            side,
            member_id=member_id,
            user_id=user_id,
            username=username,
        )
        prop = _relation_metric_property(metric, context)
        join, source = await _derived_join_for_property(
            prop,
            index=index,
            main_table=main_table,
            main_column_mappings=column_mappings,
            main_dimensions=dimensions,
            relation_cache=relation_cache,
            current_id=current_id,
            member_id=member_id,
            user_id=user_id,
            username=username,
            alias_prefix="rm",
            coalesce_empty_aggregate=False,
        )
        joins.append(join)
        expressions[relation_metric_source_key(alias)] = source
    return joins, expressions


def _derived_target_column(
    derivation: dict[str, Any],
    column_mappings: dict[str, Any],
    dimensions: dict[str, dict[str, str]],
    table: str,
) -> str:
    target_property = _text(derivation.get("target_property"))
    if not target_property:
        return ""
    target_table, target_column = _derived_physical_column(target_property, column_mappings, dimensions)
    if target_table != table:
        raise ObjectProjectionError("派生属性目标属性与关联列不在同一张表，MVP 不支持")
    return target_column


async def _annotate_list_objects_async(detail: dict[str, Any], objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """列表/搜索口径：剔除已删除实例、给有覆盖值的对象打 `has_overrides` 角标。

    与详情保持一致的两件事：删除后对象在任何入口都不可见；列表要能告诉前端
    「这条对象的属性来自 Action 覆盖层，不是源数据」。值本身仍由详情合并
    （列表不合并覆盖值是有意取舍，避免整页 N 次覆盖查询）。
    """
    if not objects or not ontology_action_enabled():
        return objects
    object_type_id = int(detail.get("id") or 0)
    if not object_type_id:
        return objects
    instance_dao = OntologyObjectInstanceDao()
    instances = await instance_dao.instances_async(object_type_id, [_text(item.get("object_key")) for item in objects])
    visible = [
        item
        for item in objects
        if _text((instances.get(_text(item.get("object_key"))) or {}).get("lifecycle_status") or ACTIVE) == ACTIVE
    ]
    if not visible:
        return visible
    generations = {
        _text(item.get("object_key")): int((instances.get(_text(item.get("object_key"))) or {}).get("generation") or 1)
        for item in visible
    }
    overridden = await OntologyActionExecutionDao().overridden_keys_async(
        object_type_id, list(generations), generations
    )
    for item in visible:
        item["has_overrides"] = _text(item.get("object_key")) in overridden
    return visible


def _assemble_list_item(
    query: dict[str, Any],
    row: dict[str, Any],
    member_scope: dict[str, str] | None = None,
    derived_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scope = member_scope or {}
    local_key = _text(row.get(query["identifier_property"]))
    properties = {name: row.get(name) for name in query["properties"]}
    properties.update(derived_values or {})
    return {
        "object_type": query["object_type"],
        "object_key": _qualified_object_key(scope.get("member_datasource_id", ""), query["object_type"], local_key),
        "properties": properties,
        **scope,
    }


async def search_object_projection(
    object_type_name: str,
    *,
    member_datasource_ids: list[str] | None = None,
    keyword: str = "",
    filters: list[dict[str, Any]] | None = None,
    sorts: list[dict[str, Any]] | None = None,
    limit: int = 20,
    offset: int = 0,
    include_total: bool = True,
    semantic_config_id: str | None = None,
    where: dict[str, Any] | None = None,
    include_derived_properties: list[str] | None = None,
    access: OntologyAccessContext | None = None,
) -> dict[str, Any]:
    """通用对象查询（只读投影）：关键词、where 过滤、排序、分页和可选总数。"""
    detail = await _get_object_type_for_read(object_type_name, access)
    if (_text(detail.get("write_mode")) or "read_only") == "action_created":
        return await _search_action_objects(
            detail,
            keyword=keyword,
            filters=filters,
            sorts=sorts,
            where=where,
            limit=limit,
            offset=offset,
        )
    expression_names = _expression_derived_names(detail)
    relation_names = _requested_relation_derived_names(detail, include_derived_properties)
    query_detail, config, targets, group_id = await _projection_context(
        detail,
        semantic_config_id=semantic_config_id,
        member_datasource_ids=member_datasource_ids,
        access=access,
    )
    user_id, username, _ = _access_values(access)
    scope = _member_scope(targets)
    derived_joins, derived_expressions = await _resolve_derived_filter_sort_async(
        query_detail,
        config,
        filters or [],
        sorts or [],
        member_id=scope.get("member_datasource_id", ""),
        user_id=user_id,
        username=username,
        semantic_config_id=semantic_config_id,
        where=where,
        include_property_names=sorted(expression_names | relation_names),
    )
    derived_select = {
        name: expression
        for name, expression in derived_expressions.items()
        if name in expression_names or name in relation_names
    }
    query = build_object_search_query(
        query_detail,
        config,
        keyword=keyword,
        filters=filters or [],
        sorts=sorts or [],
        limit=limit,
        offset=offset,
        semantic_config_id=semantic_config_id,
        where=where,
        derived_joins=derived_joins,
        derived_expressions=derived_expressions,
        derived_select=derived_select,
    )
    started_at = time.perf_counter()
    row_query = _query_rows(
        targets,
        query["sql"],
        group_id=group_id,
        user_id=user_id,
        username=username,
        limit=query["limit"] + 1,
    )
    if include_total:
        rows, count_rows = await asyncio.gather(
            row_query,
            _query_rows(
                targets,
                query["count_sql"],
                group_id=group_id,
                user_id=user_id,
                username=username,
                limit=1,
            ),
        )
    else:
        rows, count_rows = await row_query, []
    execution_time_ms = int((time.perf_counter() - started_at) * 1000)
    has_more = len(rows) > query["limit"]
    page_rows = rows[: query["limit"]]
    total = int((count_rows[0] if count_rows else {}).get("total_count") or 0) if include_total else None
    page_objects = await _annotate_list_objects_async(
        detail, [_assemble_list_item(query, row, scope) for row in page_rows]
    )
    return {
        "objects": page_objects,
        "has_more": has_more,
        "limit": query["limit"],
        "offset": query["offset"],
        "total": total,
        "title_property": query["title_property"],
        "properties": query["properties"],
        "sql": query["sql"],
        "execution_time_ms": execution_time_ms,
        **_member_scope(targets),
    }


_MULTI_MEMBER_CONCURRENCY = 8


def _search_member_result(data: dict[str, Any], member_datasource_id: str) -> dict[str, Any]:
    """把单 member 对象查询结果收敛成统一 results[] 成员结构。"""
    properties = [str(name) for name in data.get("properties") or []]
    rows = [
        {"object_key": obj.get("object_key"), **(obj.get("properties") or {})}
        for obj in data.get("objects") or []
        if isinstance(obj, dict)
    ]
    return {
        "member_datasource_id": _text(data.get("member_datasource_id")) or member_datasource_id,
        "member_name": _text(data.get("member_name")),
        "status": "succeeded",
        "sql": _text(data.get("sql")),
        "columns": ["object_key", *properties],
        "data": rows,
        # total_count 与语义查询口径一致，表示本次返回的行数；匹配总数另存 total_matched。
        "total_count": len(rows),
        "total_matched": max(0, int(data.get("total") or 0)),
        "execution_time_ms": data.get("execution_time_ms"),
        "error": None,
        "has_more": bool(data.get("has_more")),
        "limit": data.get("limit"),
        "offset": data.get("offset"),
    }


def _failed_member_result(member_datasource_id: str, error: str) -> dict[str, Any]:
    """单 member 失败结果：保持 results[] 成员状态，避免整体查询被拖垮。"""
    return {
        "member_datasource_id": member_datasource_id,
        "member_name": "",
        "status": "failed",
        "sql": "",
        "columns": [],
        "data": [],
        "total_count": 0,
        "execution_time_ms": 0,
        "error": error,
    }


def _aggregate_member_result(data: dict[str, Any], member_datasource_id: str) -> dict[str, Any]:
    """把单 member 聚合结果收敛成统一 results[] 成员结构。"""
    group_by = [str(name) for name in data.get("group_by") or []]
    metric_keys = [str(name) for name in data.get("metric_keys") or []]
    rows = [
        {**(group.get("keys") or {}), **(group.get("metrics") or {})}
        for group in data.get("groups") or []
        if isinstance(group, dict)
    ]
    return {
        "member_datasource_id": _text(data.get("member_datasource_id")) or member_datasource_id,
        "member_name": _text(data.get("member_name")),
        "status": "succeeded",
        "sql": _text(data.get("sql")),
        "columns": [*group_by, *metric_keys],
        "data": rows,
        "total_count": len(rows),
        "execution_time_ms": data.get("execution_time_ms"),
        "error": None,
    }


async def _run_member_projections(
    members: list[str],
    loader: Any,
) -> list[dict[str, Any]]:
    """按 member 并行执行单 member 查询；单成员异常收敛为 failed，不中断其他成员。"""
    semaphore = asyncio.Semaphore(_MULTI_MEMBER_CONCURRENCY)

    async def load(member_id: str) -> dict[str, Any]:
        async with semaphore:
            try:
                return await loader(member_id)
            except ObjectProjectionError as exc:
                logger.warning("多机构本体查询单成员失败: %s: %s", member_id, exc)
                return _failed_member_result(member_id, str(exc))
            except Exception as exc:  # noqa: BLE001 - 单成员异常不能拖垮其它机构
                logger.warning("多机构本体查询单成员异常: %s: %s", member_id, exc, exc_info=True)
                return _failed_member_result(member_id, "对象查询失败")

    return list(await asyncio.gather(*(load(member_id) for member_id in members)))


async def search_objects_multi_projection(
    object_type_name: str,
    *,
    member_datasource_ids: list[str] | None = None,
    keyword: str = "",
    filters: list[dict[str, Any]] | None = None,
    sorts: list[dict[str, Any]] | None = None,
    limit: int = 20,
    offset: int = 0,
    semantic_config_id: str | None = None,
    where: dict[str, Any] | None = None,
    include_derived_properties: list[str] | None = None,
    access: OntologyAccessContext | None = None,
) -> dict[str, Any]:
    """多机构对象查询：按 member 各生成一条 SQL 并行下发，返回与指标层一致的 results[]。

    - 显式 member 列表：逐成员并行查询，单成员失败只影响该成员结果；
    - 未指定 member：退化为数据源组默认成员；
    - 顶层 total_count 为成功成员本次返回行数合计，与语义查询口径一致；
    - total_matched 为成功成员匹配总数合计，分页/limit/offset 仍按各成员独立下推。
    """
    detail = await ontology_service.get_object_type_async(
        object_type_name, datasource_group_id=_text(access.datasource_group_id) if access is not None else ""
    )
    if detail is None:
        raise ObjectProjectionError(f"本体对象类型不存在: {object_type_name}")
    members = [str(member).strip() for member in member_datasource_ids or [] if str(member).strip()]
    if (_text(detail.get("write_mode")) or "read_only") == "action_created" or not members:
        data = await search_object_projection(
            object_type_name,
            member_datasource_ids=members or None,
            keyword=keyword,
            filters=filters,
            sorts=sorts,
            limit=limit,
            offset=offset,
            semantic_config_id=semantic_config_id,
            where=where,
            include_derived_properties=include_derived_properties,
            access=access,
        )
        members = [_text(data.get("member_datasource_id"))]
        results = [_search_member_result(data, members[0])]
    else:

        async def load(member_id: str) -> dict[str, Any]:
            data = await search_object_projection(
                object_type_name,
                member_datasource_ids=[member_id],
                keyword=keyword,
                filters=filters,
                sorts=sorts,
                limit=limit,
                offset=offset,
                semantic_config_id=semantic_config_id,
                where=where,
                include_derived_properties=include_derived_properties,
                access=access,
            )
            return _search_member_result(data, member_id)

        results = await _run_member_projections(members, load)
    payload = build_query_result_payload(
        sql=next((str(item.get("sql")) for item in results if item.get("sql")), ""),
        member_results=results,
    )
    payload.update(
        {
            "query_mode": "ontology_find_objects",
            "object_type": object_type_name,
            "limit": limit,
            "offset": offset,
            "total_matched": sum(
                int(item.get("total_matched") or 0) for item in results if item.get("status") == "succeeded"
            ),
            "has_more": any(bool(item.get("has_more")) for item in results),
        }
    )
    return payload


async def aggregate_objects_multi_projection(
    object_type_name: str,
    *,
    member_datasource_ids: list[str] | None = None,
    group_by: list[str] | None = None,
    metrics: list[dict[str, Any]] | None = None,
    filters: list[dict[str, Any]] | None = None,
    keyword: str = "",
    limit: int = 100,
    semantic_config_id: str | None = None,
    where: dict[str, Any] | None = None,
    order_by: list[dict[str, Any]] | None = None,
    having: list[dict[str, Any]] | None = None,
    access: OntologyAccessContext | None = None,
) -> dict[str, Any]:
    """多机构对象聚合：按 member 并行下发聚合 SQL，返回 results[]（每机构一组结果）。"""
    detail = await ontology_service.get_object_type_async(
        object_type_name, datasource_group_id=_text(access.datasource_group_id) if access is not None else ""
    )
    if detail is None:
        raise ObjectProjectionError(f"本体对象类型不存在: {object_type_name}")
    members = [str(member).strip() for member in member_datasource_ids or [] if str(member).strip()]
    if (_text(detail.get("write_mode")) or "read_only") == "action_created" or not members:
        data = await aggregate_object_projection(
            object_type_name,
            member_datasource_ids=members or None,
            group_by=group_by,
            metrics=metrics,
            filters=filters,
            keyword=keyword,
            limit=limit,
            semantic_config_id=semantic_config_id,
            where=where,
            order_by=order_by,
            having=having,
            access=access,
        )
        members = [_text(data.get("member_datasource_id"))]
        results = [_aggregate_member_result(data, members[0])]
    else:

        async def load(member_id: str) -> dict[str, Any]:
            data = await aggregate_object_projection(
                object_type_name,
                member_datasource_ids=[member_id],
                group_by=group_by,
                metrics=metrics,
                filters=filters,
                keyword=keyword,
                limit=limit,
                semantic_config_id=semantic_config_id,
                where=where,
                order_by=order_by,
                having=having,
                access=access,
            )
            return _aggregate_member_result(data, member_id)

        results = await _run_member_projections(members, load)
    payload = build_query_result_payload(
        sql=next((str(item.get("sql")) for item in results if item.get("sql")), ""),
        member_results=results,
    )
    payload.update(
        {
            "query_mode": "ontology_aggregate_objects",
            "object_type": object_type_name,
            "limit": limit,
        }
    )
    return payload


async def aggregate_object_projection(
    object_type_name: str,
    *,
    member_datasource_ids: list[str] | None = None,
    group_by: list[str] | None = None,
    metrics: list[dict[str, Any]] | None = None,
    filters: list[dict[str, Any]] | None = None,
    keyword: str = "",
    limit: int = 100,
    semantic_config_id: str | None = None,
    where: dict[str, Any] | None = None,
    order_by: list[dict[str, Any]] | None = None,
    having: list[dict[str, Any]] | None = None,
    access: OntologyAccessContext | None = None,
) -> dict[str, Any]:
    """对象聚合（只读投影）：按映射属性分组，返回白名单指标结果。"""
    detail = await ontology_service.get_object_type_async(
        object_type_name, datasource_group_id=_text(access.datasource_group_id) if access is not None else ""
    )
    if detail is None:
        raise ObjectProjectionError(f"本体对象类型不存在: {object_type_name}")
    query_detail, config, targets, group_id = await _projection_context(
        detail,
        semantic_config_id=semantic_config_id,
        member_datasource_ids=member_datasource_ids,
        access=access,
    )
    user_id, username, _ = _access_values(access)
    scope = _member_scope(targets)
    metric_property_names = [
        _text(metric.get("property"))
        for metric in metrics or []
        if not _text(metric.get("relation_type_name")) and _text(metric.get("property"))
    ]
    derived_joins, derived_expressions = await _resolve_derived_filter_sort_async(
        query_detail,
        config,
        filters or [],
        [],
        member_id=scope.get("member_datasource_id", ""),
        user_id=user_id,
        username=username,
        semantic_config_id=semantic_config_id,
        where=where,
        include_property_names=metric_property_names,
    )
    metric_joins, metric_expressions = await _resolve_relation_metric_expressions_async(
        query_detail,
        config,
        metrics or [],
        member_id=scope.get("member_datasource_id", ""),
        user_id=user_id,
        username=username,
        semantic_config_id=semantic_config_id,
    )
    derived_joins.extend(metric_joins)
    derived_expressions.update(metric_expressions)
    query = build_object_aggregate_query(
        query_detail,
        config,
        group_by=group_by or [],
        metrics=metrics or [],
        filters=filters or [],
        keyword=keyword,
        limit=limit,
        semantic_config_id=semantic_config_id,
        where=where,
        derived_joins=derived_joins,
        derived_expressions=derived_expressions,
        order_by=order_by,
        having=having,
    )
    started_at = time.perf_counter()
    rows = await _query_rows(
        targets,
        query["sql"],
        group_id=group_id,
        user_id=user_id,
        username=username,
        limit=query["limit"],
    )
    execution_time_ms = int((time.perf_counter() - started_at) * 1000)
    groups = [
        {
            "keys": {name: row.get(name) for name in query["group_by"]},
            "metrics": {name: row.get(name) for name in query["metric_keys"]},
        }
        for row in rows
    ]
    return {
        "object_type": query["object_type"],
        "group_by": query["group_by"],
        "metric_keys": query["metric_keys"],
        "groups": groups,
        "limit": query["limit"],
        "sql": query["sql"],
        "execution_time_ms": execution_time_ms,
        **_member_scope(targets),
    }


async def list_object_projection(
    object_type_name: str,
    *,
    member_datasource_ids: list[str] | None = None,
    keyword: str = "",
    limit: int = 20,
    offset: int = 0,
    semantic_config_id: str | None = None,
    access: OntologyAccessContext | None = None,
) -> dict[str, Any]:
    """对象实例列表（只读投影；MVP 不批量加载 links/overrides）。"""
    detail = await ontology_service.get_object_type_async(
        object_type_name, datasource_group_id=_text(access.datasource_group_id) if access is not None else ""
    )
    if detail is None:
        raise ObjectProjectionError(f"本体对象类型不存在: {object_type_name}")
    query_detail, config, targets, group_id = await _projection_context(
        detail,
        semantic_config_id=semantic_config_id,
        member_datasource_ids=member_datasource_ids,
        access=access,
    )
    user_id, username, _ = _access_values(access)
    derived_select = _expression_derived_expressions(
        query_detail,
        config,
        semantic_config_id=semantic_config_id,
    )
    query = build_object_list_query(
        query_detail,
        config,
        keyword=keyword,
        limit=limit,
        offset=offset,
        semantic_config_id=semantic_config_id,
        derived_select=derived_select,
    )
    rows = await _query_rows(
        targets,
        query["sql"],
        group_id=group_id,
        user_id=user_id,
        username=username,
        limit=query["limit"] + 1,
    )
    has_more = len(rows) > query["limit"]
    rows = rows[: query["limit"]]
    objects = await _annotate_list_objects_async(
        detail, [_assemble_list_item(query, row, _member_scope(targets)) for row in rows]
    )
    return {
        "objects": objects,
        "has_more": has_more,
        "limit": query["limit"],
        "offset": query["offset"],
        "title_property": query["title_property"],
        "properties": query["properties"],
    }


__all__ = [
    "ObjectProjectionError",
    "build_object_list_query",
    "build_object_query",
    "build_object_aggregate_query",
    "build_object_search_query",
    "build_related_key_query",
    "ontology_action_enabled",
    "aggregate_object_projection",
    "list_object_projection",
    "search_object_projection",
    "ontology_object_read_enabled",
    "read_object_projection",
]
