# ontology_app

本体（Ontology）业务域：本体建模、治理、对象投影查询与本体内置 MCP 入口。
本应用由 `chat_data_app` 中本体相关文件迁移而来，文件相对层级保持不变。

## 目录

```text
ontology_app/
├── daos/
│   └── ontology_dao.py                  # 本体 5 张表的 DAO
├── routers/
│   ├── ontology_admin.py                # /admin/meta/ontology/** 治理接口
│   └── ontology_modeling_admin.py       # 本体建模 zip 预览/应用
├── services/
│   └── ontology/                        # 本体建模、校验、对象投影与查询模式
├── mcp/                                 # /mcp/ontology、/mcp/ontology-modeling
└── tests/                               # 本体单元测试与 API 契约测试
```

服务层职责与不变量见 [services/ontology/README.md](services/ontology/README.md)。

## 装配入口

- `server/routes.py` 导入并注册两个本体 router。
- `server/main.py` 挂载 `mcp_lifespan` / `mount_mcp_servers`，并保留
  `OntologyModelingBodyLimitMiddleware`。
- 本体表 ORM 与 DDL 仍在 `server/utils/models.py`、`server/utils/schema.py`；
  本体管理请求模型仍在 `server/apps/chat_data_app/schema.py`。

## 依赖边界（当前过渡态）

本次迁移保留了共享文件原位，因此存在临时跨 app 引用：

- `ontology_app` 依赖 `chat_data_app` 的 `daos.dao_session`、数据源
  manager/table_catalog、`meta.global_enum_service`、查询层与 `schema`。
- `chat_data_app.services.query.actions` 延迟导入 `ontology_app` 处理
  `ontology_query` action。
- 本体测试复用 `chat_data_app/tests` 下的共享测试 conftest。

后续需要把上述公共能力收敛到公共层，再移除 `ontology_app` 与 `chat_data_app`
之间的双向依赖。

## 测试

```bash
cd server
pytest apps/ontology_app/tests -q
pytest apps/ontology_app/tests/api -q
```
