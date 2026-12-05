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

本体模式下对象类型、属性、关系、绑定全部通过 `mcp_chatdata_ontology_catalog` / `mcp_chatdata_ontology_object_dsl` 等工具实时获取，**不要读取项目里的语义模型或本体结构文件**。

## 调用形状

```text
mcp_chatdata_ontology_catalog            object_types?: string[]
mcp_chatdata_ontology_relations          object_type: string, relation_type?: string
mcp_chatdata_ontology_object_detail      object_type: string, object_key: string, member_datasource_id?: string
mcp_chatdata_ontology_object_dsl         object_type: string, dsl: object, member_datasource_ids?: string[]
mcp_chatdata_ontology_targets            （无参数）
mcp_chatdata_ontology_list_action_types  object_type?: string
```

不确定字段时先调用 `mcp_chatdata_ontology_help`；不认识的字段会被拒绝。

## 标准流程

```text
1. mcp_chatdata_ontology_targets             拿当前用户可查机构（member_datasource_id）与 source_type
2. mcp_chatdata_ontology_catalog             列对象类型；object_types=[...] 查看属性、绑定与关系详情
3. mcp_chatdata_ontology_relations           看中心对象类型的一跳关系与 join 物理列
4. mcp_chatdata_ontology_object_detail       按主键读单个对象属性与一跳 links
5. mcp_chatdata_ontology_object_dsl          按属性过滤/排序/分页查对象集，或做分组聚合
```

`member_datasource_ids` 只能来自 `targets` 返回清单；不传表示由服务端在授权成员内选择。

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
```

## 对象详情

`object_detail` 返回对象属性与一跳 `links`；`links_meta` 标记关系是否被截断。需要对象当前属性时用它，不要凭上一次查询结果推断。

## 边界

```text
不编造对象类型、属性、关系、枚举或查询结果
对象查询不走语义模型 DSL/SQL，也不要回退语义查询
Action 执行不在只读范围；list_action_types 只用于了解定义
```
