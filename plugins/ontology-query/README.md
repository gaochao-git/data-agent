# 本体查询插件

`ontology-query` 提供独立的 `ontology-query` 技能，并声明一个只读本体 MCP server。
对象类型、属性、关系与物理表口径保存在项目根下的本体文件中，由智能体自行读取探索；
MCP 只负责执行对象查询。

## MCP server

- server `id`：`ontology`（同时是 JWT `audience`；工具完整名以 `mcp_ontology_` 开头）；
- 工具在 server 定义时即使用完整名：`mcp_ontology_list_targets` / `mcp_ontology_query_dsl` /
  `mcp_ontology_query_sql` / `mcp_ontology_object_detail` / `mcp_ontology_help`；
- `query_sql` 只在对象视图无法覆盖时使用，执行单条只读 SQL，复用成员授权；
- 不提供 `catalog`、`relations` 和 Action 工具：对象目录、属性、关系与绑定只从项目
  `_catalog.yaml`、`object_types/*.yaml`、`tables/*.yaml`、`relation_types.yaml` 读取；
- 端点：`plugin.json` 的 `mcp_servers[].url`，默认 `http://127.0.0.1:5001/mcp/ontology`；
- 数据源组由调用时传入的 `datasource_id` 指定（取 `_catalog.yaml` 的
  `datasource_group_id`），服务端按当前用户校验访问权限，同一实例可服务多个数据源组。

该端点由主进程内置 MCP 提供（`server/apps/chat_data_app/mcp`），JWT audience 为 `ontology`；
工具直接调用 ChatData service，不经过独立 MCP 进程。

## 项目文件

本体查询项目按以下结构保存语义：

```text
AGENTS.md（可选，由用户自行维护）
_catalog.yaml
object_types/<object_type>.yaml
tables/<physical_table>.yaml
relation_types.yaml
query-guide.md
```

`_catalog.yaml` 是轻量根索引；对象文件保存 `properties` 与 `source_tables[].file`；
table 文件是物理字段的唯一详情；`relation_types.yaml` 保存关系方向与 join 列。

## 部署约束

- 生产环境使用 HTTPS；本地回环地址允许 HTTP。
- 插件安装时严格校验 `required=true` 的 MCP 配置；运行期 MCP 不可用只跳过本体工具，
  不阻断智能体基础问答。
- ChatData 每次枚举和调用前动态签发短时 JWT，插件不保存静态 token 或数据库凭据。
