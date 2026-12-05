# ChatData 本体查询插件

`chatdata-ontology` 提供独立的 `chatdata-ontology` 技能，并声明一个只读 MCP server，
通过 Query MCP 实时读取 ChatData 后台维护的本体对象类型、关系与对象数据。

技能与项目文件完全解耦：不读取 `semantic/`、`ontology/` 或任何项目内本体 YAML，
对象类型、属性、关系、绑定全部由 MCP 实时返回，避免与后台本体编辑产生语义漂移。

## MCP server

- server `id`：`chatdata_ontology`（同时是 JWT `audience` 与工具名前缀）；
- 工具：`help` / `catalog` / `relations` / `object_detail` / `object_dsl` / `targets` / `list_action_types`，
  全名统一为 `mcp_chatdata_ontology_<tool>`；
- 端点：`plugin.json` 的 `mcp_servers[].url`，默认 `http://127.0.0.1:3007/mcp`；
- 一个 Query MCP 实例只服务一个数据源组，`QUERY_DATASOURCE_ID` 必须指向本体所在数据源组。

该端点由 `mcp_servers/query_server/` 提供。为不覆盖语义查询实例（默认 3004，
audience `chatdata`），本体插件使用独立端口与独立 audience；同一部署需要同时启用
`chatdata-query` 与 `chatdata-ontology` 时，分别启动两个 query_server 实例：

```bash
# 本体查询实例（与 chatdata-ontology 插件匹配）
QUERY_MCP_PORT=3007 \
QUERY_MCP_ONTOLOGY_ONLY=1 \
MCP_IDENTITY_AUDIENCE=chatdata_ontology \
QUERY_DATASOURCE_ID=<本体所在数据源组> \
python -m mcp_servers.query_server
```

## 部署约束

- 生产环境使用 HTTPS；本地回环地址允许 HTTP。
- 插件安装时严格校验 `required=true` 的 MCP 配置；运行期 MCP 不可用只跳过本体工具，
  不阻断智能体基础问答。
- ChatData 每次枚举和调用前动态签发短时 JWT，插件不保存静态 token 或数据库凭据。
