"""Hello MCP server 模板的 HTTP/HTTPS 启动分支。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
import uvicorn

_SERVER_PATH = (
    Path(__file__).resolve().parents[2] / "agent_core" / "mcp" / "template" / "hello-mcp-server" / "server.py"
)


def _load_template_server(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.setenv("MCP_IDENTITY_AUDIENCE", "hello-http")
    monkeypatch.syspath_prepend(str(_SERVER_PATH.parent))
    spec = importlib.util.spec_from_file_location("hello_mcp_template_server_for_test", _SERVER_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def test_template_main_uses_http_without_tls_files(monkeypatch: pytest.MonkeyPatch):
    module = _load_template_server(monkeypatch)
    monkeypatch.setattr(module, "validate_auth_configuration", lambda: None)
    monkeypatch.setenv("MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("MCP_PORT", "9000")
    monkeypatch.delenv("MCP_SSL_CERTFILE", raising=False)
    monkeypatch.delenv("MCP_SSL_KEYFILE", raising=False)
    app = object()
    app_calls: dict[str, object] = {}
    run_calls: dict[str, object] = {}
    monkeypatch.setattr(module.mcp, "streamable_http_app", lambda **kwargs: app_calls.update(kwargs) or app)
    monkeypatch.setattr(uvicorn, "run", lambda actual_app, **kwargs: run_calls.update(app=actual_app, **kwargs))

    module.main()

    assert app_calls == {"streamable_http_path": "/mcp", "host": "127.0.0.1"}
    assert run_calls == {
        "app": app,
        "host": "127.0.0.1",
        "port": 9000,
        "ssl_certfile": None,
        "ssl_keyfile": None,
    }


def test_template_main_uses_https_when_cert_and_key_are_configured(monkeypatch: pytest.MonkeyPatch):
    module = _load_template_server(monkeypatch)
    monkeypatch.setattr(module, "validate_auth_configuration", lambda: None)
    monkeypatch.setenv("MCP_HOST", "0.0.0.0")
    monkeypatch.setenv("MCP_PORT", "8443")
    monkeypatch.setenv("MCP_SSL_CERTFILE", "/etc/ssl/certs/mcp.crt")
    monkeypatch.setenv("MCP_SSL_KEYFILE", "/etc/ssl/private/mcp.key")
    app = object()
    app_calls: dict[str, object] = {}
    run_calls: dict[str, object] = {}
    monkeypatch.setattr(module.mcp, "streamable_http_app", lambda **kwargs: app_calls.update(kwargs) or app)
    monkeypatch.setattr(uvicorn, "run", lambda actual_app, **kwargs: run_calls.update(app=actual_app, **kwargs))

    module.main()

    assert app_calls == {"streamable_http_path": "/mcp", "host": "0.0.0.0"}
    assert run_calls == {
        "app": app,
        "host": "0.0.0.0",
        "port": 8443,
        "ssl_certfile": "/etc/ssl/certs/mcp.crt",
        "ssl_keyfile": "/etc/ssl/private/mcp.key",
    }


def test_template_main_rejects_only_one_tls_file(monkeypatch: pytest.MonkeyPatch):
    module = _load_template_server(monkeypatch)
    monkeypatch.setattr(module, "validate_auth_configuration", lambda: None)
    monkeypatch.setenv("MCP_SSL_CERTFILE", "/etc/ssl/certs/mcp.crt")
    monkeypatch.delenv("MCP_SSL_KEYFILE", raising=False)

    with pytest.raises(RuntimeError, match="必须同时配置"):
        module.main()
