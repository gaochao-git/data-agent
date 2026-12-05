"""本体只读查询 action：供内部 Query MCP 调用，复用对象投影与导航报告。

本模块不依赖 `services.query.actions` 的返回类型，避免查询 action 与本体 action
互相 import；由调用方把 :class:`OntologyQueryOutcome` 包装成统一的 QueryActionResult。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from apps.chat_data_app.services.datasource.manager import get_datasource_manager
from apps.chat_data_app.services.ontology import ontology_service
from apps.chat_data_app.services.ontology.access_context import OntologyAccessContext
from apps.chat_data_app.services.ontology.action_type_service import OntologyActionTypeService
from apps.chat_data_app.services.ontology.object_projection import (
    aggregate_objects_multi_projection,
    ontology_object_read_enabled,
    read_object_projection,
    search_objects_multi_projection,
)
from apps.chat_data_app.services.ontology.object_type_locator import (
    build_locator_usage_hint,
    build_object_list_report,
    build_object_list_usage_hint,
    build_object_type_locator_report,
    build_search_around_report,
    object_type_locator_enabled,
)
from apps.chat_data_app.services.ontology.query_mode import load_domain_ontology_bundle_async
from apps.chat_data_app.services.ontology.query_models import (
    HELP_OPERATION,
    ONTOLOGY_HELP_DOC_ROOT,
    ONTOLOGY_QUERY_OPERATION_HELP,
    ONTOLOGY_QUERY_OPERATION_PARAM_MODELS,
    ObjectQueryDSL,
    build_model_field_contract,
    dsl_for_display,
    metric_for_projection,
    validate_dsl_mode,
    validate_query_params,
)
from apps.chat_data_app.services.query.actions import QueryActionContext, list_execution_targets

ONTOLOGY_FIND_QUERY_MODE = "ontology_find_objects"
ONTOLOGY_AGGREGATE_QUERY_MODE = "ontology_aggregate_objects"


@dataclass(frozen=True)
class OntologyQueryOutcome:
    """本体 action 的返回值：payload 为业务数据，query_mode 非空时按查询结果渲染。"""

    payload: dict[str, Any]
    query_mode: str | None = None


def _help_payload() -> dict[str, Any]:
    contracts = {
        operation: build_model_field_contract(model)
        for operation, model in ONTOLOGY_QUERY_OPERATION_PARAM_MODELS.items()
    }
    operations = [
        {
            "operation": operation,
            "purpose": purpose,
            "doc": f"{ONTOLOGY_HELP_DOC_ROOT}/{doc_name}",
            "params": contracts[operation],
        }
        for operation, (purpose, doc_name) in ONTOLOGY_QUERY_OPERATION_HELP.items()
    ]
    return {
        "success": True,
        "status": "ok",
        "brief": "本体只读查询：先 catalog 发现对象类型，再 relations 看关联，最后 object_dsl/object_detail 取数。",
        "operations": operations,
        "rules": [
            "operation 与 params 一起传；params 结构见对应 operation 的 params。",
            "未知字段会被拒绝；参数不确定时先调用 operation=help。",
            "对象查询不走语义 DSL/SQL；成员范围先用 targets 获取，再传 member_datasource_ids。",
        ],
    }


def _ensure_navigable() -> None:
    if not object_type_locator_enabled():
        raise ValueError("本体查询未启用：需要 CHAT_DATA_QUERY_MODE=ontology")


def _ensure_readable() -> None:
    if not ontology_object_read_enabled():
        raise ValueError("本体对象读取未启用：需要 CHAT_DATA_QUERY_MODE=ontology")


async def _load_bundle(context: QueryActionContext) -> dict[str, Any]:
    _ensure_navigable()
    return await load_domain_ontology_bundle_async(context.normalized_datasource_id)


async def _ensure_object_type(object_type_name: str) -> dict[str, Any]:
    detail = await ontology_service.get_object_type_async(object_type_name)
    if not detail:
        raise ValueError(f"对象类型不存在或不可用: {object_type_name}")
    return detail


def _access(context: QueryActionContext) -> OntologyAccessContext:
    return OntologyAccessContext(
        user_id=context.normalized_user_id,
        username=str(context.operator_name or ""),
        datasource_group_id=context.normalized_datasource_id,
    )


async def _run_catalog(params: Any, context: QueryActionContext) -> dict[str, Any]:
    bundle = await _load_bundle(context)
    if params.object_types:
        report = build_object_type_locator_report(bundle, object_type_names=params.object_types)
        report["usage"] = build_locator_usage_hint()
        return report
    report = build_object_list_report(bundle)
    report["usage"] = build_object_list_usage_hint()
    return report


async def _run_relations(params: Any, context: QueryActionContext) -> dict[str, Any]:
    bundle = await _load_bundle(context)
    report = build_search_around_report(bundle, object_type=params.object_type, relation=params.relation_type)
    report["usage"] = build_locator_usage_hint()
    return report


async def _run_object_detail(params: Any, context: QueryActionContext) -> dict[str, Any]:
    _ensure_readable()
    await _ensure_object_type(params.object_type)
    member_ids = [params.member_datasource_id] if params.member_datasource_id else None
    return await read_object_projection(
        params.object_type,
        params.object_key,
        member_datasource_ids=member_ids,
        access=_access(context),
    )


def _dsl_where(dsl: ObjectQueryDSL) -> dict[str, Any] | None:
    return dsl.where.model_dump(exclude_none=True) if dsl.where else None


async def _run_object_dsl(params: Any, context: QueryActionContext) -> OntologyQueryOutcome:
    _ensure_readable()
    await _ensure_object_type(params.object_type)
    dsl: ObjectQueryDSL = params.dsl
    is_aggregate, error = validate_dsl_mode(dsl)
    if error:
        raise ValueError(error)
    access = _access(context)
    if not is_aggregate:
        result = await search_objects_multi_projection(
            params.object_type,
            member_datasource_ids=params.member_datasource_ids,
            keyword=dsl.keyword,
            sorts=[item.model_dump() for item in dsl.sort],
            limit=dsl.limit,
            offset=dsl.offset,
            where=_dsl_where(dsl),
            include_derived_properties=dsl.include_derived_properties,
            access=access,
        )
        result["dsl"] = dsl_for_display(dsl)
        return OntologyQueryOutcome(payload=result, query_mode=ONTOLOGY_FIND_QUERY_MODE)

    aggregate = dsl.aggregate
    if aggregate is None:  # pragma: no cover - validate_dsl_mode 已保证聚合分支
        raise ValueError("聚合查询缺少 aggregate")
    result = await aggregate_objects_multi_projection(
        params.object_type,
        member_datasource_ids=params.member_datasource_ids,
        group_by=aggregate.group_by,
        metrics=[metric_for_projection(item) for item in aggregate.metrics],
        keyword=dsl.keyword,
        limit=dsl.limit,
        where=_dsl_where(dsl),
        order_by=[item.model_dump() for item in aggregate.order_by],
        having=[item.model_dump() for item in aggregate.having],
        access=access,
    )
    result["dsl"] = dsl_for_display(dsl)
    return OntologyQueryOutcome(payload=result, query_mode=ONTOLOGY_AGGREGATE_QUERY_MODE)


async def _run_targets(context: QueryActionContext) -> dict[str, Any]:
    result = await list_execution_targets(context=context)
    payload = dict(result.payload)
    payload["usage"] = "对象查询的 member_datasource_ids 只能从 targets 返回的成员里选择。"
    return payload


async def _run_list_action_types(params: Any, context: QueryActionContext) -> dict[str, Any]:
    _ensure_navigable()
    manager = get_datasource_manager()
    bundle = await load_domain_ontology_bundle_async(context.normalized_datasource_id)
    object_type_names = {
        str(item.get("object_type_name") or "").strip()
        for item in bundle.get("object_types") or []
        if str(item.get("object_type_name") or "").strip()
    }
    action_types = await OntologyActionTypeService().list_action_types_async()
    visible = [
        item
        for item in action_types
        if not str(item.get("object_type_name") or "").strip()
        or str(item.get("object_type_name") or "").strip() in object_type_names
    ]
    return {
        "success": True,
        "count": len(visible),
        "action_types": visible,
        "usage": "Action 执行不在只读查询范围内；这里只展示当前业务域可用的 Action 定义。",
        "datasource_group_id": context.normalized_datasource_id,
        "source_type": str(
            (await manager.get_datasource_meta_async(context.normalized_datasource_id) or {}).get("source_type") or ""
        ),
    }


async def dispatch_ontology_query(
    *,
    operation: str,
    params: dict[str, Any] | None,
    context: QueryActionContext,
) -> OntologyQueryOutcome:
    """校验并执行一个本体只读 operation。"""
    if operation == HELP_OPERATION:
        return OntologyQueryOutcome(payload=_help_payload())
    validated = validate_query_params(operation, params or {})
    if operation == "catalog":
        return OntologyQueryOutcome(payload=await _run_catalog(validated, context))
    if operation == "relations":
        return OntologyQueryOutcome(payload=await _run_relations(validated, context))
    if operation == "object_detail":
        return OntologyQueryOutcome(payload=await _run_object_detail(validated, context))
    if operation == "object_dsl":
        return await _run_object_dsl(validated, context)
    if operation == "targets":
        return OntologyQueryOutcome(payload=await _run_targets(context))
    if operation == "list_action_types":
        return OntologyQueryOutcome(payload=await _run_list_action_types(validated, context))
    raise ValueError(f"不支持的本体 operation: {operation}")  # pragma: no cover - 参数校验已拦截


__all__ = [
    "ONTOLOGY_AGGREGATE_QUERY_MODE",
    "ONTOLOGY_FIND_QUERY_MODE",
    "OntologyQueryOutcome",
    "dispatch_ontology_query",
]
