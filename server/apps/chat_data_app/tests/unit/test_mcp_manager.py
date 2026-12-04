"""``agent/mcp`` 管理器单测：配置解析、枚举缓存、调用与健康检查。

用门面契约的假客户端（async with + ``list_tools`` / ``call_tool``）模拟
MCP server 响应，不需要真实进程/网络；真实传输（stdio/http/sse）仅做
配置解析校验，协议行为由 SDK 自身与真机回环探针覆盖。
"""

import os
import sys
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

from apps.agent_app.contracts.mcp_identity import McpAccessToken  # noqa: E402
from apps.agent_app.mcp import manager as manager_module  # noqa: E402
from apps.agent_app.mcp.config import (  # noqa: E402
    MCPIdentityConfig,
    MCPServerConfig,
    MCPServerConfigError,
    MCPToolPolicy,
    default_mcp_connect_timeout_seconds,
    load_mcp_server_configs,
    parse_mcp_server_config,
)
from apps.agent_app.mcp.manager import (  # noqa: E402
    MCPRequiredServerError,
    MCPToolInfo,
    MCPToolManager,
    build_langchain_tools,
    get_mcp_tool_display_name,
    reset_mcp_tool_manager,
    sanitize_mcp_tool_name,
)


@pytest.fixture(autouse=True)
def _bind_plugin_mcp_source(monkeypatch):
    from apps.agent_app.contracts import mcp_server_source
    from apps.chat_data_app.services.plugin_loader import PluginMcpServerSource

    monkeypatch.setattr(mcp_server_source, "_source", PluginMcpServerSource())


def _tool_obj(name: str, description: str, schema: dict):
    """模拟 2.x ``list_tools`` 返回的工具条目（字段名 input_schema，camelCase 仅为序列化 alias）。"""
    return SimpleNamespace(name=name, description=description, input_schema=schema)


def _tool_obj_serialized_alias(name: str, description: str, schema: dict):
    """模拟反序列化后同时可按 alias 访问的条目，确保两个属性路径都兼容。"""
    return SimpleNamespace(name=name, description=description, input_schema=schema, inputSchema=schema)


def _list_result(tools, ttl_ms=None):
    """模拟 2.x ``tools/list`` 结果（含 CacheableResult 可选字段）。"""
    result = SimpleNamespace(tools=tools)
    if ttl_ms is not None:
        result.ttlMs = ttl_ms
    return result


def _call_result(text: str, *, is_error: bool = False, result_type: str | None = None):
    """模拟 ``call_tool`` 结果：content[].text + isError + resultType（MRTR）。"""
    return SimpleNamespace(
        content=[SimpleNamespace(text=text)],
        structuredContent=None,
        isError=is_error,
        resultType=result_type,
    )


class _TestIdentityProvider:
    def __init__(self) -> None:
        self.count = 0

    def issue_access_token(self, _request):
        self.count += 1
        return McpAccessToken(
            token=f"signed-{self.count}",
            expires_at=int(time.time()) + 60,
            jti=f"jti-{self.count}",
        )


def _identity(audience: str = "chatdata-test", scope: str = "test:read") -> MCPIdentityConfig:
    return MCPIdentityConfig(audience=audience, scope=scope)


def _fake_client(response_builder):
    class FakeClient:
        """门面契约假客户端：async with + list_tools/call_tool（无 initialize，门面内部协商）。"""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def list_tools(self):
            return response_builder()

        async def call_tool(self, name, arguments, *, meta=None):
            if name == "echo":
                return _call_result(f"echo: {arguments.get('text', '')}")
            if name == "greet":
                return _call_result(f"{arguments.get('greeting', 'hello')}, {arguments.get('name', '')}")
            return _call_result(f"unknown tool: {name}")

    return FakeClient()


def _make_manager(*, config_loader=None, cache_ttl=60):
    opens = {"count": 0}

    @asynccontextmanager
    async def factory(config: MCPServerConfig):
        if config.server_id == "bad":
            raise RuntimeError("simulated connection failure")
        opens["count"] += 1
        yield _fake_client(
            lambda: _list_result(
                [
                    _tool_obj(
                        "echo",
                        "回显输入文本",
                        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
                    ),
                    _tool_obj(
                        "greet",
                        "必选+可选参数",
                        {
                            "type": "object",
                            "properties": {"name": {"type": "string"}, "greeting": {"type": "string"}},
                            "required": ["name"],
                        },
                    ),
                ]
            )
        )

    manager = MCPToolManager(
        tool_timeout_seconds=10,
        cache_ttl_seconds=cache_ttl,
        session_factory=factory,
        identity_provider=_TestIdentityProvider(),
        config_loader=config_loader
        or (
            lambda _username: [
                MCPServerConfig(
                    server_id="srv",
                    transport="streamable_http",
                    url="https://mcp.example.com/mcp",
                    identity=_identity(),
                )
            ]
        ),
    )
    return manager, opens


# ============ 配置解析 ============


def test_parse_mcp_server_config_streamable_http_ok():
    config = parse_mcp_server_config(
        {
            "id": "fs",
            "transport": "streamable_http",
            "url": "https://mcp.example.com/mcp",
            "identity": {"audience": "chatdata-test", "scope": "test:read"},
        },
        source="env",
    )
    assert config.server_id == "fs"
    assert config.transport == "streamable_http"
    assert config.url == "https://mcp.example.com/mcp"
    assert config.enabled is True


def test_parse_mcp_server_config_http_ok():
    config = parse_mcp_server_config(
        {
            "id": "remote",
            "transport": "streamable_http",
            "url": "https://mcp.example.com/mcp",
            "headers": {"k": "v"},
            "identity": {"audience": "chatdata-test", "scope": "test:read"},
        },
        source="env",
    )
    assert config.url == "https://mcp.example.com/mcp"
    assert config.headers == {"k": "v"}


def test_parse_mcp_server_config_tools_ok():
    config = parse_mcp_server_config(
        {
            "id": "srv",
            "transport": "streamable_http",
            "url": "https://mcp.example.com/mcp",
            "identity": {"audience": "chatdata-test", "scope": "test:read"},
            "tools": {
                "echo": {"label": " 回显 ", "approval": "allow", "timeout_ms": 10000},
                "greet": {"label": "问候"},
            },
        },
        source="env",
    )
    assert config.tools["echo"] == MCPToolPolicy(label="回显", approval="allow", timeout_ms=10000)
    assert config.tools["greet"] == MCPToolPolicy(label="问候", approval="ask", timeout_ms=None)
    assert config.resolve_tool("echo", 60000).timeout_ms == 10000
    assert config.resolve_tool("greet", 60000).timeout_ms == 60000
    assert config.resolve_tool("missing", 60000) == MCPToolPolicy(label="missing", approval="ask", timeout_ms=60000)


@pytest.mark.parametrize(
    "tools",
    [
        "not-a-dict",
        {"echo": "not-a-dict"},
        {" ": {"label": "x"}},
        {"echo": {"label": 1}},
        {"echo": {"approval": "deny"}},
        {"echo": {"timeout_ms": 0}},
        {"echo": {"timeout_ms": 1.5}},
        {"echo": {"timeout_ms": True}},
        {"echo": {"unknown": 1}},
    ],
)
def test_parse_mcp_server_config_rejects_invalid_tools(tools):
    with pytest.raises(MCPServerConfigError):
        parse_mcp_server_config(
            {
                "id": "ok",
                "transport": "streamable_http",
                "url": "https://mcp.example.com/mcp",
                "identity": {"audience": "chatdata-test", "scope": "test:read"},
                "tools": tools,
            },
            source="env",
        )


def test_parse_mcp_server_config_caps_tool_timeout():
    config = parse_mcp_server_config(
        {
            "id": "ok",
            "transport": "streamable_http",
            "url": "https://mcp.example.com/mcp",
            "identity": {"audience": "chatdata-test", "scope": "test:read"},
            "tools": {"slow": {"timeout_ms": 99_999_999}},
        },
        source="env",
    )
    assert config.tools["slow"].timeout_ms == 30 * 60 * 1000


@pytest.mark.parametrize("legacy_key", ["tool_labels", "tool_approvals"])
def test_parse_mcp_server_config_rejects_legacy_tool_maps(legacy_key):
    with pytest.raises(MCPServerConfigError, match="已废弃"):
        parse_mcp_server_config(
            {
                "id": "ok",
                "transport": "streamable_http",
                "url": "https://mcp.example.com/mcp",
                "identity": {"audience": "chatdata-test", "scope": "test:read"},
                legacy_key: {"echo": "allow"},
            },
            source="env",
        )


@pytest.mark.parametrize(
    "raw",
    [
        "not-a-dict",
        {},
        {"id": "bad id!", "transport": "stdio", "command": "x"},
        {"id": "ok", "transport": "websocket", "command": "x"},
        {"id": "ok", "transport": "stdio"},
        {"id": "ok", "transport": "sse"},
        {"id": "ok", "transport": "sse", "url": "ftp://x"},
        {"id": "ok", "transport": "stdio", "command": "x", "args": "no"},
        {"id": "ok", "transport": "stdio", "command": "x", "env": {"a": 1}},
        {"id": "ok", "transport": "stdio", "command": "x", "enabled": "yes"},
    ],
)
def test_parse_mcp_server_config_rejects_invalid(raw):
    with pytest.raises(MCPServerConfigError):
        parse_mcp_server_config(raw, source="env")


def test_load_mcp_server_configs_plugin_only_skips_disabled_and_rejected(monkeypatch):
    """MCP server 唯一来源为插件声明：禁用/未通过准入的条目被跳过。"""
    from apps.chat_data_app.services import plugin_loader as plugin_loader

    entries = [
        {
            "id": "off",
            "transport": "streamable_http",
            "url": "https://off.example.com/mcp",
            "identity": {"audience": "chatdata-test", "scope": "test:read"},
            "enabled": False,
        },
        {
            "id": "on",
            "transport": "streamable_http",
            "url": "https://on.example.com/mcp",
            "identity": {"audience": "chatdata-test", "scope": "test:read"},
        },
        # stdio 默认被准入拒绝
        {"id": "stdio", "transport": "stdio", "command": "npx"},
    ]
    monkeypatch.setattr(plugin_loader, "enabled_plugin_mcp_servers", lambda username=None: entries)

    configs = load_mcp_server_configs()

    assert [config.server_id for config in configs] == ["on"]


def test_load_required_plugin_mcp_server_resolves_env_placeholders(monkeypatch):
    from apps.chat_data_app.services import plugin_loader as plugin_loader

    entries = [
        {
            "id": "chatdata",
            "transport": "streamable_http",
            "url": "${CHAT_DATA_PLUGIN_CHATDATA_QUERY_MCP_URL}",
            "required": True,
            "identity": {"audience": "chatdata-query", "scope": "query:read"},
            "tools": {"query_execute": {"approval": "allow"}},
        }
    ]
    monkeypatch.setattr(plugin_loader, "enabled_plugin_mcp_servers", lambda username=None: entries)
    monkeypatch.setenv("CHAT_DATA_PLUGIN_CHATDATA_QUERY_MCP_URL", "http://127.0.0.1:3004/mcp")

    configs = load_mcp_server_configs()

    assert [config.server_id for config in configs] == ["chatdata"]
    query_config = configs[0]
    assert query_config.url == "http://127.0.0.1:3004/mcp"
    assert query_config.identity == MCPIdentityConfig(audience="chatdata-query", scope="query:read")
    assert query_config.required is True
    assert query_config.resolve_tool("query_execute", 60000).approval == "allow"


def test_load_required_plugin_mcp_server_requires_identity(monkeypatch):
    from apps.chat_data_app.services import plugin_loader as plugin_loader

    entries = [
        {
            "id": "chatdata",
            "transport": "streamable_http",
            "url": "${CHAT_DATA_PLUGIN_CHATDATA_QUERY_MCP_URL}",
            "required": True,
        }
    ]
    monkeypatch.setattr(plugin_loader, "enabled_plugin_mcp_servers", lambda username=None: entries)
    monkeypatch.setenv("CHAT_DATA_PLUGIN_CHATDATA_QUERY_MCP_URL", "http://127.0.0.1:3004/mcp")

    with pytest.raises(MCPServerConfigError, match="identity"):
        load_mcp_server_configs()


def test_load_required_plugin_mcp_server_rejects_invalid_config(monkeypatch):
    from apps.chat_data_app.services import plugin_loader as plugin_loader

    entries = [
        {
            "id": "chatdata",
            "transport": "streamable_http",
            "url": "not-a-url",
            "required": True,
            "identity": {"audience": "chatdata-query", "scope": "query:read"},
        }
    ]
    monkeypatch.setattr(plugin_loader, "enabled_plugin_mcp_servers", lambda username=None: entries)

    with pytest.raises(MCPServerConfigError, match="http"):
        load_mcp_server_configs()


# ============ 工具名 ============


def test_sanitize_mcp_tool_name():
    assert sanitize_mcp_tool_name("srv", "read_file") == "mcp_srv_read_file"
    assert sanitize_mcp_tool_name("中文", "读文件") == "mcp_______"
    long = sanitize_mcp_tool_name("s" * 80, "t" * 80)
    assert len(long) <= 64
    assert long.startswith("mcp_")
    assert sanitize_mcp_tool_name("srv", "1tool") == "mcp_srv_1tool"


# ============ 枚举 / 调用 / 健康检查 ============


@pytest.mark.asyncio
async def test_list_tools_async_enumerates_and_caches():
    manager, opens = _make_manager()
    tools = await manager.list_tools_async(user_id="10001")
    assert opens["count"] == 1
    names = {tool.qualified_name for tool in tools}
    assert "mcp_srv_echo" in names
    assert "mcp_srv_greet" in names
    echo_info = next(t for t in tools if t.qualified_name == "mcp_srv_echo")
    assert echo_info.server_id == "srv"
    assert echo_info.name == "echo"
    assert "回显" in echo_info.description
    # schema 必须从 input_schema 字段透传（回归：误取序列化 alias 会退化为空 properties）
    assert echo_info.input_schema["properties"] == {"text": {"type": "string"}}
    assert echo_info.input_schema["required"] == ["text"]
    # 命中缓存不再打开会话
    again = await manager.list_tools_async(user_id="10001")
    assert opens["count"] == 1
    assert {t.qualified_name for t in again} == names
    # 强刷重新枚举
    await manager.list_tools_async(user_id="10001", force_refresh=True)
    assert opens["count"] == 2


@pytest.mark.asyncio
async def test_list_tools_async_fail_soft_on_bad_server():
    def config_loader(_username):
        return [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity(),
            ),
            MCPServerConfig(
                server_id="bad",
                transport="streamable_http",
                url="https://bad.example.com/mcp",
                identity=_identity(),
            ),
        ]

    manager, _opens = _make_manager(config_loader=config_loader)
    tools = await manager.list_tools_async(user_id="10001")
    assert {t.server_id for t in tools} == {"srv"}


@pytest.mark.asyncio
async def test_list_tools_async_fails_closed_for_required_server():
    @asynccontextmanager
    async def factory(_config):
        raise RuntimeError("query mcp unavailable")
        yield

    manager = MCPToolManager(
        tool_timeout_seconds=10,
        cache_ttl_seconds=60,
        session_factory=factory,
        identity_provider=_TestIdentityProvider(),
        config_loader=lambda _username: [
            MCPServerConfig(
                server_id="required",
                transport="streamable_http",
                url="https://query.example.com/mcp",
                required=True,
                identity=_identity(),
            )
        ],
    )

    with pytest.raises(MCPRequiredServerError, match="query mcp unavailable"):
        await manager.list_tools_async(user_id="10001")


@pytest.mark.asyncio
async def test_list_tools_async_dedupes_colliding_qualified_names():
    def config_loader(_username):
        return [
            MCPServerConfig(
                server_id="s" * 80,
                transport="streamable_http",
                url="https://long.example.com/mcp",
                identity=_identity(),
            )
        ]

    manager, _opens = _make_manager(config_loader=config_loader)
    tools = await manager.list_tools_async(user_id="10001")
    qualified = [t.qualified_name for t in tools]
    assert len(qualified) == len(set(qualified))


@pytest.mark.asyncio
async def test_list_tools_async_tools_config_and_fallback():
    """tools 命中原始工具名时透传 label/approval/timeout，未配置的工具走默认。"""

    def config_loader(_username):
        return [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity(),
                tools={"echo": MCPToolPolicy(label="回显输入", approval="allow", timeout_ms=12000)},
            ),
        ]

    manager, _opens = _make_manager(config_loader=config_loader)
    tools = await manager.list_tools_async(user_id="10001")
    by_qualified = {t.qualified_name: t for t in tools}
    assert by_qualified["mcp_srv_echo"].label == "回显输入"
    assert by_qualified["mcp_srv_echo"].approval == "allow"
    assert by_qualified["mcp_srv_echo"].timeout_ms == 12000
    assert by_qualified["mcp_srv_echo"].configured is True
    assert by_qualified["mcp_srv_greet"].label == "greet"
    assert by_qualified["mcp_srv_greet"].timeout_ms == 10000
    assert by_qualified["mcp_srv_greet"].configured is False


@pytest.mark.asyncio
async def test_list_tools_async_invalidates_on_config_change():
    """工具策略（approval）变化后，TTL 未到也要重新枚举，不能继续吐旧档位。"""
    state = {"approval": "allow"}

    def config_loader(_username):
        return [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity(),
                tools={"echo": MCPToolPolicy(approval=state["approval"])},
            ),
        ]

    manager, opens = _make_manager(config_loader=config_loader)
    first = {t.qualified_name: t for t in await manager.list_tools_async(user_id="10001")}
    assert first["mcp_srv_echo"].approval == "allow"

    state["approval"] = "ask"
    second = {t.qualified_name: t for t in await manager.list_tools_async(user_id="10001")}
    assert second["mcp_srv_echo"].approval == "ask"
    assert opens["count"] == 2


def test_session_timeout_covers_longest_tool_timeout():
    manager = MCPToolManager(
        tool_timeout_seconds=10,
        session_factory=lambda _config: None,
        config_loader=lambda _username: [],
    )
    config = MCPServerConfig(
        server_id="srv",
        transport="streamable_http",
        url="https://mcp.example.com/mcp",
        identity=_identity(),
        tools={"slow": MCPToolPolicy(timeout_ms=120_000)},
    )
    assert manager._session_timeout_seconds(config) == 120


def test_dedupe_qualified_names_preserves_timeout_and_configured():
    from apps.agent_app.mcp.manager import _dedupe_qualified_names

    infos = [
        MCPToolInfo(
            server_id="s",
            name="t",
            qualified_name="mcp_s_t",
            description="",
            input_schema={},
            label="甲",
            timeout_ms=1000,
            configured=True,
        ),
        MCPToolInfo(
            server_id="s",
            name="t",
            qualified_name="mcp_s_t",
            description="",
            input_schema={},
            label="乙",
            timeout_ms=2000,
            configured=False,
        ),
    ]
    out = _dedupe_qualified_names(infos)
    assert [t.qualified_name for t in out] == ["mcp_s_t", "mcp_s_t_1"]
    assert [t.label for t in out] == ["甲", "乙"]
    assert [t.timeout_ms for t in out] == [1000, 2000]
    assert [t.configured for t in out] == [True, False]


@pytest.mark.asyncio
async def test_call_tool_async_returns_text():
    manager, _opens = _make_manager()
    result = await manager.call_tool_async("srv", "echo", {"text": "hi"}, user_id="10001")
    assert result == "echo: hi"


@pytest.mark.asyncio
async def test_call_tool_async_injects_only_request_meta():
    captured = {}

    @asynccontextmanager
    async def factory(_config):
        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def call_tool(self, name, arguments, *, meta=None):
                captured.update(name=name, arguments=arguments, meta=meta)
                return _call_result("ok")

        yield Client()

    manager = MCPToolManager(
        tool_timeout_seconds=10,
        session_factory=factory,
        identity_provider=_TestIdentityProvider(),
        config_loader=lambda _username: [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity("chatdata-query", "query:read"),
            )
        ],
    )

    result = await manager.call_tool_async(
        "srv",
        "echo",
        {"text": "hi"},
        username="测试用户",
        user_id="10001",
        user_name="测试用户",
        request_time="2026-12-03 18:00:00",
        conversation_id="conv_a",
        query_text="查交易",
    )

    assert result == "ok"
    assert captured["arguments"] == {"text": "hi"}
    assert captured["meta"] == {
        "request_time": "2026-12-03 18:00:00",
        "conversation_id": "conv_a",
        "query_text": "查交易",
    }


def test_parse_mcp_identity_config_is_explicit():
    config = parse_mcp_server_config(
        {
            "id": "srv",
            "transport": "streamable_http",
            "url": "https://mcp.example.com/mcp",
            "identity": {"audience": "chatdata-query", "scope": "query:read"},
        },
        source="test",
    )

    assert config.identity.audience == "chatdata-query"
    assert config.identity.scope == "query:read"


@pytest.mark.parametrize(
    "identity",
    [
        None,
        {"audience": "chatdata-query"},
        {"scope": "query:read"},
        {"audience": "chatdata-query", "scope": "query:read", "mode": "jwt"},
    ],
)
def test_parse_mcp_identity_config_rejects_ambiguity(identity):
    with pytest.raises(MCPServerConfigError):
        parse_mcp_server_config(
            {
                "id": "srv",
                "transport": "streamable_http",
                "url": "https://mcp.example.com/mcp",
                **({"identity": identity} if identity is not None else {}),
            },
            source="test",
        )


def test_parse_mcp_identity_rejects_static_authorization_header():
    with pytest.raises(MCPServerConfigError, match="Authorization"):
        parse_mcp_server_config(
            {
                "id": "srv",
                "transport": "streamable_http",
                "url": "https://mcp.example.com/mcp",
                "headers": {"Authorization": "Bearer static"},
                "identity": {"audience": "chatdata-query", "scope": "query:read"},
            },
            source="test",
        )


@pytest.mark.asyncio
async def test_call_tool_mints_jwt_per_call_and_omits_identity_meta():
    captured: dict[str, object] = {}
    calls: list[dict[str, object]] = []

    class _IdentityProvider:
        def __init__(self):
            self.requests = []
            self.count = 0

        def issue_access_token(self, request):
            self.count += 1
            self.requests.append(request)
            return McpAccessToken(
                token=f"signed-{self.count}",
                expires_at=int(time.time()) + 60,
                jti=f"jti-{self.count}",
            )

    identity_provider = _IdentityProvider()

    @asynccontextmanager
    async def factory(config):
        captured["config"] = config

        class Client:
            async def call_tool(self, name, arguments, *, meta=None):
                captured.update(name=name, arguments=arguments, meta=meta)
                calls.append({"meta": meta, "arguments": arguments})
                return _call_result("ok")

        yield Client()

    manager = MCPToolManager(
        tool_timeout_seconds=10,
        session_factory=factory,
        identity_provider=identity_provider,
        config_loader=lambda _username: [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                headers={"X-Client": "chatdata"},
                identity=MCPIdentityConfig(audience="chatdata-query", scope="query:read"),
            )
        ],
    )

    await manager.call_tool_async(
        "srv",
        "echo",
        {"text": "hi"},
        username="测试用户",
        user_id="10001",
        request_time="2026-12-04 12:00:00",
        conversation_id="conv_a",
        query_text="查交易",
        project_id="project_a",
    )
    await manager.call_tool_async(
        "srv",
        "echo",
        {"text": "second"},
        username="测试用户",
        user_id="10001",
        conversation_id="conv_a",
        project_id="project_a",
    )

    first_request = identity_provider.requests[0]
    assert first_request.user_id == "10001"
    assert first_request.user_name == "测试用户"
    assert first_request.project_id == "project_a"
    assert first_request.conversation_id == "conv_a"
    assert identity_provider.count == 2
    assert captured["config"].headers == {"X-Client": "chatdata", "Authorization": "Bearer signed-2"}
    assert calls[0]["meta"] == {
        "conversation_id": "conv_a",
        "query_text": "查交易",
        "request_time": "2026-12-04 12:00:00",
    }
    assert "user_id" not in calls[0]["meta"]
    assert "user_name" not in calls[0]["meta"]


@pytest.mark.asyncio
async def test_call_tool_fails_closed_without_user_or_token(monkeypatch):
    @asynccontextmanager
    async def factory(_config):
        class Client:
            async def call_tool(self, name, arguments, *, meta=None):
                return _call_result("must-not-run")

        yield Client()

    config = MCPServerConfig(
        server_id="srv",
        transport="streamable_http",
        url="https://mcp.example.com/mcp",
        identity=MCPIdentityConfig(audience="chatdata-query", scope="query:read"),
    )
    manager = MCPToolManager(
        session_factory=factory,
        config_loader=lambda _username: [config],
    )

    with pytest.raises(RuntimeError, match="requires user_id"):
        await manager.call_tool_async("srv", "echo", {})

    class _ExpiredProvider:
        def issue_access_token(self, _request):
            return McpAccessToken(token="expired", expires_at=int(time.time()) - 1, jti="jti")

    manager._identity_provider = _ExpiredProvider()
    with pytest.raises(RuntimeError, match="expired"):
        await manager.call_tool_async("srv", "echo", {}, user_id="10001")

    manager._identity_provider = None

    def unavailable(_request):
        raise RuntimeError("identity unavailable")

    monkeypatch.setattr(manager_module, "issue_mcp_access_token", unavailable)
    with pytest.raises(RuntimeError, match="identity unavailable"):
        await manager.call_tool_async("srv", "echo", {}, user_id="10001")


def test_build_mcp_caller_meta_contains_no_identity():
    meta = manager_module.build_mcp_caller_meta(
        request_time="2026-12-04 12:00:00",
        conversation_id="conv_a",
    )

    assert meta == {"conversation_id": "conv_a", "request_time": "2026-12-04 12:00:00"}


@pytest.mark.asyncio
async def test_mcp_tools_and_calls_are_scoped_by_username():
    def config_loader(username):
        if username != "张三":
            return []
        return [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity(),
            )
        ]

    manager, opens = _make_manager(config_loader=config_loader)

    assert await manager.list_tools_async(username="李四", user_id="10002") == []
    assert opens["count"] == 0
    assert {tool.qualified_name for tool in await manager.list_tools_async(username="张三", user_id="10001")} >= {
        "mcp_srv_echo",
        "mcp_srv_greet",
    }
    with pytest.raises(ValueError, match="MCP server 未配置"):
        await manager.call_tool_async("srv", "echo", {"text": "blocked"}, username="李四", user_id="10002")
    assert (
        await manager.call_tool_async("srv", "echo", {"text": "allowed"}, username="张三", user_id="10001")
        == "echo: allowed"
    )


@pytest.mark.asyncio
async def test_call_tool_async_optional_param_defaults():
    manager, _opens = _make_manager()
    result = await manager.call_tool_async("srv", "greet", {"name": "world"}, user_id="10001")
    assert result == "hello, world"


@pytest.mark.asyncio
async def test_call_tool_async_marks_input_required_result():
    """MRTR（SEP-2322）：input_required 中间结果必须显式标记，不能被当成最终答案。"""

    @asynccontextmanager
    async def factory(config: MCPServerConfig):
        class InputRequiredClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def list_tools(self):
                return _list_result([])

            async def call_tool(self, name, arguments):
                return _call_result("请补充查询时间范围", result_type="input_required")

        yield InputRequiredClient()

    manager = MCPToolManager(
        tool_timeout_seconds=10,
        session_factory=factory,
        identity_provider=_TestIdentityProvider(),
        config_loader=lambda _username: [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity(),
            )
        ],
    )
    result = await manager.call_tool_async("srv", "ask", {}, user_id="10001")
    assert result.startswith("[mcp tool input_required]")


@pytest.mark.asyncio
async def test_list_tools_async_adopts_server_ttl_hint():
    """2026-07-28 CacheableResult：服务端 ttlMs 提示应缩短本地缓存 TTL。"""

    @asynccontextmanager
    async def factory(config: MCPServerConfig):
        yield _fake_client(
            lambda: _list_result(
                [_tool_obj("echo", "回显", {"type": "object", "properties": {}})],
                ttl_ms=30_000,
            )
        )

    manager = MCPToolManager(
        tool_timeout_seconds=10,
        cache_ttl_seconds=300,
        session_factory=factory,
        identity_provider=_TestIdentityProvider(),
        config_loader=lambda _username: [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity(),
            )
        ],
    )
    await manager.list_tools_async(user_id="10001")
    # 基础 TTL 不被永久改写；生效 TTL 取服务端提示换算的更短者
    assert manager._cache_ttl == 300
    assert manager._effective_cache_ttl == 30  # 30000ms → 30s


@pytest.mark.asyncio
async def test_call_tool_async_unknown_server_raises():
    manager, _opens = _make_manager()
    with pytest.raises(ValueError, match="MCP server 未配置"):
        await manager.call_tool_async("nope", "echo", {})


@pytest.mark.asyncio
async def test_check_health_async():
    manager, _opens = _make_manager()
    assert await manager.check_health_async("srv", user_id="10001") is True
    assert await manager.check_health_async("bad", user_id="10001") is False
    assert await manager.check_health_async("missing", user_id="10001") is False
    assert await manager.check_health_async("srv") is False


def test_sync_bridge_list_tools():
    """同步入口（装配路径）：无事件循环时直接 asyncio.run。"""
    manager, _opens = _make_manager()
    tools = manager.list_tools(user_id="10001")
    assert {t.qualified_name for t in tools} >= {"mcp_srv_echo", "mcp_srv_greet"}


# ============ LangChain 包装 ============


@pytest.mark.asyncio
async def test_build_langchain_tools_schema_and_call():
    manager, _opens = _make_manager()
    tools_info = await manager.list_tools_async(user_id="10001", force_refresh=True)

    async def _call_as_user(server_id, tool_name, arguments):
        return await manager.call_tool_async(server_id, tool_name, arguments, user_id="10001")

    wrapped = build_langchain_tools(tools_info, call_tool_async=_call_as_user)
    by_name = {tool.name: tool for tool in wrapped}
    assert set(by_name) == {"mcp_srv_echo", "mcp_srv_greet"}
    echo_tool = by_name["mcp_srv_echo"]
    schema = echo_tool.args_schema.model_json_schema()
    assert schema["properties"]["text"]["type"] == "string"
    assert "text" in schema.get("required", [])
    greet_tool = by_name["mcp_srv_greet"]
    greet_schema = greet_tool.args_schema.model_json_schema()
    assert "greeting" not in greet_schema.get("required", [])
    result = await echo_tool.coroutine(text="hello")
    assert result == "echo: hello"


@pytest.mark.asyncio
async def test_build_langchain_tools_metadata_display_name():
    """label 随 StructuredTool.metadata 透传；无 label 的工具不下发 metadata。"""
    tools_info = [
        MCPToolInfo(
            server_id="srv",
            name="echo",
            qualified_name="mcp_srv_echo",
            description="回显输入文本",
            input_schema={"type": "object", "properties": {}},
            label="回显输入",
        ),
        MCPToolInfo(
            server_id="srv",
            name="raw",
            qualified_name="mcp_srv_raw",
            description="",
            input_schema={"type": "object", "properties": {}},
        ),
    ]

    async def _call(_server_id, _tool_name, _payload):
        return ""

    wrapped = build_langchain_tools(tools_info, call_tool_async=_call)
    by_name = {tool.name: tool for tool in wrapped}
    assert by_name["mcp_srv_echo"].metadata == {
        "origin": "mcp",
        "mcp_server_id": "srv",
        "mcp_tool_name": "echo",
        "display_name": "回显输入",
    }
    # 无 label 时仍带来源信息（审批卡展示用），只是没有 display_name
    assert by_name["mcp_srv_raw"].metadata == {
        "origin": "mcp",
        "mcp_server_id": "srv",
        "mcp_tool_name": "raw",
    }


def test_get_mcp_tool_display_name_reads_singleton_cache():
    """展示名解析只读进程级缓存：命中返回 label，未命中/空名返回空串。"""
    manager = reset_mcp_tool_manager(tool_timeout_seconds=10, cache_ttl_seconds=60)
    try:
        manager._tools_cache = [
            MCPToolInfo(
                server_id="srv",
                name="echo",
                qualified_name="mcp_srv_echo",
                description="",
                input_schema={},
                label="回显输入",
            ),
        ]
        assert get_mcp_tool_display_name("mcp_srv_echo") == "回显输入"
        assert get_mcp_tool_display_name("mcp_srv_missing") == ""
        assert get_mcp_tool_display_name("") == ""
    finally:
        manager._tools_cache = None


# ============ 装配入口（零配置零开销） ============


def test_load_mcp_tools_empty_without_config(monkeypatch):
    from apps.agent_app.mcp import manager as mcp_manager
    from apps.chat_data_app.services import plugin_loader as plugin_loader

    monkeypatch.setattr(plugin_loader, "enabled_plugin_mcp_servers", lambda username=None: [])
    assert mcp_manager.load_mcp_tools() == []


@pytest.mark.asyncio
async def test_load_mcp_tools_binds_username_to_enumeration_and_invocation(monkeypatch):
    from apps.agent_app.mcp import manager as mcp_manager

    calls: list[tuple[str, str | None, str | None, str | None, str | None]] = []
    info = MCPToolInfo(
        server_id="srv",
        name="echo",
        qualified_name="mcp_srv_echo",
        description="回显",
        input_schema={"type": "object", "properties": {"text": {"type": "string"}}},
    )

    class _Manager:
        def list_tools(
            self,
            *,
            username=None,
            user_id=None,
            user_name=None,
            project_id=None,
            conversation_id=None,
            force_refresh: bool = False,
        ):
            calls.append(("list", username, user_id, user_name, project_id))
            return [info] if username == "张三" else []

        async def call_tool_async(
            self,
            server_id,
            tool_name,
            arguments,
            *,
            username=None,
            user_id=None,
            user_name=None,
            request_time=None,
            conversation_id=None,
            query_text=None,
            project_id=None,
        ):
            calls.append(("call", username, user_id, user_name, project_id))
            return f"{server_id}/{tool_name}:{arguments['text']}"

    monkeypatch.setattr(mcp_manager, "load_mcp_server_configs", lambda username=None: [object()])
    monkeypatch.setattr(mcp_manager, "get_mcp_tool_manager", lambda: _Manager())

    tools = mcp_manager.load_mcp_tools(username="张三", user_id="10001", project_id="project_a")
    assert [tool.name for tool in tools] == ["mcp_srv_echo"]
    assert await tools[0].coroutine(text="hi") == "srv/echo:hi"
    assert calls == [
        ("list", "张三", "10001", "张三", "project_a"),
        ("call", "张三", "10001", "张三", "project_a"),
    ]


# ============ 插件 MCP 配置合并 ============


def test_load_mcp_server_configs_uses_plugin_entries_only(monkeypatch):
    """插件声明的 MCP server 是当前唯一来源：禁用/重复 id/非法条目各有归宿。

    - 重复 id：后到者告警后忽略；
    - 插件条目 enabled=false：跳过；
    - 非 streamable_http 传输：拒绝；
    - 非法条目：忽略不阻断。

    告警走项目自定义日志器（handler 绑定全局流，caplog/capsys/capfd 均收不到），
    直接替换 config 模块的 logger 为内存记录器。
    """
    from types import SimpleNamespace

    from apps.agent_app.mcp import config as mcp_config
    from apps.chat_data_app.services import plugin_loader as plugin_loader

    records: list[str] = []
    monkeypatch.setattr(
        mcp_config,
        "logger",
        SimpleNamespace(warning=lambda msg, *args: records.append(msg % args if args else str(msg))),
    )
    plugin_entries = [
        {
            "id": "docs",
            "transport": "streamable_http",
            "url": "https://docs.example.com/mcp",
            "identity": {"audience": "chatdata-test", "scope": "test:read"},
        },
        {
            "id": "docs",
            "transport": "streamable_http",
            "url": "https://dup.example.com/mcp",
            "identity": {"audience": "chatdata-test", "scope": "test:read"},
        },
        {
            "id": "off",
            "transport": "streamable_http",
            "url": "https://off.example.com/mcp",
            "identity": {"audience": "chatdata-test", "scope": "test:read"},
            "enabled": False,
        },
        {"id": "search", "transport": "sse", "url": "https://search.example.com/sse"},
        {"id": "bad id", "transport": "carrier-pigeon", "url": "https://x.example.com"},
    ]
    monkeypatch.setattr(plugin_loader, "enabled_plugin_mcp_servers", lambda username=None: plugin_entries)

    configs = load_mcp_server_configs()

    assert [config.server_id for config in configs] == ["docs"]
    assert configs[0].url == "https://docs.example.com/mcp"
    assert any("MCP server id 重复" in message for message in records)
    assert any("transport 只支持" in message for message in records)


@pytest.mark.asyncio
async def test_list_tools_async_keeps_ask_allow_approval_policy():
    def config_loader(_username):
        return [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity(),
                tools={"echo": MCPToolPolicy(approval="allow"), "greet": MCPToolPolicy(approval="ask")},
            ),
        ]

    manager, _opens = _make_manager(config_loader=config_loader)
    tools = await manager.list_tools_async(user_id="10001")
    by_name = {tool.name: tool for tool in tools}
    assert by_name["echo"].approval == "allow"
    assert by_name["greet"].approval == "ask"


def test_dedupe_qualified_names_preserves_approval():
    from apps.agent_app.mcp.manager import _dedupe_qualified_names

    infos = [
        MCPToolInfo(
            server_id="s", name="t", qualified_name="mcp_s_t", description="", input_schema={}, approval="allow"
        ),
        MCPToolInfo(server_id="s", name="t", qualified_name="mcp_s_t", description="", input_schema={}, approval="ask"),
    ]
    out = _dedupe_qualified_names(infos)
    assert [t.approval for t in out] == ["allow", "ask"]


@pytest.mark.asyncio
async def test_call_tool_async_translates_wait_for_timeout():
    from contextlib import asynccontextmanager

    class SlowClient:
        async def call_tool(self, name, arguments):
            raise TimeoutError("inner timeout")

    @asynccontextmanager
    async def factory(_config):
        yield SlowClient()

    manager = MCPToolManager(
        tool_timeout_seconds=1,
        session_factory=factory,
        identity_provider=_TestIdentityProvider(),
        config_loader=lambda _username: [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity(),
            )
        ],
    )
    with pytest.raises(TimeoutError, match="MCP tool srv/slow timed out after 1s"):
        await manager.call_tool_async("srv", "slow", {}, user_id="10001")


@pytest.mark.asyncio
async def test_call_tool_async_unwraps_taskgroup_timeout():
    from contextlib import asynccontextmanager

    class SlowClient:
        async def call_tool(self, name, arguments):
            raise ExceptionGroup("unhandled errors in a TaskGroup", [TimeoutError("inner")])

    @asynccontextmanager
    async def factory(_config):
        yield SlowClient()

    manager = MCPToolManager(
        tool_timeout_seconds=1,
        session_factory=factory,
        identity_provider=_TestIdentityProvider(),
        config_loader=lambda _username: [
            MCPServerConfig(
                server_id="srv",
                transport="streamable_http",
                url="https://mcp.example.com/mcp",
                identity=_identity(),
            )
        ],
    )
    with pytest.raises(TimeoutError, match="MCP tool srv/slow timed out after 1s"):
        await manager.call_tool_async("srv", "slow", {}, user_id="10001")


@pytest.mark.asyncio
async def test_tool_description_is_truncated_to_admission_limit(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_MCP_MAX_TOOL_DESCRIPTION_CHARS", "5")
    warnings: list[str] = []
    monkeypatch.setattr(
        manager_module.logger,
        "warning",
        lambda message, *args, **kwargs: warnings.append(str(message) % args if args else str(message)),
    )
    manager, _opens = _make_manager()
    tools = await manager.list_tools_async(user_id="10001")
    assert tools
    assert all(len(tool.description) <= 5 for tool in tools)
    assert any("tool_description_too_long" in message for message in warnings)


def test_default_mcp_connect_timeout_is_independent(monkeypatch):
    monkeypatch.delenv("CHAT_DATA_MCP_CONNECT_TIMEOUT_SECONDS", raising=False)
    assert default_mcp_connect_timeout_seconds() == 15
    monkeypatch.setenv("CHAT_DATA_MCP_CONNECT_TIMEOUT_SECONDS", "7")
    assert default_mcp_connect_timeout_seconds() == 7
