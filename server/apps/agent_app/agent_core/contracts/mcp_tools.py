"""MCP 控制工具名称契约与实体工具识别口径。"""

from collections.abc import Iterable, Mapping
from typing import Any

MCP_TOOL_LOAD_TOOL_NAME = "mcp_tool_load"
MCP_TOOL_CALL_TOOL_NAME = "mcp_tool_call"
MCP_RESERVED_TOOL_NAMES = frozenset({MCP_TOOL_LOAD_TOOL_NAME, MCP_TOOL_CALL_TOOL_NAME})


def _tool_name(tool: Any) -> str:
    return str(getattr(tool, "name", "") or "")


def is_mcp_entity_tool(tool: Any) -> bool:
    """判断工具是否为 MCP 实体工具；只认显式 metadata origin，不按名称猜测。"""
    name = _tool_name(tool)
    if not name or name in MCP_RESERVED_TOOL_NAMES:
        return False
    metadata = getattr(tool, "metadata", None)
    return isinstance(metadata, Mapping) and metadata.get("origin") == "mcp"


def mcp_entity_tool_names(tools: Iterable[Any]) -> frozenset[str]:
    """返回工具集中的 MCP 实体工具名（不含 load/call 控制网关）。"""
    return frozenset(_tool_name(tool) for tool in tools if is_mcp_entity_tool(tool))


__all__ = [
    "MCP_RESERVED_TOOL_NAMES",
    "MCP_TOOL_CALL_TOOL_NAME",
    "MCP_TOOL_LOAD_TOOL_NAME",
    "is_mcp_entity_tool",
    "mcp_entity_tool_names",
]
