# SQL 执行运行时

本体独立服务使用的只读 SQL 执行链路，从 `chat_data_app.services.sql_run` 复制而来。

- `runtime.py`：查询任务、执行明细、成员SQL执行与结果缓存编排；
- `executor.py`：SQL 方言执行器与行数/超时控制；
- `sql_guard.py`、`parser.py`：只读 SQL 校验与解析；
- `cache.py`、`concurrency.py`：结果缓存与用户/数据源并发限制。

## 边界

- 数据源路由与设置读取使用本地的 `services/datasource`、`services/setting_service`、`services/runtime_config`；
- 语义 Builder 编译分支已移除：`prepare_sql_request_for_execution` 收到 builder 请求时直接拒绝；
- 任务、执行明细和结果缓存分别使用 `ontology_app/daos` 下的本地 DAO；
- 查询历史、收藏、语义编译与看板相关服务不在本阶段迁移。
