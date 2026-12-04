# 看板构建插件

`dashboard-builder` 提供独立看板技能，并声明 `mcp_servers/dashboard_server`。
插件不包含查询执行实现，也不借用 Query MCP 的看板校验工具。

安装环境需要提供：

```text
CHAT_DATA_PLUGIN_DASHBOARD_BUILDER_MCP_URL=http://127.0.0.1:3006/mcp
CHAT_DATA_PLUGIN_DASHBOARD_BUILDER_AUTH_TOKEN=<与 Dashboard MCP 的 MCP_AUTH_TOKEN 一致>
```

需要查数或生成只读 SQL 时，项目同时绑定 `chatdata-query` 或本体查询插件；看板插件只负责看板规格、图表布局、
批量校验和 `.dashboard.json` 预览产物。
