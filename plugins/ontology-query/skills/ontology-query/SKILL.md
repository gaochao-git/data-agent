---
name: ontology-query
title: 本体查询
description: 依据当前项目中的本体对象、关系和查询口径，通过独立只读 MCP 查询本体数据库。用户要求按本体查询对象、属性、关系、指标或监管问题时使用本技能。
metadata:
  domain: 本体
  category: ontology_query
  output_type: mixed
---

# 本体查询

## 适用目标

把业务问题映射到当前项目定义的本体对象和物理表，通过本插件声明的
`ontology_*` MCP 工具执行只读查询。数据库配置和连接由 MCP 自己维护，
智能体不接触 host、port、账号、密码或数据源成员。

## 开始前

1. 读取当前项目根目录的 `AGENTS.md`。
2. 读取 `ontology/README.md`、`ontology/object-types.yaml`、
   `ontology/relations.yaml` 和 `ontology/query-guide.md`。
3. 调用 `ontology_help` 确认当前 MCP 的数据库类型和只读策略。

项目没有定义的对象、关系或口径时先说明缺失，不要自行补造业务语义。

## 工作流程

1. 从问题中识别对象、属性、过滤条件、时间范围和期望粒度。
2. 在本体文件中找到对象对应的物理表、标识属性和关系连接条件。
3. 用 `ontology_list_tables` 和 `ontology_describe_table` 校验真实表与字段。
4. 构造一条只读 `SELECT` 或 `WITH ... SELECT`，调用 `ontology_query`。
5. 结合返回数据、对象定义和业务口径给出结论。

大表查询必须尽量带机构、时间、主键或状态过滤；结果被截断时明确说明，
不要根据部分结果推断全量结论。

## 约束

- 只使用工具真实返回的数据，不编造字段、关系或结果。
- 不把数据库连接信息写进项目文件或回答。
- 不传 `datasource_id`、成员、host、port、账号或密码。
- 一次只执行一条 SQL，不使用 DML、DDL、锁表或 `OUTFILE`。
- 物理表名不确定时先查元数据，不凭命名猜测。
- 同名对象可能来自不同口径时先澄清，不混合查询。

## 输出

默认给出：

- 结论；
- 使用的对象与关系；
- 关键过滤条件和时间范围；
- 来源表；
- 实际 SQL；
- 返回行数及是否截断。

技术细节按需展开，业务结论放在最前面。

## 完成判定

回答中的数值、对象和关系都能追溯到真实项目定义与 MCP 查询结果，且明确说明
数据范围、时间范围和截断情况。
