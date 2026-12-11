# Agent Tools

模型可见工具集。每个模块暴露 `create_*_tool(workspace_runtime)` 工厂，工具只做参数校验、
调用工作区运行时/领域服务和输出格式化，不直接触达文件系统或沙箱。

## 工具清单

| 工具 | 模块 | 说明 |
|---|---|---|
| `file_read`/`file_write`/`file_edit`/`file_move`/`file_copy`/`file_delete`/`dir_create`/`dir_list`/`file_glob`/`file_grep` | `filesystem.py` | 会话工作区文件操作（统一由 `create_filesystem_tools` 构建） |
| `read_image` | `read_image.py` | 图片读入视觉上下文（下一轮注入） |
| `data2image` | `data2image.py` | 系统查询结果转 PNG；只读 result_path，不接受模型生成数据；X 轴仅时间、单图最多 5 条，不满足报错并要求调整 SQL |
| `parse_document` | `parse_document.py` | 上传文件解析为 Markdown 写入工作区 |
| `bash_run` | `bash_run.py` | 受限命令执行；**由 `ToolDefinition.enabled` 控制注册（默认关）** |
| `officecli_run` | `officecli_run.py` | OfficeCLI 文档解析/编辑（argv 直 execve，非通用执行器） |
| `present_artifacts` | `present_artifacts.py` | 展示 outputs 最终产物 |
| `semantic_query_tool` | 业务端口（`chat_data_app/services/project_capabilities/`） | 项目已绑定数据源组时装配：`list_execution_targets` / `validate_dsl` / `execute_query` / `validate_dashboard`；未绑定或未装配实现时不出现 |
| 语义查询 MCP（已下线中） | `mcp_semantic_*` | 原 `/mcp/semantic` 端点仍在主进程挂载，但 `semantic-query` 插件已下线、无插件声明：语义查询改由 `semantic_query_tool` 内置执行，本组属待清理的遗留入口 |
| 本体查询 MCP | `mcp_ontology_*` | 由主进程内置 MCP（`/mcp/ontology`）提供：`mcp_ontology_list_datasources`、`mcp_ontology_list_targets`、`mcp_ontology_query_dsl`、`mcp_ontology_query_sql`、`mcp_ontology_object_detail`、`mcp_ontology_help`。工具要求插件技能 `ontology-query` |
| 看板 MCP（已下线中） | `mcp_dashboard_*` | 原 `/mcp/dashboard` 端点仍在主进程挂载，但 `dashboard-builder` 插件已下线、无插件声明：看板校验改由 `semantic_query_tool(action="validate_dashboard")` 执行，本组属待清理的遗留入口 |
| `ask_user_question` | `ask_user_question.py` | 向用户追问 |
| `calculator`/`current_time` | 同名模块 | 基础工具 |

## 约定

- 路径参数只接受规范形式 `/mnt/user-data/{workspace,outputs,uploads}/...` 与只读
  `/mnt/skills/<name>/...`；docstring 是模型照抄的输入模板，示例必须用规范形式。
- 工具错误分两类返回：参数/路径类给可纠正消息；意外异常给通用文案并记录完整堆栈。
- 新增工具需同步：`ToolBuildGroup` 构建组、`ToolDefinition` 单工具策略、子智能体工具面（explore 只读白名单 `SUBAGENT_TOOL_ALLOWLISTS`、general 剔除集 `SUBAGENT_TOOL_DENYLISTS`）、前端展示类型（web-vue）、单元测试。

## 工具能力目录

`tools/catalog.py` 把内置工具（`TOOL_BUILD_GROUPS`）、中间件注入工具和动态 MCP 工具收成
`ToolCatalog`，统一提供来源、风险、权限、审批、启停和可检索性。装配诊断、
审批策略和管理端都应读取这份目录，不再各自维护 name map。

## 声明分层

- `ToolBuildGroup`（`TOOL_BUILD_GROUPS`）只描述构建组：哪些工具共享一次构建、如何构建；
- `ToolDefinition`（`TOOL_DEFINITIONS`）逐工具声明审批、风险、展示名、技能前置、
  交互需求和启停，构建组不再携带 `approval` / `risk` / `risk_overrides`；
- `tool_display_names()` 由 `/config` 下发，前端本地映射只做兜底；
- `ToolCatalog` 合并两类声明，运行时仍按工具粒度管理。
