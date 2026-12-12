---
name: ontology-modeling
title: 本体建模
description: 通过对话把业务域整理成 chatdata.ontology-modeling 细粒度建模包（main.yaml 统筹 + 每个对象一个 objects/*.yaml），产出对象类型、属性、标识键与关系，写入会话产物区供右侧控制台预览图谱与下载；用户要求生成、补全或修改本体建模文件、本体 YAML、对象/关系定义时使用。
metadata:
  domain: 本体建模
  category: ontology_modeling
  output_type: files
---

# 本体建模

## 目标

把用户描述的业务域整理成一个可直接导入平台的建模包（bundle），主文件统筹、对象分文件：

```text
/mnt/user-data/outputs/<domain>-ontology/
├── main.yaml
└── objects/
    ├── <object_a>.yaml
    └── <object_b>.yaml
```

- `main.yaml`：本体元数据、数据源组、对象清单（`ref` 引用或内联）、全部关系。
- `objects/<object>.yaml`：一个文件完整定义一个对象（基本信息、全部属性、标识键、物理来源）。
- 一个领域对象多时必须拆分：单文件几百个对象既难维护也无法增量修改。

本技能只产出文件，不写数据库、不调用任何本体写接口。是否生效由用户把 bundle 目录打包成 zip，在后台「本体建模 → 导入」上传后决定。

## 交付口径

1. 唯一交付是 YAML bundle：不产出 OWL/Turtle，平台导入与图谱预览都只认 `chatdata.ontology-*` YAML。
2. 每个对象一个文件，文件名用对象 API 名（英文小写下划线），放在 `objects/` 下。
3. 关系只写在主文件，用 `object_type_name` 引用两端对象，不在对象文件里写关系。
4. 产出后必须 `present_artifacts` 展示 `main.yaml` 与对象文件，并在回复里给出目录路径与「右侧控制台可预览图谱；打包成 zip 后在后台本体建模页导入」的说明。
5. 正文不粘贴文件全文；只在需要确认时引用少量关键片段。
6. 修改已有 bundle 时：只改对应对象文件；增删对象或关系时才改主文件。改前先 `file_read` 读回，不要重新生成一套命名。

## 主文件 `main.yaml`

```yaml
format: chatdata.ontology-modeling
schema_version: 1
datasource_group_name: mysql-fxcjg_ai
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
  description: 订单与客户
objects:
  - ref: objects/sales_order.yaml
  - ref: objects/customer.yaml
relations:
  - relation_type_name: order_of_customer
    from_object_type_name: sales_order
    to_object_type_name: customer
    multiplicity: many_to_one
    from_columns: [customer_id]
    to_columns: [customer_id]
    from_display_name: 下单客户
    to_display_name: 该客户订单
    from_verbalize: 订单属于客户
    to_verbalize: 客户拥有订单
```

字段口径：

| 字段 | 必填 | 说明 |
|---|---|---|
| `format` | 是 | 固定 `chatdata.ontology-modeling` |
| `schema_version` | 是 | 固定 `1` |
| `datasource_group_name` | 否 | 目标数据源组名；省略或该组不存在时按未绑定导入（对象不绑物理表、不生成 SQL，导入后在对象编辑中补绑） |
| `ontology.ontology_name` | 是 | 本体 API 名，字母数字下划线，1-64 |
| `ontology.display_name` | 是 | 本体中文名，≤128 |
| `ontology.description` | 否 | ≤512 |
| `objects[]` | 是 | 1-200 项；每项要么 `- ref: objects/x.yaml`，要么是完整对象定义（不建议） |
| `relations[]` | 否 | ≤500；只能引用本 bundle 内的对象 |

## 对象文件 `objects/<object>.yaml`

```yaml
format: chatdata.ontology-object
schema_version: 1
object:
  object_type_name: sales_order
  display_name: 订单
  description: 一笔成交的订单
  write_mode: read_only
  physical_source:
    source_type: mysql
    database: fxcjg_ai
    table: orders
  identifier_properties: [order_id]
  title_property: order_no
  properties:
    - property_name: order_id
      display_name: 订单ID
      value_type: Integer
      physical_column: order_id
    - property_name: order_no
      display_name: 订单编号
      value_type: String
      physical_column: order_no
```

字段口径：

| 字段 | 必填 | 说明 |
|---|---|---|
| `format` / `schema_version` | 是 | 固定 `chatdata.ontology-object` / `1` |
| `object.object_type_name` | 是 | 字母数字下划线，1-128，bundle 内唯一 |
| `object.display_name` | 是 | ≤128 |
| `object.description` | 否 | ≤1024 |
| `object.write_mode` | 否 | `read_only`（默认）/ `action_writable` |
| `object.physical_source` | 否 | `source_type`（mysql/hive）、`database`、`table`，必须与数据源组内真实表/View 一致；省略表示该对象暂不绑定，导入后在对象编辑中绑定 |
| `object.identifier_properties` | 是 | 1-20 个属性名，必须是已定义属性，不能是派生属性或 Decimal |
| `object.title_property` | 否 | 展示标题属性，必须已定义且非派生 |
| `object.properties[]` | 是 | 1-500；存储属性给 `physical_column`，派生属性给 `derivation` |

属性字段：`property_name`（字母数字下划线，1-128）、`display_name`、`description`、`value_type`
（`String`/`Integer`/`Decimal`/`Boolean`/`Date`/`DateTime`/`enum`）、`physical_column`、`enum_ref`、`derivation`
（仅 `kind: expression` + 当前行表达式）。

枚举属性：`value_type: enum` 必须同时给 `enum_ref`（平台全局枚举名，`枚举名` 或 `业务域:枚举名`），
枚举值不在建模文件里重复写，由全局枚举/物理列数据字典提供；物理列仍写承载编码的普通列。

## 导入模式

建模文件不声明导入模式（不要写 `import_mode` / `action`，写了会被契约拒绝）：导入按本体整体决定。
本体不存在时整包新建；本体已存在时整包覆盖更新，库里已有的对象/关系按更新处理、库里没有的按新建处理。
更新不允许静默删除既有属性，因此对象文件必须写全该对象的全部属性。

## 先建模、后绑定（可选）

不确定数据源组或还没对齐表结构时，可以省略 `datasource_group_name` 与对象 `physical_source`：
导入后得到的是未绑定数据源的概念对象，暂不生成 SQL、不能直接问数；后台在对象编辑里补绑数据源组、
物理表与列映射即可。此时预览会给 `DATASOURCE_GROUP_UNBOUND` / `OBJECT_SOURCE_UNBOUND` 警告，
属预期提示而不是错误；`physical_column` 仍要写，作为绑定时的列映射依据。

## 建模规则

| 业务概念 | 表达 | 说明 |
|---|---|---|
| 对象类型 | 一个对象文件 | 名字用英文小写下划线，中文名放 `display_name` |
| 物理来源 | `physical_source`（可选） | 必须来自项目数据源组里的真实库表/View，不编造；未对齐表结构时可省略，导入后绑定 |
| 属性 | `properties[]` | 列名写在 `physical_column`，不把物理列名当属性 API 名 |
| 派生属性 | `derivation.expression` | 只用当前行表达式，不写 SQL、不做关系聚合 |
| 标识键 | `identifier_properties` | 业务唯一键，多列组合时按顺序列出 |
| 标题 | `title_property` | 前端展示用，通常是业务编码或名称 |
| 关系 | 主文件 `relations[]` | 两端用 `object_type_name`；多对多必须建关联对象类型，不要硬写一条关系 |
| 基数 | `multiplicity` | 默认 `many_to_one`；一对一用 `one_to_one` 且两侧列等长 |

建模前先确认三件事，缺失时只提一个最关键的问题，不要自行编造：

- 域内有哪些对象类型，各自靠什么唯一标识；
- 对象之间有哪些关系，方向与基数是什么；
- 每个对象落到哪张表/View，标识键与关键属性对应哪些列。

## 硬约束

- `ref` 只能写 bundle 内相对路径（如 `objects/sales_order.yaml`），禁止 `..`、绝对路径、反斜杠、空段；被引用文件必须一起交付。
- 一个对象只能被一个文件定义；同一 bundle 内一张物理表只能支撑一个对象；对象名、关系名全局唯一。
- 关系两端必须在同一 bundle 内定义；`from_columns` 与 `to_columns` 等长。
- 更新已有对象时属性必须全量给出，只写改动项会被判为阻断。
- 限额：对象 ≤200、关系 ≤500、每对象属性 ≤500；主文件 ≤2,000,000 字符，单个对象文件 ≤2,000,000 字符，合计 ≤10,000,000 字符。
- 所有文件必须是合法 YAML，不允许重复键；缩进用 2 空格，不用 Tab。
- 校验工具按 `bundle_dir` 读文件：只接受 `/mnt/user-data/outputs/` 或 `/mnt/user-data/workspace/` 下的目录，
  不允许 `..`、绝对路径、反斜杠；文件必须先落盘再校验，参数里不放文件正文。

## 工作流程

1. 读取输入：用户业务描述、既有 bundle（`file_read`）或项目资料；需要表结构时先查数据源组的表与列，不猜。
2. 先给出对象清单与关系清单确认一版；用户已要求直接产出时跳过确认。
3. 先写 `main.yaml`（定对象清单与关系），再逐个写 `objects/*.yaml`。
4. 自检：文件全部落盘后，调用本体建模 MCP 工具 `mcp_ontology_modeling_validate_bundle`，
   只传一个参数 `bundle_dir`——建模包目录的虚拟路径（如 `/mnt/user-data/outputs/order-ontology`）；
   工具自己读取目录内的 `main.yaml` 与各 `objects/*.yaml`，**不要把文件正文放进参数**。
   `valid` 为 `false` 时按 `errors` 修正文件后重新校验，不要跳过或用人工目测替代。
   该工具只校验结构与契约，不连数据源，因此 `physical_source` 的表/列是否存在仍需另行确认
   （省略 `physical_source` 的未绑定 bundle 不涉及该确认）。
5. `file_write` 落盘、`present_artifacts` 展示，回复交付说明。

## 常见错误

- 把属性和关系都塞进主文件，用户无法按对象增量维护。
- `ref` 写成绝对路径或 `../`，导入时被拒绝。
- 对象文件里漏了 `format: chatdata.ontology-object`，被当成主文件解析。
- 标识键用了派生属性或 Decimal 属性。
- 关系引用了一个没有在 bundle 里定义的对象。
- 两个对象映射同一张物理表，导入被判为冲突。
- 只写改动的属性去更新既有对象，被当作缺属性阻断。

## 参考

- bundle 完整字段契约与模板：`references/modeling-bundle-conventions.md`
- 契约校验工具：MCP `mcp_ontology_modeling_validate_bundle`（`/mcp/ontology-modeling`，入参只有 `bundle_dir`：
  建模包目录的 `/mnt/user-data/outputs/...` 虚拟路径，工具自己读文件；返回
  `valid` / `errors` / `warnings` / `summary` / `digest`；`warnings` 对应「先建模、后绑定」的未绑定对象）
- 示例 bundle：`assets/example-orders/main.yaml`、`assets/example-orders/objects/*.yaml`
