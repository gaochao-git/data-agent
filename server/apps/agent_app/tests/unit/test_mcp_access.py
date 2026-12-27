"""MCPAccessView 分类与装配期视图消费单测。"""

from types import SimpleNamespace

from apps.agent_app.agent_core.mcp.access import MCPAccessView, is_mcp_entity_tool
from apps.agent_app.agent_core.middleware.mcp_tool_load import MCPToolLoadMiddleware


def _tool(name: str, **metadata):
    return SimpleNamespace(name=name, metadata=metadata) if metadata else SimpleNamespace(name=name)


def test_mcp_access_view_requires_explicit_metadata_origin():
    tools = [
        _tool("mcp_builtin", origin="builtin"),
        _tool("search", origin="mcp"),
        _tool("mcp_legacy"),
        _tool("mcp_tool_load"),
        _tool("mcp_tool_call", origin="mcp"),
        _tool("file_read"),
        _tool(""),
    ]

    view = MCPAccessView.from_tools(tools)

    assert view.entity_names == frozenset({"search"})
    assert [tool.name for tool in view.visible_tools(tools)] == [
        "mcp_builtin",
        "mcp_legacy",
        "mcp_tool_load",
        "mcp_tool_call",
        "file_read",
        "",
    ]
    assert is_mcp_entity_tool(tools[1]) is True
    assert is_mcp_entity_tool(tools[2]) is False
    assert is_mcp_entity_tool(tools[0]) is False


def test_mcp_tool_load_middleware_uses_assembly_view_for_filter_and_direct_reject():
    tools = [
        _tool("mcp_builtin", origin="builtin"),
        _tool("search", origin="mcp"),
        _tool("mcp_tool_load"),
        _tool("mcp_tool_call"),
    ]
    view = MCPAccessView.from_tools(tools)
    middleware = MCPToolLoadMiddleware(load_active=True, access_view=view)

    filtered = middleware._filter_request(SimpleNamespace(tools=tools, override=lambda **kwargs: kwargs))

    assert middleware._allowed_names == frozenset({"search"})
    assert [tool.name for tool in filtered["tools"]] == [
        "mcp_builtin",
        "mcp_tool_load",
        "mcp_tool_call",
    ]
    assert (
        middleware._reject_direct_target(SimpleNamespace(tool_call={"name": "search", "id": "call-1"})).status
        == "error"
    )
    assert middleware._reject_direct_target(SimpleNamespace(tool_call={"name": "mcp_builtin", "id": "call-2"})) is None
