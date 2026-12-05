---
name: ontology-query
title: 本体查询
description: 依据当前项目中的本体对象类型、关系和查询口径，通过独立只读 MCP 查询本体数据库。用户要求按本体查询对象类型、属性、关系、指标或监管问题时使用本技能。
metadata:
  domain: 本体
  category: ontology_query
  output_type: mixed
---

# 本体查询

> 术语：`object_types[]` 中的每一项是**对象类型**（Object Type），描述一类实体的结构与口径；
> 查询结果中的一行才是**对象/实例**（Object）。回答“有哪些对象”时，清单应表述为“对象类型”。

## 适用目标

把业务问题映射到当前项目定义的本体对象类型和物理表，通过本插件声明的
`ontology_*` MCP 工具执行只读查询。数据库配置和连接由 MCP 自己维护，
智能体不接触 host、port、账号、密码或数据源成员。

## 开始前

1. 读取当前项目根目录的 `AGENTS.md`。
2. 读取 `ontology/_catalog.yaml`，按用户问题从 `object_types[]` 定位对象类型。
3. 只读取命中对象类型的 `file`（固定为 `ontology/object_types/<object_type>.yaml`）。
4. 按对象类型文件 `source_tables[].file` 读取涉及的全部 `ontology/tables/<physical_table>.yaml`。
5. 读取 `ontology/relation_types.yaml` 和 `ontology/query-guide.md`。
6. 调用 `ontology_help` 确认当前 MCP 的数据库类型和只读策略。

项目没有定义的对象类型、关系或口径时先说明缺失，不要自行补造业务语义。

一个对象类型文件只能定义一个对象类型。不得创建或读取聚合的 `object-types.yaml`。
一个 table 文件只能定义一张物理表或 View；SQL 字段名、物理类型、主键和查询落点只以
`tables/<physical_table>.yaml` 为准。

## 工作流程

1. 从问题中识别对象类型、属性、过滤条件、时间范围和期望粒度。
2. 在对象类型文件中确认属性映射，在 table 文件中确认物理字段、类型和查询落点，
   在关系中查找连接条件。
3. 用 `ontology_list_tables` 和 `ontology_describe_table` 校验项目 table 文件与真实元数据一致。
4. 构造一条只读 `SELECT` 或 `WITH ... SELECT`，调用 `ontology_query`。
5. 结合返回数据、对象类型定义和业务口径给出结论。

大表查询必须尽量带机构、时间、主键或状态过滤；结果被截断时明确说明，
不要根据部分结果推断全量结论。

## 约束

- 只使用工具真实返回的数据，不编造字段、关系或结果。
- 不把数据库连接信息写进项目文件或回答。
- 不传 `datasource_id`、成员、host、port、账号或密码。
- 一次只执行一条 SQL，不使用 DML、DDL、锁表或 `OUTFILE`。
- 物理表名不确定时先查元数据，不凭命名猜测。
- 同名对象类型可能来自不同口径时先澄清，不混合查询。

## 输出

默认给出：

- 结论；
- 使用的对象类型与关系；
- 关键过滤条件和时间范围；
- 来源表；
- 实际 SQL；
- 返回行数及是否截断。

技术细节按需展开，业务结论放在最前面。

## 完成判定

回答中的数值、对象类型和关系都能追溯到真实项目定义与 MCP 查询结果，且明确说明
数据范围、时间范围和截断情况。
