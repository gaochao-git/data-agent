# 对象查询与聚合

## 适用

```text
对象列表 / 对象详情
对象属性过滤 / 排序 / 分页
对象聚合（group_by + count/count_distinct/sum/avg/min/max）
沿关系聚合关联对象（metrics[].relation_type_name）
聚合后排序（TopN）与聚合后过滤（HAVING）
对象表达式派生属性
```

对象类型、属性、关系和绑定全部从项目根下的本体文件读取：`_catalog.yaml` →
`object_types/<object_type>.yaml` → `tables/<physical_table>.yaml` →
`relation_types.yaml`。查询工具不再返回对象目录或关系清单。

## 调用形状

```text
mcp_ontology_list_datasources  （无参数）
mcp_ontology_object_detail  datasource_id: string, object_type: string, object_key: string, member_datasource_id?: string
mcp_ontology_query_dsl      datasource_id: string, object_type: string, dsl: object, member_datasource_ids?: string[]
mcp_ontology_list_targets   datasource_id: string
mcp_ontology_query_sql      datasource_id: string, sql: string, member_datasource_ids?: string[]
```

不确定字段时先调用 `mcp_ontology_help`；不认识的字段会被拒绝。

## 标准流程

```text
1. 读 _catalog.yaml，定位 object_type 与 file；datasource_group_id 即 datasource_id
2. 读 object_types/<object_type>.yaml，确认 properties[].property_name 与标识属性
3. 读 source_tables[].file 指向的 tables/<physical_table>.yaml，核对字段与类型
4. mcp_ontology_list_targets(datasource_id=...)
   拿当前用户可查机构（member_datasource_id），并读取 dialect/query_context
5. mcp_ontology_object_detail(datasource_id=...)  按主键读单个对象属性与一跳 links
6. mcp_ontology_query_dsl(datasource_id=...)      按属性过滤/排序/分页查对象集，或做分组聚合
```

`datasource_id` 取 `_catalog.yaml` 的 `datasource_group_id`；`member_datasource_ids` 只能来自 `list_targets` 返回清单，不传表示由服务端在授权成员内选择。
返回的 `query_context` 是数据源组维护的业务规则，本轮查询必须遵守。

## 对象集 DSL

明细：不传 `aggregate`。

```json
{
  "keyword": "可选标题键模糊词",
  "where": {"operator": "and", "children": [
    {"operator": "eq", "property": "<属性API名>", "value": "..."},
    {"operator": "gte", "property": "<数值属性>", "value": "100"}
  ]},
  "sort": [{"field": "<属性API名>", "direction": "desc"}],
  "limit": 20,
  "offset": 0,
  "include_derived_properties": ["<历史关系派生属性>"]
}
```

聚合：传 `aggregate`，明细的 `sort`/`offset`/`include_derived_properties` 不可再用。

```json
{
  "where": {"operator": "eq", "property": "<属性API名>", "value": "..."},
  "limit": 50,
  "aggregate": {
    "group_by": ["<属性API名>"],
    "metrics": [
      {"operation": "count"},
      {"operation": "sum", "property": "<数值属性>", "alias": "amount_sum"},
      {"operation": "count", "relation_type_name": "<关系名>", "alias": "child_count"}
    ],
    "order_by": [{"field": "amount_sum", "direction": "desc"}],
    "having": [{"field": "amount_sum", "operator": "gt", "value": 1000}]
  }
}
```

边界：

```text
明细 limit ≤ 50；聚合分组数 limit ≤ 200
where.operator 支持 and/or/not + eq/ne/contains/gt/gte/lt/lte/in/is_null/is_not_null
关系聚合暂不支持 avg
order_by/having 只能引用 metrics 的字段名（含 alias）
property 必须来自对象文件 properties[].property_name，不要写物理列名
```

## 对象详情

`object_detail` 的 `object_key` 取对象文件 `identifier_properties` 的值。返回对象属性与一跳 `links`；
`links_meta` 标记关系是否被截断。需要对象当前属性时用它，不要凭上一次查询结果推断。

## 原始只读 SQL 回退

对象视图无法覆盖的粒度、报表指标或基础表明细，用 `mcp_ontology_query_sql`：

```text
先读 tables/<physical_table>.yaml，确认字段、物理类型和表用途
只执行单条只读 SELECT；不写 DML/DDL，不拼多语句，不访问项目文件之外的表
明细默认带时间范围和 LIMIT；聚合必须说明去重键
结果截断时不能表述为全量结果
```

`member_datasource_ids` 同样只能来自 `list_targets`；授权范围与对象查询一致。

## 边界

```text
不编造对象类型、属性、关系、枚举或查询结果
对象查询不走语义模型 DSL/SQL，也不要回退语义查询
Action 定义与执行不在只读查询范围内
项目文件没有定义的关系不能自行拼外键
```
