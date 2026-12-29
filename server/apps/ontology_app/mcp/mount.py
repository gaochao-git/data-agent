"""把 MCP server 挂到主 FastAPI 进程。

本体查询 MCP 复用主 API 端口，按本体 API 名提供服务：

- ``/ontology/{ontology_name}/mcp``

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

from ..services.ontology.ontology_service import (
    ONTOLOGY_MCP_MOUNT_PREFIX,
    ONTOLOGY_MCP_ROUTE_TEMPLATE,
)
from .auth import validate_auth_configuration
from .tools import build_server

# mount 前缀 → 内部 streamable HTTP 路径模板；路径模板由 services 侧统一声明。
MCP_MOUNTS = {
    "ontology": ONTOLOGY_MCP_MOUNT_PREFIX,
}
MCP_STREAMABLE_PATHS = {
    "ontology": ONTOLOGY_MCP_ROUTE_TEMPLATE,
}
# 请求侧判定用前缀（含尾斜杠）：MCP 端点下的响应可能是流式，不能被 GZip 缓冲。
MCP_PATH_PREFIXES = tuple(f"{prefix}/" for prefix in MCP_MOUNTS.values())


def is_mcp_request_path(path: str) -> bool:
    """判断请求是否落在内置 MCP 端点；GZip 中间件据此跳过压缩。"""
    normalized = str(path or "")
    return any(normalized.startswith(prefix) for prefix in MCP_PATH_PREFIXES)


def _build_servers() -> dict[str, MCPServer]:
    return {name: build_server(name) for name in MCP_MOUNTS}


def _build_apps(servers: dict[str, MCPServer]):
    # host 不是监听地址（监听由 gunicorn 负责）；传 0.0.0.0 让 SDK 关闭
    # localhost-only 的 Host/Origin 白名单，即允许所有 Host。
    # MCP 入口由 JWT 鉴权保护；如需限制来源，在网关或部署层配置。
    stateless = str(os.getenv("MCP_STATELESS_HTTP", "true")).strip().lower() in {"1", "true", "yes", "y", "on"}
    return {
        name: server.streamable_http_app(
            streamable_http_path=MCP_STREAMABLE_PATHS.get(name, "/"),
            host="0.0.0.0",
            stateless_http=stateless,
        )
        for name, server in servers.items()
    }


MCP_SERVERS = _build_servers()
MCP_APPS = _build_apps(MCP_SERVERS)


@asynccontextmanager
async def mcp_lifespan() -> AsyncIterator[None]:
    """启动 MCP server 的会话管理器，并校验验签配置。"""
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
    "MCP_PATH_PREFIXES",
    "MCP_SERVERS",
    "MCP_STREAMABLE_PATHS",
    "is_mcp_request_path",
    "mcp_lifespan",
    "mount_mcp_servers",
]
