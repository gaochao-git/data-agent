# 数据源运行时

本体独立服务使用的数据源实现，从 `chat_data_app.services.datasource` 复制而来，保证
`ontology_app` 可以脱离 `chat_data_app` 的 provider 注册单独启动。

## 文件

- `manager.py`：数据源组读取、成员授权、列字典与元数据聚合入口；
- `credentials.py`、`metadata.py`、`permission.py`、`direct_org_codes.py`：连接配置、元数据适配、执行权限与直连机构白名单；
- `table_catalog.py`：本地物理表目录读取，使用本目录的 `get_datasource_manager`；
- `__init__.py`：导出 `DataSourceManager` / `get_datasource_manager`。

## 边界

- 只依赖 `utils` 的日志、数据库会话、模型与加密等无全局 provider 的模块；
- 不导入 `chat_data_app`、`agent_app`，也不调用 `utils.data_source_platform`；
- 原 `DataSourceDao.soft_delete_group_async` 中删除语义配置的耦合已移除；语义配置不进入本体运行时；
- 数据源后台管理路由（列表、表结构、列字典管理、字典生成）不在本阶段迁移，后续按需复制。
