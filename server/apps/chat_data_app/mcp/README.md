# ChatData 内置 MCP

主 FastAPI 进程直接提供 MCP 协议，工具直接调用 ChatData service，不经过 HTTP 路由转发。

## 端点

四个 server 共用主 API 端口（默认 `5001`）：

| server | 路径 | JWT audience |
|---|---|---|
| 语义查询 | `/mcp/semantic` | `semantic` |
| 本体查询 | `/mcp/ontology` | `ontology` |
| 看板校验 | `/mcp/dashboard` | `dashboard` |
| 本体建模校验 | `/mcp/ontology-modeling` | `ontology-modeling` |

插件 `plugin.json` 的 `mcp_servers[].id` 全局唯一且等于 JWT audience；因此共用 `/mcp/ontology`
的两个插件会冲突，需要独立工具时单独挂 server（如本体建模的 bundle 契约校验）。

## 配置

公共配置放 `server/.env`：

- `MCP_IDENTITY_PUBLIC_KEY_DIR`：验签公钥目录，每个 `*.pem` 一把公钥，文件名（去扩展名）即 `kid`；验签按 JWT header 的 `kid` 选公钥；
- `MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS`：公钥目录热加载间隔，默认 60 秒（0 表示每次验签都重读），新增/下线公钥无需重启进程；
- `MCP_STATELESS_HTTP`：默认 `true`，MCP 2026-07-28 协议本身无状态。

### 平滑轮换公钥

1. 生成新密钥对，把新公钥以 `<kid>.pem` 投放进 `MCP_IDENTITY_PUBLIC_KEY_DIR`；
2. 等各 MCP server 按刷新区间加载到新公钥（或临时把刷新区间调小）；
3. 签发端必须设置 `MCP_IDENTITY_KEY_ID=<kid>` 并切换私钥，此后 token header 带该 `kid`；
4. 旧公钥保留到旧 token 全部过期（TTL ≤300s）后再删除。


数据源组不绑定在进程上：工具参数显式传 `datasource_id`，服务端用
`can_access_datasource_async` 校验当前用户权限，因此同一部署可服务多个数据源组。
调用前先用 `mcp_*_list_datasources` 获取当前用户可用清单。

## 启动

无需单独启动，随主 API 一起运行：

```bash
cd server
python main.py
```

`main.py` 的 lifespan 会启动四个 MCP 会话管理器；`/mcp/*` 路径跳过 GZip，
避免流式响应被缓冲。

## 历史独立 MCP

原 `mcp_servers/semantic_query_server`、`ontology_query_server`、`dashboard_server`
独立进程及对应的 `/internal/query`、`/internal/dashboard` 路由均已下线并删除。

## 测试

```bash
cd server
pytest apps/chat_data_app/tests/unit/test_mcp_direct_tools.py -q
```
