# MCP 工具名定义时完整化

## Context

当前 MCP server 只定义短工具名（如 `list_targets`），manager 在枚举时用 `mcp_<server_id>_<tool_name>` 拼接成 LangChain 工具名（`server/apps/agent_app/mcp/manager.py:157-160`、`:439`），冲突时还会追加 `_1`（`_dedupe_qualified_names`）。这导致：

- 项目 `AGENTS.md` 里出现旧拼接名 `mcp_chatdata_ontology_targets`，与实际 `mcp_ontology_list_targets` 漂移；
- 工具名由运行时二次加工，定义处看不到完整名，排查和文档都容易错。

目标：**MCP server 定义工具时就写完整名，manager 原样使用，不再拼接、清洗或改名**。对外可见的完整名保持不变，避免影响前端展示和历史会话。旧插件配置不做兼容，改干净。

## 命名契约

- 完整名必须匹配 `^mcp_[A-Za-z0-9_]+$`（全部用下划线分割），长度不超过 64。
- 完整名全局唯一；冲突或非法时该 server 整体跳过并记录 error，不自动改名。
- 保持当前对外名字不变：
  - `ontology` → `mcp_ontology_{list_targets,query_dsl,query_sql,object_detail,help}`
  - `semantic` → `mcp_semantic_{list_targets,query_dsl,query_sql,help}`
  - `dashboard` → `mcp_dashboard_validate`
  - `fault-db` → `mcp_fault_db_db_query`
  - `fault-ssh` → `mcp_fault_ssh_ssh_exec`
  - `ontology-profiling` → `mcp_ontology_profiling_data_profiling`

## 实施步骤

### 1. MCP server 定义完整名

用 `MCPServer.tool(name="...")` 显式命名，保留 Python 函数名不变：

- `mcp_servers/ontology_query_server/server.py`：5 个工具
- `mcp_servers/semantic_query_server/server.py`：4 个工具
- `mcp_servers/dashboard_server/server.py`：`validate`
- `mcp_servers/db_query_server/server.py`：`db_query`
- `mcp_servers/ssh_exec_server/server.py`：`ssh_exec`
- `mcp_servers/data_profiling_server/server.py`：`data_profiling`
- `server/apps/agent_app/mcp/template/hello-mcp-server/server.py`：模板改用完整名示例

### 2. manager 去掉命名加工

`server/apps/agent_app/mcp/manager.py`：

- 删除 `MCPToolInfo.qualified_name`，`name` 直接承载完整名。
- 删除 `sanitize_mcp_tool_name` 和 `_dedupe_qualified_names`。
- `_list_server_tools` 直接 `name=tool.name`；在 `admission.py` 增加完整名校验和全局唯一校验，失败抛 `MCPAdmissionError`，跳过该 server。
- `build_langchain_tools`、`get_display_name`、`_schema_to_args_model` 全部改用 `info.name`。
- 同步删除 `mcp/__init__.py` 中 `sanitize_mcp_tool_name` 的导出。
- `catalog.py` 的 `ToolCatalogEntry` 去掉重复的 `qualified_name`，统一用 `name`；检索结果 JSON 仍输出 `"name"`，模型侧无感。
- `data_agent.py` 的 `mcp_tools_by_name` 继续用 `tool.name`。

### 3. 插件配置切完整名（不做兼容）

- `MCPServerConfig.resolve_tool` 只按完整名精确查，不再回退短名。
- 更新仓库清单：
  - `plugins/ontology-query/plugin.json`
  - `plugins/semantic-query/plugin.json`
  - `plugins/dashboard-builder/plugin.json`
  - `plugins/fault-analysis/plugin.json`
- 同步本地已安装副本 `chat_data/plugins/*/plugin.json`（`ontology-query`、`semantic-query`、`dashboard-builder`、`fault-analysis`、`ontology-auto-modeling`、`example-plugin`），或通过后台重新安装插件。
- 插件 `tools` 的 label/approval/timeout/required_skills 保持原值，只改键名。

### 4. 中间件与识别

- 完整名仍以 `mcp_` 开头，`mcp_tool_discovery.py`、`tool_approval.py` 的前缀识别可保持不变；更新注释说明前缀现在由定义保证，而不是运行时拼接。
- `tools/catalog.py` 的 `name.startswith("mcp_")` 同样保持。

### 5. 测试与回归

更新依赖旧命名的测试：

- `test_mcp_manager.py`：删除 sanitize/dedupe 用例，改为「非法名拒绝」「跨 server 重名拒绝」；假 server 工具名改为完整名。
- `test_mcp_catalog.py`、`test_agent_assembly.py`、`test_cov_mcp_plugin_branches.py`、`test_mcp_admission.py`、`test_mcp_tool_discovery.py`、`test_tool_approval_middleware.py`：`qualified_name` → `name`，断言完整名。
- 新增：完整名矩阵回归（6 个 server 的期望名）；旧短名插件键不再命中 label/approval（按新契约应走默认值，验证不会误命中）。
- 插件清单测试：`tools` 键必须是完整名。

### 6. 验证

1. `cd server && pytest`（至少 `-k "mcp or project"`）。
2. 根目录 `./scripts/verify --fast`；提交前 `./scripts/verify --all`。
3. 启动 6 个 MCP server + 后端，确认管理页插件探测正常、工具展示名正确。
4. 分别用 ontology-query、semantic-query、dashboard-builder、fault-analysis 对话，核对事件里的工具名、展示名、审批卡。
5. 项目 `chat_data/projects/ontology/AGENTS.md` 的工具名同步为完整名（或改为原始工具名 + 运行时解析说明）。

## 风险

- **旧插件配置不兼容**：未更新 `tools` 键的插件会丢失 label/approval/timeout/required_skills，回退默认值；必须同步更新仓库和已安装副本，或重装插件。
- **第三方 MCP server**：不按 `mcp_` 完整名定义的 server 会被拒绝；需要插件作者改名，不再自动拼前缀兜底。
- **滚动发布**：server 定义与 manager 必须同版本上线；否则 manager 会把完整名再拼一次，产生双前缀。一次改完并同步重启所有 MCP server。
- **历史 `_1` 后缀**：旧冲突改名产生的 `_1` 工具名不再生成，历史会话中该名字无法回放；当前仓库内未发现真实冲突。
- **示例插件**：`example-plugin` 的 `demo-http` 当前 `enabled: false`，更新其 `tools` 键和 README 示例即可；启用前其外部 server 需按完整名定义。
