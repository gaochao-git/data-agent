"""查询能力路由单一入口：当前业务域二选一（本体 / 语义）。

2026-10-23 起语义层与本体层在同一业务域内彻底二选一，规则只在这里判定，
提示词、工具注册、目录物化、上下文预算等消费方一律读取本模块的结论，
不允许各自探测 ``_catalog.yaml`` / ``_semantic_catalog.yaml`` 或
按模型映射表写第二份选择逻辑。

查询模式只有 ``semantic`` 与 ``ontology`` 两种，不提供混合模式。同一业务域
只能装配其中一套目录、提示词与查询工具。

判断范围（明确口径）：

- **业务域 = 当前数据源组**（会话绑定的 ``datasource_id``，即数据源组 ID）。
- **有本体**：该数据源组内至少存在一个 ``certified`` / ``experimental`` 的
  活跃对象类型，且该对象类型已配置数据源组物理表/View source binding、
  该组真实表/View 与可执行成员元数据可解析（对象查询的必要条件）。
  只有对象定义没有可用数据源绑定不算「有本体」——那种对象查不了数，进本体模式
  只会把可用链路一起关掉。
- **无本体**：其余情况（含配置为 semantic、会话未绑定数据源组、探测异常）。
  无本体域保持语义模型目录与 ``semantic_query_tool`` 链路。

部署级模式 ``CHAT_DATA_QUERY_MODE`` 只有 ``semantic`` / ``ontology`` 两个取值
（缺省和非法值按 ``semantic`` 安全降级）。``semantic`` 一律走语义模型；
``ontology`` 再按数据源组探测是否有可用本体，没有可用本体时仍回退语义模式。

一次 run 内解析查询模式时把判定结果发布到 ContextVar，供同步装配路径（工具注册）
与提示词构建读取；未发布时默认语义模式（历史回放、测试直连装配等入口保持原行为）。
判定结果按数据源组做短 TTL 缓存，避免一次 run 内导航工具重复探测；管理端修改对象
类型后最迟 ``_BUNDLE_CACHE_TTL_SECONDS`` 秒生效。
"""

from __future__ import annotations

import os
import time
from contextvars import ContextVar
from dataclasses import dataclass
from enum import Enum
from typing import Any

from utils.logger import get_logger

from ...daos.ontology_dao import OntologyDao
from ..datasource.table_catalog import get_group_table_catalog_async

logger = get_logger(__name__)

# 活跃对象类型状态（目录与查询共同口径）
ACTIVE_OBJECT_TYPE_STATUSES = ("certified", "experimental")

# 领域 bundle 短 TTL 缓存：一次 run 内目录物化 + 导航工具共用；管理端改动最迟 TTL 后生效。
_BUNDLE_CACHE_TTL_SECONDS = 5.0
_BUNDLE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


class QueryMode(str, Enum):
    """当前业务域的查询能力形态。"""

    ONTOLOGY = "ontology"
    SEMANTIC = "semantic"


_VALID_QUERY_MODES = {mode.value for mode in QueryMode}
_WARNED_INVALID_QUERY_MODES: set[str] = set()


@dataclass(frozen=True)
class QueryModeDecision:
    """一次模式判定结果（含判定依据，便于日志与排查）。"""

    mode: QueryMode
    datasource_group_id: str | None = None
    active_object_type_count: int = 0
    reason: str = ""
    # 探测异常降级时保留真实原因；正常判定为空。调用方/健康检查据此区分
    # 「业务域没有本体」和「本体探测基础设施故障」，避免静默降级。
    degraded_reason: str = ""

    @property
    def is_degraded(self) -> bool:
        return bool(self.degraded_reason)

    @property
    def is_ontology(self) -> bool:
        return self.mode is QueryMode.ONTOLOGY

    @property
    def is_semantic(self) -> bool:
        return self.mode is QueryMode.SEMANTIC


def configured_query_mode() -> QueryMode:
    """读取部署级查询模式；缺省或非法值安全降级为语义模式。"""
    raw = str(os.getenv("CHAT_DATA_QUERY_MODE") or "").strip().lower()
    if raw == QueryMode.ONTOLOGY.value:
        return QueryMode.ONTOLOGY
    if raw and raw not in _VALID_QUERY_MODES and raw not in _WARNED_INVALID_QUERY_MODES:
        logger.warning("CHAT_DATA_QUERY_MODE 非法，按 semantic 降级: %r", raw)
        _WARNED_INVALID_QUERY_MODES.add(raw)
    return QueryMode.SEMANTIC


def ontology_query_enabled() -> bool:
    """部署级查询模式是否允许本体链路。"""
    return configured_query_mode() is QueryMode.ONTOLOGY


def clear_query_mode_cache() -> None:
    """清空领域 bundle 缓存（测试与显式刷新入口）。"""
    _BUNDLE_CACHE.clear()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _cached_bundle(datasource_group_id: str) -> dict[str, Any] | None:
    cached = _BUNDLE_CACHE.get(datasource_group_id)
    if cached is None:
        return None
    expires_at, bundle = cached
    if time.monotonic() >= expires_at:
        _BUNDLE_CACHE.pop(datasource_group_id, None)
        return None
    return bundle


def _cache_bundle(datasource_group_id: str, bundle: dict[str, Any]) -> None:
    _BUNDLE_CACHE[datasource_group_id] = (time.monotonic() + _BUNDLE_CACHE_TTL_SECONDS, bundle)


def _source_binding_view(
    binding: dict[str, Any],
    table: dict[str, Any],
) -> dict[str, Any]:
    """单个对象类型的数据源绑定视图（目录/导航共用的唯一形状）。

    ``column_mappings`` 是对象属性 → 物理列；``columns`` 和 ``column_types``
    保留数据源组表的全部物理列，供目录和原生 SQL 使用。
    """
    columns = {
        _text(column.get("name")): _text(column.get("name"))
        for column in table.get("columns") or []
        if isinstance(column, dict) and _text(column.get("name"))
    }
    column_types = {
        _text(column.get("name")): _text(column.get("type"))
        for column in table.get("columns") or []
        if isinstance(column, dict) and _text(column.get("name")) and _text(column.get("type"))
    }
    column_mappings = {
        _text(key): _text(value) for key, value in (binding.get("column_mappings") or {}).items() if _text(key)
    }
    members = [
        {"member_datasource_id": _text(member_id)}
        for member_id in table.get("member_datasource_ids") or []
        if _text(member_id)
    ]
    return {
        "datasource_group_id": _text(binding.get("datasource_group_id")),
        "physical_table": _text(binding.get("physical_table")),
        "source_kind": _text(table.get("source_kind")),
        "column_mappings": column_mappings,
        "columns": columns,
        "column_types": column_types,
        "members": members,
    }


def translate_binding_columns(columns: list[Any] | None, binding: dict[str, Any] | None) -> tuple[list[str], bool]:
    """按 source binding 把属性名直接翻译成物理列。"""
    column_mappings = (binding or {}).get("column_mappings") or {}
    translated: list[str] = []
    unresolved = False
    for column in columns or []:
        property_name = _text(column)
        if not property_name:
            continue
        physical_column = _text(column_mappings.get(property_name))
        if not physical_column:
            translated.append(property_name)
            unresolved = True
            continue
        translated.append(physical_column)
    return translated, unresolved


def _domain_object_type_entry(
    object_type: dict[str, Any],
    datasource_group_id: str,
    binding: dict[str, Any],
    tables_by_name: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """单个对象类型 → 域内条目（无绑定或物理表不在本组时返回 None）。"""
    if not binding or _text(binding.get("datasource_group_id")) != datasource_group_id:
        return None
    table = tables_by_name.get(_text(binding.get("physical_table")))
    if table is None:
        return None
    entry = dict(object_type)
    entry["source_binding"] = _source_binding_view(binding, table)
    return entry


def _domain_object_types(
    object_types: list[dict[str, Any]],
    datasource_group_id: str,
    bindings_by_object_type: dict[int, dict[str, Any]],
    source_tables: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """过滤出绑定到指定数据源组的活跃对象类型，附带 ``source_binding`` 视图。"""
    tables_by_name = {_text(table.get("physical_table")): table for table in source_tables}
    kept: list[dict[str, Any]] = []
    for object_type in object_types:
        object_type_id = int(object_type.get("id") or 0)
        entry = _domain_object_type_entry(
            object_type,
            datasource_group_id,
            bindings_by_object_type.get(object_type_id, {}),
            tables_by_name,
        )
        if entry is None:
            continue
        kept.append(entry)
    return kept


def _filter_bundle(
    raw_bundle: dict[str, Any],
    object_types: list[dict[str, Any]],
    datasource_group_id: str,
    source_tables: list[dict[str, Any]],
) -> dict[str, Any]:
    """按域内对象类型裁剪属性/关系类型，返回目录与导航共用的 bundle。"""
    kept_ids = {int(item.get("id") or 0) for item in object_types}
    properties = [
        item
        for item in raw_bundle.get("properties") or []
        if isinstance(item, dict) and int(item.get("object_type_id") or 0) in kept_ids
    ]
    relation_types = [
        item
        for item in raw_bundle.get("relation_types") or []
        if isinstance(item, dict)
        and int(item.get("from_object_type_id") or 0) in kept_ids
        and int(item.get("to_object_type_id") or 0) in kept_ids
    ]
    return {
        "datasource_group_id": datasource_group_id,
        "object_types": object_types,
        "properties": properties,
        "relation_types": relation_types,
        "_source_tables": source_tables,
    }


def filter_bundle_by_ontology(bundle: dict[str, Any], ontology_id: int | None) -> dict[str, Any]:
    """把数据源组目录进一步收敛到当前本体；None 表示不按本体过滤（兼容旧调用）。"""
    if ontology_id is None or not isinstance(bundle, dict):
        return bundle
    normalized_id = int(ontology_id)
    object_types = [
        item
        for item in bundle.get("object_types") or []
        if isinstance(item, dict) and int(item.get("ontology_id") or 0) == normalized_id
    ]
    return _filter_bundle(
        bundle,
        object_types,
        _text(bundle.get("datasource_group_id")),
        list(bundle.get("_source_tables") or []),
    )


async def load_domain_ontology_bundle_async(datasource_group_id: str | None) -> dict[str, Any]:
    """当前数据源组可消费的本体 bundle（对象类型/属性/关系类型 + 数据源绑定视图）。

    返回空 ``object_types`` 表示该业务域无可用本体。异常向上抛出，由调用方决定
    降级口（模式判定降级语义、目录物化只告警）。
    """
    group_id = _text(datasource_group_id)
    if not group_id:
        return {
            "datasource_group_id": "",
            "object_types": [],
            "properties": [],
            "relation_types": [],
            "_source_tables": [],
        }
    cached = _cached_bundle(group_id)
    if cached is not None:
        return cached
    dao = OntologyDao()
    raw_bundle = await dao.load_injection_bundle_async()
    raw_object_types = [
        dict(item)
        for item in raw_bundle.get("object_types") or []
        if isinstance(item, dict) and int(item.get("id") or 0) > 0
    ]
    bindings = await dao.list_source_bindings_async([int(item.get("id") or 0) for item in raw_object_types])
    bindings_by_object_type = {
        int(binding.get("object_type_id") or 0): binding
        for binding in bindings
        if int(binding.get("object_type_id") or 0) and _text(binding.get("datasource_group_id")) == group_id
    }
    source_tables = await get_group_table_catalog_async(group_id) if bindings_by_object_type else []
    object_types = _domain_object_types(
        raw_object_types,
        group_id,
        bindings_by_object_type,
        source_tables,
    )
    bundle = _filter_bundle(raw_bundle, object_types, group_id, source_tables)
    _cache_bundle(group_id, bundle)
    return bundle


def decide_query_mode(
    datasource_group_id: str | None,
    *,
    object_type_count: int,
    ontology_enabled: bool | None = None,
) -> QueryModeDecision:
    """纯函数判定（不触库）：唯一选择规则，消费方与测试共用。"""
    group_id = _text(datasource_group_id)
    enabled = ontology_query_enabled() if ontology_enabled is None else bool(ontology_enabled)
    if not enabled:
        return QueryModeDecision(QueryMode.SEMANTIC, group_id or None, 0, "query_mode_semantic")
    if not group_id:
        return QueryModeDecision(QueryMode.SEMANTIC, None, 0, "datasource_group_missing")
    if int(object_type_count or 0) <= 0:
        return QueryModeDecision(QueryMode.SEMANTIC, group_id, 0, "no_domain_object_type")
    return QueryModeDecision(QueryMode.ONTOLOGY, group_id, int(object_type_count), "domain_object_type_active")


async def resolve_query_mode_async(datasource_group_id: str | None) -> QueryModeDecision:
    """异步判定入口：部署模式 → 数据源组 → 域内活跃对象类型。

    探测异常降级为语义模式并记录真实错误：模式探测属于基础设施故障，
    不能把会话启动一起打挂；数据库不可用时语义物化本身也会失败并走原有
    fail-fast 口径。
    """
    group_id = _text(datasource_group_id)
    if not ontology_query_enabled():
        return decide_query_mode(group_id, object_type_count=0, ontology_enabled=False)
    if not group_id:
        return decide_query_mode(None, object_type_count=0)
    try:
        bundle = await load_domain_ontology_bundle_async(group_id)
    except Exception as exc:  # noqa: BLE001 - 探测失败降级语义，记录真实原因
        detail = f"{type(exc).__name__}: {exc}"
        logger.error(
            "本体域模式探测失败，降级语义模式: datasource_group_id=%s error=%s",
            group_id,
            detail,
            exc_info=True,
        )
        return QueryModeDecision(
            QueryMode.SEMANTIC,
            group_id,
            0,
            "probe_failed",
            degraded_reason=detail[:500],
        )
    return decide_query_mode(
        group_id,
        object_type_count=len(bundle.get("object_types") or []),
        ontology_enabled=True,
    )


_CURRENT_MODE: ContextVar[QueryModeDecision | None] = ContextVar("chat_data_query_mode", default=None)
_UNRESOLVED_DECISION = QueryModeDecision(QueryMode.SEMANTIC, None, 0, "unresolved")


def publish_query_mode(decision: QueryModeDecision) -> None:
    """发布本次 run 的判定结果（由预物化在 agent 装配前调用）。"""
    _CURRENT_MODE.set(decision)


def current_query_mode() -> QueryModeDecision:
    """读取本次 run 的判定结果；未发布时按语义模式处理（历史回放/直连装配）。"""
    return _CURRENT_MODE.get() or _UNRESOLVED_DECISION


def ontology_query_mode_active() -> bool:
    return current_query_mode().is_ontology


def reset_query_mode() -> None:
    """清空本次 run 的判定结果（测试与请求边界清理用）。"""
    _CURRENT_MODE.set(None)


__all__ = [
    "ACTIVE_OBJECT_TYPE_STATUSES",
    "QueryMode",
    "QueryModeDecision",
    "clear_query_mode_cache",
    "current_query_mode",
    "decide_query_mode",
    "filter_bundle_by_ontology",
    "load_domain_ontology_bundle_async",
    "configured_query_mode",
    "ontology_query_enabled",
    "ontology_query_mode_active",
    "publish_query_mode",
    "reset_query_mode",
    "resolve_query_mode_async",
    "translate_binding_columns",
]
