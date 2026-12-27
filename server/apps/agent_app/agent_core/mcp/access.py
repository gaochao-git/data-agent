"""装配期冻结的 MCP 工具访问视图。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..contracts.mcp_tools import is_mcp_entity_tool, mcp_entity_tool_names


def _tool_name(tool: Any) -> str:
    return str(getattr(tool, "name", "") or "")


@dataclass(frozen=True)
class MCPAccessView:
    """一次装配的 MCP 实体工具名快照。"""

    entity_names: frozenset[str]

    @classmethod
    def from_tools(cls, tools: Iterable[Any]) -> MCPAccessView:
        return cls(entity_names=mcp_entity_tool_names(tools))

    def visible_tools(self, tools: Iterable[Any]) -> list[Any]:
        return [tool for tool in tools if _tool_name(tool) not in self.entity_names]

    def is_entity_name(self, name: str) -> bool:
        return name in self.entity_names


__all__ = ["MCPAccessView", "is_mcp_entity_tool"]
