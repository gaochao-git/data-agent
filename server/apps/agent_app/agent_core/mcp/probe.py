"""MCP server 工具探测：管理页“连接一次并列出工具”的实现。"""

from __future__ import annotations

import asyncio
import re
import ssl
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

from mcp.shared.exceptions import MCPError

from utils.logger import get_logger

from ..contracts.mcp_identity import McpIdentityPort
from .manager import authorize_mcp_server_config, open_mcp_session

logger = get_logger(__name__)

DEFAULT_PROBE_TIMEOUT_SECONDS = 10.0
_ARGS_SECTION_PATTERN = re.compile(r"\n?Args:\s*\n?", re.IGNORECASE)


def _iter_exception_tree(error: BaseException) -> Iterator[BaseException]:
    """展开 ExceptionGroup 与异常链，找到真正导致探测失败的底层异常。"""
    pending = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)


def _describe_mcp_error(error: MCPError) -> str:
    code = getattr(error, "code", None)
    if code == -32603:
        return (
            "MCP server 返回错误（-32603）。请核对插件 plugin.json 的 mcp_servers[].id 是否与 "
            "server 的 MCP_IDENTITY_AUDIENCE 一致，并确认 server 的 JWT 公钥与当前 ChatData 签发私钥匹配；"
            "也请确认 server 支持当前 MCP 协议。"
        )
    message = str(getattr(error, "message", "") or error)
    return f"MCP server 返回错误（code={code}）：{message}"


def _describe_probe_exception(current: BaseException, host: str) -> str | None:
    if isinstance(current, ssl.SSLCertVerificationError):
        return (
            f"HTTPS 证书校验失败：{host} 的证书不受信任或主机名不匹配。"
            "请检查服务器证书链（必要时把根 CA 加入信任链）；仅自签调试时可在插件 plugin.json 的 "
            "mcp_servers[] 条目设置 tls_verify:false。"
        )
    if isinstance(current, MCPError):
        return _describe_mcp_error(current)
    if isinstance(current, TimeoutError):
        return f"连接或探测 MCP server 超时（{host}），请检查网络或 server 响应。"
    response = getattr(current, "response", None)
    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int) and status_code in (401, 403):
        return (
            f"MCP server 鉴权失败（HTTP {status_code}）。请核对 plugin.json 的 mcp_servers[].id 与 "
            "server 的 MCP_IDENTITY_AUDIENCE 是否一致，并确认 JWT 公钥匹配。"
        )
    return None


def describe_mcp_probe_error(error: BaseException, config: Any = None) -> str:
    """把连接 MCP server 的异常归为可操作的文案（不向用户暴露 traceback 或内部栈）。"""
    chain = list(_iter_exception_tree(error))
    url = str(getattr(config, "url", "") or "")
    host = urlsplit(url).hostname or "目标主机"

    for current in chain:
        description = _describe_probe_exception(current, host)
        if description:
            return description

    if any(isinstance(current, OSError) for current in chain):
        return (
            f"连接 MCP server 失败（{host}）：请确认 plugin.json 的 mcp_servers[].url 正确、server 已启动、网络可达。"
        )
    return "连接 MCP server 失败，请检查地址、认证和网络后重试"


def _clean_tool_description(description: Any) -> str:
    """去掉 FastMCP 拼进 description 的 Args 段，参数改由 inputSchema 结构化展示。"""
    text = str(description or "").strip()
    return _ARGS_SECTION_PATTERN.split(text, maxsplit=1)[0].strip()


def _format_tool_parameters(input_schema: Any) -> list[dict[str, Any]]:
    """把工具 inputSchema 转成前端可渲染的参数摘要。"""
    schema = input_schema if isinstance(input_schema, dict) else {}
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return []
    required = set(schema.get("required") or []) if isinstance(schema.get("required"), list) else set()
    parameters: list[dict[str, Any]] = []
    for name, prop in properties.items():
        prop = prop if isinstance(prop, dict) else {}
        parameters.append(
            {
                "name": str(name),
                "type": str(prop.get("type") or "any"),
                "description": str(prop.get("description") or ""),
                "required": name in required,
            }
        )
    return parameters


async def probe_mcp_server_tools(
    config: Any,
    *,
    user_id: str,
    user_name: str = "",
    project_id: str = "",
    conversation_id: str = "",
    timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS,
    identity_provider: McpIdentityPort | None = None,
    include_input_schema: bool = False,
) -> list[dict[str, Any]]:
    """签发本次探测 JWT 后连接 MCP server，返回格式化的工具摘要。"""
    effective_config, _issued = authorize_mcp_server_config(
        config,
        user_id=user_id,
        user_name=user_name,
        project_id=project_id,
        conversation_id=conversation_id,
        identity_provider=identity_provider,
    )
    async with open_mcp_session(effective_config) as client:
        result = await asyncio.wait_for(client.list_tools(), timeout=timeout_seconds)
    tools: list[dict[str, Any]] = []
    for tool in list(getattr(result, "tools", None) or []):
        input_schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None)
        item: dict[str, Any] = {
            "name": str(getattr(tool, "name", "") or ""),
            "description": _clean_tool_description(getattr(tool, "description", None)),
            "parameters": _format_tool_parameters(input_schema),
        }
        if include_input_schema:
            # 管理端摘要默认不返回原始 schema；探测校验复用运行时工具级准入时才需要。
            item["input_schema"] = input_schema
        tools.append(item)
    return tools


__all__ = ["DEFAULT_PROBE_TIMEOUT_SECONDS", "describe_mcp_probe_error", "probe_mcp_server_tools"]
