# Ontology Query MCP Server

本体查询的独立 MCP 边界。对象类型、属性、关系与物理表口径保存在项目 `ontology/`
文件中，由智能体读取探索；MCP 只把对象查询与只读 SQL 转发到 ChatData 内部接口，
不直接连接业务库，也不保存数据库凭据。

## Tools

| 工具 | 作用 |
|---|---|
| `list_targets` | 列出当前用户可查询的执行成员 |
| `query_dsl` | 用对象 DSL 查询对象集明细或聚合 |
| `query_sql` | 对象视图无法覆盖时执行单条只读 SQL |
| `object_detail` | 按主键读取单个对象属性与一跳 links |
| `help` | 返回 operation 契约、参数与参考文档位置 |

插件 manifest 中的 server `id` 为 `ontology`，因此运行时全名为
`mcp_ontology_list_targets` / `mcp_ontology_query_dsl` / `mcp_ontology_query_sql` /
`mcp_ontology_object_detail` / `mcp_ontology_help`。

调用链：

```text
Agent -> Ontology Query MCP -> POST /internal/query/actions -> ChatData ontology/query actions
```

共享的 JWT 验签、调用者上下文、内部接口客户端和成员权限实现位于
`mcp_servers/query_common/`；语义查询 MCP 复用同一套协议适配层。

## 配置

```bash
cd mcp_servers/ontology_query_server
cp .env.example .env
chmod 600 .env
```

- `MCP_IDENTITY_AUDIENCE=ontology`（等于插件 manifest 中该 server 的 id）
- `QUERY_DATASOURCE_ID` 必须指向本体所在数据源组
- `MOCK_MEMBER_PERMISSIONS_JSON` 本地调试用，生产留空走 ChatData 内部接口

JWT issuer 固定为 `chatdata`，不需要配置。所有 `tools/list`、工具调用和健康探测都使用
ChatData 动态签发的 RS256 JWT；缺少可信 `sub` 时所有工具 fail-closed。

## 启动

```bash
PYTHON_BIN=/Users/gaochao/work/miniconda3/envs/fxcjg/bin/python ./start.sh
./status.sh
./restart.sh
./stop.sh
```

默认地址：`http://127.0.0.1:3007/mcp`。PID 与日志位于 `.run/`。
