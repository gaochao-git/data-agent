# Agent App

智能体域：通用 Agent 内核、ChatData 装配与智能体平台能力（会话、Run、定时任务、
工作区、项目、大模型、技能、插件、评测）。数据查询业务位于 `chat_data_app`，
两端生产代码通过 Port/Protocol 与组合根协作，互不 import。

装配为声明式规格驱动：`AgentAssemblySpec`（`data_agent.py`）声明 agent 名、system prompt
与工具选择（include/exclude），`create_agent_from_spec(spec, ...)` 按规格装配；
`create_default_agent(agent_id=..., ...)` 使用内核默认规格，业务层只提供标识，不参与
工具、prompt 与中间件决策。新增装配型智能体（如智能运维）按同一规格接入、随发版启用；
资源型扩展（技能包/MCP server）走 `plugins/`，动态安装。

## 目录结构

| 目录 | 职责 |
|---|---|
| `agent_core/` | 通用 Agent 内核：装配、工具、中间件、提示词、工作区、技能加载、MCP、上下文与跨层契约 |
| `agent_service/` | 运行态服务：会话、Run（协议/上下文/执行准入/Redis 事件总线/恢复）、定时任务、工作区、记忆、上传文件与 DAO |
| `agent_admin/` | 智能体平台管理：项目、大模型、技能、插件、评测及其适配器/DAO |
| `routers/` | 智能体域 HTTP 入口（`runtime/`、`admin/`） |

### `agent_core/` 子包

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
| `skills/` | SKILL.md 加载、元数据解析与提示词格式化；技能 CRUD 在 `agent_admin/services/skill_service.py` |
| `context/` | 上下文预算估算 |
| `mcp/` | 宿主内置 MCP client：工具枚举缓存/调用/健康检查 + 工具目录与按需加载网关（两级加载，见 `mcp/README.md`） |
| `plugins/` | 插件 manifest、模板与通用校验；安装、启停和权限在 `agent_admin/services/plugin_*.py` |
| `contracts/` | 跨层 Port/Protocol 与纯类型（见下文「跨层契约」） |

## 扩展边界

- **内置工具**：`tools/registry.py` 单一事实源，随发版；
- **MCP 工具**：当前由插件 `plugin.json` 声明（独立挂载/管理页面后续提供），agent 装配时动态枚举
  （完整工具名由 MCP server 定义，形如 `mcp_<server>_<tool>`），主智能体与 `general` 子智能体都可用并统一走
  `mcp_tool_load` → `mcp_tool_call` 按需加载；`explore` 仍按只读白名单隔离；见 `mcp/README.md`；
- **插件技能**：插件 `skills/` 声明经 `agent_admin` 的插件技能源进入会话技能快照
  （见 `agent_admin/services/plugin_loader.py`、`agent_admin/services/skill_service.py`；与系统/用户技能同名时跳过）。
- **项目专属工具与技能**：项目绑定业务资源（如数据源组）时，由业务端口
  `ProjectToolPort` / `ProjectSkillPort` 追加 `semantic_query_tool` 与 `semantic-query` 技能；
  ChatData 的业务实现在 `chat_data_app/services/project_capabilities/`；未绑定的项目两者都不出现，
  内核只保留槽位、不出现业务词汇。
- **技能名称全局唯一**：运行期使用扁平的 `/mnt/skills/<name>`，系统、项目、插件、用户四类技能共用名称空间。
  用户技能创建/发布/复制与插件安装均校验全部来源；未被当前用户看到或已禁用的插件/用户技能也占用名称。
  历史同名数据在快照构建时按系统 → 项目 → 插件 → 用户顺序去重，避免用户技能覆盖项目/插件技能。
  `ProjectSkillPort.project_skill_names()` 声明项目技能名目录，`SkillSourcePort.installed_plugin_skill_owners()` 提供插件名归属。

## 依赖方向约定

- 两端（`agent_app` / `chat_data_app`）生产代码不得互相 import，边界测试（`tests/unit/test_agent_boundary.py`）按 AST 断言为零。
- 跨层 Port/Protocol 由组合根 `server/bootstrap.py` 注册实现：Agent 通用契约在 `agent_core/contracts/`；与 app 无关的公共端口在 `server/utils/`（模型运行时、运行时配置、项目资产）。
- 实现按归属分布：项目、大模型、技能、插件、评测等平台能力在 `agent_app`；数据查询业务在 `chat_data_app`。业务侧用结构化实现满足端口契约或提供纯数据，但不 import Agent 内核；`server/utils/` 也不反向依赖任一 app。

## 运行选项与安全形态

- `workspace_backend=local`：宿主机直接 IO，信任部署假设；`bash_run_in_sandbox` 不装配进模型工具面，且在工具入口硬拒绝（即使 `CHAT_DATA_BASH_ENABLE=true`）。
- `workspace_backend=sandbox`：文件操作复用共享存储（与 local 同一份 `LocalWorkspaceBackend`），仅 `bash_run_in_sandbox` 每次创建一次性 OpenSandbox 沙箱并通过 Host Volume 挂载当前会话目录；`officecli_run` / Office 预览仍用宿主机 `officecli` 本地执行；不缓存、不续期、不做两端同步。
- `bash_run_in_sandbox` 由环境变量开关 `CHAT_DATA_BASH_ENABLE` 控制（默认 `false` 全局禁用）；只有 `workspace_backend=sandbox` 且开关开启时才进入模型工具面，local/未知后端或开关关闭时模型看不到该工具，执行入口仍保留同口径硬拒绝。

## 跨层契约（`agent_core/contracts/` 与 `utils` 端口）

`agent_core/contracts/` 只放 `Protocol` 与纯类型，由 Agent 侧声明、组合根注入实现；业务包提供结构化实现或纯数据，不 import 这些类型。目前
`InboxPort`、`ProjectAccessPort`、`MemoryRuntimePort`、`SkillSourcePort`、`McpServerSourcePort`、`ProjectToolPort` /
`ProjectSkillPort` 等断开 Agent 与业务实现。`ModelRuntimePort`、`RuntimeSettingsPort`、`ProjectAssetPort` 位于
`server/utils/`，同样不反向依赖任一 app。新增跨层 Port 前先确认确实存在可变业务实现或反向依赖；普通工具函数不抽 Port。

## 装配诊断

`data_agent.describe_agent_assembly(...)` 复用真实 builder 返回本次装配的 tools /
middleware / context budget 快照，用于启动日志、测试断言和排查“为什么某个工具没挂上”；
它不创建 graph，也不应放进每轮热路径。
