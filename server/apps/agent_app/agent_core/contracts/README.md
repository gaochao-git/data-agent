# agent_app/contracts

Harness 内部跨层契约（Port）层。

- 只放 `Protocol` 和纯类型，不 import 任何 `agent` 实现子包；
- 上层依赖接口，具体实现由 `chat_data_app/bootstrap.py` 在 composition root 注入；
- `InboxPort`：Agent 中间件不直接依赖 ChatData Run 账本；
- `ModelRuntimePort` / `RuntimeSettingsPort`：模型与热配置不再回读 ChatData DAO/配置模块；
- `ProjectAccessPort` / `MemoryRuntimePort`：项目权限与会话记忆由业务实现注入；
- `SkillSourcePort` / `SkillSnapshotPort`：技能来源和快照不再直接依赖业务技能服务；
- `ProjectToolPort` / `ProjectSkillPort`：项目专属工具与技能的槽位契约。内核只提供
  `TOOL_BUILD_GROUPS` 里的构建槽位和技能快照的询问点，绑定条件与具体工具/技能由业务域
  实现决定，未装配或项目未绑定时返回空；
- `McpServerSourcePort`：MCP 配置加载不再直接依赖业务插件加载器；
- `McpIdentityPort`：MCP 调用者 JWT 由业务层签发，Agent 内核不持有签名私钥；
- `WorkspacePreviewPort`：技能 Office 预览不再直接依赖 workspace 实现；
- `mcp_display` / `mcp_tools`：run 的事件序列化不再直接依赖 mcp.manager/catalog。
- `BusinessContext`：业务域上下文的纯类型载体，内核只按 key 原样传递，
  不解释业务含义；新增业务字段不需要修改内核类型。

端口默认实现不再在模块 import 时自动注册，由 `agent_app/port_config.py` 的
`configure_default_harness_ports()` 在 composition root 显式绑定，避免隐式副作用。

约定：只有跨层、易变、存在反向依赖或环的能力才抽 Port；普通工具函数不抽。
