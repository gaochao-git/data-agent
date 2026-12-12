"""把四个 MCP server 挂到主 FastAPI 进程。

四个 server 共用主 API 端口，通过路径区分：

- ``/mcp/semantic``
- ``/mcp/ontology``
- ``/mcp/dashboard``
- ``/mcp/ontology-modeling``

MCP 2026-07-28 协议本身是无状态的；``MCP_STATELESS_HTTP`` 只影响 SDK 对旧协议
客户端的兼容路径。本项目客户端与 server 同为 2.x，默认开启无状态模式，便于多进程
和多节点水平扩容。
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer

from .auth import validate_auth_configuration
from .tools import build_server

MCP_MOUNTS = {
    "semantic": "/mcp/semantic",
    "ontology": "/mcp/ontology",
    "dashboard": "/mcp/dashboard",
    "ontology-modeling": "/mcp/ontology-modeling",
}


def _build_servers() -> dict[str, MCPServer]:
    return {name: build_server(name) for name in MCP_MOUNTS}


def _build_apps(servers: dict[str, MCPServer]):
    # host 不是监听地址（监听由 gunicorn 负责）；传 0.0.0.0 让 SDK 关闭
    # localhost-only 的 Host/Origin 白名单，即允许所有 Host。
    # MCP 入口由 JWT 鉴权保护；如需限制来源，在网关或部署层配置。
    stateless = str(os.getenv("MCP_STATELESS_HTTP", "true")).strip().lower() in {"1", "true", "yes", "y", "on"}
    return {
        name: server.streamable_http_app(
            streamable_http_path="/",
            host="0.0.0.0",
            stateless_http=stateless,
        )
        for name, server in servers.items()
    }


MCP_SERVERS = _build_servers()
MCP_APPS = _build_apps(MCP_SERVERS)


@asynccontextmanager
async def mcp_lifespan() -> AsyncIterator[None]:
    """启动三个 MCP server 的会话管理器，并校验验签配置。"""
    validate_auth_configuration()
    async with AsyncExitStack() as stack:
        for server in MCP_SERVERS.values():
            await stack.enter_async_context(server.session_manager.run())
        yield


def mount_mcp_servers(app: FastAPI) -> None:
    for name, path in MCP_MOUNTS.items():
        app.mount(path, MCP_APPS[name])


__all__ = [
    "MCP_APPS",
    "MCP_MOUNTS",
    "MCP_SERVERS",
    "mcp_lifespan",
    "mount_mcp_servers",
]
