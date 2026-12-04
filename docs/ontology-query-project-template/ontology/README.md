# 本体上下文

本目录只保存本体语义，不保存数据库连接信息。

| 文件 | 用途 |
|---|---|
| `object-types.yaml` | 业务对象、标识、属性与物理来源 |
| `relations.yaml` | 对象关系、方向、基数和连接条件 |
| `query-guide.md` | 查询口径、时间范围、权限和常见问题 |

独立 MCP 已绑定一个本体数据库。需要切换数据库时修改
`mcp_servers/ontology_query_server/.env`，项目文件无需跟随连接变化。
