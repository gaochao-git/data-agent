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

## 发现对象结构

数据库目录（默认）：

```text
1. mcp_ontology_datasource                            只列当前本体涉及、当前用户可查的数据源组，选 datasource_id
2. mcp_ontology_catalog(operation="list_object_types", datasource_id=...) 定位对象类型
3. mcp_ontology_catalog(operation="describe_object_type", datasource_id=..., object_type=...)
   读 properties / relations / source_binding
4. mcp_ontology_catalog(operation="list_relations", datasource_id=...) 查看当前本体全部关系
```

项目文件（存在时）同样可用：`_catalog.yaml` → `object_types/<object_type>.yaml` →
`tables/<physical_table>.yaml` → `relation_types.yaml`。数据库目录与项目文件使用同一份
活跃对象口径；需要完整表字段说明时，以
`mcp_ontology_catalog(operation="describe_object_type")` 返回的
`source_binding.physical_columns` 或项目 `tables/<physical_table>.yaml` 为准。

## 调用形状

```text
mcp_ontology_datasource(datasource_id?)
    datasource_id    不传：只列全部可查数据源组，不加载成员；传：只返回该组成员与 query_context
mcp_ontology_catalog(operation, datasource_id?, object_type?)
    operation        list_object_types | describe_object_type | list_relations
    datasource_id    都需要
    object_type      仅 describe_object_type 需要
mcp_ontology_object_detail        datasource_id: string, object_type: string, object_key: string, member_datasource_id?: string
mcp_ontology_query_dsl            datasource_id: string, object_type: string, dsl: object, member_datasource_ids?: string[]
mcp_ontology_query_sql            datasource_id: string, sql: string, member_datasource_ids?: string[]
mcp_ontology_help                 datasource_id: string
```

不确定字段时先调用 `mcp_ontology_help`；不认识的字段会被拒绝。

## 标准流程

```text
1. 确定 datasource_id（mcp_ontology_datasource 返回的 datasource_id 或项目 _catalog.yaml 的 datasource_group_id）
2. catalog operation=list_object_types 找对象类型；operation=describe_object_type 确认 properties、relations、source_binding
3. mcp_ontology_datasource(datasource_id=...)
   复核该组可查机构（member_datasource_id），并读取 dialect/query_context
4. mcp_ontology_object_detail(datasource_id=...)  按主键读单个对象属性与一跳 links
5. mcp_ontology_query_dsl(datasource_id=...)      按属性过滤/排序/分页查对象集，或做分组聚合
```

`datasource_id` 取项目 `_catalog.yaml` 的 `datasource_group_id` 或
`mcp_ontology_datasource` 返回的数据源组 ID；
`member_datasource_ids` 只能来自 `mcp_ontology_datasource(datasource_id=...)` 返回的 `execution_targets`，
不传表示由服务端在授权成员内选择。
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

明细 `sort` 与聚合 `order_by`/`having` 的键名统一是 `field`；`where`/`metrics` 仍用 `property`，不要混用。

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
property 必须来自对象 properties[].property（或项目对象文件的 properties[].property_name），不要写物理列名
```

关系聚合的 `relation_type_name` 同时支持 Foreign key 与 Backing object 关系；Backing object
关系可以从任一端点对象类型发起，在 `dsl.aggregate.metrics` 中写：

```json
{
  "operation": "count_distinct",
  "relation_type_name": "<Backing object 关系名>",
  "property": "<对端对象标志/身份属性API名>",
  "alias": "distinct_related_count"
}
```

Backing object 关系的一次关系聚合就是经过对象支撑的一跳，不要拆成多轮 object_detail；
`count_distinct` 的去重键是写明的对端对象属性。`property` 必须是 `related_object_type`
的属性 API 名，不能写对象支撑的内部外键属性名。关系只返回端点对象及其聚合结果；
对象支撑自身的属性需另行查询 `backing_object_type` 对象类型。

Backing object 关系的 `from_properties` / `to_properties` 为空、
`physical_join.from_columns` / `to_columns` 为空，或 `multiplicity: many_to_many`，都是正常形态，
不是关系不可用的理由。`where.property` 只能写当前对象自身属性，不能写关系名；需要一跳对端对象时
必须优先用 `object_detail` 的 `links`，需要关系计数/聚合时优先用
`aggregate.metrics[].relation_type_name`，不得默认拆成 foreign_key 分步查询并手拼 `IN`。
只有对象关系查询无法覆盖所需粒度或报表口径时，才走 `mcp_ontology_query_sql` 回退并说明原因。

## 对象详情

`object_detail` 的 `object_key` 取对象类型 `identifier_properties` 的值。返回对象属性与一跳 `links`；
`links_meta` 标记关系是否被截断。需要对象当前属性时用它，不要凭上一次查询结果推断。
`object_key` 可以为 `member:object_type:local_key` 或本地键；多机构下建议使用完整身份。

## 原始只读 SQL 回退

对象视图无法覆盖的粒度、报表指标或基础表明细，用 `mcp_ontology_query_sql`：

```text
先用 `mcp_ontology_catalog(operation="describe_object_type")` 的 `source_binding.physical_columns`
或 `tables/<physical_table>.yaml` 确认字段
只执行单条只读 SELECT；不写 DML/DDL，不拼多语句，不访问目录之外的表
明细默认带时间范围和 LIMIT；聚合必须说明去重键
结果截断时不能表述为全量结果
```

`member_datasource_ids` 同样只能来自 `mcp_ontology_datasource(datasource_id=...)` 返回的 `execution_targets`；授权范围与对象查询一致。

## 边界

```text
不编造对象类型、属性、关系、枚举或查询结果
对象查询不走语义模型 DSL/SQL，也不要回退语义查询
Action 定义与执行不在只读查询范围内
目录未定义的关系不能自行拼外键
```
