"""MCP 工具两级加载单测：按名加载目录、``mcp_tool_load`` 工具与加载中间件。

- ``catalog``：指纹同步失效、按完整工具名查条目；
- ``service/tool``：加载结果 JSON 契约（加载中间件按此解析）与无命中提示；
- ``middleware``：按需加载模式下模型请求只保留内置工具与 MCP 网关，
  加载结果并入 ``loaded_tool_names`` 作为 ``mcp_tool_call`` 门禁。
"""

import json
import os
import sys
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

from langchain_core.messages import ToolMessage  # noqa: E402
from langchain_core.tools import StructuredTool, ToolException  # noqa: E402
from langgraph.types import Command  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from apps.agent_app.agent_core.agent_state import merge_loaded_tool_names  # noqa: E402
from apps.agent_app.agent_core.mcp.access import MCPAccessView  # noqa: E402
from apps.agent_app.agent_core.mcp.catalog import (  # noqa: E402
    MCP_TOOL_LOAD_TOOL_NAME,
    MCPCatalog,
    MCPToolLoadService,
    ToolCatalogEntry,
    create_mcp_control_tools,
    create_mcp_tool_call_tool,
    create_mcp_tool_load_tool,
    warn_long_mcp_descriptions,  # noqa: F401  # 测试按模块属性引用 warn_long_mcp_descriptions，属有意重导出
)
from apps.agent_app.agent_core.mcp.manager import MCPToolInfo  # noqa: E402
from apps.agent_app.agent_core.middleware.mcp_tool_load import (  # noqa: E402
    MCPToolLoadMiddleware,
)


def _info(server_id: str, name: str, description: str, schema: dict | None = None, label: str = "") -> MCPToolInfo:
    """构造完整名工具：``name`` 参数是 server 内短名，用于拼出契约要求的完整名。"""
    return MCPToolInfo(
        server_id=server_id,
        name=f"mcp_{server_id}_{name}",
        description=description,
        input_schema=schema or {"type": "object", "properties": {}},
        label=label,
    )


def SSH_OVERVIEW():
    return _info(
        "ssh",
        "system_overview",
        "查看系统整体运行状态：CPU、内存、磁盘使用率",
        {"type": "object", "properties": {"ip": {"type": "string", "description": "目标主机地址"}}},
    )


def LOG_GREP():
    return _info(
        "fault",
        "log_grep",
        "在服务器日志文件中按关键词检索错误记录",
        {"type": "object", "properties": {"keyword": {"type": "string", "description": "检索关键词"}}},
    )


class FakeManager:
    """只提供枚举的假 manager；list_calls 记录调用次数验证 TTL 复用。"""

    def __init__(self, tools):
        self._tools = tools
        self.list_calls = 0
        self.list_calls_detail: list[dict[str, str | None]] = []

    async def list_tools_async(
        self,
        *,
        username=None,
        user_id=None,
        user_name=None,
        project_id=None,
        conversation_id=None,
        force_refresh: bool = False,
    ):
        self.list_calls += 1
        self.list_calls_detail.append(
            {
                "username": username,
                "user_id": user_id,
                "user_name": user_name,
                "project_id": project_id,
                "conversation_id": conversation_id,
            }
        )
        return list(self._tools)


# ============ MCPCatalog ============


def test_catalog_sync_rebuilds_only_on_fingerprint_change():
    catalog = MCPCatalog()
    assert catalog.sync([SSH_OVERVIEW(), LOG_GREP()]) is True
    first = catalog.fingerprint
    assert catalog.sync([SSH_OVERVIEW(), LOG_GREP()]) is False
    assert catalog.fingerprint == first
    # 描述变化 → 指纹变化 → 重建
    changed = _info("ssh", "system_overview", "改过的描述")
    assert catalog.sync([changed, LOG_GREP()]) is True


def test_catalog_entry_lookup():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW()])
    entry = catalog.entry("mcp_ssh_system_overview")
    assert isinstance(entry, ToolCatalogEntry)
    assert entry.server_id == "ssh"
    assert catalog.entry("missing") is None


def test_catalog_label_is_exposed_in_summary():
    """tools.<name>.label 展示名随加载摘要下发给模型。"""
    labeled = _info("ssh", "system_overview", "查看系统整体运行状态", label="系统概览巡检")
    other = LOG_GREP()
    catalog = MCPCatalog()
    catalog.sync([labeled, other])
    entry = catalog.entry("mcp_ssh_system_overview")
    assert entry.label == "系统概览巡检"
    assert entry.summary()["display_name"] == "系统概览巡检"
    # 无 label 的条目摘要不携带 display_name 键
    assert "display_name" not in catalog.entry("mcp_fault_log_grep").summary()


@pytest.mark.asyncio
async def test_service_lookup_summary_includes_display_name():
    service = MCPToolLoadService(FakeManager([_info("ssh", "system_overview", "查看系统状态", label="系统概览")]))
    payload = json.loads(await service.lookup_text(["mcp_ssh_system_overview"]))
    assert payload["results"][0]["display_name"] == "系统概览"


@pytest.mark.asyncio
async def test_service_lookup_is_scoped_to_project_plugin_servers():
    service = MCPToolLoadService(
        FakeManager([SSH_OVERVIEW(), LOG_GREP()]),
        server_ids=frozenset({"ssh"}),
    )
    payload = json.loads(await service.lookup_text(["mcp_fault_log_grep"]))
    assert payload["count"] == 0
    assert payload["missing"] == ["mcp_fault_log_grep"]


def test_catalog_sync_rebuilds_on_label_change():
    """展示名变化必须触发目录指纹失效重建。"""
    catalog = MCPCatalog()
    catalog.sync([_info("ssh", "system_overview", "查看系统状态")])
    assert catalog.sync([_info("ssh", "system_overview", "查看系统状态", label="系统概览")]) is True


# ============ MCPToolLoadService / 工具 ============


@pytest.mark.asyncio
async def test_service_lookup_contract_and_catalog_fingerprint_reuse():
    manager = FakeManager([SSH_OVERVIEW(), LOG_GREP()])
    service = MCPToolLoadService(manager)
    payload = json.loads(await service.lookup_text(["mcp_ssh_system_overview"]))
    assert payload["count"] == 1
    assert payload["results"][0]["name"] == "mcp_ssh_system_overview"
    assert payload["results"][0]["server_id"] == "ssh"
    assert "guidance" in payload
    # 二次加载同一清单：目录指纹未变
    fingerprint_before = service.catalog.fingerprint
    await service.lookup_text(["mcp_fault_log_grep"])
    assert service.catalog.fingerprint == fingerprint_before


@pytest.mark.asyncio
async def test_service_enumeration_uses_bound_username():
    manager = FakeManager([SSH_OVERVIEW()])
    service = MCPToolLoadService(
        manager,
        username="张三",
        user_id="10001",
        project_id="project_a",
        conversation_id="conv_a",
    )

    await service.lookup_text(["mcp_ssh_system_overview"])

    assert manager.list_calls_detail == [
        {
            "username": "张三",
            "user_id": "10001",
            "user_name": "张三",
            "project_id": "project_a",
            "conversation_id": "conv_a",
        }
    ]


@pytest.mark.asyncio
async def test_service_lookup_text_returns_exact_schema():
    service = MCPToolLoadService(FakeManager([SSH_OVERVIEW(), LOG_GREP()]))
    payload = json.loads(await service.lookup_text(["mcp_ssh_system_overview", "mcp_missing_tool"]))
    assert payload["count"] == 1
    assert payload["results"][0]["name"] == "mcp_ssh_system_overview"
    assert payload["results"][0]["input_schema"]["properties"]["ip"]["type"] == "string"
    assert payload["missing"] == ["mcp_missing_tool"]


@pytest.mark.asyncio
async def test_mcp_tool_load_tool_invocation():
    service = MCPToolLoadService(FakeManager([SSH_OVERVIEW(), LOG_GREP()]))
    tool = create_mcp_tool_load_tool(service)
    assert tool.name == MCP_TOOL_LOAD_TOOL_NAME
    schema = tool.args_schema.model_json_schema()
    assert set(schema["properties"]) == {"query", "intent"}
    result = await tool.coroutine(query="mcp_ssh_system_overview|mcp_fault_log_grep", intent="加载两个工具 schema")
    payload = json.loads(result)
    assert payload["count"] == 2
    assert [item["name"] for item in payload["results"]] == [
        "mcp_ssh_system_overview",
        "mcp_fault_log_grep",
    ]


@pytest.mark.asyncio
async def test_mcp_tool_load_tool_excludes_blocked_names():
    service = MCPToolLoadService(FakeManager([SSH_OVERVIEW(), LOG_GREP()]))
    tool = create_mcp_tool_load_tool(service, excluded_names={"mcp_ssh_system_overview"})

    exact = json.loads(await tool.coroutine(query="mcp_ssh_system_overview"))
    assert exact["count"] == 0
    assert exact["missing"] == ["mcp_ssh_system_overview"]


@pytest.mark.asyncio
async def test_mcp_tool_load_tool_uses_assembly_allowed_names_snapshot():
    manager = FakeManager([SSH_OVERVIEW()])
    service = MCPToolLoadService(manager)
    tools_by_name = {SSH_OVERVIEW().name: SimpleNamespace(name=SSH_OVERVIEW().name)}
    load_tool = create_mcp_control_tools(tools_by_name=tools_by_name, load_service=service)[0]

    # 运行中目录刷新新增一个工具；装配时冻结的允许集不包含它。
    manager._tools = [SSH_OVERVIEW(), LOG_GREP()]
    payload = json.loads(await load_tool.coroutine(query="mcp_ssh_system_overview|mcp_fault_log_grep"))

    assert [item["name"] for item in payload["results"]] == ["mcp_ssh_system_overview"]
    assert payload["missing"] == ["mcp_fault_log_grep"]


@pytest.mark.asyncio
async def test_mcp_load_tools_keep_distinct_allowed_sets_when_sharing_service():
    ssh = SSH_OVERVIEW()
    log = LOG_GREP()
    service = MCPToolLoadService(FakeManager([ssh, log]))
    main_load = create_mcp_control_tools(tools_by_name={ssh.name: ssh, log.name: log}, load_service=service)[0]
    general_load = create_mcp_control_tools(tools_by_name={ssh.name: ssh}, load_service=service)[0]
    query = f"{ssh.name}|{log.name}"

    general_payload = json.loads(await general_load.coroutine(query=query))
    assert [item["name"] for item in general_payload["results"]] == [ssh.name]
    assert general_payload["missing"] == [log.name]

    main_payload = json.loads(await main_load.coroutine(query=query))
    assert [item["name"] for item in main_payload["results"]] == [ssh.name, log.name]


@pytest.mark.asyncio
async def test_service_lookup_allowed_names_rejects_tools_outside_gateway():
    service = MCPToolLoadService(FakeManager([SSH_OVERVIEW(), LOG_GREP()]))
    payload = json.loads(
        await service.lookup_text(
            ["mcp_ssh_system_overview", "mcp_fault_log_grep"],
            allowed_names={"mcp_ssh_system_overview"},
        )
    )

    assert [item["name"] for item in payload["results"]] == ["mcp_ssh_system_overview"]
    assert payload["missing"] == ["mcp_fault_log_grep"]


def test_warn_long_mcp_descriptions_logs_warning(monkeypatch):
    from apps.agent_app.agent_core.mcp import catalog as catalog_module

    warned: list[str] = []
    monkeypatch.setattr(
        catalog_module.logger,
        "warning",
        lambda message, *args, **kwargs: warned.append(message % args if args else message),
    )
    long_tool = _info("ssh", "verbose", "长" * 501)
    short_tool = _info("ssh", "brief", "短描述")
    catalog_module.warn_long_mcp_descriptions([long_tool, short_tool])
    assert warned and "verbose" in warned[0]


# ============ MCPToolLoadMiddleware ============


class FakeRequest:
    """轻量 ModelRequest 替身：记录 override 调用。"""

    def __init__(self, tools, state=None, messages=None):
        self.tools = tools
        self.state = state if state is not None else {}
        self.messages = messages or []
        self.overrides = None

    def override(self, **kwargs):
        self.overrides = kwargs
        return self


class _Args(BaseModel):
    query: str = ""


def _named_tool(name: str, *, origin: str | None = None):
    from langchain_core.tools import StructuredTool

    # 仅用于 catalog 解析路径，协程钩子不会被实际 await
    return StructuredTool(
        name=name,
        description=name,
        args_schema=_Args,
        coroutine=cast("Callable[..., Awaitable[Any]]", lambda **kw: None),
        metadata={"origin": origin} if origin else None,
    )


def _request_tools():
    return [
        _named_tool("file_read"),
        _named_tool("mcp_ssh_system_overview", origin="mcp"),
        _named_tool("mcp_fault_log_grep", origin="mcp"),
        _named_tool("mcp_db_slow_query", origin="mcp"),
    ]


def _middleware_with_view(tools):
    return MCPToolLoadMiddleware(load_active=True, access_view=MCPAccessView.from_tools(tools))


@pytest.mark.asyncio
async def test_middleware_filters_entity_tools_even_when_loaded():
    middleware = _middleware_with_view(_request_tools())
    state = {"mcp_run_loaded_tool_names": ["mcp_ssh_system_overview"]}
    request = FakeRequest(_request_tools(), state=state)
    result = await middleware.awrap_model_call(request, lambda req: _async_identity(req))
    assert request.overrides is not None
    exposed = [tool.name for tool in request.overrides["tools"]]
    assert exposed == ["file_read"]
    assert result is request


@pytest.mark.asyncio
async def test_middleware_does_not_use_previous_run_history():
    middleware = _middleware_with_view(_request_tools())
    history_message = ToolMessage(
        content=json.dumps(
            {
                "count": 1,
                "results": [{"name": "mcp_db_slow_query", "server_id": "db"}],
            }
        ),
        name=MCP_TOOL_LOAD_TOOL_NAME,
        tool_call_id="call-1",
    )
    request = FakeRequest(_request_tools(), state={}, messages=[history_message])
    await middleware.awrap_model_call(request, lambda req: _async_identity(req))
    exposed = [tool.name for tool in request.overrides["tools"]]
    assert exposed == ["file_read"]


@pytest.mark.asyncio
async def test_middleware_inactive_or_without_mcp_passes_through():
    request = FakeRequest(_request_tools())
    inactive = MCPToolLoadMiddleware(load_active=False)
    assert await inactive.awrap_model_call(request, _async_identity) is request
    assert request.overrides is None
    # 无 MCP 工具时不过滤
    builtin_only = FakeRequest([_named_tool("file_read")])
    active = MCPToolLoadMiddleware(load_active=True, allowed_names={"mcp_a"})
    assert await active.awrap_model_call(builtin_only, _async_identity) is builtin_only
    assert builtin_only.overrides is None


@pytest.mark.asyncio
async def test_middleware_no_override_when_all_tools_exposed():
    middleware = _middleware_with_view(_request_tools())
    request = FakeRequest(_request_tools())
    await middleware.awrap_model_call(request, _async_identity)
    assert request.overrides is not None
    assert [tool.name for tool in request.overrides["tools"]] == ["file_read"]


@pytest.mark.asyncio
async def test_middleware_captures_loaded_names_from_load_result():
    middleware = MCPToolLoadMiddleware(
        load_active=True,
        allowed_names={"mcp_ssh_system_overview", "mcp_fault_log_grep"},
    )
    tool_message = ToolMessage(
        content=json.dumps(
            {
                "count": 2,
                "results": [
                    {"name": "mcp_ssh_system_overview", "server_id": "ssh"},
                    {"name": "mcp_fault_log_grep", "server_id": "fault"},
                ],
            }
        ),
        name=MCP_TOOL_LOAD_TOOL_NAME,
        tool_call_id="call-1",
    )

    async def handler(_request):
        return tool_message

    class ToolRequest:
        tool_call = {"name": MCP_TOOL_LOAD_TOOL_NAME, "args": {"query": "x"}}

    result = await middleware.awrap_tool_call(ToolRequest(), handler)
    assert isinstance(result, Command)
    assert result.update["loaded_tool_names"] == ["mcp_ssh_system_overview", "mcp_fault_log_grep"]
    assert result.update["messages"] == [tool_message]


@pytest.mark.asyncio
async def test_middleware_passes_through_non_load_and_unparsable_results():
    middleware = MCPToolLoadMiddleware(load_active=True, allowed_names={"mcp_a"})

    class ToolRequest:
        tool_call = {"name": "file_read", "args": {}}

    async def handler(_request):
        return ToolMessage(content="普通结果", name="file_read", tool_call_id="c1")

    assert await middleware.awrap_tool_call(ToolRequest(), handler) == await handler(ToolRequest())

    class LoadRequest:
        tool_call = {"name": MCP_TOOL_LOAD_TOOL_NAME, "args": {}}

    unparsable = ToolMessage(content="不是 JSON", name=MCP_TOOL_LOAD_TOOL_NAME, tool_call_id="c2")

    async def broken_handler(_request):
        return unparsable

    assert await middleware.awrap_tool_call(LoadRequest(), broken_handler) is unparsable


def test_middleware_sync_model_call_filters():
    middleware = _middleware_with_view(_request_tools())
    state = {"mcp_run_loaded_tool_names": ["mcp_db_slow_query"]}
    request = FakeRequest(_request_tools(), state=state)
    middleware.wrap_model_call(request, lambda req: req)
    assert request.overrides is not None
    exposed = [tool.name for tool in request.overrides["tools"]]
    assert exposed == ["file_read"]


def test_merge_loaded_tool_names_dedupes_and_preserves_order():
    assert merge_loaded_tool_names(["b", "a"], ["a", " c ", "", "b"]) == ["b", "a", "c"]


async def _async_identity(value):
    return value


def test_mcp_tool_reminder_lists_names_without_always_mounted():
    from apps.agent_app.agent_core.data_agent import _mcp_tool_reminder

    class _Tool:
        def __init__(self, name, label):
            self.name = name
            self.metadata = {"mcp_server_id": "fault-ssh", "display_name": label}

    reminder = _mcp_tool_reminder(
        [
            _Tool("mcp_fault_ssh_system_disk_usage", "磁盘用量"),
            _Tool("mcp_fault_ssh_system_overview", "系统概览"),
        ]
    )
    assert "mcp_fault_ssh_system_disk_usage" in reminder
    assert "mcp_fault_ssh_system_overview" in reminder
    assert "<system-reminder>" in reminder


def test_mcp_tool_reminder_lists_all_names_without_truncation():
    from apps.agent_app.agent_core.data_agent import _mcp_tool_reminder

    tools = [SimpleNamespace(name=f"mcp_bulk_tool_{index:02d}") for index in range(60)]
    reminder = _mcp_tool_reminder(tools)

    listed = [line for line in reminder.splitlines() if line.startswith("- ")]
    assert listed == [f"- mcp_bulk_tool_{index:02d}" for index in range(60)]
    assert "其余" not in reminder


@pytest.mark.asyncio
async def test_mcp_tool_call_proxy_requires_loaded_state_and_propagates_errors():
    async def _target(query: str) -> str:
        return f"ok={query}"

    target = StructuredTool(
        name="mcp_fault_ssh_system_disk_usage",
        description="磁盘用量",
        args_schema=_Args,
        coroutine=_target,
    )
    proxy = create_mcp_tool_call_tool({target.name: target})

    with pytest.raises(ToolException, match="尚未加载"):
        await proxy.coroutine(name=target.name, input={"query": "/"}, state={})

    result = await proxy.coroutine(
        name=target.name,
        input={"query": "/"},
        state={"loaded_tool_names": [target.name]},
    )
    assert result == "ok=/"


@pytest.mark.asyncio
async def test_mcp_tool_call_proxy_rejects_unknown_and_control_targets():
    proxy = create_mcp_tool_call_tool({})
    with pytest.raises(ToolException, match="未找到"):
        await proxy.coroutine(name="mcp_missing_tool", input={})
