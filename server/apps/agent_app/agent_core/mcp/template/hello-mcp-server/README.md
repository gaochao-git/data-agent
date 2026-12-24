# Hello MCP Server 模板

最小可运行的 MCP Server 示例，基于官方 `mcp>=2.2.0` 的 `MCPServer`，
使用 **MCP 2026-07-28 + streamable_http + RS256 JWT** 鉴权。包含三个工具：

- `mcp_hello_http_hello(name)`：返回一句问候；
- `mcp_hello_http_add(a, b)`：返回两个整数之和；
- `mcp_hello_http_caller_context()`：在服务端读取验签后的调用者上下文，不把用户 ID/用户名回传给模型。

`mcp_auth.py` 单独承载 JWT 验签，`server.py` 只负责组装与启动。
正常接入不需要修改 `mcp_auth.py`，只需配置 `.env` 并在 `server.py` 中注册工具；
只有更换认证方式或 MCP 框架时才需要调整，且必须保留 RS256、`aud` 校验和只信任验签 claims 的约束。
公钥统一放在 `server/conf/mcp-jwt-keys/` 目录（每个 `*.pem` 一把，文件名即 `kid`）。私钥只由 ChatData 项目持有。
模板不携带任何密钥文件。

## 环境

- Python **>= 3.10**（本仓库使用 Python 3.12）
- 安装依赖：

```bash
cd hello-mcp-server
python -m pip install -r requirements.txt
```

## 启动

ChatData 持有 JWT 私钥，MCP server 只配置公钥目录。目录下每个 `*.pem` 一把公钥，
文件名（去 `.pem`）即 `kid`；验签按 JWT header 的 `kid` 选公钥，并按
`MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS`（默认 60s）热加载，换公钥免重启。

先用 `server/scripts/mcp_jwt_key.sh generate` 生成固定密钥，再用 `.env.example`
创建本机 `.env` 后即可启动。

```bash
nohup env \
  MCP_IDENTITY_PUBLIC_KEY_DIR=server/conf/mcp-jwt-keys \
  MCP_IDENTITY_AUDIENCE=hello-http \
  MCP_HOST=0.0.0.0 \
  MCP_PORT=8099 \
  python server.py > mcp-server.log 2>&1 &
```

默认地址：`http://127.0.0.1:8099/mcp`。

### 直接启动 HTTPS（可选）

默认不配置证书，模板自己监听 HTTP。如果前面已有 Nginx/Ingress 负责 HTTPS，也保持这个 HTTP 模式，
由 Nginx/Ingress 把请求转发给模板即可。

要让模板进程自己直接提供 HTTPS，同时设置证书和私钥两个变量：

```bash
MCP_HOST=0.0.0.0 \
MCP_PORT=8443 \
MCP_SSL_CERTFILE=/etc/ssl/certs/mcp.crt \
MCP_SSL_KEYFILE=/etc/ssl/private/mcp.key \
python server.py
```

启动后地址为 `https://your-host:8443/mcp`。`MCP_SSL_CERTFILE` 应是 PEM 证书（建议包含
中间证书/完整链），`MCP_SSL_KEYFILE` 是配套私钥。两个变量必须同时配置，只配置一个会在启动时
直接报错，不会静默回退到 HTTP。使用 Nginx/Ingress 反代时不要配置这两项，由入口终止 HTTPS。

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `MCP_IDENTITY_PUBLIC_KEY_DIR` | 是 | 公钥目录，每个 `*.pem` 一把，文件名即 `kid` |
| `MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS` | 否 | 公钥目录热加载间隔（默认 60s） |
| `MCP_IDENTITY_AUDIENCE` | 是 | 必须等于插件 `plugin.json` 中 `mcp_servers[]` 里该 server 条目的 `id`（插件侧不再单独声明 audience） |
| `MCP_HOST` / `MCP_PORT` | 否 | 监听地址和端口 |
| `MCP_SSL_CERTFILE` / `MCP_SSL_KEYFILE` | 否 | 同时配置后直接启动 HTTPS；不配置则 HTTP |

JWT issuer 固定为 `chatdata`。缺少公钥目录或 audience 时 server 启动失败，
不会退回匿名或静态 token。

## 接入插件

插件 `plugin.json` 的 `mcp_servers[]` 只声明端点与工具策略，不配置 `Authorization`；JWT `audience` 固定取该 server 条目的 `id`：

```json
{
  "mcp_servers": [
    {
      "id": "hello-http",
      "transport": "streamable_http",
      "url": "https://your-host/mcp",
      "tls_verify": true,
      "required": true,
      "tools": {
        "mcp_hello_http_hello": {
          "label": "问候",
          "approval": "allow",
          "timeout_ms": 5000
        },
        "mcp_hello_http_add": {
          "label": "加法",
          "approval": "allow"
        },
        "mcp_hello_http_caller_context": {
          "label": "查看调用者上下文",
          "approval": "allow"
        }
      }
    }
  ]
}
```

ChatData 会在每次 `tools/list`、`tools/call` 和健康探测前签发新的短时 JWT，
并通过 `Authorization: Bearer <jwt>` 发送。插件和模型都不能覆盖该 header。

`tls_verify` 默认 `true`；仅当你的 MCP server 使用自签证书/内部 CA 且暂未加入系统信任链时，
才在插件声明中显式设 `false`。关闭后存在中间人风险，建议优先把根 CA 加入信任链。

## 调用者上下文

身份只来自验签后的 JWT claims（`get_access_token().claims`）：

- `sub` → `user_id`：权限判断、数据过滤和审计的唯一依据，缺失时直接拒绝；
- `user_name`：只用于展示和审计；调用下游内部接口时应一并透传（如审计日志、操作人字段），不能用于权限判断；
- `jti`：调用审计标识；
- `iat`：签名时间，审计应使用它（或 server 自身时钟）；
- `ctx`：可信业务上下文的扩展位（当前为 `project_id` / `conversation_id`）；未来新增需要防篡改的字段放这里；
- `request_time`：来自请求 `_meta`，未签名，只用于展示。

工具实现示例：

```python
from mcp.server.auth.middleware.auth_context import get_access_token


def caller_context(ctx):
    token = get_access_token()
    claims = dict(getattr(token, "claims", None) or {})
    user_id = str(claims.get("sub") or "").strip()
    if not user_id:
        raise ValueError("缺少可信调用者身份")
    user_name = str(claims.get("user_name") or "").strip() or user_id
    # 下游/审计需要展示或记录操作人时透传 user_name；权限判断只使用 user_id。
    return {
        "authenticated": True,
        "user_id_received": bool(user_id),
        "user_name_received": bool(user_name),
        "issued_at_received": bool(claims.get("iat")),
        "request_time_received": bool((ctx.request_context.meta or {}).get("request_time")),
    }
```

不要把 `user_id/user_name` 放进工具入参，也不要原样作为工具结果返回给模型。
未来新增需要防篡改的可信字段放 JWT `ctx`；非安全请求上下文放 `_meta`，server 端忽略不认识的字段即可。

## 协议约束

- 只使用 `streamable_http`，不要改成 stdio / sse；
- 远程部署必须使用 HTTPS，并限制网络来源；
- JWT 算法固定为 RS256，验签必须校验 issuer、audience、有效期和 `jti`。
