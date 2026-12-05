# 本体查询工具移植方案（不物化文件）

## Context

用户已确认方向：**本体查询补工具能力，不把对象类型/属性/表结构物化到项目目录**，避免第二份 schema 与语义漂移。

当前状态：
- 本体后台管理已合入（`server/apps/chat_data_app/services/ontology/`、`routers/ontology_admin.py`），10 张 `chat_data_ontology*` 表存元数据，`object_projection` 负责按对象类型查实例并按成员数据源鉴权。
- agent 侧没有 `ontology_query` 工具；`plugins/ontology-query` 是“外部本体库 + 项目内 YAML + 独立 MCP”的另一条线，不能复用 chat_data 本体的多数据源/成员授权能力。
- 新 agent 架构中 `apps.agent_app` 禁止依赖 `apps.chat_data_app`（`test_agent_boundary.py` 守护），工具统一由 `tools/registry.py` 的 `TOOL_BUILD_GROUPS` 装配。

目标：本体模式下 agent 工具列表出现只读 `ontology_query`，可查对象类型、关系、对象实例、可查机构与 Action 定义；项目目录不新增任何本体结构文件。

## 架构决策：provider 显式注入

采用 A1：`agent_app` 提供通用 `tool_providers` 扩展点，`chat_data_app` 在装配时注入工具工厂。

理由：A2（把 callable 塞进 `BusinessContext.values`）会让内核依赖魔法 key，类型与测试都脆弱；A1 保持分层清晰，且 `agent_app` 仍不 import `chat_data_app`。

## 实施步骤

### 1. agent_app 增加通用工具 provider 扩展点

- `server/apps/agent_app/tools/registry.py`
  - `ToolBuildContext` 增加 `tool_providers: Mapping[str, Callable[[ToolBuildContext], Sequence[Any]]]`，默认空 dict。
  - 新增 `ToolBuildGroup(provides=("ontology_query",), build=lambda ctx: _build_provider_tools(ctx, "ontology_query"), note="本体只读查询（本体模式下由业务层提供）")`；provider 缺失时返回 `[]`，现有装配结果不变。
  - `TOOL_DEFINITIONS["ontology_query"] = ToolDefinition(approval="allow", risk="low", display_name="查询本体")`。
- `server/apps/agent_app/data_agent.py`
  - `assemble_tools()`、`create_agent_from_spec()`、`describe_agent_assembly()` 增加 `tool_providers` 参数。
  - `_AgentAssemblyInputs` / `_resolve_assembly_inputs()` 透传，`_assemble_tools()` 传入 `assemble_tools`。
  - `create_data_agent()` 已 `**kwargs` 转发，无需改签名。
- `server/apps/agent_app/data_agent.py` 子智能体：把 `ontology_query` 加入 `SUBAGENT_TOOL_ALLOWLISTS["explore"]`（只读，fail-closed）；`general` 默认继承。

### 2. chat_data 侧实现只读工具

新增两个文件（沿用 `services/ontology/` 现有 README，不复活已删除的 `chat_data_app/agent/` 目录）：

- `server/apps/chat_data_app/services/ontology/agent_query_models.py`
  - Pydantic 参数模型：`ObjectQueryDSL`、`_QueryWhere`、`_QuerySort`、`_QueryMetric`、`_QueryHaving`、`_QueryAggregate`。
  - operation 枚举：`help`、`catalog`、`relations`、`object_detail`、`object_dsl`、`targets`、`list_action_types`。
  - 参数上限与 `help` 契约（字段/默认/上限由模型现算）。
- `server/apps/chat_data_app/services/ontology/agent_query_tool.py`
  - `OntologyQueryScope(datasource_group_id, user_id, operator_name)`。
  - `create_ontology_query_provider(scope)`：返回 `ToolBuildContext -> [tool]` 的 provider。
  - `create_ontology_query_tool(scope)`：`@tool("ontology_query")`，description 内写“本体模式优先、参数不确定先 help”。
  - `run_ontology_query(scope, params)` 分派：

| operation | 复用函数 |
|---|---|
| `help` | 参数模型 + `build_locator_usage_hint()` |
| `catalog` | `query_mode.load_domain_ontology_bundle_async()` + `build_object_list_report()` / `build_object_type_locator_report()` |
| `relations` | `load_domain_ontology_bundle_async()` + `build_search_around_report()` |
| `object_detail` | `object_projection.read_object_projection()` |
| `object_dsl` 明细 | `object_projection.search_objects_multi_projection()` |
| `object_dsl` 聚合 | `object_projection.aggregate_objects_multi_projection()` |
| `targets` | `get_datasource_manager().list_authorized_execution_targets_async()` + `build_datasource_overview()` |
| `list_action_types` | `OntologyActionTypeService().list_action_types_async()` |

- 结果信封：
  - 对象明细/聚合：补 `dsl`/`preview` 后走 `apps.agent_app.tool_results.build_internal_query_result(..., query_mode="ontology")`。
  - 其余操作走 `apps.agent_app.tools.common.tool_result_payload("ontology_query", payload)`。
- 权限：统一构造 `OntologyAccessContext(user_id, username, datasource_group_id)`；catalog/relations/targets 先校验数据源组可执行成员，对象查询由投影层再校验成员授权。

### 3. agent_stream 注入 provider

- `server/apps/chat_data_app/agent_stream.py`（`create_data_agent` 调用处，约 1744 行）：
  - 仅当 `query_mode.ontology_query_enabled()` 且 `datasource_id` 非空时构造 provider：
    ```python
    tool_providers = {
        "ontology_query": create_ontology_query_provider(
            OntologyQueryScope(datasource_group_id=datasource_id, user_id=user_id, operator_name=username)
        )
    }
    ```
  - 传给 `create_data_agent(..., tool_providers=tool_providers or None)`。
  - 语义模式下不注入，模型看不到该工具。

### 4. 模型引导（不生成结构文件）

- 工具 description 保留精简 operation 表与调用顺序：`catalog → relations → object_detail/object_dsl → targets`。
- 扩展 `plugins/chatdata-query/skills/data-analyzing/SKILL.md`：增加“能力路由”——工具列表出现 `ontology_query` 时优先本体工具，否则走 Query MCP；明确“不得从项目文件读取本体结构”。
- 新增 `plugins/chatdata-query/skills/data-analyzing/references/ontology/query.md`（从源分支同名文件移植，只写操作流程与口径，不写对象结构），`references/analysis/query.md` 增加一行分支指引。

### 5. 测试

- 新增 `server/apps/chat_data_app/tests/unit/test_ontology_query_tool.py`
  - operation 参数校验、help/catalog/relations/targets/list_action_types、明细/聚合分派、缺 datasource/user/非本体模式的 fail-closed、结果信封结构。
- 新增 `server/apps/chat_data_app/tests/unit/test_ontology_query_provider.py`
  - 语义模式/缺参返回空；本体模式返回工具且绑定正确身份。
- 更新 `server/apps/chat_data_app/tests/unit/test_tools_registry.py`
  - provider 缺省时工具列表不变；注入 fake provider 后出现 `ontology_query`；explore 白名单包含它。
- 更新 `server/apps/chat_data_app/tests/unit/test_agent_assembly.py`
  - `create_agent_from_spec/assemble_tools` 透传 provider。
- 保持 `server/apps/agent_app/tests/unit/test_agent_boundary.py` 通过。

## 本轮不做

- `ontology_write` / Action 执行与撤销。
- `object_sql` 原生 SQL 逃生通道：`execute_semantic_query_sql` 当前硬编码 `query_mode="semantic"`，需先扩展统一查询门面，留到 v1.1。
- 关闭语义 MCP、下线 `plugins/ontology-query` 外部插件。
- 任何本体结构文件物化。

## 验证

```bash
cd server && python -m pytest apps/chat_data_app/tests/unit/test_ontology_query_tool.py apps/chat_data_app/tests/unit/test_ontology_query_provider.py apps/chat_data_app/tests/unit/test_tools_registry.py apps/chat_data_app/tests/unit/test_agent_assembly.py apps/agent_app/tests/unit/test_agent_boundary.py -q
cd server && python apps/chat_data_app/tests/scan_cognitive_complexity.py --target apps/chat_data_app/services/ontology
./scripts/verify --fast
```

手工验证：设置 `CHAT_DATA_QUERY_MODE=ontology`，重启后端，在绑定数据源组的会话里确认工具列表出现 `ontology_query`，依次执行 `help → catalog → object_dsl`；切回 `semantic` 确认工具不可见。
