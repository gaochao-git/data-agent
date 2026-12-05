# 本体查询插件

`ontology-query` 提供独立的 `ontology-query` 技能，并声明一个只读本体 MCP server。
对象类型、属性、关系与物理表口径保存在项目 `ontology/` 文件中，由智能体自行读取探索；
MCP 只负责执行对象查询。

## MCP server

- server `id`：`ontology`（同时是 JWT `audience` 与工具名前缀）；
- 工具：`list_targets` / `query_dsl` / `query_sql` / `object_detail` / `help`，
  全名统一为 `mcp_ontology_<tool>`；
- `query_sql` 只在对象视图无法覆盖时使用，执行单条只读 SQL，复用成员授权；
- 不提供 `catalog`、`relations` 和 Action 工具：对象目录、属性、关系与绑定只从项目
  `ontology/_catalog.yaml`、`ontology/object_types/*.yaml`、`ontology/tables/*.yaml`、
  `ontology/relation_types.yaml` 读取；
- 端点：`plugin.json` 的 `mcp_servers[].url`，默认 `http://127.0.0.1:3007/mcp`；
- 一个实例只服务一个数据源组，`QUERY_DATASOURCE_ID` 必须指向本体所在数据源组。

该端点由 `mcp_servers/ontology_query_server/` 提供，JWT audience 为 `ontology`；
共享协议适配层位于 `mcp_servers/query_common/`。

## 项目文件

本体查询项目按以下结构保存语义：

```text
AGENTS.md
ontology/_catalog.yaml
ontology/object_types/<object_type>.yaml
ontology/tables/<physical_table>.yaml
ontology/relation_types.yaml
ontology/query-guide.md
```

`_catalog.yaml` 是轻量根索引；对象文件保存 `properties` 与 `source_tables[].file`；
table 文件是物理字段的唯一详情；`relation_types.yaml` 保存关系方向与 join 列。

## 部署约束

- 生产环境使用 HTTPS；本地回环地址允许 HTTP。
- 插件安装时严格校验 `required=true` 的 MCP 配置；运行期 MCP 不可用只跳过本体工具，
  不阻断智能体基础问答。
- ChatData 每次枚举和调用前动态签发短时 JWT，插件不保存静态 token 或数据库凭据。
