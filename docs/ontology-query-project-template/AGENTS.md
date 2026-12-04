# 本体查询项目

本项目的职责是保存本体语义和查询口径；数据库连接、只读 SQL 执行和表结构读取由
`ontology-query` 插件绑定的独立 MCP 负责。

## 开始查询

1. 读取 `ontology/README.md`。
2. 读取 `ontology/object-types.yaml` 和 `ontology/relations.yaml`。
3. 读取 `ontology/query-guide.md`。
4. 调用 `ontology_help`。
5. 用元数据工具校验表字段后执行只读查询。

## 边界

- 不读取其他项目的本体文件。
- 不把数据库 host、账号、密码或数据源成员写入项目文件。
- 不修改项目文件来保存临时查询结果。
- 不执行 DML、DDL、多语句、锁表或文件导出。
