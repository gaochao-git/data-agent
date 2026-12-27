"""``agent_app/agent_core/middleware/mcp_tool_load`` 单测：加载纯函数与过滤/捕获分支。"""

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from apps.agent_app.agent_core.mcp.catalog import MCP_TOOL_LOAD_TOOL_NAME
from apps.agent_app.agent_core.middleware.mcp_tool_load import (
    MCPToolLoadMiddleware,
    _names_from_load_content,
    mcp_entity_tool_names,
    model_visible_tools,
)
from apps.agent_app.agent_core.middleware.tool_result import TOOL_RESULT_OFFLOADED_MARKER


def _tool(name: str):
    return SimpleNamespace(name=name)


def _load_content(names: list[str]) -> str:
    return json.dumps({"results": [{"name": name} for name in names]})


def _load_tool_message(content: str, *, status: str = "success") -> ToolMessage:
    return ToolMessage(content=content, name=MCP_TOOL_LOAD_TOOL_NAME, tool_call_id="call-1", status=status)


class _FakeRequest:
    """带 override 的假 ModelRequest。"""

    def __init__(self, *, tools=None, state=None, messages=None, tool_call=None):
        self.tools = tools
        self.state = state
        self.messages = messages
        self.tool_call = tool_call
        self.overridden = None

    def override(self, **kwargs):
        self.overridden = kwargs
        return self


# ---- 纯函数：_names_from_load_content ----


def test_names_from_load_content_rejects_non_string():
    assert _names_from_load_content(None) == []
    assert _names_from_load_content(b"bytes") == []


def test_names_from_load_content_rejects_invalid_json():
    assert _names_from_load_content("not-json") == []


def test_names_from_load_content_rejects_non_dict_payload():
    assert _names_from_load_content(json.dumps([1, 2, 3])) == []


def test_names_from_load_content_extracts_names_and_skips_invalid_items():
    payload = json.dumps({"results": [{"name": "mcp_a"}, {"no_name": 1}, "junk", {"name": ""}]})
    assert _names_from_load_content(payload) == ["mcp_a"]


# ---- _filter_request：load_active / 无 MCP 工具 / 全部已加载 / 过滤 ----


def _middleware(load_active=True, allowed_names=()):
    return MCPToolLoadMiddleware(load_active=load_active, allowed_names=allowed_names)


def test_filter_request_passthrough_when_load_inactive():
    request = _FakeRequest(tools=[_tool("mcp_secret")])
    result = _middleware(load_active=False)._filter_request(request)
    assert result is request


def test_filter_request_passthrough_without_mcp_tools():
    request = _FakeRequest(tools=[_tool("file_read")])
    result = _middleware()._filter_request(request)
    assert result is request


def test_filter_request_does_not_expose_previously_loaded_tools():
    request = _FakeRequest(
        tools=[_tool("mcp_known"), _tool("file_read")],
        state={"mcp_run_loaded_tool_names": ["mcp_known"]},
    )
    result = _middleware()._filter_request(request)
    assert result.overridden is not None
    assert [tool.name for tool in result.overridden["tools"]] == ["file_read"]


def test_filter_request_hides_all_mcp_tools():
    request = _FakeRequest(
        tools=[_tool("mcp_known"), _tool("mcp_hidden"), _tool("file_read")],
        state={"mcp_run_loaded_tool_names": ["mcp_known"]},
    )
    result = _middleware()._filter_request(request)
    assert result.overridden is not None
    names = [tool.name for tool in result.overridden["tools"]]
    assert names == ["file_read"]


def test_filter_request_keeps_always_mounted_without_state():
    request = _FakeRequest(tools=[_tool("mcp_always"), _tool("mcp_hidden"), _tool("file_read")])
    result = _middleware()._filter_request(request)
    names = [tool.name for tool in result.overridden["tools"]]
    assert names == ["file_read"]


def test_model_visible_tools_hides_entity_tools_but_keeps_gateways():
    tools = [
        _tool("mcp_secret"),
        _tool("mcp_tool_load"),
        _tool("mcp_tool_call"),
        _tool("file_read"),
    ]

    hidden = model_visible_tools(tools, load_active=True)
    assert [tool.name for tool in hidden] == ["mcp_tool_load", "mcp_tool_call", "file_read"]
    assert mcp_entity_tool_names(tools) == {"mcp_secret"}
    assert [tool.name for tool in model_visible_tools(tools, load_active=False)] == [
        "mcp_secret",
        "mcp_tool_load",
        "mcp_tool_call",
        "file_read",
    ]


def test_middleware_warns_when_load_active_without_allowed_names(monkeypatch):
    from apps.agent_app.agent_core.middleware import mcp_tool_load as load_module

    logged: list[str] = []
    monkeypatch.setattr(
        load_module.logger,
        "warning",
        lambda message, *args, **kwargs: logged.append(message % args if args else message),
    )

    _middleware(load_active=True, allowed_names=())

    assert logged and "allowed_names" in logged[0]


# ---- wrap_tool_call / awrap_tool_call：加载捕获与非加载直通 ----


@pytest.mark.asyncio
async def test_wrap_tool_call_passthrough_for_non_load_request():
    request = _FakeRequest(tool_call={"name": "file_read"})
    passthrough = ToolMessage(content="plain", tool_call_id="call-3")
    result = _middleware().wrap_tool_call(request, lambda _req: passthrough)
    assert result is passthrough


def test_wrap_tool_call_captures_load_hit_into_command():
    request = _FakeRequest(tool_call={"name": MCP_TOOL_LOAD_TOOL_NAME})
    message = _load_tool_message(_load_content(["mcp_a"]))
    result = _middleware(allowed_names={"mcp_a"}).wrap_tool_call(request, lambda _req: message)
    assert isinstance(result, Command)
    assert result.update["loaded_tool_names"] == ["mcp_a"]


@pytest.mark.asyncio
async def test_awrap_tool_call_merges_names_into_command_result():
    request = _FakeRequest(tool_call={"name": MCP_TOOL_LOAD_TOOL_NAME})
    message = _load_tool_message(_load_content(["mcp_b"]))
    existing = Command(
        update={
            "messages": [message],
            "loaded_tool_names": ["mcp_a"],
        }
    )

    async def handler(_req):
        return existing

    result = await _middleware(allowed_names={"mcp_a", "mcp_b"}).awrap_tool_call(request, handler)
    assert isinstance(result, Command)
    assert result.update["loaded_tool_names"] == ["mcp_a", "mcp_b"]


def test_capture_load_ignores_empty_names():
    _request = _FakeRequest(tool_call={"name": MCP_TOOL_LOAD_TOOL_NAME})
    message = _load_tool_message(_load_content([]))
    result = _middleware()._capture_load(message)
    assert result is message


def test_capture_load_recovers_query_names_when_result_is_offloaded():
    request = _FakeRequest(
        tool_call={
            "name": MCP_TOOL_LOAD_TOOL_NAME,
            "args": {"query": "select: mcp_a | mcp_b"},
        }
    )
    message = _load_tool_message(f"{TOOL_RESULT_OFFLOADED_MARKER}\nresult_path=/tmp/result.json")

    result = _middleware(allowed_names={"mcp_a", "mcp_b"}).wrap_tool_call(request, lambda _req: message)

    assert isinstance(result, Command)
    assert result.update["loaded_tool_names"] == ["mcp_a", "mcp_b"]
    assert result.update["messages"] == [message]


def test_capture_load_query_fallback_is_limited_to_assembled_allowed_names():
    request = _FakeRequest(
        tool_call={
            "name": MCP_TOOL_LOAD_TOOL_NAME,
            "args": {"query": "mcp_allowed|mcp_not_allowed|mcp_missing"},
        }
    )
    message = _load_tool_message(f"{TOOL_RESULT_OFFLOADED_MARKER}\nresult_path=/tmp/result.json")

    result = _middleware(allowed_names={"mcp_allowed"}).wrap_tool_call(request, lambda _req: message)

    assert isinstance(result, Command)
    assert result.update["loaded_tool_names"] == ["mcp_allowed"]


def test_capture_load_does_not_fallback_for_truncated_result():
    request = _FakeRequest(
        tool_call={
            "name": MCP_TOOL_LOAD_TOOL_NAME,
            "args": {"query": "mcp_allowed"},
        }
    )
    message = _load_tool_message("[tool_result_truncated]\ncontent_complete=false")

    result = _middleware(allowed_names={"mcp_allowed"}).wrap_tool_call(request, lambda _req: message)

    assert result is message


def test_capture_load_does_not_fallback_without_assembled_allowed_names():
    request = _FakeRequest(
        tool_call={
            "name": MCP_TOOL_LOAD_TOOL_NAME,
            "args": {"query": "mcp_a"},
        }
    )
    message = _load_tool_message(f"{TOOL_RESULT_OFFLOADED_MARKER}\nresult_path=/tmp/result.json")

    result = _middleware().wrap_tool_call(request, lambda _req: message)

    assert result is message


def test_capture_load_filters_disallowed_names_from_valid_result():
    request = _FakeRequest(
        tool_call={
            "name": MCP_TOOL_LOAD_TOOL_NAME,
            "args": {"query": "mcp_allowed|mcp_not_allowed"},
        }
    )
    message = _load_tool_message(_load_content(["mcp_allowed", "mcp_not_allowed"]))

    result = _middleware(allowed_names={"mcp_allowed"}).wrap_tool_call(request, lambda _req: message)

    assert isinstance(result, Command)
    assert result.update["loaded_tool_names"] == ["mcp_allowed"]


@pytest.mark.asyncio
async def test_awrap_tool_call_recovers_filtered_query_names_when_result_is_offloaded():
    request = _FakeRequest(
        tool_call={
            "name": MCP_TOOL_LOAD_TOOL_NAME,
            "args": {"query": "mcp_a|mcp_not_allowed"},
        }
    )
    message = _load_tool_message(f"{TOOL_RESULT_OFFLOADED_MARKER}\nresult_path=/tmp/result.json")

    async def handler(_req):
        return message

    result = await _middleware(allowed_names={"mcp_a"}).awrap_tool_call(request, handler)

    assert isinstance(result, Command)
    assert result.update["loaded_tool_names"] == ["mcp_a"]


def test_capture_load_merges_query_fallback_into_wrapped_command():
    request = _FakeRequest(tool_call={"name": MCP_TOOL_LOAD_TOOL_NAME, "args": {"query": "mcp_a|mcp_b|mcp_a"}})
    message = _load_tool_message(f"{TOOL_RESULT_OFFLOADED_MARKER}\nresult_path=/tmp/result.json")
    existing = Command(
        update={
            "messages": [message],
            "loaded_tool_names": ["mcp_old"],
        }
    )

    result = _middleware(allowed_names={"mcp_a", "mcp_b"}).wrap_tool_call(request, lambda _req: existing)

    assert isinstance(result, Command)
    assert result.update["loaded_tool_names"] == ["mcp_old", "mcp_a", "mcp_b"]


def test_capture_load_does_not_fallback_for_valid_zero_result_or_error():
    query = {"name": MCP_TOOL_LOAD_TOOL_NAME, "args": {"query": "mcp_missing"}}
    valid_zero = _load_tool_message(json.dumps({"count": 0, "missing": ["mcp_missing"], "guidance": "none"}))
    middleware = _middleware(allowed_names={"mcp_missing"})
    assert middleware.wrap_tool_call(_FakeRequest(tool_call=query), lambda _req: valid_zero) is valid_zero

    failed = _load_tool_message(f"{TOOL_RESULT_OFFLOADED_MARKER}\nresult_path=/tmp/failed-load.txt", status="error")
    assert middleware.wrap_tool_call(_FakeRequest(tool_call=query), lambda _req: failed) is failed


def test_load_result_parser_handles_command_without_message_and_plain_result():
    from apps.agent_app.agent_core.middleware.mcp_tool_load import _names_from_tool_result

    assert _names_from_tool_result(Command(update={"messages": []})) == []
    assert _names_from_tool_result("plain") == []

    middleware = MCPToolLoadMiddleware(load_active=True)
    request = _FakeRequest(tool_call={"name": MCP_TOOL_LOAD_TOOL_NAME})
    assert middleware.wrap_tool_call(request, lambda _req: "plain") == "plain"
