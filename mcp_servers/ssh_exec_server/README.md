# SSH Execution MCP Server

Linux 只读巡检 MCP server。该目录包含运行所需的全部代码、配置样例和依赖，
不引用其他 MCP server，也不引用 `mcp_servers` 根目录的公共代码或 `.env`。

## Lifecycle

```bash
cd mcp_servers/ssh_exec_server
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

启动时只加载 `mcp_servers/ssh_exec_server/.env`。`CHAT_DATA_HOME` 必须显式配置，
诊断日志写入：

```text
${CHAT_DATA_HOME}/logs/mcp_servers/ssh_exec_server/YYYY-MM-DD.log
```
