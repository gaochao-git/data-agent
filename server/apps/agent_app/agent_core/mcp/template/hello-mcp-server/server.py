#!/usr/bin/env python3
"""Hello World MCP Server（MCP 2026-07-28，streamable_http）+ JWT。

运行环境：Python 3.10+（官方 mcp 2.x 要求；本仓库使用 Python 3.12）。

鉴权实现拆在 mcp_auth.py；本文件只负责组装 Server、注册工具、启动。
nohup env MCP_IDENTITY_PUBLIC_KEY_DIR=server/conf/mcp-jwt-keys \
  MCP_IDENTITY_AUDIENCE=hello-http \
  MCP_HOST=0.0.0.0 MCP_PORT=8099 python server.py > mcp-server.log 2>&1 &
"""

from __future__ import annotations

import os

import uvicorn
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context, MCPServer
from mcp_auth import build_bearer_auth, validate_auth_configuration

auth_settings, token_verifier = build_bearer_auth()
mcp = MCPServer(
    "Hello MCP Server",
    version="0.1.0",
    auth=auth_settings,
    token_verifier=token_verifier,
)


@mcp.tool(name="mcp_hello_http_hello")
def hello(name: str = "world") -> str:
    """返回一句 Hello，用于验证工具发现与调用。"""
    return f"Hello, {name}!"


@mcp.tool(name="mcp_hello_http_add")
def add(a: int, b: int) -> int:
    """返回两个整数之和，用于演示多个工具和结构化参数。"""
    return a + b


@mcp.tool(name="mcp_hello_http_caller_context")
def caller_context(ctx: Context) -> dict[str, str | bool]:
    """在服务端读取并校验调用者身份，不把用户 ID/用户名返回给模型。"""
    meta = ctx.request_context.meta or {}
    token = get_access_token()
    claims = dict(getattr(token, "claims", None) or {})
    user_id = str(claims.get("sub") or getattr(token, "subject", None) or "").strip()
    if not user_id:
        raise ValueError("缺少可信调用者身份")
    # user_name 仅用于展示/审计；调用内部接口时透传，不参与权限判断。
    user_name = str(claims.get("user_name") or "").strip() or user_id
    return {
        "authenticated": True,
        "user_id_received": bool(user_id),
        "user_name_received": bool(user_name),
        "issued_at_received": bool(claims.get("iat")),
        "request_time_received": bool(str(meta.get("request_time") or "").strip()),
    }


def main() -> None:
    validate_auth_configuration()
    host = os.getenv("MCP_HOST", "0.0.0.0")
    port = int(os.getenv("MCP_PORT", "8099"))
    ssl_certfile = str(os.getenv("MCP_SSL_CERTFILE") or "").strip()
    ssl_keyfile = str(os.getenv("MCP_SSL_KEYFILE") or "").strip()
    if bool(ssl_certfile) != bool(ssl_keyfile):
        raise RuntimeError("MCP_SSL_CERTFILE 与 MCP_SSL_KEYFILE 必须同时配置")

    # 统一走 streamable_http_app + uvicorn：不传证书即 HTTP，同时传
    # ssl_certfile/ssl_keyfile 即 HTTPS（mcp.run 内部也是这条链路）。
    app = mcp.streamable_http_app(streamable_http_path="/mcp", host=host)
    uvicorn.run(
        app,
        host=host,
        port=port,
        ssl_certfile=ssl_certfile or None,
        ssl_keyfile=ssl_keyfile or None,
    )


if __name__ == "__main__":
    main()
