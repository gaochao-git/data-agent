# Query MCP Server

ChatData 查询能力的独立 MCP 边界。该目录包含运行所需的全部代码、配置样例和依赖，
不引用其他 MCP server，也不引用 `mcp_servers` 根目录的公共代码或 `.env`。
server 只负责协议适配和可信上下文转发，不直接连接业务库，也不重复实现
DSL 编译、成员权限或语义模型校验。

## Tools

- `query_list_targets`
- `query_compile`
- `query_execute`
- `dashboard_validate`
- `semantic_model_check`

调用链：

```text
Agent -> Query MCP -> POST /internal/query/actions -> ChatData query actions
```

## Environment

见本目录 `.env.example`：

- `QUERY_MCP_HOST` / `QUERY_MCP_PORT`
- `MCP_AUTH_TOKEN`
- `CHAT_DATA_INTERNAL_BASE_URL`
- `CHAT_DATA_INTERNAL_SERVICE_TOKEN`
- `CHAT_DATA_INTERNAL_TIMEOUT_SECONDS`

## Lifecycle

```bash
cd mcp_servers/query_server
cp .env.example .env
python -m pip install -r requirements.txt
./start.sh
./status.sh
./restart.sh
./stop.sh
```

`start.sh` and `restart.sh` default to `python3`. Set `PYTHON_BIN` when the MCP SDK is
installed in a different interpreter:

```bash
PYTHON_BIN=/path/to/python ./start.sh
```

Runtime PID and logs live in `.run/`.

启动时只加载 `mcp_servers/query_server/.env`。

主应用安装并启用 `plugins/chatdata-query` 后，插件环境变量
`CHAT_DATA_PLUGIN_CHATDATA_QUERY_MCP_URL` 指向本 server，
`CHAT_DATA_PLUGIN_CHATDATA_QUERY_AUTH_TOKEN` 必须与这里的 `MCP_AUTH_TOKEN` 一致；
`CHAT_DATA_INTERNAL_SERVICE_TOKEN` 必须是 ChatData `SERVICE_AUTH_TOKEN` 解密后的明文。

插件将本 MCP 声明为必需依赖，不做故障静默降级：连接失败、鉴权失败或工具不完整会
直接阻断 Agent 装配，不存在内建兼容工具。
