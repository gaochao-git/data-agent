# mcp_servers - data-agent 自维护的 MCP server 集合

故障分析插件（`plugins/fault-analysis/plugin.json`）声明的诊断类 MCP server，
从 fullstack-langgraph 平移至本仓库自维护，基于官方 `mcp==2.2.0` 的
`MCPServer`（MCP 协议 2026-07-28 世代 SDK）实现，streamable-http 传输。

每个 server 都是独立部署单元：代码、`.env`、`.env.example`、依赖清单和运行日志
全部位于各自目录，不互相引用，也不存在根级公共代码或公共配置。根目录只作为集合
目录和文档入口。

| server | 端口（默认） | 工具 | 职责 |
| --- | --- | --- | --- |
| `db_query_server` | `MCP_DB_QUERY_PORT`（3001） | `db_query` | MySQL 只读诊断 |
| `ssh_exec_server` | `MCP_SSH_EXEC_PORT`（3002） | `ssh_exec` | Linux 只读巡检 |
| `query_server` | `QUERY_MCP_PORT`（3004） | 3 个查询工具 | `plugins/chatdata-query` 的查询边界 |
| `ontology_query_server` | `ONTOLOGY_MCP_PORT`（3005） | 4 个本体工具 | `plugins/ontology-query` 的独立本体只读查询边界 |
| `dashboard_server` | `DASHBOARD_MCP_PORT`（3006） | `validate` | `plugins/dashboard-builder` 的独立 SQL 看板校验边界 |

单工具命令模型：

```text
db_query(action="help")     → 查看各 action 的 action_payload 字段与示例
db_query(action="slowlog", ip="10.0.0.12", action_payload={"since": "1h", "limit": 20})

ssh_exec(action="help")     → 查看各 action 的 action_payload 字段与示例
ssh_exec(action="file_grep", ip="10.0.0.12", action_payload={"file_path": "/var/log/app.log", "pattern": "ERROR"})
```

公共参数（`ip` / `port` / `timeout`）放在顶层；命令参数统一放 `action_payload`，由服务端按 action 校验未知字段和必填字段。参数错误时结果会带 `hint` 和 `action_help`，未知 action 会带 `available_actions`，模型可据此自行修正后重试。

## 调用者上下文

ChatData 调用 MCP 工具时，会在 `tools/call` 请求的 `_meta` 中注入：

```json
{
  "user_id": "10001",
  "user_name": "测试用户",
  "request_time": "2026-12-03 18:00:00"
}
```

每个 server 都自带同目录的 `request_context.py`，工具只从本 server 内读取：

```python
from mcp.server.mcpserver import Context

from mcp_servers.db_query_server.request_context import read_caller_context


async def tool(action: str, ctx: Context) -> str:
    caller = read_caller_context(ctx)
    # 仅用于服务端鉴权、数据归属校验和审计，不要作为工具结果返回给智能体。
    ...
```

`read_caller_context()` 返回 `CallerContext(user_id, user_name, request_time)`。
没有 ChatData 注入时字段为空，便于本地调试和第三方 MCP 客户端兼容。

调用者信息会同时写入标准日志和本 server 的诊断日志文件：

```text
${CHAT_DATA_HOME}/logs/mcp_servers/<server_name>/YYYY-MM-DD.log
```

当前开发配置下对应：

```text
/Users/gaochao/work/git_repo/data-agent/chat_data/logs/mcp_servers/db_query_server/YYYY-MM-DD.log
/Users/gaochao/work/git_repo/data-agent/chat_data/logs/mcp_servers/ssh_exec_server/YYYY-MM-DD.log
```

## 启动

每个 server 先在本目录安装依赖并创建自己的 `.env`，再通过本目录脚本管理：

```bash
mcp_servers/db_query_server/start.sh
mcp_servers/ssh_exec_server/start.sh
mcp_servers/query_server/start.sh
mcp_servers/dashboard_server/start.sh
mcp_servers/data_profiling_server/start.sh
mcp_servers/ontology_query_server/start.sh
```

每个 server 都提供：

```bash
./manage.sh start
./manage.sh stop
./manage.sh status
./manage.sh restart
```

同时保留四个快捷入口：

```bash
./start.sh
./stop.sh
./status.sh
./restart.sh
```

`start.sh` / `restart.sh` 默认使用 `python3`。MCP SDK 不在默认解释器时设置
`PYTHON_BIN=/path/to/python`。PID 和进程日志位于各 server 的 `.run/` 目录。

## 配置

- 每个 `__main__` 只加载自己目录内的 `.env`，不读取根目录或其他 server 的配置。
- `db_query_server/.env`：`CHAT_DATA_HOME`、`MCP_DB_QUERY_PORT`、
  `MCP_DIAG_DB_USER`、`MCP_DIAG_DB_PASSWORD`、`MCP_DIAG_SSH_*`。
- `ssh_exec_server/.env`：`CHAT_DATA_HOME`、`MCP_SSH_EXEC_PORT`、`MCP_DIAG_SSH_*`。
- `query_server/.env`：`QUERY_MCP_PORT`、`MCP_AUTH_TOKEN`、`QUERY_DATASOURCE_ID`、
  `MOCK_MEMBER_PERMISSIONS_JSON`、
  `CHAT_DATA_INTERNAL_BASE_URL`、`CHAT_DATA_INTERNAL_SERVICE_TOKEN`。
- `dashboard_server/.env`：`DASHBOARD_MCP_PORT`、`MCP_AUTH_TOKEN`、
  `DASHBOARD_DATASOURCE_ID`、`CHAT_DATA_INTERNAL_BASE_URL`、
  `CHAT_DATA_INTERNAL_SERVICE_TOKEN`。
- `ontology_query_server/.env`：`ONTOLOGY_MCP_*`、`MCP_AUTH_TOKEN`、
  `ONTOLOGY_DB_*`、查询超时与行数上限。数据库只在本 server 内绑定。

## 目录

```
mcp_servers/
├── db_query_server/      # 独立代码、配置、依赖、日志与 MySQL 诊断工具
├── ssh_exec_server/      # 独立代码、配置、依赖、日志与 Linux 巡检工具
├── query_server/         # 独立代码、配置、依赖与 ChatData 查询边界
├── dashboard_server/     # 独立代码、配置、依赖与 SQL 看板校验边界
├── data_profiling_server/# 独立数据剖析 server
└── ontology_query_server/# 独立 MySQL/Hive 本体元数据与只读查询 server
```

## 注意

- 本机系统代理会劫持 localhost 请求（表现为 502）：Query MCP 联调时在自己的
  `.env` 设置 `NO_PROXY=127.0.0.1,localhost`。
- Query MCP 由 `plugins/chatdata-query` 声明为 `required=true`；主应用配置
  `CHAT_DATA_PLUGIN_CHATDATA_QUERY_MCP_URL` 和
  `CHAT_DATA_PLUGIN_CHATDATA_QUERY_AUTH_TOKEN` 后生效。连接失败、鉴权失败或
  三个工具不可用都会直接阻断 Agent 装配，不存在内建查询兼容入口。
- Dashboard MCP 由 `plugins/dashboard-builder` 声明为 `required=true`；主应用配置
  `CHAT_DATA_PLUGIN_DASHBOARD_BUILDER_MCP_URL` 和
  `CHAT_DATA_PLUGIN_DASHBOARD_BUILDER_AUTH_TOKEN` 后生效。看板卡片使用直接 SQL，
  不接受语义模型 ID。
- 客户端为 `apps/agent_app/mcp/`（SDK 2.x 门面 `mode=auto`），
  对 2.x server 与旧协议 server 均兼容。
