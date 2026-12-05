# 本体查询契约

## 输入边界

项目文件负责：

- 本体名称和业务域；
- `_catalog.yaml` 中的对象类型索引与 `object_types/<object_type>.yaml` 文件导航；
- `_catalog.yaml` 中的 table 索引与 `tables/<physical_table>.yaml` 文件导航；
- 每个对象类型单独文件中的属性、标识和 `source_tables[].file`；
- 每个 table 文件中的物理字段、类型、可空性、主键和查询落点；
- 关系名称、方向、基数和连接属性；
- 业务口径、时间范围和常见查询模板。

MCP 负责：

- 数据库连接和凭据；
- 表结构读取；
- SQL 校验、执行、超时和结果截断；
- 调用者审计日志。

## 查询顺序

```text
项目本体定义
  -> 对象类型 source_tables[].file
  -> tables/<physical_table>.yaml
  -> ontology_list_tables
  -> ontology_describe_table
  -> ontology_query
  -> 业务结论
```

## 事实等级

- `confirmed`：项目定义已声明，且物理表和字段存在。
- `inferred`：项目没有明确声明，仅根据数据和命名推断；回答时必须标注。
- `unverified`：无法访问数据库或缺少项目定义；不能给出确定性结论。

## 防误用

- 不把视图和底层表重复算作两份业务数据。
- 同一指标有多个物理来源时先确认口径。
- 关联关系必须使用项目声明的 join 条件；未声明时先验证主键唯一性和 join 覆盖率。
- 明细查询限制时间窗口；聚合查询先确认去重键。
