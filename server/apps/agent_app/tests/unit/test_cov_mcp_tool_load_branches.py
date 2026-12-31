"""mcp_tool_load 残余分支补测：直调拒绝与兜底返回。"""

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage

from apps.agent_app.agent_core.middleware import mcp_tool_load as load_module
from apps.agent_app.agent_core.middleware.mcp_tool_load import MCPToolLoadMiddleware


def _request(tool_call=None):
    return SimpleNamespace(tool_call=tool_call)


def test_reject_direct_target_passthrough_when_load_inactive():
    middleware = MCPToolLoadMiddleware(load_active=False)

    assert middleware._reject_direct_target(_request({"name": "mcp_sales", "id": "c1"})) is None


def test_reject_direct_target_requires_mapping_tool_call():
    middleware = MCPToolLoadMiddleware(load_active=True, allowed_names={"mcp_sales"})

    assert middleware._reject_direct_target(_request(None)) is None


def test_reject_direct_target_ignores_builtin_tool_name():
    middleware = MCPToolLoadMiddleware(load_active=True, allowed_names={"mcp_sales"})

    assert middleware._reject_direct_target(_request({"name": "file_read", "id": "c1"})) is None


def test_wrap_tool_call_rejects_direct_mcp_target_without_invoking_handler():
    middleware = MCPToolLoadMiddleware(load_active=True, allowed_names={"mcp_sales"})
    called = []
    request = _request({"name": "mcp_sales", "id": "call-1"})

    result = middleware.wrap_tool_call(request, lambda _req: called.append(True))

    assert called == []
    assert isinstance(result, ToolMessage)
    assert result.status == "error"
    assert result.tool_call_id == "call-1"
    payload = json.loads(result.content)
    assert payload["success"] is False
    assert "mcp_tool_call" in payload["error"]


@pytest.mark.asyncio
async def test_awrap_tool_call_rejects_direct_mcp_target_without_invoking_handler():
    middleware = MCPToolLoadMiddleware(load_active=True, allowed_names={"mcp_sales"})
    called = []

    async def handler(_req):
        called.append(True)
        return ToolMessage(content="ok", tool_call_id="call-2")

    result = await middleware.awrap_tool_call(
        _request({"name": "mcp_sales", "id": "call-2"}),
        handler,
    )

    assert called == []
    assert isinstance(result, ToolMessage)
    assert result.status == "error"


def test_capture_load_returns_original_result_when_not_command_or_tool_message(monkeypatch):
    monkeypatch.setattr(load_module, "_names_from_tool_result", lambda _result: ["mcp_sales"])
    middleware = MCPToolLoadMiddleware(load_active=True, allowed_names={"mcp_sales"})
    plain = "plain-result"

    assert middleware._capture_load(plain) is plain
