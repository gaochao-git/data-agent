# ChatData 内置 MCP

主 FastAPI 进程直接提供 MCP 协议，工具直接调用 ChatData service，不经过 HTTP 路由转发。

## 端点

本体查询 MCP 共用主 API 端口（默认 `5001`），必须由插件 `plugin.json` 声明才会被装配：

| server | 路径 | JWT audience | 声明方 |
|---|---|---|---|
| 本体查询 | `/ontology/{ontology_name}/mcp` | `ontology` | `ontology-query` 插件 |

`CHAT_DATA_MCP_SERVERS` 环境变量已不支持，MCP server 只能由插件 manifest 声明。
语义查询与看板已改为项目绑定型内置工具 `semantic_query_tool`（不经过 MCP），历史上承载它们的
`semantic-query` / `dashboard-builder` 插件、`/mcp/semantic`、`/mcp/dashboard` 端点与对应
`mcp_semantic_*` / `mcp_dashboard_*` 工具均已删除。

插件 `plugin.json` 的 `mcp_servers[].id` 全局唯一且等于 JWT audience；`ontology-query` 插件
的 URL 使用 `{ontology_name}` 占位，路径参数即“当前本体”范围；插件安装后把占位手工替换为
具体本体 API 名（本体详情页显示的 MCP Server 地址）即可使用。

### 本体目录工具

该端点除查询执行外，还提供数据库活跃本体目录，智能体不必依赖项目物化文件。本体存在、未删除
且当前用户有机构权限时才可访问；本体的数据源组由对象类型 `source_binding` 反推（不维护本体级
关联表）：

- `mcp_ontology_datasource`：不传参时列出当前本体对象绑定涉及、且当前用户有机构权限的数据源组，
  每组带 `execution_targets` 与 `query_context`；传 `datasource_id` 时只返回该组的成员与业务规则；
- `mcp_ontology_catalog(operation="list_object_types", datasource_id)`：列出该组内当前本体的活跃对象类型（轻量清单）；
- `mcp_ontology_catalog(operation="describe_object_type", datasource_id, object_type)`：返回对象属性、关系、
  物理列与源表绑定；
- `mcp_ontology_catalog(operation="list_relations", datasource_id)`：返回当前本体全部关系类型（含物理 join 列与多重度）。

目录工具复用 `services/ontology/query_mode.load_domain_ontology_bundle_async` 的活跃对象、
属性、关系与绑定口径，纯投影在 `mcp/catalog.py`；权限仍由各工具入口的
`_require_datasource_access` 校验。查询执行工具（`query_dsl` / `object_detail` /
`query_sql`）保持原契约。项目有 `_catalog.yaml` 等本体文件时仍可辅助确认。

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
调用前先用 `mcp_ontology_datasource` 获取当前用户可用清单。

## 启动

无需单独启动，随主 API 一起运行：

```bash
cd server
python main.py
```

`main.py` 的 lifespan 会启动 MCP 会话管理器；MCP 挂载前缀（`/ontology/`）下的路径跳过 GZip，
避免流式响应被缓冲。

## 历史独立 MCP

原 `mcp_servers/semantic_query_server`、`ontology_query_server`、`dashboard_server`
独立进程及对应的 `/internal/query`、`/internal/dashboard` 路由均已下线并删除。

## 测试

```bash
cd server
pytest apps/ontology_app/tests/unit/test_mcp_direct_tools.py apps/ontology_app/tests/unit/test_mcp_catalog.py -q
```
