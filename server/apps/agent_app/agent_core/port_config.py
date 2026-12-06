"""Harness Port 的唯一装配入口。

各实现模块不再在 import 时注册全局 Port；由 composition root 显式调用本函数
完成绑定，避免隐式 import 副作用和注册顺序依赖。重复调用是幂等的。
"""

from __future__ import annotations

_configured = False


def configure_default_harness_ports() -> None:
    """把默认实现注册到 contracts 端口；由 agent 装配入口调用一次。"""
    global _configured
    if _configured:
        return

    from utils.tool_display import register_tool_display_provider

    from .contracts.mcp_display import register_mcp_display_name_provider
    from .contracts.workspace_preview import register_workspace_preview_source
    from .mcp.manager import get_mcp_tool_display_name
    from .tools.registry import tool_display_names
    from .workspace.skill_office_preview import WorkspacePreviewRenderer

    register_workspace_preview_source(WorkspacePreviewRenderer())
    register_mcp_display_name_provider(get_mcp_tool_display_name)
    register_tool_display_provider(tool_display_names)
    _configured = True


__all__ = ["configure_default_harness_ports"]
