# Hello MCP Server 模板

最小可运行的 MCP Server 示例，基于官方 `mcp>=2.2.0` 的 `MCPServer`，
使用 **MCP 2026-07-28 + streamable_http + RS256 JWT** 鉴权。包含三个工具：

- `hello(name)`：返回一句问候；
- `add(a, b)`：返回两个整数之和；
- `caller_context()`：在服务端读取验签后的调用者上下文，不把用户 ID/用户名回传给模型。

`mcp_auth.py` 单独承载 JWT 验签，`server.py` 只负责组装与启动。
公钥统一放在项目固定位置 `server/conf/public.pem`。私钥只由 ChatData 持有，
开发环境可放 `server/conf/private.pem`，生产环境应放在仓库外的受控目录。
模板不携带任何密钥文件。

## 环境

- Python **>= 3.10**（本仓库使用 Python 3.12）
- 安装依赖：

```bash
cd hello-mcp-server
python -m pip install -r requirements.txt
```

## 启动

ChatData 持有 JWT 私钥，MCP server 只配置公钥。公钥可写在
`MCP_IDENTITY_PUBLIC_KEY`，也可通过 `MCP_IDENTITY_PUBLIC_KEY_FILE` 指向 PEM 文件；
两者只能配置一个。

先用 `server/scripts/mcp_jwt_key.sh generate` 生成固定密钥，再用 `.env.example`
创建本机 `.env` 后即可启动。

```bash
nohup env \
  MCP_IDENTITY_PUBLIC_KEY_FILE=server/conf/public.pem \
  MCP_IDENTITY_ISSUER=chatdata \
  MCP_IDENTITY_AUDIENCE=chatdata-hello \
  MCP_IDENTITY_SCOPE=hello:read \
  MCP_HOST=0.0.0.0 \
  MCP_PORT=8099 \
  python server.py > mcp-server.log 2>&1 &
```

默认地址：`http://127.0.0.1:8099/mcp`。

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `MCP_IDENTITY_PUBLIC_KEY` | 二选一 | 内联 PEM 公钥 |
| `MCP_IDENTITY_PUBLIC_KEY_FILE` | 二选一 | PEM 公钥文件路径 |
| `MCP_IDENTITY_ISSUER` | 是 | 必须与签发端 `iss` 一致 |
| `MCP_IDENTITY_AUDIENCE` | 是 | 必须与签发端 `aud` 一致 |
| `MCP_IDENTITY_SCOPE` | 是 | `scope` 必须包含该值 |
| `MCP_HOST` / `MCP_PORT` | 否 | 监听地址和端口 |

缺少公钥、issuer、audience 或 scope 时 server 启动失败，不会退回匿名或静态 token。

## 接入插件

插件 manifest 只声明验签约束，不配置 `Authorization`：

```json
{
  "mcp_servers": [
    {
      "id": "hello-http",
      "transport": "streamable_http",
      "url": "https://your-host/mcp",
      "required": true,
      "identity": {
        "audience": "chatdata-hello",
        "scope": "hello:read"
      },
      "tools": {
        "hello": {
          "label": "问候",
          "approval": "allow",
          "timeout_ms": 5000
        },
        "add": {
          "label": "加法",
          "approval": "allow"
        },
        "caller_context": {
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

## 调用者上下文

身份只来自验签后的 JWT claims：

- `sub`：`user_id`，权限判断、数据过滤和审计的唯一依据；
- `name`：`user_name`，只用于展示和审计；
- `jti`：调用审计标识；
- `ctx.project_id` / `ctx.conversation_id`：可选业务上下文，不作为权限依据；
- `request_time`：来自请求 `_meta`，由 ChatData 在调用时生成。

工具实现示例：

```python
from mcp.server.auth.middleware.auth_context import get_access_token


def caller_context(ctx):
    token = get_access_token()
    claims = dict(getattr(token, "claims", None) or {})
    user_id = str(claims.get("sub") or "").strip()
    if not user_id:
        raise ValueError("缺少可信调用者身份")
    return {
        "authenticated": True,
        "user_id_received": bool(user_id),
        "request_time_received": bool((ctx.request_context.meta or {}).get("request_time")),
    }
```

不要把 `user_id/user_name` 放进工具入参，也不要原样作为工具结果返回给模型。

## 协议约束

- 只使用 `streamable_http`，不要改成 stdio / sse；
- 远程部署必须使用 HTTPS，并限制网络来源；
- JWT 算法固定为 RS256，验签必须校验 issuer、audience、有效期、`jti` 和 scope。
