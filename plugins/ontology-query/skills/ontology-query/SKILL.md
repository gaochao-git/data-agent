---
name: ontology-query
title: 本体查询
description: 读取当前项目根下的本体文件（_catalog.yaml、object_types/、tables/ 等）中的对象类型、属性、关系与物理表口径，再通过本体 MCP 执行对象查询。用户要求按本体查询对象类型、属性、关系、指标或监管问题时使用本技能。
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
聚合后排序（TopN）与聚合后过滤（HAVING）
对象表达式派生属性
```

对象类型、属性、关系与物理表口径全部来自当前项目根下的本体文件。查询工具不提供
对象目录和关系清单，智能体必须自行读取项目文件完成探索，再调用执行类工具取数。

## 开始前

项目文件在会话工作区的只读映射目录 `/mnt/user-data/workspace/.system/<项目目录>/` 下，
下文路径都相对该目录。

1. 读取该项目目录下的 `AGENTS.md`（存在时）。
2. 读取 `_catalog.yaml`，按用户问题从 `object_types[]` 定位对象类型。
3. 只读取命中对象类型的 `file`（固定为 `object_types/<object_type>.yaml`）。
4. 按对象类型文件 `source_tables[].file` 读取涉及的全部 `tables/<physical_table>.yaml`。
5. 读取 `relation_types.yaml` 与 `query-guide.md`。
6. 调用 `mcp_ontology_list_targets(datasource_id=<_catalog.yaml 的 datasource_group_id>)` 获取当前用户可查机构（`member_datasource_id`），同时读取返回的 `dialect` 与 `query_context`；`query_context` 中的业务规则在本轮查询中必须遵守。

项目没有定义的对象类型、关系或口径时先说明缺失，不要自行补造业务语义。
一个对象类型文件只能定义一个对象类型；不得创建或读取聚合的 `object-types.yaml`。
每张物理表/View 只读取 `tables/<physical_table>.yaml`；字段名、物理类型、主键和查询落点以 table 文件为准。

## 工具

| 能力 | MCP 工具 |
|---|---|
| 查询契约与文档 | `mcp_ontology_help` |
| 单个对象详情 | `mcp_ontology_object_detail` |
| 对象集明细/聚合 | `mcp_ontology_query_dsl` |
| 可查成员 | `mcp_ontology_list_targets` |
| 原始只读 SQL | `mcp_ontology_query_sql` |

参数已经是各自工具的显式字段，不需要再传 `operation` 或 `params`：

```text
object_detail  datasource_id: string, object_type: string, object_key: string, member_datasource_id?: string
query_dsl      datasource_id: string, object_type: string, dsl: object, member_datasource_ids?: string[]
list_targets   datasource_id: string
query_sql      datasource_id: string, sql: string, member_datasource_ids?: string[]
```

不存在对象目录、关系清单和 Action 定义工具：不要期待工具返回对象类型或关系清单。
不确定 `dsl` 字段时先调用 `mcp_ontology_help`，明细与聚合写法见 `references/query.md`。

## 标准流程

```text
路径前缀：/mnt/user-data/workspace/.system/<项目目录>/
1. 读取 _catalog.yaml                    定位对象类型、文件引用与 datasource_group_id
2. 读取 object_types/<name>.yaml         确认属性、标识属性与 source_tables
3. 读取 tables/<table>.yaml              确认物理字段、类型与查询落点
4. 读取 relation_types.yaml              确认关系方向与 join 物理列
5. mcp_ontology_list_targets(datasource_id=...)  拿当前用户可查机构（member_datasource_id）
6. mcp_ontology_object_detail(datasource_id=...) 按主键读单个对象属性与一跳 links
7. mcp_ontology_query_dsl(datasource_id=...)     按属性过滤/排序/分页查对象集，或做分组聚合
8. mcp_ontology_query_sql(datasource_id=...)     对象视图无法覆盖的粒度和报表口径，按 tables/ 文件写只读 SQL
```

`datasource_id` 取 `_catalog.yaml` 的 `datasource_group_id`；`member_datasource_ids` 只能来自 `list_targets` 返回清单，不传表示由服务端在授权成员内选择。

原始 SQL 只作为对象查询的补充：先读对应的 `tables/<physical_table>.yaml` 确认字段，再执行
单条只读 SELECT；不写 DML/DDL、不做多语句拼接、不查询项目文件之外的表。明细默认带时间范围和
`LIMIT`，聚合必须说明去重键。

对象集 DSL、聚合、关系导航的细节见：

- `references/query.md`：对象集明细/聚合、过滤、排序、分页
- `references/relations.md`：项目关系文件、一跳关系与多跳拆解

## 边界

```text
不编造对象类型、属性、关系、枚举或查询结果
对象查询不走语义模型 DSL/SQL，也不要回退语义查询
Action 定义与执行不在只读查询范围内
项目文件没有定义的关系不能自行拼外键；需要时先说明缺失
```
