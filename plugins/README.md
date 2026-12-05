# 插件包

仓库内置的资源型插件，源码目录结构即打包结构：

```text
plugins/<plugin-name>/
├── plugin.json              # manifest（name/version/skills/mcp_servers）
└── skills/<skill-name>/
    └── SKILL.md             # 技能入口（可带 references/ 子文档）
```

## chatdata-query 查询插件

`chatdata-query/plugin.json` 提供 `data-analyzing` 技能，并声明必需的 Query MCP
（server id 为 `chatdata`，对应工具 `mcp_chatdata_*`）。插件 manifest 直接声明端点和工具策略，
不依赖宿主环境变量。

插件 manifest 直接声明端点与工具策略，JWT `audience` 固定取该 server 的 `id`
（`id` 全局唯一，无需另外配置），ChatData 每次调用前动态签发短时 JWT：

```json
{
  "id": "chatdata",
  "transport": "streamable_http",
  "url": "http://127.0.0.1:3004/mcp"
}
```

ChatData 侧配置 `MCP_IDENTITY_PRIVATE_KEY_FILE` 和 `MCP_IDENTITY_TTL_SECONDS`；
Query MCP 侧的 `MCP_IDENTITY_AUDIENCE` 必须等于插件声明的 server `id`。
JWT `iss` 固定为 `chatdata`，不需要配置。

当前每个 Query MCP 实例只绑定一个数据源组，数据源组 ID 配置在
`mcp_servers/query_server/.env` 的 `QUERY_DATASOURCE_ID`。项目和 Agent 只绑定插件，
不维护数据源组 ID。

技能边界：

- `data-analyzing`：语义模型检索、DSL/SQL 查询与结果分析；
- 看板能力不在查询插件内，见下节独立的 `dashboard-builder` 插件。

语义模型治理在项目文件侧完成；Agent 侧不再提供治理技能或 YAML 自检 MCP 工具。

该 MCP 声明为 `required=true`：插件安装时会严格校验 MCP 配置。运行期连接、鉴权或
工具枚举失败只跳过该 MCP，Agent 仍可进行基础问答和其它可用工具调用。

## chatdata-ontology 本体查询插件

`chatdata-ontology/plugin.json` 提供独立的 `chatdata-ontology` 技能，并声明 Query MCP
上的 `ontology_query` 工具（server id 为 `chatdata_ontology`，工具全名
`mcp_chatdata_ontology_ontology_query`）。

- 技能不读取 `semantic/`、`ontology/` 等任何项目内文件，对象类型、属性、关系与对象数据
  全部通过 MCP 实时获取；
- 复用 `mcp_servers/query_server/`，但使用独立端点（默认 `http://127.0.0.1:3007/mcp`）
  与独立 JWT `audience`，避免和语义查询插件（3004 / `chatdata`）冲突；
- 该实例的 `QUERY_DATASOURCE_ID` 必须指向本体所在数据源组，`CHAT_DATA_QUERY_MODE` 必须为
  `ontology`；未启用时工具直接报错，不回退语义查询或项目本体文件。

## dashboard-builder 看板插件

`dashboard-builder/plugin.json` 提供 `dashboard-builder` 技能，并声明独立 Dashboard MCP
（server id 为 `dashboard`，工具 `mcp_dashboard_validate`）。MCP 地址和工具策略由插件 manifest
直接声明。

看板卡片全部使用直接只读 SQL，不接收 `semantic_config_id`、DSL 或查询结果数据。
需要生成 SQL 时，项目同时绑定 `chatdata-query` 或本体查询插件。

## fault-analysis 示例的 MCP 接入

`fault-analysis/plugin.json` 声明了 2 个 `streamable_http` 传输的 MCP server，
对应本仓库自维护的 `mcp_servers/`（MCP 协议 2026-07-28 世代，见 `mcp_servers/README.md`）：

| 声明 id | 上游服务 | 端口 | 工具 |
|---|---|---|---|
| fault-db | mcp_servers/db_query_server | 3001 | MySQL 只读诊断（`db_query` 单工具，`action="help"` 查命令参数） |
| fault-ssh | mcp_servers/ssh_exec_server | 3002 | Linux 只读巡检（`ssh_exec` 单工具，`action="help"` 查命令参数） |

两个 server 均要求 ChatData 动态签发的 RS256 JWT；JWT audience 固定取各自
server `id`（`fault-db` / `fault-ssh`），server 侧 `MCP_IDENTITY_AUDIENCE` 与之一致。

注意事项：

- server 未启动或鉴权失败时 agent 装配 fail-soft（告警跳过该 server）；
- `tools.<工具名>.label`（可选）：原始工具名 → 用户可见中文友好名，作用于前端工具卡片
  标题与 MCP 工具检索目录；`approval` 控制审批档位，`required_skills` 声明调用前必须加载的技能；
- `fault-ssh` 上游按 `mcp_servers/ssh_exec_server/config.py` 使用本 server 的 SSH 私钥配置连接目标机
  （`ip` 由模型在工具调用时指定）；目标机 22 端口不可达时返回结构化错误，由 agent 如实转述；
- 本机访问 `127.0.0.1` 若被系统代理劫持（httpx 502），启动后端时设置
  `NO_PROXY=127.0.0.1,localhost`；
- url/端口按部署环境调整时直接修改插件 manifest 并重新安装；上游数据源（MySQL/目标机）可达性决定工具返回内容，
  不可达时工具返回错误文本，由 agent 如实转述。

## 打包与安装

```bash
cd plugins
zip -r /tmp/fault-analysis.zip fault-analysis
curl -X POST -H "X-Service-Token: <token>" -F "file=@/tmp/fault-analysis.zip" \
  http://127.0.0.1:5001/api/chatdata/admin/plugins/install
```

安装后经 `PUT /admin/plugins/<name>/enabled` 启停、`DELETE /admin/plugins/<name>` 卸载；
插件技能对新会话生效（进入会话 runtime-skills 快照），声明了 `mcp_servers` 的插件
同时参与 agent 装配的 MCP 工具枚举（工具名 `mcp_<id>_<tool>`）。校验规则与生效
链路见 `server/apps/agent_app/plugins/README.md`。

## ontology-query 本体查询插件

`ontology-query/plugin.json` 提供 `ontology-query` 技能，并声明独立的只读本体 MCP。
MCP 端点由插件 manifest 直接声明，数据库连接信息只保存在 MCP 自己的 `.env`。

项目只保存本体对象、关系和查询口径，并绑定该插件；主项目不维护本体数据库账号。

