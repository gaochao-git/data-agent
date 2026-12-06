# Dashboard MCP Server

ChatData 看板能力的独立 MCP 边界。该目录包含运行所需的全部代码、配置样例和依赖，
不引用 Query MCP、其他 MCP server 或 `mcp_servers` 根目录公共代码。

server 只负责协议适配和可信上下文转发，看板结构、SQL 只读校验与预执行统一由
ChatData `/internal/dashboard/validate` 处理。

## Tools

- `mcp_dashboard_validate`：校验 SQL 看板规格，返回绑定数据源、逐卡执行结果和写入前警告。

调用链：

```text
Agent -> Dashboard MCP -> POST /internal/dashboard/validate -> ChatData dashboard spec service
```

## Environment

见本目录 `.env.example`：

- `DASHBOARD_MCP_HOST` / `DASHBOARD_MCP_PORT`
- `MCP_IDENTITY_PUBLIC_KEY` 或 `MCP_IDENTITY_PUBLIC_KEY_FILE`
- `MCP_IDENTITY_AUDIENCE`
- `DASHBOARD_DATASOURCE_ID`：当前 Dashboard MCP 实例绑定的数据源组 ID
- `CHAT_DATA_INTERNAL_BASE_URL`
- `CHAT_DATA_INTERNAL_SERVICE_TOKEN`
- `CHAT_DATA_INTERNAL_TIMEOUT_SECONDS`

JWT issuer 固定为 `chatdata`，不需要配置。

一个 Dashboard MCP 进程只服务一个数据源组。卡片查询定义全部使用直接 SQL，
不接收 `datasource_id`、`semantic_config_id`、DSL 或执行成员。

所有 `tools/list` 和工具调用都必须携带 ChatData 动态签发的短时 JWT。`user_id`
来自验签后的 `sub`，用于内部接口授权；`user_name` 来自验签后的 `user_name` claim，只用于展示和审计。
身份不接受 `_meta` 覆盖。

## Lifecycle

```bash
cd mcp_servers/dashboard_server
cp .env.example .env
python -m pip install -r requirements.txt
PYTHON_BIN=/path/to/python ./start.sh
./status.sh
./restart.sh
./stop.sh
```

Runtime PID and logs live in `.run/`.
