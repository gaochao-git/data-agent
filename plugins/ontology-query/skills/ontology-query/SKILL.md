---
name: ontology-query
title: 本体查询
description: 通过本体 MCP 发现数据库中的活跃对象类型、属性、关系与绑定（项目提供本体文件时也可读取），再执行对象只读查询。用户要求按本体查询对象类型、属性、关系、指标或监管问题时使用本技能。
metadata:
  domain: 本体
  category: ontology_query
  output_type: mixed
---

# 本体查询

> 术语：`object_types[]` 中的每一项是**对象类型**（Object Type），描述一类实体的结构与口径；
> 查询结果中的一行才是**对象/实例**（Object）。

## 适用

```text
对象类型目录 / 属性 / 绑定
具体对象 / 对象列表 / 对象详情
对象属性过滤 / 排序 / 分页
对象聚合（group_by + count/count_distinct/sum/avg/min/max）
沿关系聚合关联对象（metrics[].relation_type_name）
Backing object 关系的一跳 links 与关系聚合（返回的是对端对象，不是对象支撑）
聚合后排序（TopN）与聚合后过滤（HAVING）
对象表达式派生属性
```

对象类型、属性、关系与物理表口径优先用 MCP 数据库目录工具查询当前可用的活跃目录。
项目根下有本体文件时，也可以读取文件辅助确认属性、关系和物理字段。

## 开始前

先确认当前数据源组 `datasource_id`。如果项目提供本体目录文件，项目文件位于会话工作区的只读映射目录
`/mnt/user-data/workspace/.system/<项目目录>/` 下，下文路径都相对该目录。

数据库目录路径（不依赖项目文件）：

1. 调用 `mcp_ontology_datasource`（不传参）只列出当前本体涉及、且当前用户有机构权限的数据源组，不返回成员；按用户问题或会话上下文选择 `datasource_id`。
2. 调用 `mcp_ontology_catalog(operation="list_object_types", datasource_id=...)`，从 `object_types[]` 的 `object_type`、`display_name` 与 `ontology` 定位对象类型。
3. 调用 `mcp_ontology_catalog(operation="describe_object_type", datasource_id=..., object_type=...)`，确认 `properties`、`relations` 与 `source_binding`。
4. 需要当前本体的全部关系类型时，调用 `mcp_ontology_catalog(operation="list_relations", datasource_id=...)`。
5. 确定数据源组后，调用 `mcp_ontology_datasource(datasource_id=...)` 获取该组的 `execution_targets`（可查成员）、`dialect` 与 `query_context`；`query_context` 中的业务规则在本轮查询中必须遵守。

项目文件路径（存在时）：

1. 读取该项目目录下的 `AGENTS.md`（存在时）。
2. 读取 `_catalog.yaml`，按用户问题从 `object_types[]` 定位对象类型。
3. 只读取命中对象类型的 `file`（固定为 `object_types/<object_type>.yaml`）。
4. 按对象类型文件 `source_tables[].file` 读取涉及的全部 `tables/<physical_table>.yaml`。
5. 读取 `relation_types.yaml` 与 `query-guide.md`。

两条路径使用同一个 `datasource_id` 和对象类型名；数据库目录工具返回的活跃目录以数据库实时状态为准。
目录没有定义的对象类型、关系或口径时先说明缺失，不要自行补造业务语义。
一个对象类型文件只能定义一个对象类型；不得创建或读取聚合的 `object-types.yaml`。
使用项目文件路径时，每张物理表/View 只读取 `tables/<physical_table>.yaml`；字段名、物理类型、主键和查询落点以 table 文件为准。
使用数据库目录路径时，以 `mcp_ontology_catalog(operation="describe_object_type", ...)` 返回的 `properties`、`relations` 与 `source_binding` 为准。

## 工具

| 能力 | MCP 工具 |
|---|---|
| 可用数据源组 | `mcp_ontology_datasource`（不传参） |
| 可查成员 | `mcp_ontology_datasource`（传 `datasource_id`） |
| 对象类型目录 | `mcp_ontology_catalog`（operation=`list_object_types`） |
| 对象类型结构详情 | `mcp_ontology_catalog`（operation=`describe_object_type`） |
| 关系类型清单 | `mcp_ontology_catalog`（operation=`list_relations`） |
| 查询契约与文档 | `mcp_ontology_help` |
| 单个对象详情 | `mcp_ontology_object_detail` |
| 对象集明细/聚合 | `mcp_ontology_query_dsl` |
| 原始只读 SQL | `mcp_ontology_query_sql` |

数据源组与成员统一走 `mcp_ontology_datasource`，对象目录统一通过 `mcp_ontology_catalog` 的 `operation`
选择能力，其余工具参数为各自显式字段：

```text
mcp_ontology_datasource  datasource_id?: string
                         不传：只列可查数据源组清单，不加载成员
                         传：只返回该组的成员、dialect 与 query_context
mcp_ontology_catalog     operation: list_object_types | describe_object_type | list_relations
                         list_object_types / list_relations：datasource_id: string
                         describe_object_type：datasource_id: string, object_type: string
object_detail            datasource_id: string, object_type: string, object_key: string, member_datasource_id?: string
query_dsl                datasource_id: string, object_type: string, dsl: object, member_datasource_ids?: string[]
query_sql                datasource_id: string, sql: string, member_datasource_ids?: string[]
```

对象类型目录和关系清单由目录工具返回；不存在 Action 定义工具。
不确定 `dsl` 字段时先调用 `mcp_ontology_help`，明细与聚合写法见 `references/query.md`。

## 标准流程

```text
数据库目录：
1. mcp_ontology_datasource                                          只列可查数据源组，选 datasource_id
2. mcp_ontology_catalog(operation="list_object_types", datasource_id=...)  定位 object_type
3. mcp_ontology_catalog(operation="describe_object_type", datasource_id=..., object_type=...)  确认属性、关系和物理绑定
4. mcp_ontology_catalog(operation="list_relations", datasource_id=...)  查看当前本体全部关系
5. mcp_ontology_datasource(datasource_id=...)                      获取该组可查成员（member_datasource_id）与 query_context
6. mcp_ontology_object_detail(datasource_id=...) 按主键读单个对象属性与一跳 links
7. mcp_ontology_query_dsl(datasource_id=...)     按属性过滤/排序/分页查对象集，或做分组聚合
8. mcp_ontology_query_sql(datasource_id=...)     对象视图无法覆盖的粒度和报表口径，按物理字段写只读 SQL
```

```text
项目文件（存在时）：
路径前缀：/mnt/user-data/workspace/.system/<项目目录>/
1. 读取 _catalog.yaml                    定位对象类型、文件引用与 datasource_group_id
2. 读取 object_types/<name>.yaml         确认属性、标识属性与 source_tables
3. 读取 tables/<table>.yaml              确认物理字段、类型与查询落点
4. 读取 relation_types.yaml              确认关系方向与 join 物理列
```

`datasource_id` 取项目 `_catalog.yaml` 的 `datasource_group_id` 或 `mcp_ontology_datasource` 返回的数据源组 ID；
`member_datasource_ids` 只能来自 `mcp_ontology_datasource(datasource_id=...)` 返回的 `execution_targets`，不传表示由服务端在授权成员内选择。

原始 SQL 只作为对象查询的补充：先用 `mcp_ontology_catalog(operation="describe_object_type", ...)` 返回的
`source_binding.physical_columns` 或项目 `tables/<physical_table>.yaml` 确认字段，再执行
单条只读 SELECT；不写 DML/DDL、不做多语句拼接、不查询目录之外的表。明细默认带时间范围和
`LIMIT`，聚合必须说明去重键。

## Backing object 关系：必须优先使用关系路径

`relation_kind: backing_object` 是由对象支撑连接两端对象的正式关系，不是“不能 join”的占位定义。
`multiplicity: many_to_many`、`from_properties` / `to_properties` 为空、`physical_join.from_columns` /
`to_columns` 为空，都是 backing object 关系的正常形态。关系的两端是 `from_object_type` /
`to_object_type`，通过 `backing_object_type` 指向的对象支撑中转；不能因为它在当前对象上没有可直接
过滤的外键列，就判定关系不可用或默认绕开它。

处理关系查询时按以下顺序选择路径：

1. **取一跳对端对象**：调用 `mcp_ontology_object_detail`，直接读取返回的 `links` 中该
   `relation_type_name` 对应的对端对象引用。
2. **计数/聚合关联对象**：调用 `mcp_ontology_query_dsl`，在
   `aggregate.metrics[].relation_type_name` 中使用该关系名，`property` 写**对端对象类型**的属性 API 名。
3. **查询对象支撑自身属性**：另行查询 `backing_object_type` 对应的对象类型。

`where.property` 只能写当前对象自身的属性，不能写关系名；这并不表示关系不能用。只要问题需要
对端对象或按关系聚合，且目录已定义对应的 `backing_object` 关系，就必须优先使用上述关系路径，
**不得默认把两条前置 foreign_key 关系拆成多轮查询再手拼 `IN`**。只有对象查询确实无法覆盖所需粒度
或报表口径时，才使用 `mcp_ontology_query_sql` 作为显式回退，并说明为何对象关系查询无法满足。

对象集 DSL、聚合、关系导航的细节见：

- `references/query.md`：对象集明细/聚合、过滤、排序、分页
- `references/relations.md`：关系来源、一跳关系与多跳拆解

## 边界

```text
不编造对象类型、属性、关系、枚举或查询结果
对象查询不走语义模型 DSL/SQL，也不要回退语义查询
Action 定义与执行不在只读查询范围内
目录未定义的关系不能自行拼外键；需要时先说明缺失
```
