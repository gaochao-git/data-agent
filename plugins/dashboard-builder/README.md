# 看板构建插件

`dashboard-builder` 提供独立看板技能，并声明内置 Dashboard MCP（端点 `/mcp/dashboard`）。
插件不包含查询执行实现，也不借用 Query MCP 的看板校验工具。

MCP 端点通过 `plugin.json` 的 `mcp_servers[].url` 声明，不依赖宿主环境变量。

插件声明 server id `dashboard`（JWT `audience` 固定取该 id）；
ChatData 每次枚举和调用前动态签发短时 JWT，插件不保存静态 token。

需要查数或生成只读 SQL 时，项目同时绑定 `chatdata-query` 或本体查询插件；看板插件只负责看板规格、图表布局、
批量校验和 `.dashboard.json` 预览产物。
