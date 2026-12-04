# 本体查询项目模板

该目录是通用智能体项目的初始化样例：

- 项目文件只保存本体语义、对象关系、查询口径和业务说明；
- `ontology-query` 插件负责连接独立 MCP；
- 数据库连接、账号和 SQL 执行只存在于
  `mcp_servers/ontology_query_server/.env`。

创建项目时把本目录内容作为 `project_files` 提交，并将 `plugin_names` 设置为
`["ontology-query"]`。不同业务域可以复用同一个插件和 MCP，只替换项目内的本体文件。
