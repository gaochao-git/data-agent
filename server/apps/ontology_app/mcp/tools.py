"""本体 MCP 工具实现：直接调用 ontology_app 本地服务，不走内部 HTTP。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from apps.ontology_app.schema import validate_ontology_query_action_payload
from apps.ontology_app.services.datasource.manager import get_datasource_manager
from apps.ontology_app.services.ontology import ontology_service
from apps.ontology_app.services.ontology.modeling_import_schema import (
    MAX_OBJECT_FILES,
    ModelingImportError,
    OntologyModelingDocument,
    parse_modeling_document,
)
from apps.ontology_app.services.ontology.query_actions import dispatch_ontology_query
from apps.ontology_app.services.ontology.query_mode import load_domain_ontology_bundle_async
from apps.ontology_app.services.query.access import apply_member_scope, build_query_action_context
from apps.ontology_app.services.query.execution import execute_readonly_sql
from utils.execution_target import source_type_to_dialect
from utils.logger import get_logger
from utils.query_contract import QueryActionContext
from utils.storage_paths import assert_workspace_root, find_conversation_thread_dir

from .auth import build_bearer_auth
from .caller import CallerContext, read_caller_context
from .catalog import build_object_type_detail_report, build_object_type_list_report
from .result import json_text, query_result, tool_result

logger = get_logger(__name__)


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


# ---------------- 本体查询 ----------------


async def _ontology_query(
    ctx: Context,
    *,
    datasource_id: str,
    operation: str,
    params: dict[str, Any] | None = None,
) -> str:
    context = await _require_datasource_access(ctx, datasource_id)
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
    return tool_result({"payload": outcome.payload, "query_mode": outcome.query_mode})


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
    context = await _require_datasource_access(ctx, datasource_id)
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
    """校验数据源组权限并装载当前业务域的活跃本体目录。"""
    context = await _require_datasource_access(ctx, datasource_id)
    try:
        bundle = await load_domain_ontology_bundle_async(context.normalized_datasource_id)
    except Exception as exc:
        logger.exception("MCP 目录加载本体失败: datasource_id=%s", context.datasource_id)
        raise ToolError("加载本体目录失败，请稍后重试") from exc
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
        "mcp_ontology_describe_object_type 查看属性、关系和物理绑定，"
        "最后通过 mcp_ontology_list_targets / mcp_ontology_query_dsl / "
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
        "member_datasource_ids 只能来自 mcp_ontology_list_targets 的返回清单，"
        "physical_columns 与 column_mappings 用于 mcp_ontology_query_sql 的字段确认。"
    )
    return json_text(report)


# ---------------- 本体建模包校验 ----------------


def _modeling_bundle_summary(document: OntologyModelingDocument) -> dict[str, Any]:
    """建模包只描述业务本体：数据源组、物理表与列映射由平台映射入口单独维护。"""
    return {
        "ontology_name": document.ontology.ontology_name,
        "object_count": len(document.objects),
        "relation_count": len(document.relations),
    }


# 会话虚拟路径前缀与 agent_app 的 workspace_path_policy 同一字面值；ontology_app 生产代码
# 不得反向依赖 agent_app（边界测试守护），因此这里镜像常量而不是 import。
_USER_DATA_VIRTUAL_ROOT = "/mnt/user-data"
_MODELING_BUNDLE_MAIN_FILE = "main.yaml"
_MODELING_BUNDLE_SUFFIXES = (".yaml", ".yml")
# 建模包只可能由智能体写在产物区；uploads 是用户上传的只读区，不属于建模产物。
_MODELING_BUNDLE_ALLOWED_ROOTS = ("outputs", "workspace")
# 单文件 / 合计字节上限：与 HTTP 导入的 40MB 请求体上限同口径，避免把超大文件读进内存。
_MODELING_BUNDLE_MAX_FILE_BYTES = 8 * 1024 * 1024
_MODELING_BUNDLE_MAX_TOTAL_BYTES = 40 * 1024 * 1024


def _parse_modeling_bundle_dir(bundle_dir: str) -> tuple[str, str]:
    """把虚拟目录拆成（user-data 一级目录, 包相对路径）；越界与裸别名一律拒绝。"""
    raw = str(bundle_dir or "").strip()
    prefix = f"{_USER_DATA_VIRTUAL_ROOT}/"
    if not raw:
        raise ToolError(f"bundle_dir 不能为空，请传入建模包目录，例如 {prefix}outputs/my-ontology")
    if "\\" in raw or "\x00" in raw:
        raise ToolError("bundle_dir 不能包含反斜杠或空字节")
    if not raw.startswith(prefix):
        raise ToolError(f"bundle_dir 必须是 {_USER_DATA_VIRTUAL_ROOT}/ 开头的会话虚拟路径: {bundle_dir}")
    parts = raw[len(prefix) :].split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ToolError("bundle_dir 不能包含空段、'.' 或 '..'，也不能以斜杠结尾")
    kind, *rest = parts
    if kind not in _MODELING_BUNDLE_ALLOWED_ROOTS:
        raise ToolError(f"bundle_dir 只允许位于 {prefix}outputs 或 {prefix}workspace 下")
    if not rest:
        raise ToolError("bundle_dir 必须指向具体建模包目录，而不是 outputs/workspace 根目录")
    return kind, "/".join(rest)


def _resolve_modeling_bundle_root(ctx: Context, bundle_dir: str) -> Path:
    """虚拟目录 → 本会话 user-data 下的物理目录；会话归属只取已验签的 uid/cid。"""
    caller = _require_caller(ctx)
    if not caller.conversation_id:
        raise ToolError("缺少会话身份，无法定位建模包目录")
    kind, relative = _parse_modeling_bundle_dir(bundle_dir)
    thread_dir = find_conversation_thread_dir(caller.user_id, caller.conversation_id)
    if thread_dir is None:
        raise ToolError("当前会话工作区不存在，请先把建模包写入 /mnt/user-data/outputs/ 后再校验")
    try:
        user_data_root = assert_workspace_root(str(thread_dir / "user-data"), require_user_data_name=True)
    except ValueError as exc:
        raise ToolError(f"会话工作区路径非法，已拒绝读取: {exc}") from exc
    target = (user_data_root / kind / relative).resolve()
    if user_data_root not in target.parents:
        raise ToolError(f"bundle_dir 越界，禁止读取当前会话目录之外的路径: {bundle_dir}")
    if not target.is_dir():
        raise ToolError(f"建模包目录不存在: {bundle_dir}")
    return target


def _modeling_bundle_object_paths(bundle_root: Path) -> list[Path]:
    """列出包内对象文件；软链解析后仍须落在包目录内。"""
    paths: list[Path] = []
    for path in sorted(bundle_root.rglob("*")):
        if not path.is_file() or path.name == _MODELING_BUNDLE_MAIN_FILE:
            continue
        if path.suffix.lower() not in _MODELING_BUNDLE_SUFFIXES:
            continue
        if bundle_root not in path.resolve().parents:
            raise ToolError(f"建模包文件不能指向包目录之外: {path.name}")
        paths.append(path)
    if len(paths) > MAX_OBJECT_FILES:
        raise ToolError(f"建模包对象文件不能超过 {MAX_OBJECT_FILES} 个")
    return paths


def _read_modeling_bundle_file(path: Path) -> tuple[str, int]:
    """读取单个建模文件，返回（正文, 字节数）；单文件超限在这里先拒绝。"""
    try:
        size = path.stat().st_size
        if size > _MODELING_BUNDLE_MAX_FILE_BYTES:
            raise ToolError(f"建模文件 {path.name} 超过 {_MODELING_BUNDLE_MAX_FILE_BYTES // (1024 * 1024)}MB 上限")
        return path.read_text(encoding="utf-8"), size
    except OSError as exc:
        raise ToolError(f"读取建模文件失败: {path.name}") from exc
    except UnicodeDecodeError as exc:
        raise ToolError(f"建模文件不是 UTF-8 文本: {path.name}") from exc


def _read_modeling_bundle(bundle_root: Path) -> tuple[str, dict[str, str]]:
    """读取主文件与全部对象文件正文；文件数、单文件与合计大小都在这里收口。"""
    main_path = bundle_root / _MODELING_BUNDLE_MAIN_FILE
    if not main_path.is_file():
        raise ToolError(f"建模包缺少主文件 {_MODELING_BUNDLE_MAIN_FILE}: {bundle_root.name}")
    main_yaml, total_bytes = _read_modeling_bundle_file(main_path)
    files: dict[str, str] = {}
    for path in _modeling_bundle_object_paths(bundle_root):
        text, size = _read_modeling_bundle_file(path)
        total_bytes += size
        if total_bytes > _MODELING_BUNDLE_MAX_TOTAL_BYTES:
            raise ToolError(f"建模包文件合计超过 {_MODELING_BUNDLE_MAX_TOTAL_BYTES // (1024 * 1024)}MB 上限")
        files[path.relative_to(bundle_root).as_posix()] = text
    return main_yaml, files


async def ontology_modeling_validate_bundle(ctx: Context, bundle_dir: str) -> str:
    """Validate a chatdata.ontology-modeling bundle directory in the conversation workspace.

    `bundle_dir` is the session virtual directory that holds `main.yaml` plus the object
    YAML files referenced by `objects[].ref` (e.g. `/mnt/user-data/outputs/order-ontology`).
    The server reads those files itself, so file contents never travel through tool arguments.
    Only the business ontology is validated: datasource groups, physical tables and column
    mappings are configured separately in the platform.
    """
    bundle_root = _resolve_modeling_bundle_root(ctx, bundle_dir)
    main_yaml, object_files = _read_modeling_bundle(bundle_root)
    try:
        document = parse_modeling_document(main_yaml, object_files)
    except ModelingImportError as exc:
        return json_text({"status": "error", "valid": False, "errors": [str(exc)], "warnings": []})
    return json_text(
        {
            "status": "success",
            "valid": True,
            "errors": [],
            "warnings": [],
            "summary": _modeling_bundle_summary(document),
            "digest": document.content_digest(),
        }
    )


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


def _build_ontology_server() -> MCPServer:
    mcp = _new_server("ChatData Ontology Query Server", "ontology")
    mcp.tool(name="mcp_ontology_list_datasources")(list_datasources)
    mcp.tool(name="mcp_ontology_list_object_types")(ontology_list_object_types)
    mcp.tool(name="mcp_ontology_describe_object_type")(ontology_describe_object_type)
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


_BUILDERS = {
    "ontology": _build_ontology_server,
    "ontology-modeling": _build_ontology_modeling_server,
}


def build_server(name: str) -> MCPServer:
    builder = _BUILDERS.get(str(name or "").strip().lower())
    if builder is None:
        raise RuntimeError(f"未知 MCP server: {name}; 可选: {', '.join(sorted(_BUILDERS))}")
    return builder()


__all__ = [
    "build_server",
    "list_datasources",
    "ontology_describe_object_type",
    "ontology_help",
    "ontology_list_object_types",
    "ontology_list_targets",
    "ontology_modeling_validate_bundle",
    "ontology_object_detail",
    "ontology_query_dsl",
    "ontology_query_sql",
]
