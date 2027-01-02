# ontology

本体服务层：智能问数的语义资产导航层，对齐 Palantir Foundry 本体（Object / Property / Link Type 三等实体）。

从数据源接入、元数据同步、物理表/View 到本体查询和退出的完整生命周期统一维护在
[《系统内核链路手册》§7](../../../../../系统内核链路手册.md#7-数据资产与本体生命周期)。本 README 只描述本体服务层职责和实现边界。

## 职责与边界

- **本体**（`chat_data_onto`）：本体实体（对位 Palantir 一个 ontology），纯语义容器**不绑数据源组**，对齐 Palantir「本体不绑存储」；删除为软删，挂有活跃对象类型时拒绝。2026-10-20 由「领域」更名而来（原 `chat_data_ontology_domain`），同日解耦组绑定（`group_id` 列废弃）。
- **对象类型**（`chat_data_onto_object_type`）：业务实体类型，API 名在本体内唯一、创建后不可改（跨本体允许同名，2026-12-12 起）；状态机 `draft → experimental → certified`，`deprecated` 为终态（附原因/期限/替代对象类型，不可逆）。软删同名重建视为新建：复活时状态重置为 `draft` 并清空废弃三元数据。
- **属性**（`chat_data_onto_property`）：一等实体。主键 = `is_identifier` 属性组合（业务主键，禁自增行号），标题键 = `is_title` 属性；值类型为内建 6 种或 `enum`。枚举值、单位、存储格式不在本体维护第二份，物化时从映射物理列的数据字典继承；历史 `enum_ref` 仅兼容读取。
- **关系类型**（`chat_data_onto_relation_type`）：`relation_kind` 区分 `foreign_key` 与 `backing_object`。Foreign key 关系基数仅 `many_to_one`/`one_to_one`，目标侧关联列必须引用对方标识属性（FK→PK 红线）；Backing object 关系由对象支撑和两条从对象支撑指向端点的 `many_to_one` 前置关系定义，使用 `many_to_many`，不能提交直接关联列。状态随参与对象类型级联（降级自动、升级手动）。

## 数据源绑定（物理表/View，2026-11-30）

对象类型直接绑定数据源组内的真实物理表或 View，不再经过 Dataset：

- 绑定 = `datasource_group_id + physical_table + source_kind + column_mappings {属性API名: 物理列名}`；
- `source_kind` 只来自数据源元数据 `table_type`，不从表名推断；
- 一个对象类型一条活跃绑定；多成员数据源组默认成员表结构一致，建模与查询元数据只读取代表成员；
- 对象身份 = `member_datasource_id:object_type:local_key`（不同 member 同主键不是同一对象）；
- certified 前置：至少一个标识属性，source binding 的 `column_mappings` 必须覆盖全部标识属性；
- **一源一对象类型**：同一数据源组的同一张物理表或 View 只能被一个活跃对象类型绑定；
- **同一本体单一数据源组**：同一本体下所有对象类型的 source binding 必须使用同一个数据源组（由既有绑定反推，不新增关联表）；历史混合组数据允许旧对象未改绑继续编辑，但新增或改绑到其他组会被拒绝；
- View 是最终查询落点，不展开底层表；复杂 JOIN、UNION、类型转换放到 View 中维护。

## 本体建模文件导入（2026-12-12）

本体建模交换文件只包含业务本体，不直接写平台 ID 或凭据。文件使用
`format: chatdata.ontology-modeling`、`schema_version: 1`，只用本体 API 名、对象、属性与关系
描述业务语义。文件不保存数据源组、物理表、物理列、成员、连接信息或凭据。

- 建模与映射分开：导入只写本体、对象类型与关系类型，不解析数据源组、不校验物理表/物理列、
  不写 source binding；数据源组、物理表与列映射统一在后台对象编辑中配置；
- 契约不接受 `datasource_group_name` / `physical_source` / `physical_column`：命中时按
  「字段已移除」报错（同一机制也拒绝 `import_mode` / `action`）；
- 仍需校验的语义：属性与标识键完整性、全局枚举 `enum_ref` 是否存在、派生表达式结构与属性引用、
  关系两端列是否可用、更新不允许静默删除既有属性、certified 对象的标识/标题不能通过导入变更；
- 管理端入口：`POST /admin/meta/ontology/modeling/preview-zip` 与 `.../apply-zip`；
- preview 严格拒绝未知字段、重复 YAML 键和关系端点错误，不连数据源、不校验任何物理来源；
- 摘要锁定完整文件语义（文档摘要 + 本体动作 + 对象/关系计划）；apply 必须回传该摘要，文件或
  阻断状态变化会拒绝应用；
- apply 在一个事务内复用 `OntologyService` 写本体、对象类型与关系类型，任一写入或回读失败整体回滚；
- 导入模式按本体整体决定：本体不存在则整包新建，本体已存在则整包覆盖更新（对象类型与关系类型按
  库里是否已存在自然转为新建/更新）；建模文件不声明处置方式，更新不允许静默删除既有属性；
- YAML 不重复维护数据字典、枚举和单位，运行时继续继承物理列全局数据字典；
- 关系支持 `relation_kind: foreign_key`（默认，须填 `from_columns`/`to_columns` 且基数非 `many_to_many`）与
  `relation_kind: backing_object`（`multiplicity` 缺省补 `many_to_many`、不可填关联列，必填
  `backing_object_type_name` / `left_to_backing_link_type_name` / `backing_to_right_link_type_name`；
  前置关系若在文件内定义必须是 `foreign_key`，也可引用平台已有前置关系）。apply 时稳定排序先写
  Foreign key 再写 Backing object，保证新建前置关系先于引用它的 backing 关系落库。

### 细粒度 bundle（主文件 + 每对象一个文件）

领域对象多时必须拆分成 bundle：主文件统筹本体元数据、对象清单（`objects[].ref`）与全部关系，
每个对象一个 `format: chatdata.ontology-object` 文件（`schema_version: 1` + `object`），完整定义基本信息、
属性与标识键。

- 一个对象只能由一个文件定义；`ref` 只接受 bundle 内相对路径（禁 `..`、绝对路径、反斜杠、空段），
  被引用文件必须随同一请求提交，否则 preview 直接报「对象文件未提交」；
- 合并后再整体校验：对象名/关系名在本体内唯一、关系两端必须在同一 bundle 内；
- 导入只接受 zip：`preview-zip` / `apply-zip` 接收压缩包，包内恰好一个主文件
  （`format: chatdata.ontology-modeling`），其余 YAML 必须是对象文件（`format: chatdata.ontology-object`），
  无法识别的 YAML 直接拒绝；
- 限制：压缩包 ≤20MB、单 YAML ≤2,000,000 字符、合计 ≤10,000,000 字符、条目数 ≤250；
- 解压后剥掉公共根目录，按 `objects[].ref` 相对路径匹配，缺失或同名歧义即报错；
- 摘要锁定口径不变：预览后更换压缩包必须重新预览；
- 前端导入弹窗只接收 `.zip`，前端仅做后缀与体积拦截，格式校验全部在服务端。

## 查询能力路由（语义 / 本体二选一，2026-10-23）

**唯一选择入口**：`query_mode.py`（`resolve_query_mode_async` / `current_query_mode`）。
提示词、工具注册、目录物化、上下文预算全部读取它的结论，不允许各消费方自行探测目录或
写第二份选择逻辑。

- **判断范围 = 当前数据源组**（会话绑定的 `datasource_id`）。
- **有本体**：该数据源组内至少存在一个 `certified`/`experimental` 活跃对象类型，且对象类型
  已配置指向该组真实表/View 的 source binding（对象查询可用）。
- **无本体**：对象类型为空、没有 source binding、只绑其它数据源组、或探测失败 → 保持原语义链路。
- 部署模式 `CHAT_DATA_QUERY_MODE` 只接受 `semantic` / `ontology`（缺省或非法值按
  `semantic` 降级）。`ontology` 允许按数据源组探测并进入本体模式；没有可用本体时仍走
  语义链路。判定结果按数据源组做短 TTL 缓存（5s），管理端改动最迟 TTL 后生效。
- 模式发布经 ContextVar（一次 run 有效），由 `prematerialize_enabled_semantic_models` 在
  agent 装配前发布；未发布（历史回放/直连装配）按语义模式处理。

消费口径：

| 模块 | 有本体 | 无本体 |
|---|---|---|
| 目录物化 | 只写 `_catalog.yaml` + `objects/*.yaml` + `tables/*.yaml`，清空语义模型快照 | 只写 `_semantic_catalog.yaml` + 模型 YAML，清空本体文件 |
| 工具注册 | 只暴露 `ontology_query`（读） | 只暴露 `semantic_query_tool`（语义查询） |
| 系统提示词 | `ONTOLOGY_WORKFLOW_BLOCK` + 本体环境/技能/错误处理段 | 原语义提示词与 `semantic-query` 技能链路 |
| 回退 | **禁止**回退语义查询/语义 DSL；`ontology_query(operation=object_sql)` 的只读 SQL 是本体内的显式逃生通道 | 不出现本体目录与本体工具 |

## 只读查询 MCP 链路（2026-12-05）

本体模式下的查询工具走独立 MCP，对象发现默认由 MCP 数据库目录工具负责，项目文件可选：

```text
Agent -> plugins/ontology-query 技能
      -> mcp_ontology_datasource（不传参只列数据源组、不加载成员；传 datasource_id 才返回该组成员与 query_context）
      -> mcp_ontology_catalog(operation=list_object_types | describe_object_type | list_relations)
         （主进程内置 MCP /ontology/{ontology_name}/mcp）
         （项目提供 _catalog.yaml/object_types/tables/relation_types.yaml 时也可辅助读取）
      -> query_dsl / object_detail / query_sql
      -> apps/ontology_app/mcp/tools.py
      -> services/ontology/query_actions.py
```

- 参数契约在 `query_models.py`（operation + params，`operation="help"` 现算字段上限）；
- 分派在 `query_actions.py`：object_detail / object_dsl / targets / help；对象目录、对象结构与关系清单由
  `mcp/tools.py` 的 `mcp_ontology_catalog`（`list_object_types` / `describe_object_type` /
  `list_relations`）从数据库活跃本体读取；
- 对象视图无法覆盖时，本体 MCP 另有 `query_sql` 工具，经本地 `services/query/execution.py` 的 `execute_readonly_sql` 执行单条只读 SQL，
  成员范围同样收敛到当前用户授权集合；
- `object_dsl` 明细与聚合分别返回 `query_mode=ontology_find_objects` /
  `ontology_aggregate_objects`，由 Query MCP 包装成统一 `query_result` 信封；
- `targets` 复用 `services/query/access.py` 的 `list_execution_targets`，成员范围最终由数据源组授权决定；
- 显式只读 action 不依赖部署级 `CHAT_DATA_QUERY_MODE`，按数据源组是否有活跃本体对象类型工作；
  未命中时返回“对象类型不存在”等业务错误，不回退语义查询；
- 对象类型/属性/关系/表结构以当前数据源组的数据库活跃本体目录为准；项目本体文件（若存在）作为辅助导航信息。

## 三层计算边界（2026-11-27）

计算能力按职责拆成三层，禁止用派生属性承载关系聚合，避免关系口径在属性与查询 DSL 两处漂移：

| 层 | 位置 | 负责 | 不负责 |
|---|---|---|---|
| 表达式派生属性 | 对象属性 `derivation.kind="expression"` | 当前对象这一行的 `CASE WHEN`、算术、字符串、日期、`CAST`、`COALESCE` 等标量计算 | 关系遍历、聚合、窗口、子查询、跨对象字段 |
| 关系聚合 | `object_dsl.aggregate.metrics[].relation_type_name` | 对关联对象集合做 `count` / `count_distinct` / `sum` / `min` / `max` | 需要统一口径、时间窗口、复用和治理的业务指标 |
| Metric | 指标语义层 | 需要统一口径、时间窗口、复用和治理的聚合/复合指标 | 单对象行内字段加工 |

### 表达式派生属性

定义存 `chat_data_onto_property.derivation_json`，查询时计算、只读、不落存储：

```json
{
  "kind": "expression",
  "expression": "CASE WHEN amount IS NULL THEN 0 ELSE amount END"
}
```

- 只能引用同一对象内的普通存储属性，不能引用其他派生属性；
- 调用方声明内建值类型，不能使用 `enum`；禁主键、标题、`render_hints` 和 source binding 物理列映射；
- 物理来源绑定后立即校验表达式能否按 `column_mappings` 编译，未绑定字段直接拒绝；
- 详情/列表 SELECT 直接计算表达式；`object_sql` 中派生属性没有物理列，不能直接当列引用；
- 自关联、关系字段、聚合、窗口、子查询和写操作均拒绝。

### 关系聚合

关系聚合是查询期 DSL，不新增或修改对象属性：

```json
{
  "operation": "count",
  "relation_type_name": "order_belongs_to_customer",
  "alias": "order_count"
}
```

- Foreign key 关系聚合要求对象类型为关系 **to 侧**（被外键引用侧），沿关系聚合 from 侧关联对象；Backing object 关系可从任意端点聚合经对象支撑关联的对端对象；
- 关系 `count` 不带 `property`；`count_distinct` / `sum` / `min` / `max` 必须带对端 `property`；
- 关系 `avg` 暂不支持，需要统一口径时改用 Metric；
- 复用预聚合 LEFT JOIN，不另开第二条取数链路；结果字段默认 `{operation}_{relation_type_name}`，可用 `alias` 覆盖；
- 多机构仍按现有 `results[]` 协议逐 member 返回。

### Metric

需要统一命名、时间窗口、复用、治理或跨对象复合的口径放指标语义层，不要新增成关系派生属性。指标与本体对象通过维度值/对象键关联，查询时先走指标层，再按对象键下钻。

### 旧关系型派生兼容

历史 `aggregate` / `select` 定义仍可读取、执行和触发依赖保护，但已停止新增和修改。
新建或修改旧结构会提示改用 `object_dsl.aggregate.metrics[].relation_type_name`。

## 指标关联已下线（2026-10-24）

对象运行时不再消费语义指标：对象详情、本体目录、`ontology_query`
均已移除对象指标入口，`chat_data_dataset_semantic_link` 表与对象指标管理 API 已删除。
普通关系统计走 `object_dsl.aggregate.metrics.relation_type_name`；命名指标留在语义层，
只服务语义模式。

## 治理门禁与不变量

- 写方法统一用 `transaction_scope` 编排事务（DAO 经 ContextVar 复用同一会话），删除/状态迁移等多步写整体回滚，不产生半成功数据。
- 破坏性变更（source binding 变更、主键/标题键变更、关系类型连接对象类型/关联列/基数变更、certified 对象类型降级到 experimental/draft）需 `confirm_destructive=true`；certified→deprecated 不在此列。
- certified 冻结：主键、标题键、既有属性禁删；certified 对象类型禁止删除（只能 deprecated）。
- 升级 certified 前置：至少一个标识属性；**source binding 必须非空且覆盖全部标识属性**。
- 对象类型编辑守护：删除/改名属性、变更主键时，若会让既有关系类型的 `from_columns`/`to_columns` 悬空则直接拒绝。
- 关系类型状态：新建与软删复活一律按参与对象类型状态取较低者（Foreign key 为两端，Backing object 还包括对象支撑）；活跃编辑只降不升（`min(旧状态, 派生状态)`）。手动迁移端点 `POST .../relation-types/{name}/status` 的上限 = 参与对象类型与 Backing 前置关系状态的较低者（`bound` 计算纳入前置关系状态），deprecated 仅随对象类型级联不可手动迁移；被活跃 Backing object 关系引用的前置关系禁止手动降级为 `draft`（对象废弃级联不受影响）。
- 同名活跃对象类型/关系类型/本体再次创建且未带 `allow_overwrite` → 40073；状态违规 → 40074。
- 废弃对象类型只接受状态与可选 `successor_object_type_name`（必须存在且非自身），不再要求废弃原因或删除期限；本体 API 名限 64 字符（落库列宽）。
- Foreign key 关系 `from_columns` 必须引用 from 对象类型已定义属性；`to_columns` 必须引用 to 对象类型标识属性；`one_to_one` 两侧都要求引用标识属性（from 侧以标识属性保证唯一性）。Backing object 关系不直接存关联列，必须引用对象支撑及两条合法的既有单列关联（`from_columns`/`to_columns` 各 1 列）Foreign key 前置关系；被活跃 Backing object 关系引用的前置关系不能删除、变更结构或降级为 `draft`；作为对象支撑（`backing_object_type_id`）被活跃 Backing object 关系引用的对象类型禁止删除（提示先删除依赖关系）；关系型派生属性（`kind: relation`）不支持挂在 Backing object 关系上，会明确报错提示改用关系聚合指标。
- 一致性巡检覆盖物理来源存在性、table/view 类型、属性列映射、属性与物理列类型、关系列和跨数据源关系，详见 `ontology_consistency.py`。

## 关系查询（2026-11-27 收口：无图引擎）

- 关系一律走对象投影的一跳 links：`get_object` 返回对端引用（身份/标题），`search_around` 返回物理连接列与对端导航；
- `object_detail.links_meta` 返回当前对象参与关系总数、关系展开上限和每条关系的 `has_more`；截断同时写入 `warnings`，调用方不得把部分结果当全量；
- 多跳链路由智能体拆成多轮一跳推进，没有图存储、没有 1~3 跳遍历、没有路径查询；
- Nebula 图查询层（10-24 PoC）已下线：契约保留在设计文档 `docs/ontology-graph-layer-design.md`，代码与同步表均已删除。

## 代码边界（2026-10-24 治理）

- `object_query_builder.py`：对象投影的纯 SQL 构造层（映射/过滤/排序/分页/聚合/关联键查询），不触库、不组装对象；
- `object_projection.py`：投影服务层，负责数据源上下文、执行、关系/派生值组装与对外 API；
- `object_backing_query.py`：Backing object 关系查询的元数据解析（把关系拆成当前端点、对象支撑与对端端点的三段映射）与纯 SQL 构造函数（link / 关系聚合查询 SQL，供 `object_projection.py` 复用，不反向 import 投影服务）；
- `object_errors.py`：投影错误类型，供构造层与服务层共用；
- `query_mode.QueryModeDecision.degraded_reason`：探测异常时保留真实原因（`is_degraded`），禁止只返回 `probe_failed` 后静默降级。
- `object_projection` 的 `semantic_config_id` 仅为旧客户端兼容参数，物理表/View source binding 是唯一取数路径；
  底层 API 的旧 `filters` 兼容不入工具契约，`agent/tools/ontology_query_tool.py` 新代码只接受 `dsl.where`。

## 对象实例只读投影（MVP，2026-10-22）

在对象存储之前先提供“数据库查询 → 代码组装对象”的只读投影，验证对象契约：

- 接口：`GET /admin/meta/ontology/object-types/{object_type_name}/objects/read?object_key=...`；
- 数据来源：对象类型 source binding 的物理表/View 与属性列映射（`member_datasource_ids` 定位 member）；
- 约束：单对象类型、单 source binding、单标识属性，属性必须同表；对象一跳 links（外键型或 Backing object 型，单关系最多 20 条）；
- 返回复合 `object_key = member_datasource_id:object_type:local_key`；
- Link 对齐 Palantir：关系类型双向，当前对象既可作 from 也可作 to；对象投影的一跳 links 与关系聚合支持 foreign key → primary key 型及 Backing object 型（当前端点 → 对象支撑 → 对端对象），dataset-backed many-to-many / join table 暂不支持；
- Backing object 关系查询只返回对端对象（links 引用或关系聚合指标）；对象支撑的属性仍属于对象支撑对象类型，不合并进端点 link；关系聚合面向关联对象集合按对端对象去重后计算，`count_distinct` 统计对端属性去重值；
- 安全：表/列只来自 source binding，值参数化转义，必须复用数据源组成员授权；对象 DSL 路径不执行任意 SQL（只读原生 SQL 走 `object_sql` 的统一守卫通道）；
- 不落对象存储、不做写入；后续多列关联、对象存储/图数据库只替换 `object_projection.py` 的实现。对象类型主键唯一，只允许一个标识属性，不支持联合主键。

## 消费链路（已实现）

认证/实验态对象类型随 run 启动预物化写入 `.system/semantic/` 下的**本体文件集**（只读），
与语义资产目录严格二选一（选择逻辑见 `query_mode.py`）：

- **多文件结构**：`_catalog.yaml` 是全量轻量根索引（对象名/展示名/状态/绑定物理来源 +
  `file` 详情引用 + `tables` 全部物理表/View 摘要/用途/详情引用 + `relation_types`）；
  索引使用分层 block YAML，`comment` 使用字面量块，便于源码阅读与 `file_read` 分页定位。
  `objects/<对象名>.yaml` 按 `properties` → `source_tables` 存对象详情；
  `source_tables[]` 只保存物理表/View 名、来源类型和 `tables/<table>.yaml` 文件引用，不复制物理字段。
  `tables/<table>.yaml` 是当前数据源组全部物理表/View 的唯一字段详情，无论是否绑定对象类型。
  `properties[].source` 是属性→物理列映射；`properties[].dictionary` 是从该物理列数据字典继承的
  只读快照（`enum_ref` / 已解析 `enum_values` / `unit` / `storage_format`）。全局枚举通过
  `services/meta/global_enum_service.py` 的 `resolve_column_dicts_async` 统一解析，SQL 过滤必须使用
  `enum_values[].value`，不能使用展示标签 `label`。派生属性和未映射属性不继承字典。
  管理端对象类型详情接口同样返回 `properties[].dictionary`；只在 source binding
  指向当前数据源组和物理表时注入。同时返回
  `properties[].dictionary_source = {datasource_id, table, column}`，供管理端直接打开物理列字典。
  `tables/*.yaml` 的 `table` 是查询落点（数据库表或 View）；`fields[]` 是该来源的输出列，
  每项一行，包含 `column`/`physical_type`/`semantic_type` 及可选 `nullable`/`description`。
  source metadata 来自数据源组缓存；对象绑定 View 时直接查询 View，
  不展开或替换为 View 下面的来源原始表。fields 是该查询落点的输出列，包含未映射到对象属性的列，
  可直接用于 join、union 与只读原生 SQL。
  索引和 table 文件都用 `bound_object_types` 标明物理表/View 被哪些对象类型引用；空列表表示未绑定对象。
  属性顶层 `type` 是本体内建语义类型，`fields[].physical_type` / `source.type` 是物理类型，两者不做映射。
  属性映射以 `properties[].source` 为准，完整表列只以 `tables/*.yaml` 为准。成员数据源不重复落盘，统一通过
  `ontology_query(operation="targets")` 实时获取。
  根索引与子目录同放 `semantic/`，与语义模型快照 `{模型名}__{id后缀}.yaml` 不重名；
  预物化递归清理（`max_depth=2`），可在模式切换时清掉旧的本体/语义 YAML，无残留。
- **关系类型列翻译**：`from_columns`/`to_columns` 经两端对象类型 source binding 翻译成物理列；
  任一级未解析时 `unresolved: true`，模型必须回读两端对象详情的 `properties[].source` 与
  `source_tables[].file` 指向的 table 详情确认后再 join。
- **统一物理表目录**：全部物理表/View 都落 `tables/`，对象只引用 table 文件。join 必须从两端 table
  文件核对字段与类型；union 必须逐列保证各分支字段数量、顺序与类型兼容，禁止按位置盲合。
  对象详情中的短属性尽量使用 YAML flow style 单行表达，超长记录回退多行，避免 `file_read` 单行截断。
- **状态过滤**：只注入 `certified`/`experimental` 对象类型与关系类型；`draft`/`deprecated`
  不进目录；软删对象类型/关系类型不注入；域过滤按 source binding 的数据源组。
- **刷新与失效**：每次 run 启动预物化时重渲染目录；领域 bundle 短 TTL 缓存；模式切换时清理
  另一模式的目录与快照，避免读到上一轮陈旧文件。
- **模式与降级**：`CHAT_DATA_QUERY_MODE=semantic|ontology` 控制本体链路；目录物化失败
  只告警，不阻塞会话启动；本体模式下语义模型目录不注入。
- **工具入口**：`agent/tools/ontology_query_tool.py` 的 `ontology_query`（对象查询/关系导航），
  在 `ontology` 模式下自动开放导航和对象读取；工具的参数契约通过
  `operation="help"` 从 operation 模型现算，不维护手写参数表。
- **入口授权**：建会话与每轮 completion 绑定数据源组前，复用数据源机构授权口径校验（403 拒绝），
  避免无权用户把该组本体目录物化进自己的工作区。
- 已知限制（后续演进）：索引全量但对象详情按需精读（多一次 `file_read`）；对象查询 MVP
  可多 member（`results[]` 按机构返回）；对象存储/图查询尚未落地。

### 与 Palantir 官方 reference 的差异（2026-11-27 收敛）

参考 [Derived properties](https://www.palantir.com/docs/foundry/ontology/derived-properties/) 与
[Derived properties reference](https://www.palantir.com/docs/foundry/ontology/derived-properties-reference/)：

- 已对齐：查询时计算、不落存储、只读；主键/标题键/关系列/物理映射禁用；
- 表达式派生只做当前对象行内标量计算，明细查询默认返回且不生成 JOIN；
- 关系遍历与聚合走 `object_dsl.aggregate.metrics`；
- 旧 `aggregate` / `select` 仅保留历史数据读取兼容：过滤/排序引用时才编译，结果返回须用
  `include_derived_properties` 显式点名；新入口已封闭；
- 未实现：跨关系窗口指标、collect list/set、approximate percentile；复杂治理口径由 Metric 承担。

## 对象查询 where 过滤树（2026-10-24）

对象查询与聚合共用官方风格过滤树 `where`。底层投影 API 仍兼容旧 `filters`，但
`ontology_query(operation="object_dsl")` 的工具契约不再暴露 `filters`：

```text
组：and / or / not（<=3 层、<=50 节点）
叶子：eq/ne/contains/gt/gte/lt/lte/in/is_null/is_not_null
```

- API：`OntologyObjectSearchRequest.where`；工具：`ontology_query.dsl.where`；
- 编译：`object_projection._where_condition`；表达式派生编译成当前行标量，旧关系型派生仍按 LEFT JOIN 兼容；
- 注入防护：属性/列白名单、值 `escape_string`，不做任意 SQL 拼接。

## 与官方 Ontology 的概念差异（2026-10-24 审计）

以下是官方有、当前实现未覆盖或做了简化的能力，属于已知边界，不是 bug：

- **多数据源对象类型（MDO）**：官方一个对象类型可挂多个 backing datasource（OSv2）；我们当前只有单物理表/View source binding。官方仍要求单个 datasource 只能支撑一个对象类型，我们的「一源一对象类型」约束与其一致。
- **概念级构件**：Interfaces、Shared Properties、Structs、Time Series Properties 未实现；树中「共享属性/接口/函数」为占位。
- **数值类型**：官方 byte/short/int/long/float/double/decimal 七档；我们只有 Integer/Decimal，缺 Long 与 Float/Double。
- **搜索过滤**：官方支持 prefix/phrase/full-text/geographic/relative date；我们是 keyword LIKE + 比较/isNull/in + and/or/not。
- **派生属性类型映射**：官方 count/count_distinct → Long、avg → Double；我们收窄为 Integer/Decimal（六类型集内合理，但超大整数有 JS Number 精度风险）。
- **派生属性排序护栏**：官方 Workshop 对派生排序限制 200 行；我们的对象查询 limit 上限 100，天然低于该值，但聚合派生排序仍建议加显式上限。
- **状态生命周期**：官方 active/experimental/deprecated/example + 对象类型 promoted；我们是 draft/experimental/certified/deprecated。官方 deprecated 需废弃原因/删除期限/替代资源，我们只保留替代资源（可选），原因与期限已下线。

## 命名空间：对象/关系按本体唯一（2026-12-12）

对象类型名与关系类型名只在**所属本体内**唯一，两个本体可以各有一个 `customer`，互不覆盖。
解析优先级：`object_type_id` > `(ontology_id, name)` > `(name, 数据源组绑定)` > 仅名字（历史兼容）。

- 建模导入：只在本体内认领同名既有对象/关系；导入到新本体时全部按新建处理，不会去改其它本体的认证对象。
- 查询链路（MCP/DSL）：按「对象名 + 调用方数据源组」消歧；同名对象在同一组都有绑定属于数据冲突，直接报错。
- 后台接口：对象/关系的详情、编辑、删除、状态、绑定均支持可选 `ontology_id` 查询参数。

存量库升级（`next_version.md` 只放新环境建表，迁移语句在本节单独执行，**不要整段重跑**）。

先预检，确认现状后再动 DDL：

```sql
-- 旧索引是否还在：MySQL 8.0 不支持 DROP INDEX IF EXISTS，不存在的索引不能直接 DROP
SELECT TABLE_NAME, INDEX_NAME FROM information_schema.STATISTICS
WHERE TABLE_SCHEMA = DATABASE()
  AND INDEX_NAME IN ('uniq_object_type_name', 'uniq_relation_type_name', 'idx_object_type_ontology_id')
GROUP BY TABLE_NAME, INDEX_NAME;

-- 跨本体关系：回填只按 from 侧归属，两端不同本体会被静默归到起点侧，需先人工确认
SELECT r.id, r.relation_type_name, o1.ontology_id AS from_ontology_id, o2.ontology_id AS to_ontology_id
FROM `chat_data_onto_relation_type` r
JOIN `chat_data_onto_object_type` o1 ON o1.id = r.from_object_type_id
JOIN `chat_data_onto_object_type` o2 ON o2.id = r.to_object_type_id
WHERE r.delete_flag = 0 AND o1.ontology_id <> o2.ontology_id;

-- 回填后是否出现同本体重名关系（有结果先改名，再加唯一键）
SELECT ontology_id, relation_type_name, COUNT(*) AS cnt
FROM `chat_data_onto_relation_type`
WHERE delete_flag = 0
GROUP BY ontology_id, relation_type_name HAVING cnt > 1;
```

分四步执行，每步独立提交：

```sql
-- 1) 对象表：旧唯一索引存在时才 DROP（见预检第一条），再单独加新唯一键
ALTER TABLE `chat_data_onto_object_type`
  DROP INDEX `uniq_object_type_name`;

ALTER TABLE `chat_data_onto_object_type`
  ADD UNIQUE KEY `uniq_ontology_object_type` (`ontology_id`, `object_type_name`);

-- 2) 关系表加归属列（列已存在则跳过本步）
ALTER TABLE `chat_data_onto_relation_type`
  ADD COLUMN `ontology_id` bigint(20) DEFAULT NULL COMMENT '所属本体ID（chat_data_onto.id，逻辑关联无外键），NULL=未挂本体' AFTER `id`;

-- 3) 回填（可重复执行）
UPDATE `chat_data_onto_relation_type` r
  JOIN `chat_data_onto_object_type` o ON o.id = r.from_object_type_id
  SET r.ontology_id = o.ontology_id;

-- 4) 关系表换唯一键并补二级索引
ALTER TABLE `chat_data_onto_relation_type`
  DROP INDEX `uniq_relation_type_name`;

ALTER TABLE `chat_data_onto_relation_type`
  ADD UNIQUE KEY `uniq_ontology_relation_type` (`ontology_id`, `relation_type_name`),
  ADD KEY `idx_relation_ontology_id` (`ontology_id`, `delete_flag`);
```

续跑：任一步报错时先重跑预检确认当前状态，只从未完成的那一步继续，不要整段重跑。
历史上部分环境存在 `idx_object_type_ontology_id`，新结构不再需要：若预检显示它仍在，单独执行
`ALTER TABLE chat_data_onto_object_type DROP INDEX idx_object_type_ontology_id;`，不要与唯一键变更合并在同一条 ALTER。

迁移完成后校验：对象/关系表的唯一键都应为 `(ontology_id, name)`，旧索引 `uniq_object_type_name` /
`uniq_relation_type_name` 已不存在；`ontology_id` 为 NULL 的存量对象/关系仍由业务层按名字唯一，
建议上线前把历史对象挂到对应本体。

绑定表升级（一源一对象类型改为「本体内唯一、跨本体可复用同一张表」）：

```sql
-- 预检：回填后是否出现同本体同表的多条活跃绑定（有结果先解绑再继续）
SELECT o.ontology_id, b.datasource_group_id, b.physical_table, b.delete_flag, COUNT(*) AS cnt
FROM `chat_data_onto_source_binding` b
JOIN `chat_data_onto_object_type` o ON o.id = b.object_type_id
GROUP BY o.ontology_id, b.datasource_group_id, b.physical_table, b.delete_flag
HAVING cnt > 1;

-- 1) 绑定表补本体归属列
ALTER TABLE `chat_data_onto_source_binding`
  ADD COLUMN `ontology_id` bigint(20) DEFAULT NULL COMMENT '归属本体ID（一源一对象的唯一性只在本体内生效）' AFTER `object_type_id`;

-- 2) 回填历史绑定的本体归属（可重复执行）
UPDATE `chat_data_onto_source_binding` b
JOIN `chat_data_onto_object_type` o ON o.id = b.object_type_id
SET b.ontology_id = o.ontology_id
WHERE b.ontology_id IS NULL;

-- 3) 唯一键加本体维度：DROP 与 ADD 必须在同一条 ALTER，避免中间态没有唯一键
ALTER TABLE `chat_data_onto_source_binding`
  DROP INDEX `uniq_source_binding_table`,
  ADD UNIQUE KEY `uniq_source_binding_table` (`ontology_id`, `datasource_group_id`, `physical_table`, `delete_flag`);
```

注意：MySQL 唯一键不约束 `NULL`，未挂本体（`ontology_id IS NULL`）的绑定互斥仍由业务层按 `ontology_id IS NULL` 校验。

## 表名与文本字段长度迁移（2026-12-24）

本版本把 5 张本体表统一由 `chat_data_ontology*` 改名为 `chat_data_onto*`，并把指定的文本列收缩为
`varchar(255)`。存量库先执行表改名，再执行上一节「命名空间：对象/关系按本体唯一」的迁移（SQL 已按新表名书写）。

```sql
RENAME TABLE
  `chat_data_ontology` TO `chat_data_onto`,
  `chat_data_ontology_object_type` TO `chat_data_onto_object_type`,
  `chat_data_ontology_property` TO `chat_data_onto_property`,
  `chat_data_ontology_relation_type` TO `chat_data_onto_relation_type`,
  `chat_data_ontology_source_binding` TO `chat_data_onto_source_binding`;
```

该 `RENAME TABLE` 只执行一次；若表名已经是 `chat_data_onto*` 说明已执行，直接跳到下面的长度预检，不要重复改名。

执行长度变更前先确认存量值不超过 255（严格模式下超长会直接导致 ALTER 失败），有结果先按业务确认清理：

```sql
SELECT 'chat_data_project.project_description' AS field, COUNT(*) AS cnt FROM `chat_data_project` WHERE CHAR_LENGTH(project_description) > 255
UNION ALL SELECT 'chat_data_onto.description_text', COUNT(*) FROM `chat_data_onto` WHERE CHAR_LENGTH(description_text) > 255
UNION ALL SELECT 'chat_data_onto_object_type.description_text', COUNT(*) FROM `chat_data_onto_object_type` WHERE CHAR_LENGTH(description_text) > 255
UNION ALL SELECT 'chat_data_onto_property.description_text', COUNT(*) FROM `chat_data_onto_property` WHERE CHAR_LENGTH(description_text) > 255
UNION ALL SELECT 'chat_data_onto_relation_type.description_text', COUNT(*) FROM `chat_data_onto_relation_type` WHERE CHAR_LENGTH(description_text) > 255
UNION ALL SELECT 'chat_data_onto_property.enum_ref', COUNT(*) FROM `chat_data_onto_property` WHERE CHAR_LENGTH(enum_ref) > 255
UNION ALL SELECT 'chat_data_onto_relation_type.from_verbalize', COUNT(*) FROM `chat_data_onto_relation_type` WHERE CHAR_LENGTH(from_verbalize) > 255
UNION ALL SELECT 'chat_data_onto_relation_type.to_verbalize', COUNT(*) FROM `chat_data_onto_relation_type` WHERE CHAR_LENGTH(to_verbalize) > 255
UNION ALL SELECT 'chat_data_onto_source_binding.physical_table', COUNT(*) FROM `chat_data_onto_source_binding` WHERE CHAR_LENGTH(physical_table) > 255
UNION ALL SELECT 'chat_data_subagent_event.last_error', COUNT(*) FROM `chat_data_subagent_event` WHERE CHAR_LENGTH(last_error) > 255;
```

```sql
ALTER TABLE `chat_data_project`
  MODIFY COLUMN `project_description` varchar(255) NOT NULL DEFAULT '' COMMENT '项目说明';

ALTER TABLE `chat_data_onto`
  MODIFY COLUMN `description_text` varchar(255) NOT NULL DEFAULT '' COMMENT '本体描述';

ALTER TABLE `chat_data_onto_object_type`
  MODIFY COLUMN `description_text` varchar(255) NOT NULL DEFAULT '' COMMENT '对象类型描述';

ALTER TABLE `chat_data_onto_property`
  MODIFY COLUMN `description_text` varchar(255) NOT NULL DEFAULT '' COMMENT '属性描述',
  MODIFY COLUMN `enum_ref` varchar(255) NOT NULL DEFAULT '' COMMENT '全局枚举引用，value_type=enum 时非空';

ALTER TABLE `chat_data_onto_relation_type`
  MODIFY COLUMN `from_verbalize` varchar(255) NOT NULL DEFAULT '' COMMENT '正向自然语言模式串',
  MODIFY COLUMN `to_verbalize` varchar(255) NOT NULL DEFAULT '' COMMENT '反向自然语言模式串',
  MODIFY COLUMN `description_text` varchar(255) NOT NULL DEFAULT '' COMMENT '关系类型描述';

ALTER TABLE `chat_data_onto_source_binding`
  MODIFY COLUMN `physical_table` varchar(255) NOT NULL COMMENT '物理表或View名';

ALTER TABLE `chat_data_subagent_event`
  MODIFY COLUMN `last_error` varchar(255) NOT NULL DEFAULT '' COMMENT '最近一次投递错误';
```
