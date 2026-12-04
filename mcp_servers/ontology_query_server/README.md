# Ontology Query MCP Server

独立本体查询 MCP。目录内的代码、`.env`、依赖、日志和生命周期脚本都属于本 server，
不读取主项目业务库配置，也不引用其他 MCP server 或 `mcp_servers` 根目录公共代码。

## 能力

| 工具 | 作用 |
|---|---|
| `ontology_help` | 返回数据库类型、只读策略和推荐调用顺序 |
| `ontology_list_tables` | 列出当前本体库中的表和视图 |
| `ontology_describe_table` | 读取字段、类型、注释、主键与分区 |
| `ontology_query` | 执行单条 `SELECT` / `WITH ... SELECT` |

`ontology_query` 一次只接受一条 SQL；拒绝 DML、DDL、多语句、`INTO OUTFILE`、
`FOR UPDATE` 和 MySQL 可执行注释。真正的最小权限边界仍应是数据库只读账号。

查询结果使用 ChatData 统一工具结果协议：

```json
{
  "type": "chatdata_internal_tool_result",
  "kind": "query_result",
  "payload": {
    "status": "succeeded",
    "query_mode": "ontology",
    "results": [{"member_datasource_id": "ontology", "columns": [], "data": []}]
  }
}
```

`ToolResultMiddleware` 会将其转换为 `result_set` 信封并外置完整结果；前端使用共享
`QueryResultPanel` 渲染表格、文本和图表视图。元数据工具仍返回普通 JSON。

## 配置

```bash
cd mcp_servers/ontology_query_server
cp .env.example .env
chmod 600 .env
```

支持 `ONTOLOGY_DB_TYPE=mysql` 和 `ONTOLOGY_DB_TYPE=hive`。所有连接信息只写在本目录
`.env`，不会进入项目文件、插件 manifest、Agent 上下文或工具结果。

配置 `MCP_IDENTITY_PUBLIC_KEY_FILE`、`MCP_IDENTITY_ISSUER`、
`MCP_IDENTITY_AUDIENCE=chatdata-ontology` 和 `MCP_IDENTITY_SCOPE=ontology:read`。

所有 `tools/list`、工具调用和健康探测都使用 ChatData 动态签发的 RS256 JWT。
包括 `ontology_help` 在内，所有工具都要求存在验签后的 `sub`；`name` 始终进入
审计上下文，但不参与权限判断。

## 启动

```bash
PYTHON_BIN=/Users/gaochao/work/miniconda3/envs/fxcjg/bin/python ./start.sh
./status.sh
./restart.sh
./stop.sh
```

默认地址：`http://127.0.0.1:3005/mcp`。

审计日志：

```text
mcp_servers/ontology_query_server/.run/logs/YYYY-MM-DD.log
```

PID 与标准输出：

```text
mcp_servers/ontology_query_server/.run/server.pid
mcp_servers/ontology_query_server/.run/server.log
```

## 与项目的关系

项目只保存本体名称、对象/关系语义和查询口径，并绑定 `ontology-query` 插件。
数据库地址、用户名、密码、SQL 执行和只读校验全部留在本 MCP。替换成外部本体平台时，
只需替换 MCP 实现或插件声明的地址。
