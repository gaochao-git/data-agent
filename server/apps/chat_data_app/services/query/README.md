# query

查询层契约与编排入口。

- `contract.py` / `envelope.py` / `access.py` / `member_scope.py`：兼容重导出，
  公共实现已下沉到 `server/utils/`（`query_contract` / `query_envelope` / `query_access`）。
- `orchestrator.py`：唯一查询编排入口，调用 `sql_run.runtime`，归一化 member 结果。
- `actions.py`：语义查询动作分派（`validate_dsl` / `execute_query` / `execute_sql` /
  `list_execution_targets`）；MCP 与内置 `semantic_query_tool` 共用。
- `execution_adapter.py`：把查询编排与只读 SQL 执行适配到
  `utils.query_execution_platform` 公共端口，供 ontology_app 使用。
- 本体 action 的校验与分派归 `apps/ontology_app`，本模块不再反向 import 本体。
- 调用方不得直接连数据源或自行拼结果；迁移顺序见 `docs/query-layer-design.md`。

当前为兼容薄门面，尚未替换既有 object/semantic/SQL/看板调用方。
