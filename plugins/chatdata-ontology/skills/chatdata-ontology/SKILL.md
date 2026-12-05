---
name: chatdata-ontology
title: ChatData 本体查询
description: 通过 Query MCP 实时查询 ChatData 本体对象类型、关系与对象数据。工具列表出现 mcp_chatdata_ontology_catalog 时使用；不依赖项目语义文件或本体文件。
metadata:
  domain: 本体
  category: ontology_query
  output_type: mixed
---

# ChatData 本体查询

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

本技能与项目文件完全解耦：**不要**读取 `semantic/`、`ontology/` 或任何项目内本体 YAML。对象类型、属性、关系、绑定全部通过下列 MCP 工具实时获取，避免与后台本体编辑产生语义漂移。

## 工具

| 能力 | MCP 工具 |
|---|---|
| 查询契约与文档 | `mcp_chatdata_ontology_help` |
| 对象类型目录/属性/绑定 | `mcp_chatdata_ontology_catalog` |
| 一跳关系 | `mcp_chatdata_ontology_relations` |
| 单个对象详情 | `mcp_chatdata_ontology_object_detail` |
| 对象集明细/聚合 | `mcp_chatdata_ontology_object_dsl` |
| 可查成员 | `mcp_chatdata_ontology_targets` |
| Action 定义（只读） | `mcp_chatdata_ontology_list_action_types` |

参数已经是各自工具的显式字段，不需要再传 `operation` 或 `params`：

```text
catalog            object_types?: string[]
relations          object_type: string, relation_type?: string
object_detail      object_type: string, object_key: string, member_datasource_id?: string
object_dsl         object_type: string, dsl: object, member_datasource_ids?: string[]
targets            （无参数）
list_action_types  object_type?: string
```

不确定字段时先调用 `mcp_chatdata_ontology_help`。`dsl` 结构只在 `object_dsl` 中使用，明细与聚合的写法见 `references/query.md`。

## 标准流程

```text
1. mcp_chatdata_ontology_targets             拿当前用户可查机构（member_datasource_id）与 source_type
2. mcp_chatdata_ontology_catalog             列对象类型；object_types=[...] 查看属性、绑定与关系详情
3. mcp_chatdata_ontology_relations           看中心对象类型的一跳关系与 join 物理列
4. mcp_chatdata_ontology_object_detail       按主键读单个对象属性与一跳 links
5. mcp_chatdata_ontology_object_dsl          按属性过滤/排序/分页查对象集，或做分组聚合
```

`member_datasource_ids` 只能来自 `targets` 返回清单；不传表示由服务端在授权成员内选择。

对象集 DSL、聚合、关系导航的细节见：

- `references/query.md`：对象集明细/聚合、过滤、排序、分页
- `references/relations.md`：一跳关系、多跳拆解与截断判断

## 边界

```text
工具不存在：说明当前插件未连接到本体 Query MCP（3007），不要读取项目本体文件兜底
不编造对象类型、属性、关系、枚举或查询结果
对象查询不走语义模型 DSL/SQL，也不要回退语义查询
Action 执行不在只读范围；list_action_types 只用于了解定义
```
