#!/usr/bin/env python3
"""本体自动建模的物理数据库只读剖析 MCP Server。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

from adapters import (
    describe_table,
    execute_readonly_query,
    hard_max_rows,
    list_schemas,
    list_tables,
)
from config import (
    DatabaseConfig,
    load_database_config,
    server_settings,
)
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_auth import build_bearer_auth, validate_auth_configuration
from output import truncate_output
from request_context import CallerContext, read_caller_context

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

auth_settings, token_verifier = build_bearer_auth()
mcp = MCPServer(
    "Data Profiling Server",
    version="1.1.0",
    auth=auth_settings,
    token_verifier=token_verifier,
)

_ACTIONS: dict[str, dict[str, Any]] = {
    "list_schemas": {
        "description": "列出当前 MCP 唯一物理连接中只读账号可见的数据库",
        "payload": {},
        "example": {"action": "list_schemas"},
    },
    "list_tables": {
        "description": "列出当前 MCP 物理连接中指定数据库的表",
        "payload": {
            "database": {"type": "string", "required": False, "description": "数据库名；省略使用目标默认库"},
        },
        "example": {
            "action": "list_tables",
            "action_payload": {"database": "fxcjg_ai"},
        },
    },
    "describe_table": {
        "description": "读取当前 MCP 物理连接中物理表的字段、类型、注释、键与分区信息",
        "payload": {
            "table_name": {"type": "string", "required": True, "description": "表名，可传 table 或 database.table"},
            "database": {"type": "string", "required": False, "description": "数据库名；名称未限定库时使用"},
        },
        "example": {
            "action": "describe_table",
            "action_payload": {"table_name": "orders"},
        },
    },
    "execute_readonly_query": {
        "description": "在当前 MCP 物理连接中执行单条只读 SQL；支持 SELECT/WITH/SHOW/DESCRIBE/EXPLAIN",
        "payload": {
            "sql": {"type": "string", "required": True, "description": "单条只读 SQL"},
            "max_rows": {
                "type": "integer",
                "required": False,
                "description": f"最多返回行数，缺省按配置，硬上限 {hard_max_rows()}",
            },
            "timeout_seconds": {
                "type": "integer",
                "required": False,
                "description": "查询超时秒数；省略时 MySQL/Hive 分别使用各自默认配置",
            },
        },
        "example": {
            "action": "execute_readonly_query",
            "action_payload": {
                "sql": "SELECT status, COUNT(*) AS cnt FROM orders GROUP BY status",
                "max_rows": 100,
            },
        },
    },
}


def json_dumps(value: Any, **kwargs: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, **kwargs)


def _audit(ctx: Context, action: str) -> CallerContext:
    caller = read_caller_context(ctx)
    if not caller.user_id:
        raise ToolError("缺少可信调用者身份")
    logger.info(
        "tool=data_profiling action=%s user_id=%s user_name=%s issued_at=%s jti=%s",
        action,
        caller.user_id,
        caller.user_name,
        caller.issued_at,
        caller.jti,
    )
    return caller


def _output_limit_kb() -> int:
    raw = str(os.getenv("MCP_DATA_PROFILING_OUTPUT_LIMIT_KB") or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return 1024
    return value if value > 0 else 1024


def format_result(result: dict[str, Any]) -> str:
    text = json_dumps(result, indent=2)
    truncated = truncate_output(text, max_size_kb=_output_limit_kb())
    if not truncated["truncated"]:
        return text
    return f"{truncated['content']}\n\n{truncated['warning']}"


def _help_payload() -> dict[str, Any]:
    try:
        scope: dict[str, Any] = {
            "configured": True,
            **load_database_config().to_public_dict(),
        }
    except Exception as exc:  # noqa: BLE001 - help 需要把配置问题原样反馈给部署者
        scope = {"configured": False, "error": str(exc)}
    return {
        "tool": "data_profiling",
        "description": "只读分析当前 MCP 实例唯一配置的 MySQL/Hive 物理库",
        "scope": scope,
        "common": {
            "action_payload": {"type": "object", "description": "各 action 的独立参数"},
        },
        "actions": {
            name: {
                "description": spec["description"],
                "action_payload": spec["payload"],
                "example": spec["example"],
            }
            for name, spec in _ACTIONS.items()
        },
        "notes": [
            "一个 MCP 进程只连接一个物理库；连接地址和凭据只存在于 MCP 私有 .env。",
            "模型不传数据源组、target_id、成员、host、端口、账号或密码。",
            "scope.datasource_group_name 必须原样写入建模 YAML 顶层，供平台导入时联动。",
            "execute_readonly_query 可自由执行单条 SELECT/WITH/SHOW/DESCRIBE/EXPLAIN。",
            "目标库必须使用数据库只读账号；MCP 的 SQL 形态校验是第二层保护。",
        ],
    }


def _validate_payload(action: str, payload: Any) -> dict[str, Any]:
    spec = _ACTIONS.get(action)
    if spec is None:
        raise ValueError(f"不支持的 action: {action!r}")
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise ValueError(f"action {action!r} 的 action_payload 必须是对象")
    allowed = set(spec["payload"])
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ValueError(
            f"action {action!r} 的 action_payload 包含未知字段: {', '.join(unknown)}；"
            f"可用字段: {', '.join(sorted(allowed)) or '无'}"
        )
    missing = [
        name for name, field in spec["payload"].items() if field.get("required") and payload.get(name) in (None, "")
    ]
    if missing:
        raise ValueError(f"action {action!r} 缺少必填字段: {', '.join(missing)}")
    return dict(payload)


def _dispatch(
    action: str,
    *,
    payload: dict[str, Any],
    database: DatabaseConfig | None = None,
) -> dict[str, Any]:
    target = database or load_database_config()
    if action == "list_schemas":
        result = list_schemas(target)
    elif action == "list_tables":
        result = list_tables(target, database=str(payload.get("database") or ""))
    elif action == "describe_table":
        result = describe_table(
            target,
            table_name=str(payload.get("table_name") or ""),
            database=str(payload.get("database") or ""),
        )
    elif action == "execute_readonly_query":
        result = execute_readonly_query(
            target,
            sql=str(payload.get("sql") or ""),
            requested_max_rows=payload.get("max_rows"),
            requested_timeout_seconds=payload.get("timeout_seconds"),
        )
    else:
        raise ValueError(f"不支持的 action: {action!r}")
    result["datasource_group_name"] = target.datasource_group_name
    result["source_type"] = target.source_type
    result["database"] = target.database
    return result


def _error_result(action: str, exc: Exception) -> dict[str, Any]:
    spec = _ACTIONS.get(action)
    result: dict[str, Any] = {
        "status": "failed",
        "action": action,
        "error": str(exc),
    }
    if spec is not None:
        result["hint"] = "参数说明调用 action='help'；如提示连接配置缺失，请检查 MCP 私有 .env"
        result["action_help"] = {"description": spec["description"], "action_payload": spec["payload"]}
    else:
        result["hint"] = "先调用 action='help' 查看可用 action"
        result["available_actions"] = sorted(_ACTIONS)
    return result


@mcp.tool(name="mcp_ontology_profiling_data_profiling")
async def data_profiling(
    action: str,
    ctx: Context,
    action_payload: dict[str, Any] | None = None,
) -> str:
    """只读分析当前 MCP 实例唯一配置的 MySQL/Hive 物理库。先调用 action="help" 查看 scope 和参数；模型不传数据源组、target_id、成员、host、端口、账号或密码。核心流程：help 读取 scope.datasource_group_name → list_schemas / list_tables → describe_table → execute_readonly_query；SQL 每次一条，可自由聚合、关联、采样和校验。"""
    normalized_action = str(action or "").strip()
    _audit(ctx, normalized_action)
    if normalized_action == "help":
        return json_dumps({"status": "succeeded", "data": _help_payload()}, indent=2)
    try:
        payload = _validate_payload(normalized_action, action_payload)
        result = await asyncio.to_thread(
            _dispatch,
            normalized_action,
            payload=payload,
        )
    except Exception as exc:  # noqa: BLE001 - MCP 边界统一转成模型可读错误
        logger.warning("data_profiling action=%s failed: %s", normalized_action, exc)
        result = _error_result(normalized_action, exc)
    return format_result(result)


def main() -> None:
    validate_auth_configuration()
    host, port = server_settings()
    database = load_database_config()
    logger.info("Starting Data Profiling Server on %s:%s", host, port)
    logger.info(
        "Physical database configured: datasource_group=%s source_type=%s database=%s",
        database.datasource_group_name,
        database.source_type,
        database.database,
    )
    mcp.run(
        transport="streamable-http",
        host=host,
        port=port,
        streamable_http_path="/mcp",
    )


if __name__ == "__main__":
    main()
