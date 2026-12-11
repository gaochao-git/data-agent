---
name: ontology-ttl-modeling
title: 本体建模（TTL）
description: 通过对话把业务概念、字段口径或已有资料整理成 OWL 本体文件（Turtle/.ttl），产出对象类型（owl:Class）、属性、关系与标识键，写入会话产物区供控制台预览下载；用户要求生成、补全或修改本体 .ttl / OWL / 本体文件时使用。
metadata:
  domain: 本体建模
  category: ontology_modeling
  output_type: files
---

# 本体建模（TTL）

## 目标

把用户描述的业务域整理成一份可直接导入的 OWL 本体文件，交付物是 Turtle 语法单文件：

```text
/mnt/user-data/outputs/<domain>-ontology.ttl
```

本技能只产出文件，不写数据库、不调用任何本体写接口。是否生效由用户在后台导入决定。

## 交付口径

1. 一次交付一个 `.ttl` 文件；用户要求多个域时按域拆成多个文件，文件名用域名的英文小写下划线形式。
2. 产出后必须调用 `present_artifacts` 展示该文件，并在回复里给出文件路径与「可在右侧控制台预览、下载」的说明。
3. 正文不粘贴文件全文；只在需要确认时引用少量关键片段。
4. 修改已有本体时，先 `file_read` 读回全文，再整体 `file_write` 覆盖；保持既有 IRI 不变，只增量补充，不要重新生成一套 IRI。

## 建模规则

| 业务概念 | TTL 表达 | 说明 |
|---|---|---|
| 对象类型 | `owl:Class` | 类 IRI 用大驼峰英文；`rdfs:label` 放中文名 |
| 属性 | `owl:DatatypeProperty` | 小驼峰英文；`rdfs:domain` 指向所属类；`rdfs:range` 用 XSD 类型 |
| 关系 | `owl:ObjectProperty` | `rdfs:domain` / `rdfs:range` 指明两端类；反向关系用 `owl:inverseOf` |
| 标识键 | `owl:hasKey` | 挂在类上，值是被标记为标识属性的 property IRI 列表 |
| 标题 | `rdfs:label` | 类与属性都要有中文 label，便于导入后展示 |
| 基数 | `owl:Restriction` | 多对一用 `owl:maxCardinality 1`（关系指向单值端），一对一两端都加 |
| 枚举 | `owl:oneOf` + `owl:NamedIndividual` | 值较少时展开；值多时只建枚举类，不逐个列个体 |
| 注释 | `rdfs:comment` | 写口径说明、取值范围或来源表，一段不超过 200 字 |

建模前先确认三件事，缺失时向用户提一个最关键的问题，不要自行编造：

- 域内有哪些对象类型（业务实体），各自靠什么唯一标识；
- 对象之间有哪些关系，方向与基数是什么；
- 属性值类型与单位口径（金额/比率/日期时间）。

物理表信息（库表名、列名、主键）只在用户明确提供时使用，写入 `rdfs:comment` 作为来源说明，
不要把物理表名当作类名或属性名。

## Turtle 语法硬约束

- 文件开头声明前缀，至少包含 `rdf`、`rdfs`、`owl`、`xsd` 与域命名空间。
- 域命名空间固定为 `https://chatdata.local/ontology/<domain>#`，同一域的所有 IRI 都在该命名空间下。
- 每条三元组以 `.` 结尾；多行写法时主语只写一次，谓词宾语逐行列出，最后一行以 `.` 收尾。
- IRI 用尖括号包裹；中文标签写成 `"中文名"@zh`；字符串值写成 `"..."`，带类型时用 `"1"^^xsd:integer`。
- 布尔值写 `true` / `false`，数值不加引号。
- 不使用 JSON-LD、RDF/XML 或 YAML 语法混写；文件扩展名必须是 `.ttl`。

## 工作流程

1. 读取输入：用户给的业务描述、既有本体文件（`file_read`）或项目里的资料。
2. 先列出对象类型清单与关系清单，与用户确认一版后再写文件；用户已明确要求直接产出时跳过确认。
3. 按「类 → 属性 → 关系 → 标识键 → 基数」顺序写文件，保证同一主语的三元组写在一起。
4. 自检：每个 `owl:Class` 至少有一个 `rdfs:label`；每个对象属性两端都有 `rdfs:domain` / `rdfs:range`；
   每个类至多一个 `owl:hasKey`；不存在未被引用的孤立属性。
5. `file_write` 落盘到 `outputs`，`present_artifacts` 展示，回复交付说明。

## 常见错误

- 写完三元组忘记结尾的 `.`，导致整个文件解析失败。
- 类名用中文或物理表名，导入后与平台对象类型对不上。
- 关系只写 `rdfs:domain` 不写 `rdfs:range`，导入时无法判断目标对象类型。
- 一个类重复声明多个 `owl:hasKey`，标识键口径冲突。
- 把「多对多」硬写成对象属性；多对多应通过关联对象类型（junction class）表达。
- 修改时重建 IRI，导致本应保留的对象类型被当成新对象。

## 参考

- 语法模板与完整示例：`references/ttl-conventions.md`
- 示例文件：`assets/example-orders.ttl`
