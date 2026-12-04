# Database Query MCP Server

MySQL 只读诊断 MCP server。该目录包含运行所需的全部代码、配置样例和依赖，
不引用其他 MCP server，也不引用 `mcp_servers` 根目录的公共代码或 `.env`。

## Start

```bash
cd mcp_servers/db_query_server
cp .env.example .env
python -m pip install -r requirements.txt
cd ../..
python -m mcp_servers.db_query_server
```

启动时只加载 `mcp_servers/db_query_server/.env`。`CHAT_DATA_HOME` 必须显式配置，
诊断日志写入：

```text
${CHAT_DATA_HOME}/logs/mcp_servers/db_query_server/YYYY-MM-DD.log
```

临时文件写入：

```text
${CHAT_DATA_HOME}/tmp/mcp_servers/db_query_server/
```
