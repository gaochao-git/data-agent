# Datasource Services

本目录负责数据源配置、执行对象权限、凭据适配和元数据同步。

SQL 执行统一通过 `services/sql_run/`；语义模型配置和查询编排统一通过 `services/semantic/run/`。

`table_catalog.py` / `target_context.py` 的公共实现已下沉到 `utils.table_catalog` / `utils.execution_target`，本目录保留兼容重导出。
