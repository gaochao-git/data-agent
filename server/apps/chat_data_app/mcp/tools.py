"""项目内置 MCP 工具实现：直接调用 ChatData service，不走内部 HTTP。"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from apps.chat_data_app.services.dashboard.spec_service import validate_dashboard_spec_payload
from apps.chat_data_app.services.datasource.manager import get_datasource_manager
from apps.chat_data_app.services.datasource.target_context import source_type_to_dialect
from apps.chat_data_app.services.ontology.modeling_import_schema import (
    ModelingImportError,
    OntologyModelingDocument,
    parse_modeling_document,
)
from apps.chat_data_app.services.query.access import build_query_action_context
from apps.chat_data_app.services.query.actions import (
    QueryActionContext,
    QueryActionResult,
    dispatch_query_action,
)
from apps.chat_data_app.services.query.member_scope import apply_member_scope
from utils.logger import get_logger

from .auth import build_bearer_auth
from .caller import CallerContext, read_caller_context
from .result import json_text, query_result, tool_result

logger = get_logger(__name__)

MCP_AUDIENCES = ("semantic", "ontology", "dashboard", "ontology-modeling")

SEMANTIC_HELP_DOC_ROOT = "/mnt/skills/semantic-query/references"


def _require_caller(ctx: Context) -> CallerContext:
    caller = read_caller_context(ctx)
    if not caller.user_id:
        raise ToolError("缺少可信调用者身份")
    return caller


async def _require_datasource_access(ctx: Context, datasource_id: str) -> QueryActionContext:
    """数据源组由调用方显式传入，并校验当前用户确实有权访问。"""
    caller = _require_caller(ctx)
    try:
        return await build_query_action_context(
            datasource_id=datasource_id,
            user_id=caller.user_id,
            operator_name=caller.user_name or "",
            conversation_id=caller.conversation_id or "",
            query_text=str((ctx.request_context.meta or {}).get("query_text") or "").strip(),
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


async def _call_action(
    ctx: Context,
    *,
    action: str,
    action_payload: dict[str, Any],
    datasource_id: str,
) -> QueryActionResult:
    context = await _require_datasource_access(ctx, datasource_id)
    payload = dict(action_payload)
    try:
        await apply_member_scope(context, payload)
        return await dispatch_query_action(action=action, action_payload=payload, context=context)
    except ToolError:
        raise
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        logger.exception("MCP 工具执行失败: action=%s datasource_id=%s", action, context.datasource_id)
        raise ToolError(f"{action} 执行失败，请稍后重试") from exc


def _envelope(result: QueryActionResult) -> str:
    return tool_result({"payload": result.payload, "query_mode": result.query_mode})


# ---------------- 语义查询 ----------------


async def semantic_list_targets(ctx: Context, datasource_id: str) -> str:
    """List execution members authorized for the given datasource group."""
    result = await _call_action(
        ctx,
        action="list_execution_targets",
        action_payload={},
        datasource_id=datasource_id,
    )
    return json_text(result.payload)


async def semantic_query_dsl(
    ctx: Context,
    datasource_id: str,
    dsl: dict[str, Any],
    semantic_config_id: str,
    member_datasource_ids: list[str] | None = None,
) -> str:
    """Execute one semantic-model DSL query and return the unified query result."""
    result = await _call_action(
        ctx,
        action="execute_query",
        action_payload={
            "dsl": dsl,
            "semantic_config_id": semantic_config_id,
            "member_datasource_ids": member_datasource_ids,
        },
        datasource_id=datasource_id,
    )
    return query_result({"payload": result.payload, "query_mode": result.query_mode})


async def semantic_query_sql(
    ctx: Context,
    datasource_id: str,
    sql: str,
    member_datasource_ids: list[str] | None = None,
) -> str:
    """Execute one read-only SQL fallback query against authorized members."""
    result = await _call_action(
        ctx,
        action="execute_sql",
        action_payload={"sql": sql, "member_datasource_ids": member_datasource_ids},
        datasource_id=datasource_id,
    )
    return query_result({"payload": result.payload, "query_mode": result.query_mode})


async def semantic_help(ctx: Context) -> str:
    """Get the semantic query contract, tool parameters and reference docs."""
    _require_caller(ctx)
    return json_text(
        {
            "status": "success",
            "brief": "语义查询：先取授权数据源组与成员，再用项目语义模型生成 DSL；DSL 无法表达时用只读 SQL。",
            "tools": {
                "list_datasources": {
                    "purpose": "实时获取当前用户可查询的数据源组",
                    "parameters": [],
                },
                "list_targets": {
                    "purpose": "实时获取指定数据源组下当前用户可查询的执行对象与方言",
                    "parameters": ["datasource_id"],
                },
                "query_dsl": {
                    "purpose": "执行一个语义模型 DSL 查询",
                    "parameters": ["datasource_id", "dsl", "semantic_config_id", "member_datasource_ids?"],
                },
                "query_sql": {
                    "purpose": "DSL 无法表达时执行单条只读 SQL",
                    "parameters": ["datasource_id", "sql", "member_datasource_ids?"],
                },
            },
            "docs": {
                "query": f"{SEMANTIC_HELP_DOC_ROOT}/analysis/query.md",
                "dialect": f"{SEMANTIC_HELP_DOC_ROOT}/analysis/dialect.md",
            },
            "rules": [
                "datasource_id 只能从 list_datasources 返回清单中选择。",
                "member_datasource_ids 只能从 list_targets 返回清单中选择；不传表示由服务端按授权范围选择，显式空列表会被拒绝。",
                "query_dsl 必须传 semantic_config_id，一次查询只使用一个语义模型。",
                "query_sql 只在 DSL 无法表达查询结构时使用，不做编译校验。",
                "指标、维度与口径以当前项目 semantic/ 文件为准，不要凭常识编造。",
            ],
        }
    )


# ---------------- 本体查询 ----------------


async def _ontology_query(
    ctx: Context,
    *,
    datasource_id: str,
    operation: str,
    params: dict[str, Any] | None = None,
) -> str:
    result = await _call_action(
        ctx,
        action="ontology_query",
        action_payload={"operation": operation, "params": params or {}},
        datasource_id=datasource_id,
    )
    return _envelope(result)


async def ontology_list_targets(ctx: Context, datasource_id: str) -> str:
    """List execution members authorized for the given datasource group."""
    return await _ontology_query(ctx, datasource_id=datasource_id, operation="targets")


async def ontology_query_dsl(
    ctx: Context,
    datasource_id: str,
    object_type: str,
    dsl: dict[str, Any],
    member_datasource_ids: list[str] | None = None,
) -> str:
    """Query or aggregate projected objects with the ontology object DSL."""
    params: dict[str, Any] = {"object_type": object_type, "dsl": dsl}
    if member_datasource_ids is not None:
        params["member_datasource_ids"] = member_datasource_ids
    return await _ontology_query(ctx, datasource_id=datasource_id, operation="object_dsl", params=params)


async def ontology_query_sql(
    ctx: Context,
    datasource_id: str,
    sql: str,
    member_datasource_ids: list[str] | None = None,
) -> str:
    """Execute one read-only SQL fallback query against authorized members."""
    result = await _call_action(
        ctx,
        action="execute_sql",
        action_payload={"sql": sql, "member_datasource_ids": member_datasource_ids},
        datasource_id=datasource_id,
    )
    return query_result({"payload": result.payload, "query_mode": result.query_mode})


async def ontology_object_detail(
    ctx: Context,
    datasource_id: str,
    object_type: str,
    object_key: str,
    member_datasource_id: str = "",
) -> str:
    """Read one object by primary key together with its one-hop links."""
    params = {"object_type": object_type, "object_key": object_key}
    if member_datasource_id:
        params["member_datasource_id"] = member_datasource_id
    return await _ontology_query(ctx, datasource_id=datasource_id, operation="object_detail", params=params)


async def ontology_help(ctx: Context, datasource_id: str) -> str:
    """Get the ontology query contract, parameters and reference docs."""
    return await _ontology_query(ctx, datasource_id=datasource_id, operation="help")


# ---------------- 本体建模包校验 ----------------


def _modeling_bundle_warnings(document: OntologyModelingDocument) -> list[dict[str, str]]:
    """未声明数据源组或对象物理来源属于「先建模、后绑定」，只提示不判错。"""
    warnings: list[dict[str, str]] = []
    if not document.datasource_group_name:
        warnings.append(
            {
                "code": "DATASOURCE_GROUP_UNBOUND",
                "subject": "",
                "message": "未声明 datasource_group_name：本次只建模不绑定，导入后需在对象编辑中绑定数据源组",
            }
        )
    warnings.extend(
        {
            "code": "OBJECT_SOURCE_UNBOUND",
            "subject": item.object_type_name,
            "message": f"对象 {item.object_type_name} 未声明 physical_source，导入后为未绑定数据源的概念对象",
        }
        for item in document.objects
        if item.physical_source is None
    )
    return warnings


def _modeling_bundle_summary(document: OntologyModelingDocument) -> dict[str, Any]:
    return {
        "ontology_name": document.ontology.ontology_name,
        "datasource_group_name": document.datasource_group_name,
        "object_count": len(document.objects),
        "relation_count": len(document.relations),
        "bound_object_count": sum(1 for item in document.objects if item.physical_source is not None),
    }


async def ontology_modeling_validate_bundle(
    ctx: Context,
    main_yaml: str,
    object_files: dict[str, str] | None = None,
) -> str:
    """Validate a chatdata.ontology-modeling bundle (main YAML plus objects/*.yaml contents).

    `object_files` maps the bundle-relative path (e.g. objects/sales_order.yaml) to YAML text,
    matching the `objects[].ref` entries in the main file.
    """
    _require_caller(ctx)
    try:
        document = parse_modeling_document(main_yaml, object_files)
    except ModelingImportError as exc:
        return json_text({"status": "error", "valid": False, "errors": [str(exc)], "warnings": []})
    return json_text(
        {
            "status": "success",
            "valid": True,
            "errors": [],
            "warnings": _modeling_bundle_warnings(document),
            "summary": _modeling_bundle_summary(document),
            "digest": document.content_digest(),
        }
    )


# ---------------- 看板校验 ----------------


async def dashboard_validate(ctx: Context, datasource_id: str, dashboard_spec: dict[str, Any]) -> str:
    """Validate a SQL dashboard spec and return per-card execution results."""
    context = await _require_datasource_access(ctx, datasource_id)
    try:
        result = await validate_dashboard_spec_payload(
            dashboard_spec=dashboard_spec,
            datasource_id=context.datasource_id,
            user_id=context.user_id,
            username=context.operator_name or context.user_id,
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        logger.exception("看板校验失败: datasource_id=%s", context.datasource_id)
        raise ToolError("看板校验失败，请稍后重试") from exc
    return json_text(result)


# ---------------- 数据源发现 ----------------


async def list_datasources(ctx: Context) -> str:
    """List datasource groups the current user is authorized to query."""
    caller = _require_caller(ctx)
    manager = get_datasource_manager()
    datasources = await manager.get_authorized_datasources_async(
        include_tables=False,
        user_id=caller.user_id,
        username=caller.user_name or None,
    )
    entries = []
    for datasource in datasources:
        datasource_id = str(datasource.get("group_id") or datasource.get("id") or "").strip()
        if not datasource_id:
            continue
        source_type = str(datasource.get("source_type") or "").strip()
        entries.append(
            {
                "datasource_id": datasource_id,
                "name": str(datasource.get("group_name") or datasource.get("name") or "").strip(),
                "source_type": source_type,
                "dialect": source_type_to_dialect(source_type),
            }
        )
    return json_text({"success": True, "count": len(entries), "datasources": entries})


# ---------------- server 装配 ----------------


def _new_server(title: str, audience: str) -> MCPServer:
    auth_settings, token_verifier = build_bearer_auth(audience)
    return MCPServer(title, version="0.1.0", auth=auth_settings, token_verifier=token_verifier)


def _build_semantic_server() -> MCPServer:
    mcp = _new_server("ChatData Semantic Query Server", "semantic")
    mcp.tool(name="mcp_semantic_list_datasources")(list_datasources)
    mcp.tool(name="mcp_semantic_list_targets")(semantic_list_targets)
    mcp.tool(name="mcp_semantic_query_dsl")(semantic_query_dsl)
    mcp.tool(name="mcp_semantic_query_sql")(semantic_query_sql)
    mcp.tool(name="mcp_semantic_help")(semantic_help)
    return mcp


def _build_ontology_server() -> MCPServer:
    mcp = _new_server("ChatData Ontology Query Server", "ontology")
    mcp.tool(name="mcp_ontology_list_datasources")(list_datasources)
    mcp.tool(name="mcp_ontology_list_targets")(ontology_list_targets)
    mcp.tool(name="mcp_ontology_query_dsl")(ontology_query_dsl)
    mcp.tool(name="mcp_ontology_query_sql")(ontology_query_sql)
    mcp.tool(name="mcp_ontology_object_detail")(ontology_object_detail)
    mcp.tool(name="mcp_ontology_help")(ontology_help)
    return mcp


def _build_ontology_modeling_server() -> MCPServer:
    """建模工具单独一个 server id：MCP server id 全局唯一，不能与 ontology-query 共用。"""
    mcp = _new_server("ChatData Ontology Modeling Server", "ontology-modeling")
    mcp.tool(name="mcp_ontology_modeling_validate_bundle")(ontology_modeling_validate_bundle)
    return mcp


def _build_dashboard_server() -> MCPServer:
    mcp = _new_server("ChatData Dashboard Server", "dashboard")
    mcp.tool(name="mcp_dashboard_list_datasources")(list_datasources)
    mcp.tool(name="mcp_dashboard_validate")(dashboard_validate)
    return mcp


_BUILDERS = {
    "semantic": _build_semantic_server,
    "ontology": _build_ontology_server,
    "dashboard": _build_dashboard_server,
    "ontology-modeling": _build_ontology_modeling_server,
}


def build_server(name: str) -> MCPServer:
    builder = _BUILDERS.get(str(name or "").strip().lower())
    if builder is None:
        raise RuntimeError(f"未知 MCP server: {name}; 可选: {', '.join(sorted(_BUILDERS))}")
    return builder()


__all__ = [
    "MCP_AUDIENCES",
    "build_server",
    "dashboard_validate",
    "list_datasources",
    "ontology_help",
    "ontology_list_targets",
    "ontology_modeling_validate_bundle",
    "ontology_object_detail",
    "ontology_query_dsl",
    "ontology_query_sql",
    "semantic_help",
    "semantic_list_targets",
    "semantic_query_dsl",
    "semantic_query_sql",
]
