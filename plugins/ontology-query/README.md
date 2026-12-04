# 本体查询插件

`ontology-query` 提供 `ontology-query` 技能，并声明独立的
`mcp_servers/ontology_query_server`。插件不包含数据库实现或凭据。

MCP 端点通过 `plugin.json` 的 `mcp_servers[].url` 声明，不依赖宿主环境变量。

插件声明 server id `ontology`（JWT `audience` 固定取该 id）；
ChatData 每次枚举和调用前动态签发短时 JWT，插件不保存静态 token。

生产环境使用 HTTPS；本地回环地址允许 HTTP。插件安装时会严格校验 `required=true`
的 MCP 配置；运行期 MCP 不可用只跳过本体工具，不阻断智能体基础问答。
