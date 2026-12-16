# 查询运行时门面

本体独立服务的查询门面与本地 provider 实现：

- `orchestrator.py` / `contract.py`：统一查询入口与公共查询契约；
- `access.py`：可信上下文、成员授权收敛与执行对象清单，使用本地 `get_datasource_manager`；
- `execution.py`：对象投影成员执行与 MCP `query_sql` 的单条只读 SQL 执行，使用本地查询运行时；
- `__init__.py`：导出 `QueryOrchestrator` 与公共查询类型。

## 与 ChatData 的区别

- 不导入 `chat_data_app`，也不调用 `utils.query_execution_platform` / `utils.query_access`；
- SQL 回退走本地 `QueryOrchestrator.execute_agent_async` → 本地 `sql_run.runtime.execute_agent_sql`；
- 不加载语义模型；`services/query/actions.py` 中的语义 DSL 编译与指标集逻辑不在本体运行时内；
- `QuerySpec.source` 使用 `QuerySource.ONTOLOGY`，结果仍包装为统一 `query_result` 信封。
