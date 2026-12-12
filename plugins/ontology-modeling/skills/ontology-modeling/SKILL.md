---
name: ontology-modeling
title: 业务本体建模
description: 通过对话把业务域整理成 chatdata.ontology-modeling 细粒度业务本体建模包（main.yaml 统筹 + 每个对象一个 objects/*.yaml），产出对象类型、属性、标识键与关系，写入会话产物区供右侧控制台预览图谱与下载；用户要求生成、补全或修改本体建模文件、本体 YAML、对象/关系定义时使用。
metadata:
  domain: 业务本体建模
  category: ontology_modeling
  output_type: files
---

# 业务本体建模

## 目标

把用户描述的业务域整理成一个可直接导入平台的建模包（bundle），主文件统筹、对象分文件：

```text
/mnt/user-data/outputs/<场景>/<本体目录>_<YYYYMMDD>/
├── main.yaml
└── objects/
    ├── <object_a>.yaml
    └── <object_b>.yaml
```

- `main.yaml`：本体元数据、对象清单（`ref` 引用或内联）、全部关系。
- `objects/<object>.yaml`：一个文件完整定义一个对象（基本信息、全部属性、标识键）。
- 建模文件只描述业务本体（对象、属性、关系），不写数据源组、物理表与物理列；物理映射在后台对象编辑中单独配置。
- 一个领域对象多时必须拆分：单文件几百个对象既难维护也无法增量修改。
- 交付目录名带时间戳：默认 `<本体目录>_<YYYYMMDD>`；同一本体同一天要留多版时用
  `<本体目录>_<YYYYMMDD>_<HHmmss>`（如 `本体建模_20261212_230512`）。带时间戳的是**交付目录**，
  里面仍是固定的 `main.yaml` + `objects/*.yaml`，`ref` 始终写相对路径，目录改名不影响引用。
- 用户按场景归档时放在 `outputs/<场景>/` 下（如 `outputs/建模场景/本体目录_20261212/`），
  没给场景就直接 `outputs/<本体目录>_<YYYYMMDD>/`。

本技能只产出文件，不写数据库、不调用任何本体写接口。是否生效由用户把 bundle 目录打包成 zip，在后台「本体建模 → 导入」上传后决定。

## 过程目录与交付目录

- 改本体一律先在 `workspace/` 下做：`/mnt/user-data/workspace/<本体目录>_<YYYYMMDD>[_<HHmmss>]/`。
  `workspace/.system/<项目名>` 是项目目录的只读映射（本地是受控符号链接、沙箱是只读挂载），
  智能体改不了，不要尝试直接写回。
- workspace 里是编辑草稿，不算交付；`validate_bundle` 通过后再把同一份内容（`main.yaml` +
  `objects/*.yaml`）写一份到交付目录 `outputs/[<场景>/]<本体目录>_<YYYYMMDD>[_<HHmmss>]/`，
  `outputs/` 只放最终交付，不堆中间版本。
- 校验工具本来就接受 `outputs/` 与 `workspace/` 两种目录，过程校验直接指向 workspace 里的草稿即可。

## 交付口径

1. 唯一交付是 YAML bundle：不产出 OWL/Turtle，平台导入与图谱预览都只认 `chatdata.ontology-*` YAML。
2. 每个对象一个文件，文件名用对象 API 名（英文小写下划线），放在 `objects/` 下。
3. 关系只写在主文件，用 `object_type_name` 引用两端对象，不在对象文件里写关系。
4. 产出后必须 `present_artifacts` 展示 `main.yaml` 与对象文件，并在回复里给出目录路径与「右侧控制台可预览图谱；打包成 zip 后在后台本体建模页点『导入业务本体建模文件』」的说明。
5. 正文不粘贴文件全文；只在需要确认时引用少量关键片段。
6. 修改已有 bundle 时：先整目录复制到 `workspace/` 的带时间戳目录再改（`outputs/` 与 `.system/` 下的旧版本都不原地改），只改对应对象文件；增删对象或关系时才改主文件。改前先 `file_read` 读回，不要重新生成一套命名。

## 主文件 `main.yaml`

```yaml
format: chatdata.ontology-modeling
schema_version: 1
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
| `ontology.ontology_name` | 是 | 本体 API 名，字母数字下划线，1-64 |
| `ontology.display_name` | 是 | 本体中文名，≤128 |
| `ontology.description` | 否 | ≤512 |
| `objects[]` | 是 | 1-200 项；每项要么 `- ref: objects/x.yaml`，要么是完整对象定义（不建议） |
| `relations[]` | 否 | ≤500；只能引用本 bundle 内的对象 |

建模文件不接受 `datasource_group_name`、对象 `physical_source`、属性 `physical_column`：写了会按「字段已移除」被契约拒绝，
物理映射在后台对象编辑中单独配置。对象写性与动作类型已下线，建模文件不承载，也不再需要填写 `write_mode` 等旧字段。

## 对象文件 `objects/<object>.yaml`

```yaml
object:
  object_type_name: sales_order
  display_name: 订单
  description: 一笔成交的订单
  identifier_properties: [order_id]
  title_property: order_no
  properties:
    - property_name: order_id
      display_name: 订单ID
      value_type: Integer
    - property_name: order_no
      display_name: 订单编号
      value_type: String
```

字段口径：

| 字段 | 必填 | 说明 |
|---|---|---|
| `format` / `schema_version` | 否 | 对象文件可省略（省略即按对象文件解析）；主文件必须写 `chatdata.ontology-modeling` / `1` |
| `object.object_type_name` | 是 | 字母数字下划线，1-128，bundle 内唯一 |
| `object.display_name` | 是 | ≤128 |
| `object.description` | 否 | ≤1024 |
| `object.identifier_properties` | 是 | **恰好 1 个**属性名，必须是已定义属性，不能是派生属性或 Decimal；主键唯一，不支持联合主键 |
| `object.title_property` | 否 | 展示标题属性，必须已定义且非派生 |
| `object.properties[]` | 是 | 1-500；存储属性只写语义，派生属性给 `derivation` |

属性字段：`property_name`（字母数字下划线，1-128）、`display_name`、`description`、`value_type`
（`String`/`Integer`/`Decimal`/`Boolean`/`Date`/`DateTime`/`enum`）、`enum_ref`、`derivation`
（仅 `kind: expression` + 当前行表达式）。

枚举属性：`value_type: enum` 必须同时给 `enum_ref`（平台全局枚举名，`枚举名` 或 `业务域:枚举名`），
枚举值不在建模文件里重复写，由全局枚举/物理列数据字典提供。

## 导入模式

建模文件不声明导入模式（不要写 `import_mode` / `action`，写了会被契约拒绝）：导入按本体整体决定。
本体不存在时整包新建；本体已存在时整包覆盖更新，库里已有的对象/关系按更新处理、库里没有的按新建处理。
更新不允许静默删除既有属性，因此对象文件必须写全该对象的全部属性。

## 先业务，后物理

顺序不能颠倒：认出业务实体/事件 → 判该不该建 → 定数据来源 → 再谈物理落地。

- 一张物理表不等于一个对象类型：表是数据的物理组织，对象类型是业务概念的 schema。
- 一个对象类型只对应一条数据来源（本项目单表或视图）；同一实体散在多张表/多个系统时，先在视图或管道里合并成一套统一数据，不要按来源系统拆成多个对象类型。
- 没有数据来源的对象类型暂不支持（动作写入能力未开放）：每个对象类型最终都要能挂到一张物理表或 View 上。

## 建模与映射分开

建模文件只交付业务语义：对象、属性、标识键、标题与关系。数据源组、物理表（或 View）、
列映射、派生表达式编译都在后台对象编辑中单独配置——导入只负责建立/覆盖业务模型，
不解析也不校验任何物理来源，因此不需要先对齐表结构，也不需要把库表信息写进文件。

## 本体范式对齐（Palantir Ontology）

平台按 Palantir Ontology 的思路组织业务语义：建模文件只承载其中的静态语义，动作与运行时能力在平台侧配置。

| Palantir 概念 | 平台对应 | 建模文件是否承载 |
|---|---|---|
| Ontology | 本体（`ontology.ontology_name`） | 是 |
| Object Type | 对象类型（一个对象文件） | 是 |
| Property | 属性（`properties[]`） | 是 |
| Primary Key | 标识键（`identifier_properties`，唯一，不支持联合主键） | 是 |
| Title Property | 标题属性（`title_property`） | 是 |
| Link Type | 关系类型（方向、基数、两端展示名与动词） | 是 |
| Value Type / Enum | `value_type` 与全局枚举 `enum_ref` | 是 |
| Function | 仅当前行表达式派生（`derivation`），无跨对象函数 | 部分 |
| Interface | 平台不支持接口与对象类型继承 | 否 |
| Action Type | 动作类型暂未开放，建模文件与平台均不承载 | 否 |
| Write-back | 对象写性已下线，对象类型统一按只读建模 | 否 |
| Certified | 对象认证状态，认证后标识键与标题冻结 | 否 |

由此得三条取舍：

1. 只建「有业务身份、会被查询或关联」的对象；状态、类型、渠道这类值域用枚举属性表达，不建对象。
2. 一条关系只表达一个业务含义，命名用「主对象_动词_从对象」（如 `order_of_customer`），并写两端动词。
3. 平台没有接口和多对多直接关系：共性靠同名字段对齐；多对多必须建关联对象类型（如 `order_product`），关联对象同样要有标识键。

## 建模方法

### 对象边界

三问全过才建：

1. **是现实里的一个东西或一件事？** 业务专家能指着说「这是一个 X」（订单、设备、航班）。存在于数据里而不是现实里的（一张表、一次快照、一个指标）不是。
2. **能指到「这一个」？** 有稳定唯一的标识值。
3. **粒度是「一个当前状态」？** 不是一批、也不是一段历史。

**实体还是事件**：去掉所有时间戳，还剩一个能持续存在、能被反复指认的对象 → 实体（客户、设备、合同）；什么都剩不下、只剩「某件事发生了一次」→ 事件（巡检、告警、航班起降）。事件同样要建对象时，必须有稳定单号；没有单号就在来源侧把身份列（类型 + 主体 + 时间 + 序号）压成一个单列，且绝不把状态列压进主键，否则同一事件会算出不同身份。

- 一个对象类型对应一类有独立生命周期、能被单独引用与查询的业务实体（订单、客户、产品）。
- 值是文字、枚举、数值、时间的做属性；只有本身有标识、有属性、能独立被关联的才拆成对象。
- 明细行有业务身份（行号或业务单号）时建对象，否则并入主对象属性。

### 标识键

- **主键唯一**：一个对象类型必须且只能有一个标识属性，不支持联合主键。
- 四条硬要求，缺一不可：**唯一**（一值一对象）、**稳定**（身份确定后不改）、**确定性**（每次构建算出同一个值）、**不可复用**（旧值不回收）。
- 取法顺序：源里已有自然单列（业务编号、事件号）直接用；只有联合唯一时，先在视图或管道里把身份列压成一个单列（hash 或带长度前缀的规范化拼接），并保证它是来源里真实存在的列；压不出稳定唯一键就不建对象类型，不要用 `ROW_NUMBER()` 临时补。
- 不用可变属性（手机号、邮箱、状态）作标识，也不用 Decimal 或派生属性作标识；`Date`/`DateTime` 可用但不建议，改用 `String` 存规范化的时间。
- 代理键与业务键并存时，用业务键作标识，代理键作普通属性，避免跨环境不一致。

### 关系

- 先定方向与基数：多条明细指向一个主对象用 `many_to_one`；两侧都可能多条说明应建关联对象。
- `to_columns` 只能写对方唯一的标识属性，因此恰好 1 列；`from_columns` 写本侧的对应属性，与 `to_columns` 等长。
- 只建业务上会走的关系，不为穷举外键建关系；关联对象本身也要参与建模。

### 派生与存储

- 能由当前行算出的（金额 = 单价 × 数量、日期截断）用 `derivation.expression`，不重复落存储属性。
- 需要跨对象聚合、需要回写、需要在物理层索引查询的，落成存储属性，由物理映射提供。
- 派生属性不能作标识键、标题，也不能是枚举属性。

### 演进

- 以加为主：新增属性直接加；要改语义时新增属性并在 `description` 标注替代关系，不直接改名。
- 拆对象属破坏性变更：先新增对象与新关系，等看板、问数口径切换后再下线旧对象。
- 对象名与关系名在本体内唯一；跨本体可同名，导入按本体整体匹配与覆盖。

### 命名

- 对象类型用**单数、具体的业务名词**：`patient`、`work_order`、`flight_segment`，业务专家一眼能认。
- 不要用 `data`、`item`、`record` 这类泛化词，也不要把表名、源系统名塞进名字。
- 关系名用「主对象_动词_从对象」（如 `order_of_customer`），并同时写两端展示名与动词。

## 建模规则

| 业务概念 | 表达 | 说明 |
|---|---|---|
| 对象类型 | 一个对象文件 | 名字用英文小写下划线，中文名放 `display_name` |
| 属性 | `properties[]` | 只写业务属性名，不把物理列名当属性 API 名 |
| 派生属性 | `derivation.expression` | 只用当前行表达式，不写 SQL、不做关系聚合 |
| 标识键 | `identifier_properties` | 单个业务唯一键；不支持联合主键，多列唯一需先在来源侧压成单列 |
| 标题 | `title_property` | 前端展示用，通常是业务编码或名称 |
| 关系 | 主文件 `relations[]` | 两端用 `object_type_name`；多对多必须建关联对象类型，不要硬写一条关系 |
| 基数 | `multiplicity` | 默认 `many_to_one`；一对一用 `one_to_one` 且两侧列等长 |

建模前先确认三件事，缺失时只提一个最关键的问题，不要自行编造：

- 域内有哪些对象类型，各自靠什么唯一标识；
- 对象之间有哪些关系，方向与基数是什么；
- 每个对象有哪些关键属性、展示标题用哪个属性。

## 硬约束

- `ref` 只能写 bundle 内相对路径（如 `objects/sales_order.yaml`），禁止 `..`、绝对路径、反斜杠、空段；被引用文件必须一起交付。
- 一个对象只能被一个文件定义；对象名、关系名在本体内唯一。
- `identifier_properties` 必须且只能有一个属性：主键唯一，不支持联合主键；多列唯一需先在来源侧压成单列。
- 关系两端必须在同一 bundle 内定义；`from_columns` 与 `to_columns` 等长。
- 建模文件不写 `datasource_group_name`、`physical_source`、`physical_column`、`write_mode`，写了会被契约按「字段已移除」拒绝。
- 更新已有对象时属性必须全量给出，只写改动项会被判为阻断。
- 限额：对象 ≤200、关系 ≤500、每对象属性 ≤500；主文件 ≤2,000,000 字符，单个对象文件 ≤2,000,000 字符，合计 ≤10,000,000 字符。
- 所有文件必须是合法 YAML，不允许重复键；缩进用 2 空格，不用 Tab。
- 校验工具按 `bundle_dir` 读文件：只接受 `/mnt/user-data/outputs/` 或 `/mnt/user-data/workspace/` 下的目录，
  不允许 `..`、绝对路径、反斜杠；文件必须先落盘再校验，参数里不放文件正文。

## 工作流程

1. 读取输入：用户业务描述、既有 bundle（`file_read`）或项目资料；不要为了凑物理映射去猜库表。
2. 先给出对象清单与关系清单确认一版；用户已要求直接产出时跳过确认。
3. 在 `workspace/<本体目录>_<YYYYMMDD>[_<HHmmss>]/` 下先写 `main.yaml`（定对象清单与关系），再逐个写 `objects/*.yaml`。
4. 业务自检（在调用契约校验之前先过一遍）：
   1. 每个对象类型都能一句话说清「它代表现实中的哪一个东西」；
   2. 没有任何对象类型只是因为「有一张表」而存在；
   3. 同一实体在多个系统有数据时，已合并而不是拆成多个类型；
   4. 每个主键都回答过「这个值业务上会不会变」，答案是不会；
   5. 没有任何对象类型靠行号、时间戳或随机值当主键，且每个对象恰好一个标识属性；
   6. 关联表、汇总表没有被建成对象类型；宽表已明确拆成几个类型；
   7. 无解的表已标注「暂不建对象类型」及原因，没有硬凑标识。
5. 契约自检：文件全部落盘后，调用本体建模 MCP 工具 `mcp_ontology_modeling_validate_bundle`，
   只传一个参数 `bundle_dir`——建模包目录的虚拟路径（如 `/mnt/user-data/workspace/order-ontology_202612122305`）；
   工具自己读取目录内的 `main.yaml` 与各 `objects/*.yaml`，**不要把文件正文放进参数**。
   `valid` 为 `false` 时按 `errors` 修正文件后重新校验，不要跳过或用人工目测替代。
   该工具只校验业务模型契约，不连数据源；物理映射是否配置属于平台对象编辑，不在建模文件范围内。
6. 校验通过后按同一份内容写一份到交付目录 `outputs/[<场景>/]<本体目录>_<YYYYMMDD>[_<HHmmss>]/`，再 `present_artifacts`
   展示 `main.yaml` 与对象文件，回复交付说明（说明里给交付目录路径，并提示导入后单独配置物理映射）。

## 业务反模式

| 现象 | 处置 |
|---|---|
| 每张表都建成一个对象类型 | 先归并到业务实体，一张表可能只是某个实体的一个来源 |
| 宽表所有列塞一个类型 | 拆成多个对象类型 |
| 同一实体按来源系统/部门拆多个 | 合成一个，靠视图合并 |
| 中间表、关联表 | 多对多建关联对象类型（关联对象同样要有标识键），不要硬写一条关系 |
| 计数、汇总、比率 | 不建对象，用派生属性或管道预计算 |
| 有 `version` / `is_current` 区分副本 | 单对象 + 历史对象或时间序列 |
| 主键用姓名、手机号（可变、易重复、含 PII） | 换键 |
| 主键用自增行号、随机值、状态列 | 必须换，身份会漂移 |
| 主键用 Decimal、派生属性，或试图用多列联合主键 | 必须换，平台与契约都会拒 |
| 主键是 `Date` / `DateTime` | 不建议，改用 `String` 存规范化的时间 |

## 常见错误

- 把属性和关系都塞进主文件，用户无法按对象增量维护。
- `ref` 写成绝对路径或 `../`，导入时被拒绝。
- 对象文件里漏了 `object` 键，被当成主文件解析。
- 标识键用了派生属性、Decimal 属性，或写了多个标识属性（不支持联合主键）。
- 关系引用了一个没有在 bundle 里定义的对象。
- 在建模文件里写 `datasource_group_name` / `physical_source` / `physical_column` / `write_mode`，被契约判为「字段已移除」。
- 只写改动的属性去更新既有对象，被当作缺属性阻断。

## 参考

- bundle 完整字段契约与模板：`references/modeling-bundle-conventions.md`
- 契约校验工具：MCP `mcp_ontology_modeling_validate_bundle`（`/mcp/ontology-modeling`，入参只有 `bundle_dir`：
  建模包目录的 `/mnt/user-data/outputs/...` 或 `/mnt/user-data/workspace/...` 虚拟路径，工具自己读文件；返回
  `valid` / `errors` / `summary` / `digest`）
- 示例 bundle：`assets/example-orders/main.yaml`、`assets/example-orders/objects/*.yaml`
