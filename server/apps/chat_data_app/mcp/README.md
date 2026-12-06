# ChatData 内置 MCP

主 FastAPI 进程直接提供 MCP 协议，工具直接调用 ChatData service，不再经过
`/internal/query/actions` 或 `/internal/dashboard/validate` 转发。

## 端点

三个 server 共用主 API 端口（默认 `5001`）：

| server | 路径 | JWT audience |
|---|---|---|
| 语义查询 | `/mcp/semantic` | `semantic` |
| 本体查询 | `/mcp/ontology` | `ontology` |
| 看板校验 | `/mcp/dashboard` | `dashboard` |

插件 `plugin.json` 的 `mcp_servers[].url` 需要指向对应路径。

## 配置

公共配置放 `server/.env`：

- `MCP_IDENTITY_PUBLIC_KEY_FILE`：验签公钥，与签发私钥配对；
- `MCP_STATELESS_HTTP`：默认 `true`，MCP 2026-07-28 协议本身无状态。

数据源组不绑定在进程上：工具参数显式传 `datasource_id`，服务端用
`can_access_datasource_async` 校验当前用户权限，因此同一部署可服务多个数据源组。
调用前先用 `mcp_*_list_datasources` 获取当前用户可用清单。

## 启动

无需单独启动，随主 API 一起运行：

```bash
cd server
python main.py
```

`main.py` 的 lifespan 会启动三个 MCP 会话管理器；`/mcp/*` 路径跳过 GZip，
避免流式响应被缓冲。

## 历史独立 MCP

原 `mcp_servers/semantic_query_server`、`ontology_query_server`、`dashboard_server`
独立进程已下线并删除；`/internal/query`、`/internal/dashboard` 路由暂留作回滚入口。

## 测试

```bash
cd server
pytest apps/chat_data_app/tests/unit/test_mcp_direct_tools.py -q
```
