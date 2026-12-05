# 本体查询项目

本项目的职责是保存本体语义和查询口径；数据库连接、只读 SQL 执行和表结构读取由
`ontology-query` 插件绑定的独立 MCP 负责。

## 开始查询

1. 读取 `ontology/_catalog.yaml` 定位对象类型，并按 `object_types[].file` 读取命中的对象类型文件。
2. 按对象类型文件 `source_tables[].file` 读取涉及的全部 `ontology/tables/*.yaml`。
3. 读取 `ontology/relation_types.yaml`。
4. 读取 `ontology/query-guide.md`。
5. 调用 `ontology_help`。
6. 用元数据工具校验表字段后执行只读查询。

每个对象类型必须单独保存为 `ontology/object_types/<object_type>.yaml`，不得把多个对象类型合并到一个 YAML。
每张物理表或 View 必须单独保存为 `ontology/tables/<physical_table>.yaml`，字段名、物理类型、主键和
查询落点只以 table 文件为准。

## 边界

- 不读取其他项目的本体文件。
- 不把数据库 host、账号、密码或数据源成员写入项目文件。
- 不修改项目文件来保存临时查询结果。
- 不执行 DML、DDL、多语句、锁表或文件导出。
