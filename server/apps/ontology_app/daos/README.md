# ontology_app/daos

本体独立运行所需的数据访问层：

- `ontology_dao.py`：本体建模与治理 5 张表的 DAO；
- `datasource_dao.py`、`datasource_dao_helpers.py`：数据源读取与元数据缓存 DAO（本地副本，删除了对语义配置 DAO 的反向清理）；
- `meta_global_enum_dao.py`：全局枚举 DAO（本地副本）；
- `query_task_dao.py`、`query_execution_dao.py`、`sql_result_cache_dao.py`：查询任务、执行明细与结果缓存 DAO（本地副本）。

这些本地副本只依赖 `utils` 中的会话、ORM 与通用查询结果类型；`ontology_app` 不再引用
`chat_data_app` 的进程级查询/数据源 provider。`dao_session` 直接复用 `utils.session`。
