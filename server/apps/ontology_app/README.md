# ontology_app

本体（Ontology）业务域：本体建模、治理、对象投影查询与本体内置 MCP 入口。
本应用由 `chat_data_app` 中本体相关文件迁移而来，文件相对层级保持不变；数据源、全局枚举与查询运行时
使用域内本地副本，生产代码不依赖 `chat_data_app`。本体 API 与 MCP 由主应用统一加载。

## 目录

```text
ontology_app/
├── daos/
│   ├── ontology_dao.py                  # 本体 5 张表的 DAO
│   ├── datasource_dao.py                # 本地数据源 DAO（副本）
│   ├── meta_global_enum_dao.py          # 本地全局枚举 DAO（副本）
│   └── query_*_dao.py / sql_result_cache_dao.py  # 本地查询任务/结果缓存 DAO（副本）
├── routers/
│   ├── ontology_admin.py                # /admin/meta/ontology/** 治理接口
│   ├── ontology_modeling_admin.py       # 本体建模 zip 预览/应用
│   └── dependencies.py                  # 本体路由的 service token 依赖
├── services/
│   ├── ontology/                        # 本体建模、校验、对象投影与查询模式
│   ├── datasource/                      # 本地数据源实现（副本）
│   ├── meta/                            # 本地全局枚举实现（副本）
│   ├── query/                           # 本地查询门面、访问与执行适配
│   ├── sql_run/                         # 本地只读 SQL 执行运行时（副本）
│   ├── runtime_config.py                # 运行时环境变量读取
│   └── setting_service.py               # 本地后台配置变量读取（副本）
├── mcp/                                 # /mcp/ontology、/mcp/ontology-modeling
└── tests/                               # 本体单元测试与 API 契约测试
```

服务层职责与不变量见 [services/ontology/README.md](services/ontology/README.md)；
本地运行时模块说明见 `services/{datasource,meta,query,sql_run}/README.md` 与 `daos/README.md`。

## 装配入口

- 唯一入口：`server/routes.py` 导入并注册两个本体 router；`server/main.py`
  挂载 `mcp_lifespan` / `mount_mcp_servers`，并保留 `OntologyModelingBodyLimitMiddleware`。
- 本体不再提供独立服务入口；API 与 MCP 随主应用（默认 5001）统一提供。
- 本体表 ORM 与 DDL 仍在 `server/utils/models.py`、`server/utils/schema.py`；
  本体管理请求模型、`ontology_query` 入参契约和查询运行时请求模型在
  `apps/ontology_app/schema.py`。

## 本体 MCP Server 连接信息

管理端本体详情展示的 MCP Server 地址来自环境变量 `ONTOLOGY_MCP_SERVER_BASE_URL`（实际运行配置见
`server/conf/.env-<env>`，示例值 `http://127.0.0.1:5001`），由后端按
`{base}/ontology/{本体API名}/mcp` 拼接。该地址是管理端展示的外部连接信息；内置查询 MCP 端点仍为
`/mcp/ontology`。

## 依赖边界

`ontology_app` 生产代码不 import `chat_data_app` 或 `agent_app`，也不依赖带全局 provider
注册的公共端口：

- 已本地化：`services/datasource/**`、`services/meta/**`、`services/query/**`、
  `services/sql_run/**` 及对应的 `daos/**`；
- 仍可共用无全局状态的模块：`utils.query_contract`、`utils.query_envelope`、
  `utils.execution_target`、`utils.enum_ref`、`utils.session`、`utils.query_result`、
  `utils.models`、`utils.schema`、`utils.logger`、`utils.database` 等。

数据源、全局枚举与查询执行目前在 `chat_data_app` 和 `ontology_app` 各有一份实现，各自直接
使用共享数据库表；允许冗余，以保持本体域与 ChatData 解耦、不反向依赖。这些能力归各业务域自己
所有，不向 `utils` 导出全局 provider。
本体测试仍复用 `chat_data_app/tests` 下的共享测试 conftest（仅测试依赖）。

## 运行方式

本体 API 与 MCP 随主应用 `server/main.py` 统一启动，不再提供独立端口或独立服务入口。

## 测试

```bash
cd server
pytest apps/ontology_app/tests -q
pytest apps/ontology_app/tests/api -q
```
