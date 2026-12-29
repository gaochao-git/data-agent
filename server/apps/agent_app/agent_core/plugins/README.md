# agent/plugins - 插件契约

本目录只放「技能 + MCP server 声明」的通用 manifest、模板与结构校验。
插件的磁盘安装、DB 启停状态、人员权限和管理接口位于 `chat_data_app`：

- `apps.chat_data_app.services.plugin_loader`
- `apps.chat_data_app.services.plugin_installer`
- `apps.chat_data_app.services.plugin_service`

插件安装到 ``CHAT_DATA_HOME/plugins/<name>/`` 后，由 ChatData 在装配/快照构建时自动发现。

## 目录布局

```
CHAT_DATA_HOME/plugins/<name>/
  plugin.json                 # manifest（必须）
  skills/<skill>/SKILL.md     # manifest.skills 声明的技能入口
  skills/<skill>/references/  # 可选：技能详细资料
  skills/<skill>/assets/      # 可选：模板/素材
```

磁盘只存内容；启停不是磁盘标记，而以 DB 表 `chat_data_plugin` 为唯一真值
（`daos/plugin_dao.py`）。历史版本的 `.disabled` 文件已废弃，不再参与判定。

## plugin.json schema

```json
{
  "name": "ops-readonly",
  "version": "1.0.0",
  "display_name": "智能运维只读插件",
  "description": "提供故障分析技能与只读 MCP 工具",
  "skills": ["fault-analysis"],
  "mcp_servers": [
    {
      "id": "demo-http",
      "transport": "streamable_http",
      "url": "https://mcp.example.com/mcp",
      "tools": {
        "mcp_demo_http_read_data": {"label": "读取数据", "approval": "allow", "timeout_ms": 10000},
        "mcp_demo_http_write_data": {"label": "写入数据", "approval": "ask"}
      }
    }
  ]
}
```

- `name`：`^[a-z][a-z0-9_-]{1,63}$`，同时是磁盘目录名与管理 API 资源 id；
- `mcp_servers[].enabled`：`false` 时只保留声明、不参与装配（缺省 `true`）；
- `mcp_servers[].url`：必须是具体的 `http(s)` 地址，插件安装即注册完整连接信息，不从宿主环境变量展开；
- `mcp_servers[].tools`：按 MCP 完整工具名（`mcp_...`）配置 `label` / `approval` / `timeout_ms`；未配置的工具走默认（完整工具名 / ask / 全局默认）；
- `tools.<name>.timeout_ms` 为工具级超时（1000~1800000ms），未配置时使用全局 `CHAT_DATA_MCP_TOOL_TIMEOUT_SECONDS`；
- `skills` / `mcp_servers` 可任选其一或同时声明；
- 未知字段忽略（前向兼容）。

## 生效链路

| 声明 | 消费点 | 生效时机 |
| --- | --- | --- |
| `skills` | ChatData `plugin_loader.enabled_plugin_skill_sources(username)` → `skill_service.list_runtime_skill_sources_async()` → 会话 runtime-skills 快照 | 新会话/下一次快照重建（技能指纹变更自动触发）；与系统/用户技能同名时跳过并告警 |
| `mcp_servers` | ChatData `plugin_loader.enabled_plugin_mcp_servers(username)` → `mcp/config.load_mcp_server_configs(username)` → agent 装配/检索/调用 | 下一次 agent 装配（新运行） |

磁盘 manifest 按 ``plugin.json`` 的 ``(mtime_ns, size)`` 指纹缓存：每轮扫描逐插件
``stat``，文件被原地修改后下一轮即生效，不需要重启或跨 worker 广播；安装/卸载路径
仍会显式清空缓存。

启停读取链路：ChatData `plugin_loader.refresh_plugin_state()` 从 DB 拉启用名集合写入进程内快照
`_enabled_state`，装配/技能快照/管理列表三个入口都先 `await` 它。DB 读失败按
fail-closed 处理（快照清空、当轮全部按禁用，不兜底旧值），因此**表不可用 = 插件静默
不生效**，排障先看 `刷新插件启停状态失败` 日志。

## 人员权限

插件权限以 `chat_data_plugin.scope_type` 和 `chat_data_plugin_permission.user_name` 为准：

- `scope_type=all`：所有已认证用户可用，不读取人员授权行；
- `scope_type=selected`：仅 username 命中的已认证用户可用；username 缺失时 fail-closed；
- username 只取服务端认证层转发的 `X-Username`，不读取请求体或前端自报身份；
- 插件声明的技能随插件授权：用户技能列表、详情和运行快照都按 username 过滤；
- 管理端技能总览与详情使用全量视图，不受当前管理员自身插件授权影响；
- 撤销授权只软删，同一 `(plugin_name, user_name)` 再次授权时复活原行。

`chat_data_plugin_permission` 同时约束插件及其声明的 MCP server：未授权用户不会装配、
检索或调用该插件的 MCP 工具。普通运行必须传可信 `username`；`username=None` 仅用于
系统/管理端读取全量声明，不进入普通用户 Agent 装配链路。

## 管理入口

前端：后台管理 → 插件（`web-vue/src/views/chat-data/components/PluginAdminPanel.vue`，
由 `ChatDataAdminManager.vue` 挂载），支持列表分页、插件模板下载、MCP 工具探测、zip 安装、启停开关、
人员授权与卸载二次确认。列表不展示人员授权明细；行内授权按钮以 users / user-lock 图标区分
全部用户或指定人员，点击后在弹窗中查看和修改。MCP server 列只展示数量摘要，点击后在
独立列表中查看 server、连接方式、地址、工具配置与准入状态；工具探测结果在同一弹窗下方
展示，工具参数详情也在下方切换，不再叠加第二层弹窗。

接口（`routers/plugins.py`，service token 保护）：

- `GET  /api/chatdata/admin/plugins/template`：下载插件模板 zip（plugin.json + 示例技能 + README）；
- `GET  /api/chatdata/admin/plugins/mcp-template`：下载 MCP Server hello-world 模板 zip（Python + streamable_http）；
- `GET  /api/chatdata/admin/plugins/{plugin_id}/mcp-servers/{server_id}/tools`：临时连接 MCP server 探测工具清单（不执行工具、不落库）；
- `GET  /api/chatdata/admin/plugins`：列出已安装插件（含审计字段，分页 limit∈[1,200]）；
- `POST /api/chatdata/admin/plugins/install`：上传 zip 安装（≤50MB，manifest 校验、
  zip-slip/符号链接/解压总量防护，同名拒绝；隐藏唯一临时目录 + rename 原子落盘，
  多节点并发安装同名插件互不覆盖；MCP server id（同时作为 JWT `audience`）与技能名
  必须全局唯一，与内置技能或已安装插件冲突时拒绝安装；macOS 打包附带的
  `.DS_Store`、`__MACOSX/`、AppleDouble `._*` 元数据会被忽略，不参与根目录判断也不落盘）；
- `PUT  /api/chatdata/admin/plugins/{plugin_id}/enabled`：启用/禁用（写 DB
  `enabled_flag`，立即影响新会话快照与新装配）；
- `PUT  /api/chatdata/admin/plugins/{plugin_id}/permissions`：设置 `all` 或 `selected`
  人员权限；`selected` 使用 username 列表，服务端去空格、精确去重并保留大小写；
- `DELETE /api/chatdata/admin/plugins/{plugin_id}`：卸载（删磁盘目录 + 软删 DB 行）。

安装先解包落盘再写 DB，DB 写失败回滚目录；卸载先删盘后软删 DB。重装按 `plugin_name`
复活同一行（单列 UNIQUE + `delete_flag` 翻转），可无限次装卸循环；重装保留原
`scope_type`，但卸载时已软删的人员授权不会自动恢复。原 `selected` 插件重装后仍是
`selected` 且暂无授权用户，需管理员重新配置；不会自动扩大为全员可用。磁盘有目录而
DB 无行的"半装态"插件，在列表里审计字段留空，触发一次启停即自愈补行。

## 上线前置

- 建表：`chat_data_plugin` 的 DDL 在 `utils/schema.py` 的
  `MYSQL_CHAT_DATA_PLUGIN_TABLE`；人员权限表见
  `MYSQL_CHAT_DATA_PLUGIN_PERMISSION_TABLE`。两者都**需在业务库手工执行**
  （生产代码无自动建表入口），存量升级 SQL 见 `next_version.md`。
- 迁移：历史版本（磁盘 `.disabled` 时代）遗留的插件目录，执行一次
  `server/scripts/migrate_plugins_to_db.py` 把启停状态导入 DB。

## 明确不做（v1）

- 不做进程内 Python 工具热插拔；工具扩展统一走 MCP（见 `agent/mcp/`）。
- 不做插件市场与版本管理；升级 = 卸载后重装新版本 zip。
- 插件不做运行时热更新到进行中的会话：安装/启停只对新会话与下一次装配生效。

## MCP server 准入状态（管理列表）

`GET /api/chatdata/admin/plugins` 返回的每个 `mcp_servers[]` 条目附带
`admission: {ok, errors[], warnings[]}`（由 `services/plugin_service._mcp_server_admission_view`
按 `mcp/admission.py` 同口径计算），管理页据此对未通过准入的 server 标红并展示原因；
安装时未通过准入的插件会被直接拒绝（不落盘）。
