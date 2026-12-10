# 插件包

仓库内置的资源型插件，源码目录结构即打包结构：

```text
plugins/<plugin-name>/
├── plugin.json              # manifest（name/version/skills/mcp_servers）
└── skills/<skill-name>/
    └── SKILL.md             # 技能入口（可带 references/ 子文档）
```

## semantic-query 语义查询插件

`semantic-query/plugin.json` 提供 `semantic-query` 技能，并声明必需的语义查询 MCP
（server id 为 `semantic`，对应工具 `mcp_semantic_*`）。插件 manifest 直接声明端点和工具策略，
不依赖宿主环境变量。

插件 manifest 直接声明端点与工具策略，JWT `audience` 固定取该 server 的 `id`
（`id` 全局唯一，无需另外配置），ChatData 每次调用前动态签发短时 JWT：

```json
{
  "id": "semantic",
  "transport": "streamable_http",
  "url": "http://127.0.0.1:5001/mcp/semantic"
}
```

ChatData 侧配置 `MCP_IDENTITY_PRIVATE_KEY_FILE`、`MCP_IDENTITY_KEY_ID`（必填，与公钥文件名一致）
和 `MCP_IDENTITY_TTL_SECONDS`；每个 MCP Server 配置 `MCP_IDENTITY_PUBLIC_KEY_DIR`（公钥目录）
和 `MCP_IDENTITY_AUDIENCE`；内置 MCP 端点由主进程提供，audience 固定为插件声明的 server `id`。
JWT `iss` 固定为 `chatdata`，不需要配置。

数据源组不绑定在进程上：工具参数显式传 `datasource_id`，服务端校验当前用户权限，
因此同一部署可服务多个数据源组。调用前先用对应插件的
`mcp_*_list_datasources` 获取当前用户可用清单。

工具：`mcp_semantic_list_targets` / `mcp_semantic_query_dsl` / `mcp_semantic_query_sql` / `mcp_semantic_help`。

技能边界：

- `semantic-query`：语义模型检索、DSL/SQL 查询与结果分析；
- 看板能力不在查询插件内，见下节独立的 `dashboard-builder` 插件。

语义模型治理在项目文件侧完成；Agent 侧不再提供治理技能或 YAML 自检 MCP 工具。

该 MCP 声明为 `required=true`：插件安装时会严格校验 MCP 配置。运行期连接、鉴权或
工具枚举失败只跳过该 MCP，Agent 仍可进行基础问答和其它可用工具调用。

## ontology-query 本体查询插件

`ontology-query/plugin.json` 提供独立的 `ontology-query` 技能，并声明本体查询 MCP
（server id 为 `ontology`，工具完整名由 server 定义，形如 `mcp_ontology_<tool>`）。

- 对象类型、属性、关系与物理表口径由项目根下的本体文件提供，智能体按
  `_catalog.yaml` 自行探索；MCP 不提供 `catalog` / `relations` 工具；
- 工具：`mcp_ontology_list_targets` / `mcp_ontology_query_dsl` / `mcp_ontology_query_sql` /
  `mcp_ontology_object_detail` / `mcp_ontology_help`；
- 端点（默认 `http://127.0.0.1:5001/mcp/ontology`）与独立 JWT `audience`（`ontology`），
  与语义查询插件（`/mcp/semantic` / `semantic`）共用主 API 端口、按路径区分；
- 数据源组由工具参数 `datasource_id` 传入（取 `_catalog.yaml` 的 `datasource_group_id`），
  服务端校验当前用户访问权限，同一实例可服务多个数据源组；未启用本体时工具直接报错，
  不回退语义查询。

## dashboard-builder 看板插件

`dashboard-builder/plugin.json` 提供 `dashboard-builder` 技能，并声明内置 Dashboard MCP
（server id 为 `dashboard`，工具 `mcp_dashboard_validate`，端点 `/mcp/dashboard`）。
MCP 地址和工具策略由插件 manifest 直接声明。

看板卡片全部使用直接只读 SQL，不接收 `semantic_config_id`、DSL 或查询结果数据。
需要生成 SQL 时，项目同时绑定 `semantic-query` 或 `ontology-query` 插件。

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
- `tools.<工具名>.label`（可选）：完整工具名（`mcp_...`）→ 用户可见中文友好名，作用于前端工具卡片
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
同时参与 agent 装配的 MCP 工具枚举（工具完整名由 server 定义，形如 `mcp_<id>_<tool>`）。校验规则与生效
链路见 `server/apps/agent_app/plugins/README.md`。



