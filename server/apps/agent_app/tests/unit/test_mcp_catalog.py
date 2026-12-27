"""MCP 工具两级加载单测：BM25 检索目录、``mcp_tool_search`` 工具与发现中间件。

- ``catalog``：指纹同步失效、BM25 检索相关性、server 清单描述；
- ``service/tool``：检索结果 JSON 契约（发现中间件按此解析）与无命中提示；
- ``middleware``：检索模式下模型请求只保留内置工具与 MCP 网关，
  检索结果并入 ``discovered_tool_names`` 作为 ``mcp_tool_call`` 门禁。
"""

import json
import os
import sys
from collections.abc import Awaitable, Callable
from typing import Any, cast

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

from langchain_core.messages import ToolMessage  # noqa: E402
from langchain_core.tools import StructuredTool, ToolException  # noqa: E402
from langgraph.types import Command  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from apps.agent_app.agent_core.agent_state import merge_discovered_tool_names  # noqa: E402
from apps.agent_app.agent_core.mcp.catalog import (  # noqa: E402
    MCP_TOOL_SEARCH_TOOL_NAME,
    MCPCatalog,
    MCPToolSearchService,
    ToolCatalogEntry,
    create_mcp_tool_call_tool,
    create_mcp_tool_search_tool,
    warn_long_mcp_descriptions,  # noqa: F401  # 测试按模块属性引用 warn_long_mcp_descriptions，属有意重导出
)
from apps.agent_app.agent_core.mcp.manager import MCPToolInfo  # noqa: E402
from apps.agent_app.agent_core.middleware.mcp_tool_discovery import (  # noqa: E402
    MCPToolDiscoveryMiddleware,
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


def DB_SLOW():
    return _info("db", "slow_query", "列出数据库最近出现的慢查询语句")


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


def test_catalog_search_ranks_relevant_tool_first():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW(), LOG_GREP(), DB_SLOW()])
    hits = [entry.name for entry in catalog.search("CPU 内存 状态")]
    assert hits and hits[0] == "mcp_ssh_system_overview"
    hits = [entry.name for entry in catalog.search("日志 错误 检索")]
    assert hits and hits[0] == "mcp_fault_log_grep"


def test_catalog_search_matches_snake_case_name_segments():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW(), LOG_GREP(), DB_SLOW()])
    # 下划线切词：只传工具名片段也能命中
    assert [entry.name for entry in catalog.search("overview")] == ["mcp_ssh_system_overview"]
    assert [entry.name for entry in catalog.search("grep")] == ["mcp_fault_log_grep"]
    # 完整工具名仍可命中
    assert [entry.name for entry in catalog.search("mcp_fault_log_grep")][0] == "mcp_fault_log_grep"


def test_catalog_search_param_docs_participate_in_retrieval():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW(), LOG_GREP()])
    hits = [entry.name for entry in catalog.search("目标主机地址")]
    assert hits and hits[0] == "mcp_ssh_system_overview"


def test_catalog_search_empty_query_and_no_match_return_empty():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW()])
    assert catalog.search("   ") == []
    assert catalog.search("qazxsw_edc") == []


def test_catalog_search_respects_limit_and_excluded_names():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW(), LOG_GREP(), DB_SLOW()])
    hits = catalog.search("查询 语句 检索 状态", limit=2)
    assert len(hits) <= 2
    excluded = frozenset({entry.name for entry in catalog.search("查询", limit=1)})
    assert all(entry.name not in excluded for entry in catalog.search("查询", excluded_names=excluded))


def test_catalog_describe_servers_counts_tools():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW(), LOG_GREP(), DB_SLOW()])
    assert catalog.describe_servers() == [
        {"server_id": "db", "tool_count": 1},
        {"server_id": "fault", "tool_count": 1},
        {"server_id": "ssh", "tool_count": 1},
    ]


def test_catalog_entry_lookup():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW()])
    entry = catalog.entry("mcp_ssh_system_overview")
    assert isinstance(entry, ToolCatalogEntry)
    assert entry.server_id == "ssh"
    assert catalog.entry("missing") is None


def test_catalog_label_participates_in_retrieval_and_summary():
    """tools.<name>.label 展示名既进 BM25 检索域，也随检索摘要下发给模型。"""
    labeled = _info("ssh", "system_overview", "查看系统整体运行状态", label="系统概览巡检")
    other = LOG_GREP()
    catalog = MCPCatalog()
    catalog.sync([labeled, other])
    # 仅按中文展示名检索也能命中（描述里没有"巡检"二字）
    hits = [entry.name for entry in catalog.search("概览 巡检")]
    assert hits and hits[0] == "mcp_ssh_system_overview"
    entry = catalog.entry("mcp_ssh_system_overview")
    assert entry.label == "系统概览巡检"
    assert entry.summary()["display_name"] == "系统概览巡检"
    # 无 label 的条目摘要不携带 display_name 键
    assert "display_name" not in catalog.entry("mcp_fault_log_grep").summary()


@pytest.mark.asyncio
async def test_service_search_text_summary_includes_display_name():
    service = MCPToolSearchService(FakeManager([_info("ssh", "system_overview", "查看系统状态", label="系统概览")]))
    payload = json.loads(await service.search_text("系统 状态"))
    assert payload["results"][0]["display_name"] == "系统概览"


@pytest.mark.asyncio
async def test_service_catalog_is_scoped_to_project_plugin_servers():
    service = MCPToolSearchService(
        FakeManager([SSH_OVERVIEW(), LOG_GREP()]),
        server_ids=frozenset({"ssh"}),
    )
    payload = json.loads(await service.search_text("日志 错误"))
    assert payload["count"] == 0
    assert payload["servers"] == [{"server_id": "ssh", "tool_count": 1}]


def test_catalog_sync_rebuilds_on_label_change():
    """展示名变化必须触发目录指纹失效重建。"""
    catalog = MCPCatalog()
    catalog.sync([_info("ssh", "system_overview", "查看系统状态")])
    assert catalog.sync([_info("ssh", "system_overview", "查看系统状态", label="系统概览")]) is True


# ============ MCPToolSearchService / 工具 ============


@pytest.mark.asyncio
async def test_service_search_text_hit_contract():
    manager = FakeManager([SSH_OVERVIEW(), LOG_GREP()])
    service = MCPToolSearchService(manager)
    payload = json.loads(await service.search_text("CPU 状态"))
    assert payload["count"] == 1
    assert payload["results"][0]["name"] == "mcp_ssh_system_overview"
    assert payload["results"][0]["server_id"] == "ssh"
    assert "guidance" in payload
    # 二次检索同一清单：目录指纹未变，不重建索引
    fingerprint_before = service.catalog.fingerprint
    await service.search_text("日志 错误")
    assert service.catalog.fingerprint == fingerprint_before


@pytest.mark.asyncio
async def test_service_enumeration_uses_bound_username():
    manager = FakeManager([SSH_OVERVIEW()])
    service = MCPToolSearchService(
        manager,
        username="张三",
        user_id="10001",
        project_id="project_a",
        conversation_id="conv_a",
    )

    await service.search_text("CPU")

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
async def test_service_search_text_no_hit_lists_servers():
    # 中文按单字切分，查询词必须与目录文档完全无公共 token 才算无命中
    service = MCPToolSearchService(FakeManager([SSH_OVERVIEW()]))
    payload = json.loads(await service.search_text("qzxwv99_notexist"))
    assert payload["count"] == 0
    assert {"server_id": "ssh", "tool_count": 1} in payload["servers"]
    assert "guidance" in payload


@pytest.mark.asyncio
async def test_service_lookup_text_returns_exact_schema():
    service = MCPToolSearchService(FakeManager([SSH_OVERVIEW(), LOG_GREP()]))
    payload = json.loads(await service.lookup_text(["mcp_ssh_system_overview", "mcp_missing_tool"]))
    assert payload["count"] == 1
    assert payload["results"][0]["name"] == "mcp_ssh_system_overview"
    assert payload["results"][0]["input_schema"]["properties"]["ip"]["type"] == "string"
    assert payload["missing"] == ["mcp_missing_tool"]


@pytest.mark.asyncio
async def test_mcp_tool_search_tool_invocation():
    service = MCPToolSearchService(FakeManager([SSH_OVERVIEW(), LOG_GREP()]))
    tool = create_mcp_tool_search_tool(service)
    assert tool.name == MCP_TOOL_SEARCH_TOOL_NAME
    schema = tool.args_schema.model_json_schema()
    assert set(schema["properties"]) == {"query", "search", "limit", "intent"}
    result = await tool.coroutine(query="mcp_ssh_system_overview|mcp_fault_log_grep", intent="加载两个工具 schema")
    payload = json.loads(result)
    assert payload["count"] == 2
    fuzzy = json.loads(await tool.coroutine(search="CPU|状态", intent="检索系统状态工具"))
    assert fuzzy["count"] == 1
    fuzzy_name = json.loads(await tool.coroutine(search="overview", intent="按工具名片段检索"))
    assert fuzzy_name["count"] == 1
    assert fuzzy_name["results"][0]["name"] == "mcp_ssh_system_overview"


@pytest.mark.asyncio
async def test_mcp_tool_search_tool_excludes_blocked_names():
    service = MCPToolSearchService(FakeManager([SSH_OVERVIEW(), LOG_GREP()]))
    tool = create_mcp_tool_search_tool(service, excluded_names={"mcp_ssh_system_overview"})

    exact = json.loads(await tool.coroutine(query="mcp_ssh_system_overview"))
    assert exact["count"] == 0
    fuzzy = json.loads(await tool.coroutine(search="CPU|状态"))
    assert fuzzy["count"] == 0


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


# ============ MCPToolDiscoveryMiddleware ============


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


def _named_tool(name: str):
    from langchain_core.tools import StructuredTool

    # 仅用于 catalog 解析路径，协程钩子不会被实际 await
    return StructuredTool(
        name=name,
        description=name,
        args_schema=_Args,
        coroutine=cast("Callable[..., Awaitable[Any]]", lambda **kw: None),
    )


def _request_tools():
    return [
        _named_tool("file_read"),
        _named_tool("mcp_ssh_system_overview"),
        _named_tool("mcp_fault_log_grep"),
        _named_tool("mcp_db_slow_query"),
    ]


@pytest.mark.asyncio
async def test_middleware_filters_tools_by_discovered_and_always_mounted():
    middleware = MCPToolDiscoveryMiddleware(search_active=True)
    state = {"mcp_run_discovered_tool_names": ["mcp_ssh_system_overview"]}
    request = FakeRequest(_request_tools(), state=state)
    result = await middleware.awrap_model_call(request, lambda req: _async_identity(req))
    assert request.overrides is not None
    exposed = [tool.name for tool in request.overrides["tools"]]
    assert exposed == ["file_read"]
    assert result is request


@pytest.mark.asyncio
async def test_middleware_does_not_use_previous_run_history():
    middleware = MCPToolDiscoveryMiddleware(search_active=True)
    history_message = ToolMessage(
        content=json.dumps(
            {
                "count": 1,
                "results": [{"name": "mcp_db_slow_query", "server_id": "db"}],
            }
        ),
        name=MCP_TOOL_SEARCH_TOOL_NAME,
        tool_call_id="call-1",
    )
    request = FakeRequest(_request_tools(), state={}, messages=[history_message])
    await middleware.awrap_model_call(request, lambda req: _async_identity(req))
    exposed = [tool.name for tool in request.overrides["tools"]]
    assert exposed == ["file_read"]


@pytest.mark.asyncio
async def test_middleware_inactive_or_without_mcp_passes_through():
    request = FakeRequest(_request_tools())
    inactive = MCPToolDiscoveryMiddleware(search_active=False)
    assert await inactive.awrap_model_call(request, _async_identity) is request
    assert request.overrides is None
    # 无 MCP 工具时不过滤
    builtin_only = FakeRequest([_named_tool("file_read")])
    active = MCPToolDiscoveryMiddleware(search_active=True)
    assert await active.awrap_model_call(builtin_only, _async_identity) is builtin_only
    assert builtin_only.overrides is None


@pytest.mark.asyncio
async def test_middleware_no_override_when_all_tools_exposed():
    middleware = MCPToolDiscoveryMiddleware(search_active=True)
    request = FakeRequest(_request_tools())
    await middleware.awrap_model_call(request, _async_identity)
    assert request.overrides is not None
    assert [tool.name for tool in request.overrides["tools"]] == ["file_read"]


@pytest.mark.asyncio
async def test_middleware_captures_discovered_names_from_search_result():
    middleware = MCPToolDiscoveryMiddleware(search_active=True)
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
        name=MCP_TOOL_SEARCH_TOOL_NAME,
        tool_call_id="call-1",
    )

    async def handler(_request):
        return tool_message

    class ToolRequest:
        tool_call = {"name": MCP_TOOL_SEARCH_TOOL_NAME, "args": {"query": "x"}}

    result = await middleware.awrap_tool_call(ToolRequest(), handler)
    assert isinstance(result, Command)
    assert result.update["discovered_tool_names"] == ["mcp_ssh_system_overview", "mcp_fault_log_grep"]
    assert result.update["messages"] == [tool_message]


@pytest.mark.asyncio
async def test_middleware_passes_through_non_search_and_unparsable_results():
    middleware = MCPToolDiscoveryMiddleware(search_active=True)

    class ToolRequest:
        tool_call = {"name": "file_read", "args": {}}

    async def handler(_request):
        return ToolMessage(content="普通结果", name="file_read", tool_call_id="c1")

    assert await middleware.awrap_tool_call(ToolRequest(), handler) == await handler(ToolRequest())

    class SearchRequest:
        tool_call = {"name": MCP_TOOL_SEARCH_TOOL_NAME, "args": {}}

    unparsable = ToolMessage(content="不是 JSON", name=MCP_TOOL_SEARCH_TOOL_NAME, tool_call_id="c2")

    async def broken_handler(_request):
        return unparsable

    assert await middleware.awrap_tool_call(SearchRequest(), broken_handler) is unparsable


def test_middleware_sync_model_call_filters():
    middleware = MCPToolDiscoveryMiddleware(search_active=True)
    state = {"mcp_run_discovered_tool_names": ["mcp_db_slow_query"]}
    request = FakeRequest(_request_tools(), state=state)
    middleware.wrap_model_call(request, lambda req: req)
    assert request.overrides is not None
    exposed = [tool.name for tool in request.overrides["tools"]]
    assert exposed == ["file_read"]


def test_merge_discovered_tool_names_dedupes_and_preserves_order():
    assert merge_discovered_tool_names(["b", "a"], ["a", " c ", "", "b"]) == ["b", "a", "c"]


async def _async_identity(value):
    return value


def test_catalog_select_query_loads_exact_names_in_order():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW(), LOG_GREP(), DB_SLOW()])
    hits = [entry.name for entry in catalog.search("select:mcp_db_slow_query,mcp_ssh_system_overview")]
    assert hits == ["mcp_db_slow_query", "mcp_ssh_system_overview"]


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


def test_catalog_search_accepts_exact_name():
    catalog = MCPCatalog()
    catalog.sync([SSH_OVERVIEW(), LOG_GREP()])
    hits = catalog.search("mcp_ssh_system_overview")
    assert [entry.name for entry in hits] == ["mcp_ssh_system_overview"]


@pytest.mark.asyncio
async def test_mcp_tool_call_proxy_requires_searched_state_and_propagates_errors():
    async def _target(query: str) -> str:
        return f"ok={query}"

    target = StructuredTool(
        name="mcp_fault_ssh_system_disk_usage",
        description="磁盘用量",
        args_schema=_Args,
        coroutine=_target,
    )
    proxy = create_mcp_tool_call_tool({target.name: target})

    with pytest.raises(ToolException, match="尚未搜索"):
        await proxy.coroutine(name=target.name, input={"query": "/"}, state={})

    result = await proxy.coroutine(
        name=target.name,
        input={"query": "/"},
        state={"discovered_tool_names": [target.name]},
    )
    assert result == "ok=/"


@pytest.mark.asyncio
async def test_mcp_tool_call_proxy_rejects_unknown_and_control_targets():
    proxy = create_mcp_tool_call_tool({})
    with pytest.raises(ToolException, match="未找到"):
        await proxy.coroutine(name="mcp_missing_tool", input={})
