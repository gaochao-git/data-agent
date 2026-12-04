# Data Profiling MCP Server

数据剖析 MCP server。该目录独立维护 `.env`、目标配置和生命周期脚本，
不引用其他 MCP server 的代码或配置。

首次使用先基于示例创建本地配置，真实 Token 只保存在 `.env`：

```bash
cp .env.example .env
```

## Lifecycle

```bash
cd mcp_servers/data_profiling_server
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
