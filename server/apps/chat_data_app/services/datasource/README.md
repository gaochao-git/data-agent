# Datasource Services

本目录负责数据源配置、执行对象权限、凭据适配和元数据同步。

SQL 执行统一通过 `services/sql_run/`；语义模型配置和查询编排统一通过 `services/semantic/run/`。

`table_catalog.py` 在本域实现只读表目录；`target_context.py` 复用无状态的 `utils.execution_target` 数据源方言与执行对象格式化工具。
