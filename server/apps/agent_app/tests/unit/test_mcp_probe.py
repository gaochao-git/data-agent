"""MCP 工具探测的单元测试。"""

import asyncio
import ssl
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from mcp.shared.exceptions import MCPError

from apps.agent_app.agent_admin.services import plugin_installer as installer
from apps.agent_app.agent_core.mcp import probe


def test_probe_mcp_server_tools_returns_summary(monkeypatch):
    class FakeClient:
        async def list_tools(self):
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(
                        name="echo",
                        description="回显\n\nArgs:\n    text: 输入文本",
                        input_schema={
                            "type": "object",
                            "properties": {"text": {"type": "string", "description": "输入文本"}},
                            "required": ["text"],
                        },
                    ),
                    SimpleNamespace(name="add", description=None, input_schema={}),
                ]
            )

    @asynccontextmanager
    async def fake_session(_config):
        yield FakeClient()

    def authorize(config, **_kwargs):
        return config, SimpleNamespace(token="test", expires_at=1, jti="test")

    monkeypatch.setattr(probe, "authorize_mcp_server_config", authorize)
    monkeypatch.setattr(probe, "open_mcp_session", fake_session)
    result = asyncio.run(probe.probe_mcp_server_tools(SimpleNamespace(), user_id="10001"))
    assert result[0]["description"] == "回显"
    assert result[0]["parameters"] == [{"name": "text", "type": "string", "description": "输入文本", "required": True}]
    assert result[1] == {"name": "add", "description": "", "parameters": []}

    with_schema = asyncio.run(
        probe.probe_mcp_server_tools(SimpleNamespace(), user_id="10001", include_input_schema=True)
    )
    assert with_schema[0]["input_schema"]["required"] == ["text"]


def test_installer_probe_tools_adds_approval(monkeypatch):
    entry = {
        "id": "demo",
        "transport": "streamable_http",
        "url": "https://mcp.example.com/mcp",
        "identity": {"audience": "chatdata-demo"},
        "tools": {"mcp_demo_echo": {"label": "回显", "approval": "allow", "timeout_ms": 12000}},
    }
    metadata = SimpleNamespace(manifest=SimpleNamespace(mcp_servers=(entry,)))
    monkeypatch.setattr(installer, "load_plugins_metadata", lambda: {"p": metadata})

    async def fake_probe(_config, *, user_id, user_name, include_input_schema):
        assert user_id == "10001"
        assert user_name == "测试用户"
        assert include_input_schema is True
        return [
            {"name": "mcp_demo_echo", "description": "回显", "input_schema": {}},
            {"name": "mcp_demo_add", "description": "加法", "input_schema": {}},
        ]

    monkeypatch.setattr(installer, "_probe_mcp_server_tools", fake_probe)
    result = asyncio.run(
        installer.probe_mcp_server_tools(
            "p",
            "demo",
            user_id="10001",
            user_name="测试用户",
        )
    )
    assert result["tools"][0]["label"] == "回显"
    assert result["tools"][0]["approval"] == "allow"
    assert result["tools"][0]["timeout_ms"] == 12000
    assert result["tools"][0]["configured"] is True
    assert result["tools"][1]["label"] == "mcp_demo_add"
    assert result["tools"][1]["approval"] == "ask"
    assert result["tools"][1]["configured"] is False


def test_installer_probe_rejects_tools_failing_runtime_admission(monkeypatch):
    entry = {
        "id": "demo",
        "transport": "streamable_http",
        "url": "https://mcp.example.com/mcp",
    }
    metadata = SimpleNamespace(manifest=SimpleNamespace(mcp_servers=(entry,)))
    monkeypatch.setattr(installer, "load_plugins_metadata", lambda: {"p": metadata})

    async def fake_probe(_config, **kwargs):
        assert kwargs["include_input_schema"] is True
        return []

    monkeypatch.setattr(installer, "_probe_mcp_server_tools", fake_probe)

    with pytest.raises(ValueError, match="工具准入未通过"):
        asyncio.run(
            installer.probe_mcp_server_tools(
                "p",
                "demo",
                user_id="10001",
                user_name="测试用户",
            )
        )


def test_installer_probe_rejects_config_failing_runtime_admission(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_MCP_REQUIRE_HTTPS", "true")
    entry = {
        "id": "demo",
        "transport": "streamable_http",
        "url": "http://mcp.example.com/mcp",
    }
    metadata = SimpleNamespace(manifest=SimpleNamespace(mcp_servers=(entry,)))
    monkeypatch.setattr(installer, "load_plugins_metadata", lambda: {"p": metadata})
    called = []

    async def fake_probe(*_args, **_kwargs):
        called.append(True)
        return []

    monkeypatch.setattr(installer, "_probe_mcp_server_tools", fake_probe)

    with pytest.raises(ValueError, match="未通过准入"):
        asyncio.run(
            installer.probe_mcp_server_tools(
                "p",
                "demo",
                user_id="10001",
                user_name="测试用户",
            )
        )
    assert called == []


def test_installer_probe_rejects_unknown_plugin_and_server(monkeypatch):
    monkeypatch.setattr(installer, "load_plugins_metadata", lambda: {})
    with pytest.raises(ValueError, match="插件不存在"):
        asyncio.run(installer.probe_mcp_server_tools("missing", "demo", user_id="10001"))

    entry = {"id": "demo", "transport": "streamable_http", "url": "https://mcp.example.com/mcp"}
    metadata = SimpleNamespace(manifest=SimpleNamespace(mcp_servers=(entry,)))
    monkeypatch.setattr(installer, "load_plugins_metadata", lambda: {"p": metadata})
    with pytest.raises(ValueError, match="未声明"):
        asyncio.run(installer.probe_mcp_server_tools("p", "missing", user_id="10001"))


def test_installer_probe_rejects_ontology_placeholder_url(monkeypatch):
    """本体 MCP 地址含 {ontology_name} 占位：脱离本体上下文无法探测，直接给可读提示。"""
    entry = {
        "id": "ontology",
        "transport": "streamable_http",
        "url": "http://127.0.0.1:5001/ontology/{ontology_name}/mcp",
    }
    metadata = SimpleNamespace(manifest=SimpleNamespace(mcp_servers=(entry,)))
    monkeypatch.setattr(installer, "load_plugins_metadata", lambda: {"p": metadata})

    with pytest.raises(ValueError, match="本体上下文"):
        asyncio.run(installer.probe_mcp_server_tools("p", "ontology", user_id="10001"))


def test_describe_mcp_probe_error_identifies_certificate_failure():
    error = ExceptionGroup(
        "unhandled errors",
        [ssl.SSLCertVerificationError(1, "certificate is not trusted")],
    )
    message = probe.describe_mcp_probe_error(error, SimpleNamespace(url="https://localhost:18443/mcp"))

    assert "HTTPS 证书校验失败" in message
    assert "tls_verify:false" in message


def test_describe_mcp_probe_error_explains_jwt_identity_error():
    error = ExceptionGroup(
        "unhandled errors",
        [MCPError(-32603, "Server returned an error response")],
    )
    message = probe.describe_mcp_probe_error(error, SimpleNamespace(url="https://localhost:18443/mcp"))

    assert "MCP server 返回错误（-32603）" in message
    assert "mcp_servers[].id" in message
    assert "MCP_IDENTITY_AUDIENCE" in message


@pytest.mark.parametrize(
    ("inner", "expected"),
    [
        (TimeoutError("timed out"), "超时"),
        (OSError(61, "Connection refused"), "连接 MCP server 失败"),
    ],
)
def test_describe_mcp_probe_error_handles_network_failures(inner, expected):
    message = probe.describe_mcp_probe_error(
        ExceptionGroup("unhandled errors", [inner]),
        SimpleNamespace(url="https://localhost:18443/mcp"),
    )
    assert expected in message


def test_installer_probe_turns_transport_failure_into_actionable_value_error(monkeypatch):
    entry = {"id": "demo", "transport": "streamable_http", "url": "https://localhost:18443/mcp"}
    metadata = SimpleNamespace(manifest=SimpleNamespace(mcp_servers=(entry,)))
    monkeypatch.setattr(installer, "load_plugins_metadata", lambda: {"p": metadata})

    async def fake_probe(*_args, **_kwargs):
        raise ExceptionGroup("unhandled errors", [ssl.SSLCertVerificationError(1, "certificate is not trusted")])

    monkeypatch.setattr(installer, "_probe_mcp_server_tools", fake_probe)

    with pytest.raises(ValueError, match="HTTPS 证书校验失败"):
        asyncio.run(installer.probe_mcp_server_tools("p", "demo", user_id="10001"))
