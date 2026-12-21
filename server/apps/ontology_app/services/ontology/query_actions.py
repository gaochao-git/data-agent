"""本体只读查询 action：供内部 Query MCP 调用，复用对象投影与导航报告。

本模块不依赖 `services.query.actions` 的返回类型，避免查询 action 与本体 action
互相 import；由调用方把 :class:`OntologyQueryOutcome` 包装成统一的 QueryActionResult。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from apps.ontology_app.services.ontology import ontology_service
from apps.ontology_app.services.ontology.access_context import OntologyAccessContext
from apps.ontology_app.services.ontology.object_projection import (
    aggregate_objects_multi_projection,
    read_object_projection,
    search_objects_multi_projection,
)
from apps.ontology_app.services.ontology.query_models import (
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
from apps.ontology_app.services.query.access import list_execution_targets
from utils.query_contract import QueryActionContext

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
        "brief": (
            "本体只读查询：用 mcp_ontology_list_object_types / "
            "mcp_ontology_describe_object_type（或项目根下本体文件）确认对象结构，"
            "再用 targets 取成员、object_dsl/object_detail 取数。"
        ),
        "operations": operations,
        "rules": [
            "operation 与 params 一起传；params 结构见对应 operation 的 params。",
            "未知字段会被拒绝；参数不确定时先调用 operation=help。",
            "对象查询不走语义 DSL/SQL；成员范围先用 targets 获取，再传 member_datasource_ids。",
            "本工具是查询执行器；对象类型目录和关系定义用 mcp_ontology_list_object_types / "
            "mcp_ontology_describe_object_type 获取，项目有本体文件时也可读取。Action 定义不在只读查询范围内。",
        ],
    }


async def _ensure_object_type(object_type_name: str, context: QueryActionContext) -> dict[str, Any]:
    """按「对象名 + 数据源组」解析对象类型：跨本体同名时用物理源绑定组消歧。"""
    try:
        return await ontology_service.resolve_object_type_for_group_async(
            object_type_name, context.normalized_datasource_id
        )
    except LookupError as exc:
        raise ValueError(str(exc)) from exc


def _access(context: QueryActionContext) -> OntologyAccessContext:
    return OntologyAccessContext(
        user_id=context.normalized_user_id,
        username=str(context.operator_name or ""),
        datasource_group_id=context.normalized_datasource_id,
    )


async def _run_object_detail(params: Any, context: QueryActionContext) -> dict[str, Any]:
    await _ensure_object_type(params.object_type, context)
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
    await _ensure_object_type(params.object_type, context)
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
    if operation == "object_detail":
        return OntologyQueryOutcome(payload=await _run_object_detail(validated, context))
    if operation == "object_dsl":
        return await _run_object_dsl(validated, context)
    if operation == "targets":
        return OntologyQueryOutcome(payload=await _run_targets(context))
    raise ValueError(f"不支持的本体 operation: {operation}")  # pragma: no cover - 参数校验已拦截


__all__ = [
    "ONTOLOGY_AGGREGATE_QUERY_MODE",
    "ONTOLOGY_FIND_QUERY_MODE",
    "OntologyQueryOutcome",
    "dispatch_ontology_query",
]
