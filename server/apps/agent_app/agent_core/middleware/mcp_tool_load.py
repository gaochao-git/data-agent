"""MCP 工具按需加载中间件：两级加载的请求侧执行点。

与 ``agent_app/agent_core/mcp/catalog.py`` 的分工：目录与加载工具在那边，本模块负责把
"加载"落到 agent 运行环路上：

- ``awrap_tool_call``：拦截 ``mcp_tool_load`` 的执行结果，把命中工具名
  并入 state 的 ``loaded_tool_names``（会话累积、随 checkpoint 持久）。
- ``awrap_model_call``：按需加载模式下从每次模型请求的 ``tools`` 中移除全部
  MCP 实体工具，只保留内置工具与 ``mcp_tool_load`` / ``mcp_tool_call`` 两个网关；
  实体工具仍注册在 ToolNode 中，供 ``mcp_tool_call`` 代理执行。

工具执行查找基于 create_agent 时的全量注册（``ToolNode.tools_by_name``），
与本模块的请求级过滤无关；因此模型"先加载、后调用"链路无需额外注册。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelCallResult, ModelRequest, ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from utils.logger import get_logger

from ..agent_state import merge_loaded_tool_names
from ..mcp.catalog import MCP_TOOL_CALL_TOOL_NAME, MCP_TOOL_LOAD_TOOL_NAME, parse_mcp_load_query_names
from .tool_result import TOOL_RESULT_OFFLOADED_MARKER

logger = get_logger(__name__)


def _tool_name(tool: Any) -> str:
    return str(getattr(tool, "name", "") or "")


def _is_mcp_tool_name(name: str) -> bool:
    return name.startswith("mcp_") and name not in {MCP_TOOL_LOAD_TOOL_NAME, MCP_TOOL_CALL_TOOL_NAME}


def _is_mcp_tool(tool: Any) -> bool:
    return _is_mcp_tool_name(_tool_name(tool))


def model_visible_tools(tools: Iterable[Any], *, load_active: bool) -> list[Any]:
    """返回模型实际可见的工具：按需加载模式下隐藏 MCP 实体工具，保留控制网关。"""
    tool_list = list(tools)
    if not load_active:
        return tool_list
    return [tool for tool in tool_list if not _is_mcp_tool(tool)]


def mcp_entity_tool_names(tools: Iterable[Any]) -> frozenset[str]:
    """返回工具集中的 MCP 实体工具名（不含 load/call 控制网关）。"""
    names: set[str] = set()
    for tool in tools:
        name = _tool_name(tool)
        if _is_mcp_tool_name(name):
            names.add(name)
    return frozenset(names)


def _parse_load_payload(content: Any) -> dict[str, Any] | None:
    if not isinstance(content, str):
        return None
    try:
        payload = json.loads(content)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _names_from_load_content(content: Any) -> list[str]:
    """解析 mcp_tool_load 消息的 JSON 内容，返回命中工具名列表（结构非法返回空）。"""
    payload = _parse_load_payload(content)
    if payload is None:
        return []
    return [str(item["name"]) for item in payload.get("results") or [] if isinstance(item, dict) and item.get("name")]


def _is_offloaded_result_content(content: Any) -> bool:
    """仅结果为成功外置信封时允许按 query 恢复；截断/普通文本不恢复。"""
    return isinstance(content, str) and content.lstrip().startswith(TOOL_RESULT_OFFLOADED_MARKER)


class MCPToolLoadMiddleware(AgentMiddleware):
    """按需加载模式下隐藏每轮模型请求的 MCP 实体工具，并维护代理调用的加载门禁。"""

    def __init__(self, *, load_active: bool, allowed_names: Iterable[str] = ()) -> None:
        self.load_active = bool(load_active)
        self._allowed_names = frozenset(allowed_names)

    # ---- model request 过滤 ----

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelCallResult]
    ) -> ModelCallResult:
        return handler(self._filter_request(request))

    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelCallResult]]
    ) -> ModelCallResult:
        return await handler(self._filter_request(request))

    def _filter_request(self, request: ModelRequest) -> ModelRequest:
        if not self.load_active:
            return request
        tools = list(getattr(request, "tools", None) or [])
        visible_tools = model_visible_tools(tools, load_active=True)
        if len(visible_tools) == len(tools):
            return request
        # 代理模式：所有目标 MCP 工具 schema 都不进入 tools。
        logger.info(
            "[mcp_tool_load] 请求工具过滤: total=%d mcp=%d exposed=0",
            len(tools),
            len(tools) - len(visible_tools),
        )
        return request.override(tools=visible_tools)

    # ---- 加载结果捕获 ----

    def _reject_direct_target(self, request: Any) -> ToolMessage | None:
        if not self.load_active:
            return None
        tool_call = getattr(request, "tool_call", None)
        if not isinstance(tool_call, dict):
            return None
        tool_name = str(tool_call.get("name") or "")
        if not _is_mcp_tool_name(tool_name):
            return None
        return ToolMessage(
            content=json.dumps(
                {"success": False, "error": f"{tool_name} 必须通过 mcp_tool_call 代理调用"},
                ensure_ascii=False,
            ),
            name=tool_name,
            tool_call_id=str(tool_call.get("id") or ""),
            status="error",
        )

    def wrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]]
    ) -> ToolMessage | Command[Any]:
        rejected = self._reject_direct_target(request)
        if rejected is not None:
            return rejected
        if not self._is_load_request(request):
            return handler(request)
        result = handler(request)
        return self._capture_load(result, fallback_names=self._query_names(request))

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        rejected = self._reject_direct_target(request)
        if rejected is not None:
            return rejected
        if not self._is_load_request(request):
            return await handler(request)
        result = await handler(request)
        return self._capture_load(result, fallback_names=self._query_names(request))

    def _is_load_request(self, request: Any) -> bool:
        tool_call = getattr(request, "tool_call", None)
        return isinstance(tool_call, dict) and str(tool_call.get("name") or "") == MCP_TOOL_LOAD_TOOL_NAME

    def _query_names(self, request: Any) -> list[str]:
        tool_call = getattr(request, "tool_call", None)
        if not isinstance(tool_call, dict):
            return []
        args = tool_call.get("args")
        if not isinstance(args, dict):
            return []
        return parse_mcp_load_query_names(args.get("query"))

    def _filter_allowed_names(self, names: list[str]) -> list[str]:
        return [name for name in names if name in self._allowed_names]

    def _capture_load(self, result: Any, *, fallback_names: list[str] | None = None) -> Any:
        """把加载命中的工具名并入 state；解析失败原样返回不阻断链路。"""
        names = self._filter_allowed_names(_names_from_tool_result(result))
        message = _load_result_message(result)
        if (
            not names
            and fallback_names
            and message is not None
            and message.status != "error"
            and _is_offloaded_result_content(message.content)
        ):
            names = merge_loaded_tool_names(None, self._filter_allowed_names(fallback_names))
        if not names:
            return result
        if isinstance(result, Command):
            update = dict(result.update or {})
            update["loaded_tool_names"] = merge_loaded_tool_names(update.get("loaded_tool_names"), names)
            return Command(update=update, goto=result.goto, resume=result.resume)
        if isinstance(result, ToolMessage):
            logger.info("[mcp_tool_load] 加载工具: %s", names)
            return Command(
                update={
                    "messages": [result],
                    "loaded_tool_names": names,
                }
            )
        return result


def _load_result_message(result: Any) -> ToolMessage | None:
    """提取加载结果里的 ToolMessage；Command 取 update 中的首条消息。"""
    message = result
    if isinstance(result, Command):
        messages = (result.update or {}).get("messages")
        if isinstance(messages, list) and messages and isinstance(messages[0], ToolMessage):
            message = messages[0]
        else:
            return None
    return message if isinstance(message, ToolMessage) else None


def _names_from_tool_result(result: Any) -> list[str]:
    """从加载工具的 ToolMessage 内容解析命中的完整工具名列表。"""
    message = _load_result_message(result)
    if message is None or message.status == "error":
        return []
    return merge_loaded_tool_names(None, _names_from_load_content(message.content))


__all__ = ["MCPToolLoadMiddleware", "mcp_entity_tool_names", "model_visible_tools"]
