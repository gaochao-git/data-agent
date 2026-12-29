"""本体 MCP 工具实现：直接调用 ontology_app 本地服务，不走内部 HTTP。"""

from __future__ import annotations

from typing import Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from apps.ontology_app.schema import validate_ontology_query_action_payload
from apps.ontology_app.services.datasource.manager import get_datasource_manager
from apps.ontology_app.services.ontology import ontology_service
from apps.ontology_app.services.ontology.query_actions import dispatch_ontology_query
from apps.ontology_app.services.ontology.query_mode import (
    filter_bundle_by_ontology,
    load_domain_ontology_bundle_async,
)
from apps.ontology_app.services.query.access import apply_member_scope, build_query_action_context
from apps.ontology_app.services.query.execution import execute_readonly_sql
from utils.execution_target import source_type_to_dialect
from utils.logger import get_logger
from utils.query_contract import QueryActionContext

from .auth import build_bearer_auth
from .caller import CallerContext, read_caller_context
from .catalog import (
    build_object_type_detail_report,
    build_object_type_list_report,
    build_relation_list_report,
)
from .result import json_text, query_result, tool_result

logger = get_logger(__name__)


def _require_caller(ctx: Context) -> CallerContext:
    caller = read_caller_context(ctx)
    if not caller.user_id:
        raise ToolError("缺少可信调用者身份")
    return caller


async def _require_datasource_access(
    ctx: Context,
    datasource_id: str,
    *,
    ontology_id: int | None = None,
) -> QueryActionContext:
    """数据源组由调用方显式传入，并校验当前用户确实有权访问。"""
    caller = _require_caller(ctx)
    try:
        return await build_query_action_context(
            datasource_id=datasource_id,
            user_id=caller.user_id,
            operator_name=caller.user_name or "",
            conversation_id=caller.conversation_id or "",
            query_text=str((ctx.request_context.meta or {}).get("query_text") or "").strip(),
            ontology_id=ontology_id,
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


def _request_ontology_name(ctx: Context) -> str:
    """按本体挂载点从请求路径取本体 API 名；不读取模型参数。"""
    request_context = getattr(ctx, "request_context", None)
    request = getattr(request_context, "request", None)
    path_params = getattr(request, "path_params", None)
    if not isinstance(path_params, dict):
        scope = getattr(request, "scope", None)
        path_params = scope.get("path_params") if isinstance(scope, dict) else None
    if isinstance(path_params, dict):
        return str(path_params.get("ontology_name") or "").strip()
    return ""


async def _ontology_scope(ctx: Context) -> dict[str, Any]:
    """读取按本体端点注入的本体；缺少路径本体上下文时拒绝。"""
    name = _request_ontology_name(ctx)
    if not name:
        raise ToolError("缺少本体上下文：请通过 /ontology/{ontology_name}/mcp 调用")
    ontology = await ontology_service.get_ontology_async(name)
    if ontology is None:
        raise ToolError(f"本体不存在: {name}")
    return ontology


async def _ontology_group_ids(ontology: dict[str, Any]) -> set[str]:
    """当前本体涉及的数据源组由对象类型 source binding 反推，不维护关联表。"""
    try:
        group_ids = await ontology_service.list_ontology_datasource_group_ids_async(
            str(ontology.get("ontology_name") or "")
        )
    except LookupError as exc:
        raise ToolError(str(exc)) from exc
    return set(group_ids)


def _ensure_group_in_scope(ontology: dict[str, Any], group_ids: set[str], datasource_id: str) -> None:
    normalized = str(datasource_id or "").strip()
    if normalized not in group_ids:
        raise ToolError(f"数据源组不属于当前本体 {ontology.get('ontology_name', '')}: {normalized or '-'}")


async def _datasource_context_for_scope(
    ctx: Context,
    datasource_id: str,
    ontology: dict[str, Any],
) -> QueryActionContext:
    """构造数据源上下文；按本体入口额外校验组归属并注入本体范围。"""
    context = await _require_datasource_access(ctx, datasource_id, ontology_id=int(ontology["id"]))
    group_ids = await _ontology_group_ids(ontology)
    _ensure_group_in_scope(ontology, group_ids, context.normalized_datasource_id)
    return context


# ---------------- 本体查询 ----------------


async def _ontology_query_payload(
    ctx: Context,
    *,
    datasource_id: str,
    operation: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行一个本体只读 operation，返回未编码的 payload（供拼接与直接返回复用）。"""
    ontology = await _ontology_scope(ctx)
    context = await _datasource_context_for_scope(ctx, datasource_id, ontology)
    action_payload: dict[str, Any] = {"operation": operation, "params": params or {}}
    try:
        await apply_member_scope(context, action_payload)
        validated = validate_ontology_query_action_payload(action_payload)
        outcome = await dispatch_ontology_query(
            operation=validated.operation,
            params=validated.params,
            context=context,
        )
    except ToolError:
        raise
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        logger.exception("MCP 工具执行失败: action=ontology_query datasource_id=%s", context.datasource_id)
        raise ToolError("ontology_query 执行失败，请稍后重试") from exc
    return {"payload": outcome.payload, "query_mode": outcome.query_mode}


async def _ontology_query(
    ctx: Context,
    *,
    datasource_id: str,
    operation: str,
    params: dict[str, Any] | None = None,
) -> str:
    return tool_result(
        await _ontology_query_payload(ctx, datasource_id=datasource_id, operation=operation, params=params)
    )


async def ontology_datasource(ctx: Context, datasource_id: str | None = None) -> str:
    """列当前本体可用的数据源组，或指定组下的可查成员。

    两级读取：
    - 不传 ``datasource_id``：只返回本体涉及、当前用户有机构权限的数据源组清单，
      不加载成员与 ``query_context``；
    - 传 ``datasource_id``：只返回该组的 ``execution_targets``、``dialect`` 与
      ``query_context``。

    一次列出全部组和成员会放大上下文，因此把成员展开留给确定数据源组后的第二次调用。
    """
    ontology = await _ontology_scope(ctx)
    entries = await _authorized_scope_datasources(ctx, ontology)
    requested = str(datasource_id or "").strip()
    if requested:
        entries = [entry for entry in entries if entry["datasource_id"] == requested]
        if not entries:
            raise ToolError(f"数据源组不属于当前本体或当前用户不可访问: {requested}")
        target_payload = (await _ontology_query_payload(ctx, datasource_id=requested, operation="targets"))["payload"]
        datasources = [
            {
                **entries[0],
                "count": int(target_payload.get("count") or 0),
                "execution_targets": list(target_payload.get("execution_targets") or []),
                "query_context": str(target_payload.get("query_context") or "").strip(),
            }
        ]
        usage = (
            "member_datasource_ids 只能从 datasources[].execution_targets 选择；"
            "query_context 是数据源组的业务规则，本轮查询必须遵守。"
        )
    else:
        datasources = entries
        usage = (
            "当前只返回数据源组清单，不加载成员；确定数据源组后再调用 "
            "mcp_ontology_datasource(datasource_id=...) 获取 execution_targets 与 query_context。"
            "查询时 datasource_id 必须取 datasources[].datasource_id。"
        )
    return json_text(
        {
            "success": True,
            "ontology": {
                "id": int(ontology.get("id") or 0),
                "ontology_name": str(ontology.get("ontology_name") or ""),
                "display_name": str(ontology.get("display_name") or ""),
            },
            "count": len(datasources),
            "datasources": datasources,
            "usage": usage,
        }
    )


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
    ontology = await _ontology_scope(ctx)
    context = await _datasource_context_for_scope(ctx, datasource_id, ontology)
    action_payload: dict[str, Any] = {"sql": sql, "member_datasource_ids": member_datasource_ids}
    try:
        await apply_member_scope(context, action_payload)
        result = await execute_readonly_sql(
            sql=str(action_payload.get("sql") or ""),
            member_datasource_ids=action_payload.get("member_datasource_ids"),
            context=context,
        )
    except ToolError:
        raise
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        logger.exception("MCP 工具执行失败: action=execute_sql datasource_id=%s", context.datasource_id)
        raise ToolError("execute_sql 执行失败，请稍后重试") from exc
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


# ---------------- 本体对象目录 ----------------


async def _load_ontology_labels() -> dict[int, dict[str, str]]:
    """补充对象类型所在本体名称；名称查询失败不阻断对象目录读取。"""
    try:
        ontologies = await ontology_service.list_ontologies_async()
    except Exception as exc:
        logger.warning("MCP 目录加载本体名称失败，继续返回对象类型目录: %s", exc)
        return {}
    labels: dict[int, dict[str, str]] = {}
    for item in ontologies or []:
        if not isinstance(item, dict):
            continue
        ontology_id = int(item.get("id") or 0)
        if ontology_id:
            labels[ontology_id] = {
                "ontology_name": str(item.get("ontology_name") or "").strip(),
                "display_name": str(item.get("display_name") or "").strip(),
            }
    return labels


async def _load_ontology_catalog(
    ctx: Context, datasource_id: str
) -> tuple[QueryActionContext, dict[str, Any], dict[int, dict[str, str]]]:
    """校验本体/数据源组权限并装载当前本体目录。"""
    ontology = await _ontology_scope(ctx)
    context = await _datasource_context_for_scope(ctx, datasource_id, ontology)
    try:
        bundle = await load_domain_ontology_bundle_async(context.normalized_datasource_id)
    except Exception as exc:
        logger.exception("MCP 目录加载本体失败: datasource_id=%s", context.datasource_id)
        raise ToolError("加载本体目录失败，请稍后重试") from exc
    bundle = filter_bundle_by_ontology(bundle, int(ontology["id"]))
    return context, bundle, await _load_ontology_labels()


async def ontology_list_object_types(ctx: Context, datasource_id: str) -> str:
    """List active ontology object types available for the given datasource group."""
    context, bundle, labels = await _load_ontology_catalog(ctx, datasource_id)
    try:
        report = build_object_type_list_report(bundle, ontology_labels=labels)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    report["datasource_id"] = context.normalized_datasource_id
    report["usage"] = (
        "先按用户问题从 object_types 选择对象类型，再用 "
        'mcp_ontology_catalog(operation="describe_object_type") 查看属性、关系和物理绑定，'
        "最后通过 mcp_ontology_datasource / mcp_ontology_query_dsl / "
        "mcp_ontology_object_detail / mcp_ontology_query_sql 取数。"
    )
    return json_text(report)


async def ontology_describe_object_type(ctx: Context, datasource_id: str, object_type: str) -> str:
    """Describe one active ontology object type with properties, relations and source binding."""
    context, bundle, labels = await _load_ontology_catalog(ctx, datasource_id)
    try:
        report = build_object_type_detail_report(bundle, object_type, ontology_labels=labels)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    report["datasource_id"] = context.normalized_datasource_id
    report["usage"] = (
        "查询对象时 property 必须使用 properties[].property 的 API 名；"
        "member_datasource_ids 只能来自 mcp_ontology_datasource(datasource_id=...) 的返回清单，"
        "physical_columns 与 column_mappings 用于 mcp_ontology_query_sql 的字段确认。"
    )
    return json_text(report)


async def ontology_list_relations(ctx: Context, datasource_id: str) -> str:
    """List all relations of the current ontology in the current datasource group."""
    context, bundle, _labels = await _load_ontology_catalog(ctx, datasource_id)
    try:
        report = build_relation_list_report(bundle)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    report["datasource_id"] = context.normalized_datasource_id
    report["usage"] = (
        "用 relations[].relation_type_name 作为关系名；需要对象端定义时用 "
        'mcp_ontology_catalog(operation="describe_object_type", datasource_id=..., object_type=...)。'
    )
    return json_text(report)


CatalogOperation = Literal[
    "list_object_types",
    "describe_object_type",
    "list_relations",
]


async def ontology_catalog(
    ctx: Context,
    operation: CatalogOperation,
    datasource_id: str | None = None,
    object_type: str | None = None,
) -> str:
    """按 operation 读取本体对象类型、对象结构与关系清单。"""
    normalized_datasource = str(datasource_id or "").strip()
    if operation == "list_object_types":
        if not normalized_datasource:
            raise ToolError("operation=list_object_types 需要 datasource_id")
        return await ontology_list_object_types(ctx, normalized_datasource)
    if operation == "describe_object_type":
        if not normalized_datasource or not str(object_type or "").strip():
            raise ToolError("operation=describe_object_type 需要 datasource_id 和 object_type")
        return await ontology_describe_object_type(ctx, normalized_datasource, str(object_type or "").strip())
    if operation == "list_relations":
        if not normalized_datasource:
            raise ToolError("operation=list_relations 需要 datasource_id")
        return await ontology_list_relations(ctx, normalized_datasource)
    raise ToolError(f"不支持的目录 operation: {operation}")


# ---------------- 数据源发现 ----------------


async def _authorized_scope_datasources(ctx: Context, ontology: dict[str, Any]) -> list[dict[str, Any]]:
    """当前本体对象绑定涉及、且当前用户有机构权限的数据源组（含组元信息）。"""
    caller = _require_caller(ctx)
    group_ids = await _ontology_group_ids(ontology)
    manager = get_datasource_manager()
    datasources = await manager.get_authorized_datasources_async(
        include_tables=False,
        user_id=caller.user_id,
        username=caller.user_name or None,
    )
    entries = []
    for datasource in datasources:
        datasource_id = str(datasource.get("group_id") or datasource.get("id") or "").strip()
        if not datasource_id or datasource_id not in group_ids:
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
    return entries


# ---------------- server 装配 ----------------


def _new_server(title: str, audience: str) -> MCPServer:
    auth_settings, token_verifier = build_bearer_auth(audience)
    return MCPServer(title, version="0.1.0", auth=auth_settings, token_verifier=token_verifier)


def _build_ontology_server() -> MCPServer:
    mcp = _new_server("ChatData Ontology Query Server", "ontology")
    mcp.tool(name="mcp_ontology_catalog")(ontology_catalog)
    mcp.tool(name="mcp_ontology_datasource")(ontology_datasource)
    mcp.tool(name="mcp_ontology_query_dsl")(ontology_query_dsl)
    mcp.tool(name="mcp_ontology_query_sql")(ontology_query_sql)
    mcp.tool(name="mcp_ontology_object_detail")(ontology_object_detail)
    mcp.tool(name="mcp_ontology_help")(ontology_help)
    return mcp


_BUILDERS = {
    "ontology": _build_ontology_server,
}


def build_server(name: str) -> MCPServer:
    builder = _BUILDERS.get(str(name or "").strip().lower())
    if builder is None:
        raise RuntimeError(f"未知 MCP server: {name}; 可选: {', '.join(sorted(_BUILDERS))}")
    return builder()


__all__ = [
    "build_server",
    "ontology_catalog",
    "ontology_datasource",
    "ontology_describe_object_type",
    "ontology_help",
    "ontology_list_object_types",
    "ontology_list_relations",
    "ontology_object_detail",
    "ontology_query_dsl",
    "ontology_query_sql",
]
