# Database Query MCP Server

MySQL 只读诊断 MCP server。该目录包含运行所需的全部代码、配置样例和依赖，
不引用其他 MCP server，也不引用 `mcp_servers` 根目录的公共代码或 `.env`。

## Lifecycle

```bash
cd mcp_servers/db_query_server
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

启动时只加载 `mcp_servers/db_query_server/.env`。`CHAT_DATA_HOME` 必须显式配置，
诊断日志写入：

```text
${CHAT_DATA_HOME}/logs/mcp_servers/db_query_server/YYYY-MM-DD.log
```

临时文件写入：

```text
${CHAT_DATA_HOME}/tmp/mcp_servers/db_query_server/
```

## Authentication

入口使用 ChatData 动态签发的 RS256 JWT。配置公钥和
`MCP_IDENTITY_AUDIENCE=fault-db`（等于插件 manifest 中该 server 的 id）；JWT issuer 固定为 `chatdata`。

`mcp_fault_db_db_query` 的 `user_id/user_name` 只来自验签后的 claims。缺少 `sub` 时，
包括 `action=help` 在内都会拒绝执行。
