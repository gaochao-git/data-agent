# 本体查询插件

`ontology-query` 提供独立的 `ontology-query` 技能，并声明一个只读本体 MCP server。
对象类型、属性、关系与物理表口径可以从数据库活跃本体实时发现；项目根下已有本体文件时，
智能体也可以读取文件作为补充。MCP 负责目录发现与对象查询。

## MCP server

- server `id`：`ontology`（同时是 JWT `audience`；工具完整名以 `mcp_ontology_` 开头）；
- 工具在 server 定义时即使用完整名：`mcp_ontology_datasource`（不传参只列数据源组、不加载成员；
  传 `datasource_id` 才返回该组成员与业务规则）/ `mcp_ontology_catalog`（`operation` 选 `list_object_types` /
  `describe_object_type` / `list_relations`）/ `mcp_ontology_query_dsl` / `mcp_ontology_query_sql` /
  `mcp_ontology_object_detail` / `mcp_ontology_help`；
- `catalog` 的 `list_object_types` / `describe_object_type` / `list_relations` 读取当前数据源组的
  活跃对象、属性、关系与绑定；不提供 Action 工具；
- `query_sql` 只在对象视图无法覆盖时使用，执行单条只读 SQL，复用成员授权；
- 端点：`plugin.json` 的 `mcp_servers[].url`，默认
  `http://127.0.0.1:5001/ontology/{ontology_name}/mcp`。`{ontology_name}` 是占位，按部署手工替换为
  本体详情页显示的 MCP Server 地址（形如 `http://127.0.0.1:5001/ontology/<本体API名>/mcp`），
  替换后再探测与装配；
- `mcp_ontology_datasource` 不传参时只返回该本体对象类型绑定涉及、且当前用户有机构权限的数据源组；
  确定组后再传 `datasource_id` 获取该组 `execution_targets` 与 `query_context`。查询时 `datasource_id`
  必须是组清单之一。

该端点由主进程内置 MCP 提供（`server/apps/ontology_app/mcp`），JWT audience 为 `ontology`；
工具直接调用 ChatData service，不经过独立 MCP 进程。

## 项目文件（可选）

项目也可以按以下结构提供本体文件，供智能体辅助确认属性、关系和物理字段：

```text
AGENTS.md（可选，由用户自行维护）
_catalog.yaml
object_types/<object_type>.yaml
tables/<physical_table>.yaml
relation_types.yaml
query-guide.md
```

`_catalog.yaml` 是轻量根索引；对象文件保存 `properties` 与 `source_tables[].file`；
table 文件保存物理字段详情；`relation_types.yaml` 保存关系方向与 join 列。

## 部署约束

- 生产环境使用 HTTPS；本地回环地址允许 HTTP。
- 插件安装时严格校验 MCP 声明与准入（不通过直接拒绝安装）；运行期 MCP 不可用只跳过本体工具，
  不阻断智能体基础问答。
- ChatData 每次枚举和调用前动态签发短时 JWT，插件不保存静态 token 或数据库凭据。
