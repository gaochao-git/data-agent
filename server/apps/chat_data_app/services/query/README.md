# query

查询层契约与编排入口。

- `contract.py`：`QuerySpec` / `QueryResult`，可序列化，供回放、审计、迁移。
- `orchestrator.py`：唯一查询编排入口，调用 `sql_run.runtime`，归一化 member 结果。
- `actions.py`：查询动作分派（`validate_dsl` / `execute_query` / `execute_sql` /
  `list_execution_targets` / `ontology_query`），MCP 工具与内置 `semantic_query_tool` 共用。
- `access.py`：数据源组访问校验与可信 `QueryActionContext` 构造，越权判断的唯一入口。
- `member_scope.py`：把模型请求的成员数据源收敛到当前用户授权清单，防横向越权。
- `envelope.py`：`chatdata_internal_tool_result` 结果信封，两个工具入口共用同一结构。
- 调用方不得直接连数据源或自行拼结果；迁移顺序见 `docs/query-layer-design.md`。

当前为兼容薄门面，尚未替换既有 object/semantic/SQL/看板调用方。
