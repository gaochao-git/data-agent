# Agent App

通用 Agent 内核及 ChatData 装配：装配、工具、中间件、提示词、工作区文件系统、
技能加载与通用运行时契约。业务持久化、插件管理、Run 账本和具体端口实现位于
`chat_data_app`。

装配为声明式规格驱动：`AgentAssemblySpec`（`data_agent.py`）声明 agent 名、system prompt
与工具选择（include/exclude），`create_agent_from_spec(spec, ...)` 按规格装配；
`create_default_agent(agent_id=..., ...)` 使用内核默认规格，业务层只提供标识，不参与
工具、prompt 与中间件决策。新增装配型智能体（如智能运维）按同一规格接入、随发版启用；
资源型扩展（技能包/MCP server）走 `plugins/`，动态安装。

## 目录结构

| 子包/文件 | 职责 |
|---|---|
| `data_agent.py` | Agent 装配入口：`AgentAssemblySpec` / `create_agent_from_spec` / `create_default_agent`，工具按 `tools/registry.py` 注册表 + 规格筛选装配 |
| `agent_state.py` | LangGraph 状态定义（`ChatDataAgentState`） |
| `agent_runtime.py` | 共享运行时工具（模型获取等） |
| `runtime_options.py` | 运行选项：`workspace_backend`（local/sandbox）、子智能体开关；工具启停见 `tools/registry.py` 的 `ToolDefinition.enabled` |
| `tool_results.py` | 工具结果通用结构 |
| `tools/` | 模型可见工具（见 `tools/README.md`） |
| `middleware/` | create_agent 中间件（上下文压缩、工具结果卸载、图片注入等） |
| `prompts/` | 提示词包；`agent_prompt.py` 为 system prompt 构建 |
| `workspace/` | 会话工作区虚拟文件系统（见 `workspace/README.md`，重点） |
| `run/` | 通用 Run 协议、上下文构造、执行准入、Redis 事件总线和恢复契约 |
| `skills/` | SKILL.md 加载、元数据解析与提示词格式化；技能 CRUD 在 `chat_data_app/services/skill_service.py` |
| `context/` | 上下文预算估算 |
| `mcp/` | 宿主内置 MCP client：工具枚举缓存/调用/健康检查 + 检索目录（两级加载，见 `mcp/README.md`） |
| `plugins/` | 插件 manifest、模板与通用校验；安装、启停和权限在 `chat_data_app/services/plugin_*.py` |

## 扩展边界

- **内置工具**：`tools/registry.py` 单一事实源，随发版；
- **MCP 工具**：当前由插件 `plugin.json` 声明（独立挂载/管理页面后续提供），agent 装配时动态枚举
  （完整工具名由 MCP server 定义，形如 `mcp_<server>_<tool>`），主智能体可用，`general` 子智能体继承实体工具，
  `explore` 仍按只读白名单隔离；MCP 工具固定按需检索（目录 + 检索网关），见 `mcp/README.md`；
- **插件技能**：插件 `skills/` 声明经 `chat_data_app.services.skill_service.list_runtime_skill_sources_async`
  进入会话技能快照（与系统/用户技能同名时跳过）。
- **项目专属工具与技能**：项目绑定业务资源（如数据源组）时，由业务端口
  `ProjectToolPort` / `ProjectSkillPort` 追加 `semantic_query_tool` 与 `semantic-query` 技能；
  未绑定的项目两者都不出现，内核只保留槽位、不出现业务词汇。

## 依赖方向约定

- `agent_app` 不得导入任何 `chat_data_app` 实现，边界测试按 AST 直接断言为零。
- 模型、运行时配置、项目权限、会话记忆、技能来源、MCP 来源和子智能体任务的业务实现，
  由 `chat_data_app/bootstrap.py` 在 composition root 注册到 `agent_app/contracts`。
- `chat_data_app` 可以依赖 Agent 的通用契约与机制；禁止把业务 DAO、数据库模型或路由反向塞回 Agent。

## 运行选项与安全形态

- `workspace_backend=local`：宿主机直接 IO，信任部署假设；**建议保持 `bash_run` 的 `ToolDefinition.enabled=False`**。
- `workspace_backend=sandbox`：OpenSandbox 容器执行，强隔离形态。
- `bash_run.enabled=True` 且 `workspace_backend=local` 是最危险组合（宿主机裸执行），开启前必须确认部署环境可信。

## 跨层契约（contracts/）

`agent_app/contracts/` 只放 `Protocol` 与纯类型，供上层依赖、由装配层注入实现；目前
`InboxPort`、`ModelRuntimePort`、`RuntimeSettingsPort`、`ProjectAccessPort`、
`MemoryRuntimePort`、`SkillSourcePort`、`McpServerSourcePort`、`ProjectToolPort` /
`ProjectSkillPort` 等断开 Agent 与业务实现。新增跨层 Port 前先确认确实存在可变业务实现或反向依赖；普通工具函数不抽 Port。

## 装配诊断

`data_agent.describe_agent_assembly(...)` 复用真实 builder 返回本次装配的 tools /
middleware / context budget 快照，用于启动日志、测试断言和排查“为什么某个工具没挂上”；
它不创建 graph，也不应放进每轮热路径。
