# Data Profiling MCP Server

本目录是独立的数据剖析 MCP Server，默认监听 `0.0.0.0:3003`，本机入口为
`http://127.0.0.1:3003/mcp`。
一个进程只连接一个由本目录 `.env` 配置的 MySQL/Hive 物理库，不读取平台的数据源组、
成员或 Dataset 表。数据源组名称只作为 YAML 与平台联动的业务标识。

## 安装与配置

```bash
cd mcp_servers/data_profiling_server
python -m pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
```

`.env` 必须配置以下三类信息：

```ini
# MCP HTTP 与 JWT 验签
MCP_HOST=0.0.0.0
MCP_PORT=3003
MCP_IDENTITY_PUBLIC_KEY_DIR=server/conf/mcp-jwt-keys
MCP_IDENTITY_AUDIENCE=ontology-profiling

# 当前实例唯一物理库
MCP_DATA_PROFILING_DATASOURCE_GROUP=
MCP_DATA_PROFILING_SOURCE_TYPE=mysql
MCP_DATA_PROFILING_ADDRESS=host:3306
MCP_DATA_PROFILING_DATABASE=
MCP_DATA_PROFILING_USERNAME=
MCP_DATA_PROFILING_PASSWORD=
```

`MCP_DATA_PROFILING_SOURCE_TYPE` 只支持 `mysql` / `hive`。`ADDRESS` 格式为
`host[:port]`，省略端口时使用 MySQL `3306` 或 Hive `10000` 默认值。生产环境必须使用
数据库只读账号，且 `.env` 不得提交到 Git。

JWT 必须满足：

- `alg=RS256`
- `iss=chatdata`
- `aud=ontology-profiling`（等于插件 manifest 中该 server 的 id）
- 包含 `sub`、`iat`、`exp`、`jti`

身份只读取验签后的 claims；工具参数和 MCP `_meta` 都不能覆盖用户身份。

## 启动

```bash
cd mcp_servers/data_profiling_server
PYTHON_BIN=/path/to/python ./manage.sh start
./manage.sh status
./manage.sh restart
./manage.sh stop
```

前台调试：

```bash
cd /path/to/data-agent
python -m mcp_servers.data_profiling_server
```

PID 和日志位于本目录 `.run/`。启动时会校验公钥、audience 和当前物理库配置；
配置缺失时直接拒绝启动，避免服务以不可用状态运行。

## 工具

工具完整名为 `mcp_ontology_profiling_data_profiling`，支持：

```text
mcp_ontology_profiling_data_profiling(action="help")
mcp_ontology_profiling_data_profiling(action="list_schemas")
mcp_ontology_profiling_data_profiling(action="list_tables", action_payload={"database": "orders"})
mcp_ontology_profiling_data_profiling(action="describe_table", action_payload={"table_name": "orders"})
mcp_ontology_profiling_data_profiling(
  action="execute_readonly_query",
  action_payload={"sql": "SELECT COUNT(*) FROM orders", "max_rows": 100}
)
```

`help` 返回的 `scope.datasource_group_name` 应写入自动建模 YAML。模型不接受
`target_id`、成员 ID、数据库地址、账号或密码。SQL 只允许单条
`SELECT` / `WITH` / `SHOW` / `DESCRIBE` / `EXPLAIN`；数据库只读账号是最终权限边界，
SQL 结构校验是第二层保护。

## 插件注册

插件 `plugin.json` 只声明 MCP 地址，JWT audience 固定取该 server 的 `id`，不配置静态 Token：

```json
{
  "id": "ontology-profiling",
  "transport": "streamable_http",
  "url": "http://127.0.0.1:3003/mcp",
  "enabled": true,
  "tools": {
    "mcp_ontology_profiling_data_profiling": {
      "label": "物理库只读分析",
      "approval": "allow",
      "timeout_ms": 900000
    }
  }
}
```

ChatData 为每次调用签发短期 JWT。远程部署必须使用 HTTPS，并通过网络策略限制访问来源。
