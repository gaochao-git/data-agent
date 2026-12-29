# 插件包

仓库内置的资源型插件，源码目录结构即打包结构：

```text
plugins/<plugin-name>/
├── plugin.json              # manifest（name/version/skills/mcp_servers）
└── skills/<skill-name>/
    └── SKILL.md             # 技能入口（可带 references/ 子文档）
```

当前仓库只保留 `ontology-query`（本体查询）与 `fault-analysis`（MCP 接入示例）。
语义查询与看板生成已改为**项目绑定型内置能力**（`semantic_query_tool` + `semantic-query` 技能），
不再以插件形态分发，见 `server/apps/chat_data_app/services/project_capabilities/README.md`。

## 插件 manifest 与 MCP 鉴权

插件 manifest 直接声明端点与工具策略，不依赖宿主环境变量。JWT `audience` 固定取该 server 的 `id`
（`id` 全局唯一，无需另外配置），ChatData 每次调用前动态签发短时 JWT：

```json
{
  "id": "ontology",
  "transport": "streamable_http",
  "url": "http://127.0.0.1:5001/ontology/{ontology_name}/mcp"
}
```

支持可选 `tls_verify`（默认 `true`）控制 HTTPS 证书校验；仅对使用自签证书且暂无法加入信任链的
MCP server 显式设 `false`，关闭后存在中间人风险。

ChatData 侧配置 `MCP_IDENTITY_PRIVATE_KEY_FILE`、`MCP_IDENTITY_KEY_ID`（必填，与公钥文件名一致）
和 `MCP_IDENTITY_TTL_SECONDS`；每个 MCP Server 配置 `MCP_IDENTITY_PUBLIC_KEY_DIR`（公钥目录）
和 `MCP_IDENTITY_AUDIENCE`；内置 MCP 端点由主进程提供，audience 固定为插件声明的 server `id`。
JWT `iss` 固定为 `chatdata`，不需要配置。

## ontology-query 本体查询插件

`ontology-query/plugin.json` 提供独立的 `ontology-query` 技能，并声明本体查询 MCP
（server id 为 `ontology`，工具完整名由 server 定义，形如 `mcp_ontology_<tool>`）。

- 对象类型、属性、关系与物理表口径可以通过 MCP 目录工具从数据库活跃本体实时发现，
  智能体也可以用项目根下 `_catalog.yaml` 等本体文件辅助确认；
- 工具：`mcp_ontology_datasource`（不传参只列数据源组、不加载成员；传 `datasource_id` 才返回该组成员与业务规则）/
  `mcp_ontology_catalog`（`operation` 选 `list_object_types` / `describe_object_type` /
  `list_relations`）/ `mcp_ontology_query_dsl` / `mcp_ontology_query_sql` /
  `mcp_ontology_object_detail` / `mcp_ontology_help`；
- 端点（默认 `http://127.0.0.1:5001/ontology/{ontology_name}/mcp`，`{ontology_name}` 按部署手工替换为本体 API 名）
  与独立 JWT `audience`（`ontology`），
  与其它内置 MCP 端点共用主 API 端口、按路径区分；
- 数据源组由工具参数 `datasource_id` 传入（取 `mcp_ontology_datasource` 的组清单或项目
  `_catalog.yaml` 的 `datasource_group_id`），服务端校验当前用户访问权限，
  同一实例可服务多个数据源组；未启用本体时工具直接报错，不回退语义查询。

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
