# project_capabilities

项目业务能力实现：把「项目绑定数据源组」翻译成运行期的专属工具与内置技能。

- `capabilities.py`：`ChatDataProjectTools`（`ProjectToolPort`）与 `ChatDataProjectSkills`
  （`ProjectSkillPort`）。绑定由项目上下文（`ProjectRuntimeContext.bindings`，键名见
  `services/project_bindings.py`）原样透传，本包不再回查项目存储；没有数据源组绑定即返回空，
  工具与技能都不出现，通用智能体形态不变。
- `semantic_query_tool.py`：`semantic_query_tool` 单工具，按 `action` 分派
  `list_execution_targets` / `validate_dsl` / `execute_query` / `validate_dashboard`。
  项目可绑定多个数据源组：工具只接受绑定范围内的 `datasource_group_id`（单组可省略），
  一条查询只落一个组，不做跨组关联。
  权限与成员范围收敛复用 `services/query/access.py` 与 `services/query/member_scope.py`，
  结果信封复用 `services/query/envelope.py`，与 MCP 工具同一口径。
- 技能资产在 `apps/chat_data_app/skills/semantic-query/`，由 `capabilities.py` 按绑定纳入
  runtime-skills 快照（不进 `agent_core/skills` 系统技能目录，因为它不是全量可见）。
  技能含两条路径：`references/analysis/`（查数与结果分析）、`references/dashboard/`
  （看板生成：工作流 + 规格规范 + `assets/dashboard/examples/` 示例），因此绑定数据源组即自带
  查数与看板生成，不依赖 `semantic-query` / `dashboard-builder` 插件。
  同名技能里项目版本优先于插件版本（见 `skill_service.list_runtime_skill_sources_async`）。

装配入口：`server/bootstrap.py` 通过 `register_project_tools` / `register_project_skills`
注册；`agent_core` 只保留工具槽位（`TOOL_BUILD_GROUPS`）与技能槽位
（`build_runtime_skill_snapshot_async` → `SkillSnapshotPort`），不出现业务词汇。
