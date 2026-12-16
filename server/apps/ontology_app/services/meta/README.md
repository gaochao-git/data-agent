# 元数据运行时

本体独立服务使用的全局枚举实现，从 `chat_data_app.services.meta` 复制而来。

- `global_enum_service.py`：全局枚举读取、校验与列字典 `enum_ref` 解析；
- 数据访问在 `daos/meta_global_enum_dao.py`，使用本地 `datasource_dao_helpers` 与 `utils.session`。

本体服务直接使用本地 `global_enum_service` 单例，不再经过
`utils.global_enum_platform` 的进程级 provider 注册；因此与 `chat_data_app` 可以并行存在，
也可以独立启动。
