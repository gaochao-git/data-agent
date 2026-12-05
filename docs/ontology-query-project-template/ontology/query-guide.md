# 查询口径

- 用户问题涉及的时间和机构范围必须先确认。
- 对象类型清单与文件导航以 `_catalog.yaml` 为准，每个对象类型读取 `object_types/<object_type>.yaml`。
- 每张物理表/View 读取 `tables/<physical_table>.yaml`，SQL 字段名、物理类型和主键以 table 文件为准。
- 对象属性与物理列的映射以 `properties[].source` 为准；对象文件的 `source_tables[].file` 指向 table 文件。
- 关系 join 条件以 `relation_types.yaml` 为准。
- 未定义关系需要先验证键唯一性和 join 覆盖率。
- 明细查询默认带时间范围和 `LIMIT`；聚合查询必须说明去重键。
- 查询结果截断时不能把它表述为全量结果。
