"""ChatData query actions shared by the Agent adapter and internal Query MCP API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from apps.chat_data_app.schema import validate_query_action_payload
from apps.chat_data_app.services.dashboard.spec_service import (
    remove_mixed_raw_metrics_for_aggregate_dsl,
    validate_dashboard_spec_payload,
)
from apps.chat_data_app.services.datasource.manager import get_datasource_manager
from apps.chat_data_app.services.datasource.target_context import (
    get_execution_target_member_id,
    get_execution_target_name,
    get_execution_target_org_code,
    source_type_to_dialect,
)
from apps.chat_data_app.services.runtime_config import SEMANTIC_MODEL_DISCOVERY_HINT
from apps.chat_data_app.services.semantic.run.chat_data_ossie_importer import build_model_checklist
from apps.chat_data_app.services.semantic.run.semantic_config_service import (
    get_semantic_config_service,
    load_semantic_physical_columns,
    prepare_ossie_import_models,
    quality_findings_for_imports,
)
from apps.chat_data_app.services.semantic.run.semantic_model_repository import (
    load_runtime_semantic_config,
    load_semantic_model,
)
from apps.chat_data_app.services.semantic.run.semantic_query_service import (
    SemanticCompileOptions,
    compile_semantic_ai_dsl,
    execute_semantic_query_sql,
    normalize_member_datasource_ids,
)
from apps.chat_data_app.services.setting_service import get_runtime_setting
from utils.json_payload import normalize_json_like_payload
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class QueryActionContext:
    """Trusted request context. Callers must not source these fields from model arguments."""

    datasource_id: str
    user_id: str
    operator_name: str | None = None
    conversation_id: str | None = None
    query_text: str = ""

    @property
    def normalized_datasource_id(self) -> str:
        value = str(self.datasource_id or "").strip()
        if not value:
            raise ValueError("当前会话未绑定数据源")
        return value

    @property
    def normalized_user_id(self) -> str:
        return str(self.user_id or "system").strip() or "system"


@dataclass(frozen=True)
class QueryActionResult:
    """Normalized result returned by the internal query API."""

    action: str
    payload: dict[str, Any]
    query_mode: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "payload": self.payload,
            "query_mode": self.query_mode,
        }


@dataclass(frozen=True)
class _PreparedQueryRequest:
    dsl: dict[str, Any] | None
    sql: str
    has_dsl: bool


@dataclass(frozen=True)
class _ResolvedQueryContext:
    datasource_id: str
    semantic_config_id: str
    query_text: str
    user_id: str
    operator_name: str | None
    conversation_id: str | None
    member_datasource_ids: list[str]


def _prepare_query_request(*, dsl: Any, sql: str | None) -> _PreparedQueryRequest:
    has_dsl = dsl is not None
    normalized_sql = str(sql or "").strip()
    has_sql = bool(normalized_sql)
    if has_dsl == has_sql:
        raise ValueError("必须且只能传入 dsl 或 sql 其中一个")
    if has_dsl:
        dsl = normalize_json_like_payload(dsl)
    if has_dsl and not isinstance(dsl, dict):
        raise ValueError("dsl 必须是对象")
    if isinstance(dsl, dict) and "sql" in dsl:
        raise ValueError("sql 必须放在顶层 sql 参数中，不要放入 dsl")
    if isinstance(dsl, dict) and isinstance(dsl.get("cards"), list):
        raise ValueError("dsl 必须是单个查询对象")
    return _PreparedQueryRequest(
        dsl=dsl if isinstance(dsl, dict) else None,
        sql=normalized_sql,
        has_dsl=has_dsl,
    )


def _resolve_query_context(
    *,
    action_context: QueryActionContext,
    semantic_config_id: str | None,
    member_datasource_ids: list[str] | None,
) -> _ResolvedQueryContext:
    normalized_semantic_config_id = str(semantic_config_id or "").strip()
    if not normalized_semantic_config_id:
        raise ValueError(f"缺少指标集ID，请先{SEMANTIC_MODEL_DISCOVERY_HINT}后显式传入 semantic_config_id")
    return _ResolvedQueryContext(
        datasource_id=action_context.normalized_datasource_id,
        semantic_config_id=normalized_semantic_config_id,
        query_text=str(action_context.query_text or "").strip(),
        user_id=action_context.normalized_user_id,
        operator_name=action_context.operator_name,
        conversation_id=str(action_context.conversation_id or "").strip() or None,
        member_datasource_ids=normalize_member_datasource_ids(member_datasource_ids),
    )


async def _compile_query(request: _PreparedQueryRequest, context: _ResolvedQueryContext) -> tuple[str, str]:
    query_mode = "sql" if not request.has_dsl else "dsl"
    config = await load_runtime_semantic_config(
        context.datasource_id,
        context.semantic_config_id,
        user_id=context.user_id,
    )
    if not config:
        raise ValueError(f"未找到可用指标集 {context.semantic_config_id or '-'}")
    if not request.has_dsl:
        return request.sql, query_mode
    compile_result = compile_semantic_ai_dsl(
        config,
        request.dsl or {},
        options=SemanticCompileOptions(max_rows=await get_runtime_setting("CHATDATA_ROW_LIMIT")),
    )
    if not compile_result.get("success"):
        raise ValueError(compile_result.get("error") or "DSL2SQL 编译失败")
    sql = str(compile_result.get("sql") or "").strip()
    if not sql:
        raise ValueError("DSL2SQL 未生成 SQL")
    return sql, query_mode


async def execute_query(
    *,
    dsl: Any = None,
    sql: str | None = None,
    semantic_config_id: str | None,
    member_datasource_ids: list[str] | None,
    context: QueryActionContext,
) -> QueryActionResult:
    """Compile and execute one DSL or read-only SQL query."""
    prepared = _prepare_query_request(dsl=dsl, sql=sql)
    resolved = _resolve_query_context(
        action_context=context,
        semantic_config_id=semantic_config_id,
        member_datasource_ids=member_datasource_ids,
    )
    compiled_sql, query_mode = await _compile_query(prepared, resolved)
    logger.info(
        "chatdata query execute: user_id=%s operator_name=%s datasource_id=%s member_datasource_ids=%s",
        resolved.user_id,
        resolved.operator_name,
        resolved.datasource_id,
        resolved.member_datasource_ids,
    )
    payload = await execute_semantic_query_sql(
        sql=compiled_sql,
        datasource_id=resolved.datasource_id,
        member_datasource_ids=resolved.member_datasource_ids,
        user_id=resolved.user_id,
        semantic_config_id=resolved.semantic_config_id,
        query_text=resolved.query_text,
        conversation_id=resolved.conversation_id,
        operator_name=resolved.operator_name,
    )
    payload["sql"] = payload.get("sql") or compiled_sql
    payload["query_mode"] = query_mode
    return QueryActionResult(action="execute_query", payload=payload, query_mode=query_mode)


def _single_validation_payload(
    *,
    datasource_id: str,
    semantic_config_id: str | None,
    dsl: Any,
    sql: Any,
    error: Any,
    warnings: list[Any],
    success: bool,
) -> dict[str, Any]:
    return {
        "success": success,
        "mode": "single",
        "datasource_id": datasource_id,
        "semantic_config_id": semantic_config_id,
        "dsl": dsl,
        "sql": sql,
        "error": error,
        "warnings": warnings,
    }


async def validate_dsl(
    *,
    dsl: Any,
    semantic_config_id: str | None,
    context: QueryActionContext,
) -> QueryActionResult:
    """Validate one DSL and return compiled SQL without executing it."""
    datasource_id = context.normalized_datasource_id
    effective_semantic_config_id = str(semantic_config_id or "").strip() or None
    dsl = normalize_json_like_payload(dsl)
    if not isinstance(dsl, dict):
        raise ValueError("dsl 必须是对象")
    if not effective_semantic_config_id:
        raise ValueError(f"缺少 semantic_config_id，请先{SEMANTIC_MODEL_DISCOVERY_HINT}后显式传入语义模型ID")
    semantic_config = await load_semantic_model(
        datasource_id,
        effective_semantic_config_id,
        user_id=context.normalized_user_id,
        mode="full",
    )
    payload, warnings = remove_mixed_raw_metrics_for_aggregate_dsl(dsl, semantic_config)
    if payload.get("compare"):
        result = _single_validation_payload(
            datasource_id=datasource_id,
            semantic_config_id=effective_semantic_config_id,
            dsl=payload,
            sql=None,
            error="错误：DSL2SQL 不再支持 compare 同比/环比；请拆成基础 DSL 查询；复杂同比/环比请使用智能分析",
            warnings=warnings,
            success=False,
        )
        return QueryActionResult(action="validate_dsl", payload=result)
    compiled = compile_semantic_ai_dsl(
        semantic_config,
        payload,
        options=SemanticCompileOptions(max_rows=await get_runtime_setting("CHATDATA_ROW_LIMIT")),
    )
    result = _single_validation_payload(
        datasource_id=datasource_id,
        semantic_config_id=effective_semantic_config_id,
        dsl=payload,
        sql=compiled.get("sql"),
        error=compiled.get("error"),
        warnings=warnings,
        success=bool(compiled.get("success")),
    )
    return QueryActionResult(action="validate_dsl", payload=result)


def _batch_validation_payload(
    *,
    result: dict[str, Any],
    datasource_id: str,
    semantic_config_id: str | None,
) -> dict[str, Any]:
    return {
        "success": bool(result.get("valid")),
        "mode": "batch",
        "datasource_id": datasource_id,
        "semantic_config_id": semantic_config_id,
        "semantic_config_ids": result.get("semantic_config_ids") or [],
        "valid_count": result.get("valid_count") or 0,
        "warnings": result.get("warnings") or [],
        "panels": result.get("panels") or [],
    }


async def validate_dashboard(
    *,
    dsl: Any,
    semantic_config_id: str | None,
    context: QueryActionContext,
) -> QueryActionResult:
    """Validate a complete dashboard spec, or a list interpreted as its cards."""
    datasource_id = context.normalized_datasource_id
    effective_semantic_config_id = str(semantic_config_id or "").strip() or None
    normalized = normalize_json_like_payload(dsl)
    if isinstance(normalized, dict) and isinstance(normalized.get("cards"), list):
        dashboard_spec = normalized
    elif isinstance(normalized, list):
        if not effective_semantic_config_id and not any(
            isinstance(card, dict) and str(card.get("semantic_config_id") or "").strip() for card in normalized
        ):
            raise ValueError(f"批量看板卡片缺少 semantic_config_id，请先{SEMANTIC_MODEL_DISCOVERY_HINT}")
        dashboard_spec = {"cards": normalized}
    else:
        raise ValueError("dsl 必须是对象或数组")
    result = await validate_dashboard_spec_payload(
        dashboard_spec=dashboard_spec,
        datasource_id=datasource_id,
        semantic_config_id=effective_semantic_config_id,
        user_id=context.normalized_user_id,
        username=context.operator_name,
    )
    payload = _batch_validation_payload(
        result=result,
        datasource_id=datasource_id,
        semantic_config_id=effective_semantic_config_id,
    )
    return QueryActionResult(action="validate_dashboard", payload=payload)


async def check_yaml(
    *,
    yaml_content: str,
    context: QueryActionContext,
) -> QueryActionResult:
    """Run the same semantic-model import checks used by the preview endpoint."""
    datasource_id = context.normalized_datasource_id
    user_id = context.normalized_user_id
    manager = get_datasource_manager()
    datasource = await manager.get_datasource_async(datasource_id)
    if not datasource:
        raise ValueError(f"数据源不存在: {datasource_id}")
    try:
        imports, duplicate_error = await prepare_ossie_import_models(
            manager,
            datasource,
            datasource_id,
            str(yaml_content or ""),
            semantic_service=get_semantic_config_service(),
            user_id=user_id,
        )
    except ValueError as exc:
        payload = {
            "success": False,
            "stage": "parse",
            "datasource_id": datasource_id,
            "error": str(exc),
            "models": [],
            "all_importable": False,
        }
        return QueryActionResult(action="check_yaml", payload=payload)
    if duplicate_error:
        payload = {
            "success": False,
            "stage": "duplicate_names",
            "datasource_id": datasource_id,
            "error": duplicate_error,
            "models": [],
            "all_importable": False,
        }
        return QueryActionResult(action="check_yaml", payload=payload)
    payload = await _build_yaml_check_payload(manager, imports, datasource_id, user_id)
    return QueryActionResult(action="check_yaml", payload=payload)


async def _build_yaml_check_payload(
    manager: Any,
    imports: list[Any],
    datasource_id: str,
    user_id: str,
) -> dict[str, Any]:
    physical_columns = await load_semantic_physical_columns(manager, datasource_id)
    findings_by_model = await quality_findings_for_imports(
        imports,
        datasource_id,
        physical_columns=physical_columns,
        user_id=user_id,
    )
    models: list[dict[str, Any]] = []
    for item in imports:
        model_payload: dict[str, Any] = {
            "name": item.name,
            "importable": item.importable,
            "errors": list(item.errors),
            "warnings": list(item.warnings),
            "metric_count": len(item.metrics),
            "dimension_count": len(item.dimensions),
            "relationship_count": len(item.relationships),
            "existing_config": dict(item.existing_config) if item.existing_config else None,
            "conflict_locked": bool(item.conflict_locked),
        }
        findings = findings_by_model.get(item.name, []) if item.importable else None
        if item.importable:
            model_payload["quality"] = {"findings": findings}
        model_payload["checklist"] = build_model_checklist(
            item,
            validation_error=item.validation_error,
            quality_findings=findings,
            inventory_available=physical_columns is not None,
        )
        models.append(model_payload)
    return {
        "success": True,
        "stage": "checked",
        "datasource_id": datasource_id,
        "all_importable": bool(models) and all(model["importable"] for model in models),
        "models": models,
    }


def _execution_target_entry(target: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "member_name": get_execution_target_name(target, index),
        "member_datasource_id": get_execution_target_member_id(target),
        "org_code": get_execution_target_org_code(target),
    }


async def list_execution_targets(*, context: QueryActionContext) -> QueryActionResult:
    """List execution members authorized for the current user and datasource group."""
    datasource_id = context.normalized_datasource_id
    manager = get_datasource_manager()
    targets = await manager.list_authorized_execution_targets_async(
        datasource_id,
        user_id=context.normalized_user_id,
        username=context.operator_name,
    )
    meta = await manager.get_datasource_meta_async(datasource_id) or {}
    source_type = str(meta.get("source_type") or "").strip().lower()
    entries = [_execution_target_entry(target, index) for index, target in enumerate(targets, start=1)]
    payload = {
        "success": True,
        "source_type": source_type,
        "dialect": source_type_to_dialect(source_type),
        "query_context": str(meta.get("query_context") or "").strip(),
        "count": len(entries),
        "execution_targets": entries,
    }
    return QueryActionResult(action="list_execution_targets", payload=payload)


async def dispatch_query_action(
    *,
    action: str,
    action_payload: dict[str, Any],
    context: QueryActionContext,
    yaml_content: str | None = None,
) -> QueryActionResult:
    """Validate and dispatch one query action from a trusted internal caller."""
    payload = validate_query_action_payload(action, action_payload)
    if action == "validate_dsl":
        return await validate_dsl(
            dsl=payload.dsl,
            semantic_config_id=payload.semantic_config_id,
            context=context,
        )
    if action == "validate_dashboard":
        return await validate_dashboard(
            dsl=payload.dsl,
            semantic_config_id=payload.semantic_config_id,
            context=context,
        )
    if action == "execute_query":
        return await execute_query(
            dsl=payload.dsl,
            sql=payload.sql,
            semantic_config_id=payload.semantic_config_id,
            member_datasource_ids=payload.member_datasource_ids,
            context=context,
        )
    if action == "list_execution_targets":
        return await list_execution_targets(context=context)
    if yaml_content is None:
        raise ValueError("check_yaml 需要服务端读取 yaml_content")
    return await check_yaml(yaml_content=yaml_content, context=context)


__all__ = [
    "QueryActionContext",
    "QueryActionResult",
    "check_yaml",
    "dispatch_query_action",
    "execute_query",
    "list_execution_targets",
    "validate_dashboard",
    "validate_dsl",
]
