# mcp_servers - data-agent 自维护的 MCP server 集合

故障分析插件（`plugins/fault-analysis/plugin.json`）声明的诊断类 MCP server，
从 fullstack-langgraph 平移至本仓库自维护，基于官方 `mcp==2.2.0` 的
`MCPServer`（MCP 协议 2026-07-28 世代 SDK）实现，streamable-http 传输。

每个 server 都是独立部署单元：代码、`.env`、`.env.example`、依赖清单和运行日志
全部位于各自目录。语义查询与本体查询两个 server 共用根级 `query_common/` 协议适配层，
其余 server 不互相引用、也不依赖 `query_common/`。根目录只作为集合目录和文档入口。

| server | 端口（默认） | 工具 | 职责 |
| --- | --- | --- | --- |
| `db_query_server` | `MCP_DB_QUERY_PORT`（3001） | `mcp_fault_db_db_query` | MySQL 只读诊断 |
| `ssh_exec_server` | `MCP_SSH_EXEC_PORT`（3002） | `mcp_fault_ssh_ssh_exec` | Linux 只读巡检 |
| `data_profiling_server` | `MCP_PORT`（3003） | `mcp_ontology_profiling_data_profiling` | 单物理库 MySQL/Hive 只读剖析 |
| `semantic_query_server` | `QUERY_MCP_PORT`（3004） | `mcp_semantic_list_targets` / `mcp_semantic_query_dsl` / `mcp_semantic_query_sql` / `mcp_semantic_help` | `plugins/semantic-query` 的语义查询边界 |
| `ontology_query_server` | `QUERY_MCP_PORT`（3007） | `mcp_ontology_list_targets` / `mcp_ontology_query_dsl` / `mcp_ontology_query_sql` / `mcp_ontology_object_detail` / `mcp_ontology_help` | `plugins/ontology-query` 的本体查询边界 |
| `dashboard_server` | `DASHBOARD_MCP_PORT`（3006） | `mcp_dashboard_validate` | `plugins/dashboard-builder` 的独立 SQL 看板校验边界 |

单工具命令模型：

```text
db_query(action="help")     → 查看各 action 的 action_payload 字段与示例
db_query(action="slowlog", ip="10.0.0.12", action_payload={"since": "1h", "limit": 20})

ssh_exec(action="help")     → 查看各 action 的 action_payload 字段与示例
ssh_exec(action="file_grep", ip="10.0.0.12", action_payload={"file_path": "/var/log/app.log", "pattern": "ERROR"})
```

公共参数（`ip` / `port` / `timeout`）放在顶层；命令参数统一放 `action_payload`，由服务端按 action 校验未知字段和必填字段。参数错误时结果会带 `hint` 和 `action_help`，未知 action 会带 `available_actions`，模型可据此自行修正后重试。

## 调用者上下文

所有 server 都必须建立 `CallerContext`，无论具体工具是否把身份用于权限判断。

- `user_id` 取验签后的 `sub`，`user_name` 取验签后的同名 claim，
  `jti/project_id/conversation_id` 同样来自签名 claims。
- ChatData 在每次 `tools/list`、`tools/call` 和健康探测前签发新的短时 JWT；
  MCP server 只接受 RS256 公钥验签，不存在静态 token 或 `_meta` 身份兜底。
- `user_name` 为空时统一回退为 `user_id`，但禁止用于权限判断。
- 缺少可信 `user_id` 时所有工具 fail-closed，包括 `help` 和元数据查询。

请求 `_meta` 只承载非身份上下文：

```json
{
  "request_time": "2026-12-03 18:00:00",
  "conversation_id": "conv_a",
  "query_text": "查询交易"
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

`read_caller_context()` 返回 `CallerContext`，包含 `user_id`、`user_name`、
`request_time`、`issued_at`、`jti`、`project_id`、`conversation_id`。其中
`request_time` 来自未签名的 `_meta`，只用于展示；审计请使用签名 claims 推导的
`issued_at`。故障分析等独立 server 自己维护 `mcp_auth.py` 和 `request_context.py`；
语义查询与本体查询统一引用 `query_common/` 中的同一实现。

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
mcp_servers/semantic_query_server/start.sh
mcp_servers/ontology_query_server/start.sh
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
  JWT 公钥/audience、`MCP_DIAG_DB_USER`、`MCP_DIAG_DB_PASSWORD`、
  `MCP_DIAG_SSH_*`。
- `ssh_exec_server/.env`：`CHAT_DATA_HOME`、`MCP_SSH_EXEC_PORT`、
  JWT 公钥/audience、`MCP_DIAG_SSH_*`。
- `semantic_query_server/.env`：`QUERY_MCP_PORT`、JWT 公钥/audience（`semantic`）、
  `QUERY_DATASOURCE_ID`、
  `MOCK_MEMBER_PERMISSIONS_JSON`、
  `CHAT_DATA_INTERNAL_BASE_URL`、`CHAT_DATA_INTERNAL_SERVICE_TOKEN`。
- `dashboard_server/.env`：`DASHBOARD_MCP_PORT`、JWT 公钥/audience、
  `DASHBOARD_DATASOURCE_ID`、`CHAT_DATA_INTERNAL_BASE_URL`、
  `CHAT_DATA_INTERNAL_SERVICE_TOKEN`。
- `ontology_query_server/.env`：`QUERY_MCP_PORT`（3007）、JWT 公钥/audience（`ontology`）、
  `QUERY_DATASOURCE_ID`、`CHAT_DATA_INTERNAL_BASE_URL`、
  `CHAT_DATA_INTERNAL_SERVICE_TOKEN`。
- `data_profiling_server/.env`：`MCP_HOST`、`MCP_PORT`、JWT 公钥/audience，
  以及当前实例唯一物理库的 `MCP_DATA_PROFILING_*` 连接、超时与行数配置。
- `db_query_server/.env` 与 `ssh_exec_server/.env`：端口、JWT 公钥约束，以及各自的目标系统只读凭据。

JWT `iss` 在 ChatData 和所有 MCP Server 中固定为 `chatdata`，不再通过环境变量配置。

### 生产 JWT 密钥部署

每个部署环境只生成一套 RSA 密钥对，不能在每台 ChatData 副本或每个 MCP Server
上分别生成。ChatData 读取私钥签发 JWT，所有 MCP Server 只读取同一把公钥验签。
私钥不得提交到 Git；公钥不是秘密，可以进入模板或部署配置。

密钥生成、校验和公钥分发统一使用
[`server/scripts/mcp_jwt_key.sh`](../server/scripts/mcp_jwt_key.sh)，具体步骤见
[`server/scripts/README.md`](../server/scripts/README.md)。

然后分别配置：

- 开发 ChatData：`MCP_IDENTITY_PRIVATE_KEY_FILE=<repo>/server/conf/private.pem`
- 生产 ChatData：私钥放在仓库外，由 `MCP_IDENTITY_PRIVATE_KEY_FILE` 指向完整路径
- 每个 MCP Server：`MCP_IDENTITY_PUBLIC_KEY_FILE=<repo>/server/conf/public.pem`

## 目录

```
mcp_servers/
├── db_query_server/      # 独立代码、配置、依赖、日志与 MySQL 诊断工具
├── ssh_exec_server/      # 独立代码、配置、依赖、日志与 Linux 巡检工具
├── query_common/         # 语义/本体查询共享的 JWT、上下文、内部接口与权限实现
├── semantic_query_server/# 语义查询边界
├── ontology_query_server/# 本体查询边界
├── dashboard_server/     # 独立代码、配置、依赖与 SQL 看板校验边界
└── data_profiling_server/# 独立数据剖析 server
```

## 注意

- 本机系统代理会劫持 localhost 请求（表现为 502）：Query MCP 联调时在自己的
  `.env` 设置 `NO_PROXY=127.0.0.1,localhost`。
- 语义查询 MCP 由 `plugins/semantic-query`、本体查询 MCP 由 `plugins/ontology-query`
  声明为 `required=true`；MCP 地址来自插件 manifest，JWT audience 固定取该 server 的 `id`
  （`semantic` / `ontology`）。运行期连接、鉴权或工具枚举失败只跳过对应 MCP，
  智能体仍可完成基础问答和其它可用工具调用。
- `query_common/` 是语义/本体查询两个 server 的共享协议适配层，只被这两个 server 引用；
  故障分析等其它独立 server 仍保持各自的 `mcp_auth.py` / `request_context.py`。
- Dashboard MCP 由 `plugins/dashboard-builder` 声明为 `required=true`；MCP 地址由插件
  manifest 声明。看板卡片使用直接 SQL，
  不接受语义模型 ID。
- fault-analysis 的 DB/SSH server 也必须配置 JWT 公钥验签；JWT audience 固定取
  各自 server 的 `id`。
- 客户端为 `apps/agent_app/mcp/`（SDK 2.x 门面 `mode=auto`），
  对 2.x server 与旧协议 server 均兼容。
