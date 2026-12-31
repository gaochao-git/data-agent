# 本体关系导航

## 适用

```text
对象一跳关系
沿关系找对端对象
关系方向确认
多跳链路（拆成多轮一跳推进）
```

## 关系来源

关系定义由 `mcp_ontology_catalog(operation="list_relations", datasource_id=...)` 返回的
`relations[]` 提供，`operation="describe_object_type"` 的返回里也带当前对象的 `relations[]`；
项目提供本体文件时也可读取项目根下的 `relation_types.yaml`。

```text
relation_type_name           关系名，关系聚合 metrics[].relation_type_name 引用它
from_object_type / to_object_type
                             起点与对端对象类型
relation_kind                foreign_key / backing_object
direction                    outgoing / incoming / self（相对当前对象类型）
related_object_type          当前对象沿该关系查看时的对端对象类型
backing_object_type          仅 backing_object：对象支撑对象类型
left_to_backing_link_type / backing_to_right_link_type
                             仅 backing_object：两条前置关系类型名
from_properties / to_properties
                             本体内属性名（仅 foreign_key；backing_object 为空）
physical_join.from_columns / to_columns
                             两端绑定的物理列（仅 foreign_key）
physical_join.unresolved     true 时需回读两端对象详情与 source_binding 核对映射
multiplicity                 many_to_one / one_to_many / one_to_one / many_to_many
```

运行期一跳 links 通过 `mcp_ontology_object_detail` 的 `links` 获取；关系定义以
`mcp_ontology_catalog(operation="list_relations")` / `(operation="describe_object_type")` 的返回
（或项目 `relation_types.yaml`）为准。

## 一跳关系

```text
foreign_key 关系方向：from 侧持有外键，to 侧持有对象标识
Backing object 关系：from/to 是两端对象类型，对象支撑类型由 backing_object_type 指向；
  从任一端对象出发都只算一跳，查询时经对象支撑连接对端对象，不要自行手工拼外键
单次一跳，每关系最多 20 条
join 列以 from_physical_columns / to_physical_columns 为准，不要自行推断外键
```

对 Backing object 关系，`from_properties` / `to_properties` 为空是正常现象，不能用它们拼 join。

### Backing object 关系：强制优先使用关系路径

- `relation_kind: backing_object` 是正式关系类型；`multiplicity: many_to_many` 是标准的对象支撑
  桥表式建模，不能据此认为关系不好用。
- `from_properties` / `to_properties` 为空、`physical_join.from_columns` / `to_columns` 为空是正常
  形态：该关系没有自己的连接列，必须通过 `backing_object_type` 指向的对象支撑中转，而不是
  直接 join 两端对象。
- 需要一跳对端对象时，调用 `mcp_ontology_object_detail`，读取 `links` 中该关系名对应的对端引用。
- 需要计数等关系聚合时，在 `mcp_ontology_query_dsl` 的
  `aggregate.metrics[].relation_type_name` 中直接使用该关系名，`property` 写**对端对象类型**的
  属性 API 名。
- 关系存在且能回答问题时，必须优先使用上述关系路径。**不得默认拆成两条前置 foreign_key 关系
  分步查询再手拼 `IN`**；只有对象查询无法覆盖粒度或报表口径时，才使用 `mcp_ontology_query_sql`
  回退，并说明原因。
- 要读取对象支撑自身的属性，另行查询 `backing_object_type` 对应的对象类型，不要把支撑对象
  属性当作端点对象属性来过滤或聚合。

`object_detail` 除 `links` 外还返回 `links_meta`：

```text
relation_count：当前对象参与的关系总数
relation_limit：本次最多展开的关系数（20）
has_more_relations：关系总数超过上限时为 true
relations.<name>.limit / has_more：该关系返回的对端引用上限（20）与是否还有更多
```

`has_more_relations` 或任一关系的 `has_more` 为 `true` 时，只能表述为部分结果；同时检查 `warnings`
中的截断说明，不能称为全量一跳关系。

## 多跳链路：拆成多轮一跳

没有图查询，多跳只能一跳一跳走：

```text
第 1 轮 query_dsl 拿起点对象（或按属性过滤）
第 2 轮 object_detail 对每个起点对象取 links，拿到对端 key
第 3 轮 object_detail 对需要的对端 key 再取一跳
```

要点：

```text
每轮只解决一跳，不要试图一次拿到整条链路
扇出大时只对前 N 个对象继续推进，回答里说明“只覆盖部分对象”
目录（或 relation_types.yaml）未定义的关系先说明缺失，不自行拼外键
```

不要声称“全量链路无断点”：要回答“有没有断点”，必须逐跳核对，不能凭一跳结果外推。
