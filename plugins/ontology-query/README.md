# 本体查询插件

`ontology-query` 提供 `ontology-query` 技能，并声明独立的
`mcp_servers/ontology_query_server`。插件不包含数据库实现或凭据。

MCP 端点通过 `plugin.json` 的 `mcp_servers[].url` 声明，不依赖宿主环境变量。

插件声明 `identity.audience=chatdata-ontology`；
ChatData 每次枚举和调用前动态签发短时 JWT，插件不保存静态 token。

生产环境使用 HTTPS；本地回环地址允许 HTTP。插件为 `required=true`，项目绑定后
MCP 不可用会直接阻断装配，不会静默退回主项目内建查询能力。
