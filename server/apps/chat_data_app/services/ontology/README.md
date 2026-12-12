# ontology

本体服务层：智能问数的语义资产导航层，对齐 Palantir Foundry 本体（Object / Property / Link Type 三等实体）。

从数据源接入、元数据同步、物理表/View 到本体查询、Action 和退出的完整生命周期统一维护在
[《系统内核链路手册》§7](../../../../../系统内核链路手册.md#7-数据资产与本体生命周期)。本 README 只描述本体服务层职责和实现边界。

## 职责与边界

- **本体**（`chat_data_ontology`）：本体实体（对位 Palantir 一个 ontology），纯语义容器**不绑数据源组**，对齐 Palantir「本体不绑存储」；删除为软删，挂有活跃对象类型时拒绝。2026-10-20 由「领域」更名而来（原 `chat_data_ontology_domain`），同日解耦组绑定（`group_id` 列废弃）。
- **对象类型**（`chat_data_ontology_object_type`）：业务实体类型，API 名在本体内唯一、创建后不可改（跨本体允许同名，2026-12-12 起）；状态机 `draft → experimental → certified`，`deprecated` 为终态（附原因/期限/替代对象类型，不可逆）。软删同名重建视为新建：复活时状态重置为 `draft` 并清空废弃三元数据。
- **属性**（`chat_data_ontology_property`）：一等实体。主键 = `is_identifier` 属性组合（业务主键，禁自增行号），标题键 = `is_title` 属性；值类型为内建 6 种或 `enum`。枚举值、单位、存储格式不在本体维护第二份，物化时从映射物理列的数据字典继承；历史 `enum_ref` 仅兼容读取。
- **关系类型**（`chat_data_ontology_relation_type`）：基数仅 `many_to_one`/`one_to_one`（多对多走 junction 对象类型）；目标侧关联列必须引用对方标识属性（FK→PK 红线）；状态随对象类型级联（降级自动、升级手动）。
- **Action Type**（`chat_data_ontology_action_type`）：参数 + `set_property` 编辑契约，experimental/certified 可执行（写属性覆盖层 + 审计，不改源库）。

## 数据源绑定（物理表/View，2026-11-30）

对象类型直接绑定数据源组内的真实物理表或 View，不再经过 Dataset：

- 绑定 = `datasource_group_id + physical_table + source_kind + column_mappings {属性API名: 物理列名}`；
- `source_kind` 只来自数据源元数据 `table_type`，不从表名推断；
- 一个对象类型一条活跃绑定；多成员数据源组默认成员表结构一致，建模与查询元数据只读取代表成员；
- 对象身份 = `member_datasource_id:object_type:local_key`（不同 member 同主键不是同一对象）；
- certified 前置：至少一个标识属性，source binding 的 `column_mappings` 必须覆盖全部标识属性；
- **一源一对象类型**：同一数据源组的同一张物理表或 View 只能被一个活跃对象类型绑定；
- View 是最终查询落点，不展开底层表；复杂 JOIN、UNION、类型转换放到 View 中维护。

## 本体建模文件导入（2026-12-12）

自动建模插件只产出稳定的交换文件，不直接写平台 ID 或凭据。文件使用
`format: chatdata.ontology-modeling`、`schema_version: 1`，只用本体 API 名、对象、属性与关系
描述业务语义。文件不保存数据源组、物理表、物理列、成员、连接信息或凭据。

- 建模与映射分开：导入只写本体、对象类型与关系类型，不解析数据源组、不校验物理表/物理列、
  不写 source binding；数据源组、物理表与列映射统一在后台对象编辑中配置；
- 契约不接受 `datasource_group_name` / `physical_source` / `physical_column` / `write_mode`：命中时按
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
- 多成员组只暴露一个代表物理目标给建模 MCP，member 仅参与运行时执行，不进入建模上下文；
- YAML 不重复维护数据字典、枚举和单位，运行时继续继承物理列全局数据字典。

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
- 前端导入弹窗只接收 `.zip`，前端仅做后缀与体积拦截，格式校验全部在服务端；
- 建模包契约自检走独立 MCP `/mcp/ontology-modeling`（工具 `mcp_ontology_modeling_validate_bundle`，
  入参只有 `bundle_dir`：建模包目录的 `/mnt/user-data/outputs|workspace/...` 虚拟路径，工具在会话工作区内
  自行读文件，不把文件正文放进参数），与导入共用 `parse_modeling_document`；技能不执行本地脚本。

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
| 工具注册 | 只暴露 `ontology_query`（读）与 `ontology_write`（改） | 只暴露 `semantic_query_tool`（语义查询） |
| 系统提示词 | `ONTOLOGY_WORKFLOW_BLOCK` + 本体环境/技能/错误处理段 | 原语义提示词与 `semantic-query` 技能链路 |
| 回退 | **禁止**回退语义查询/语义 DSL；`ontology_query(operation=object_sql)` 的只读 SQL 是本体内的显式逃生通道 | 不出现本体目录与本体工具 |

## 只读查询 MCP 链路（2026-12-05）

本体模式下的查询工具走独立 MCP，对象发现由项目文件负责：

```text
Agent -> 读取项目根下 _catalog.yaml、object_types/、tables/、relation_types.yaml
      -> plugins/ontology-query 技能
      -> mcp_ontology_query_dsl / mcp_ontology_object_detail（主进程内置 MCP /mcp/ontology）
      -> apps/chat_data_app/mcp/tools.py（直调 dispatch）
      -> services/ontology/query_actions.py
```

- 参数契约在 `query_models.py`（operation + params，`operation="help"` 现算字段上限）；
- 分派在 `query_actions.py`：object_detail / object_dsl / targets / help；
  MCP 不注册 `catalog`、`relations` 工具，对象类型、属性与关系只从项目本体文件读取；
- 对象视图无法覆盖时，本体 MCP 另有 `query_sql` 工具，经 `execute_sql` 执行单条只读 SQL，
  成员范围同样收敛到当前用户授权集合；
- `object_dsl` 明细与聚合分别返回 `query_mode=ontology_find_objects` /
  `ontology_aggregate_objects`，由 Query MCP 包装成统一 `query_result` 信封；
- `targets` 复用 `services/query/actions.list_execution_targets`，成员范围最终由数据源组授权决定；
- 显式只读 action 不依赖部署级 `CHAT_DATA_QUERY_MODE`，按数据源组是否有活跃本体对象类型工作；
  未命中时返回“对象类型不存在”等业务错误，不回退语义查询；
- 对象类型/属性/关系/表结构由本体查询项目物化到项目根下的本体文件，MCP 不再返回对象目录与关系清单。

## 三层计算边界（2026-11-27）

计算能力按职责拆成三层，禁止用派生属性承载关系聚合，避免关系口径在属性与查询 DSL 两处漂移：

| 层 | 位置 | 负责 | 不负责 |
|---|---|---|---|
| 表达式派生属性 | 对象属性 `derivation.kind="expression"` | 当前对象这一行的 `CASE WHEN`、算术、字符串、日期、`CAST`、`COALESCE` 等标量计算 | 关系遍历、聚合、窗口、子查询、跨对象字段 |
| 关系聚合 | `object_dsl.aggregate.metrics[].relation_type_name` | 对关联对象集合做 `count` / `count_distinct` / `sum` / `min` / `max` | 需要统一口径、时间窗口、复用和治理的业务指标 |
| Metric | 指标语义层 | 需要统一口径、时间窗口、复用和治理的聚合/复合指标 | 单对象行内字段加工 |

### 表达式派生属性

定义存 `chat_data_ontology_property.derivation_json`，查询时计算、只读、不落存储：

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

- 对象类型须为关系的 **to 侧**（被外键引用侧），沿关系聚合 from 侧关联对象；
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

对象运行时不再消费语义指标：对象详情、本体目录、`ontology_query` / `ontology_write`
均已移除对象指标入口，`chat_data_dataset_semantic_link` 表与对象指标管理 API 已删除。
普通关系统计走 `object_dsl.aggregate.metrics.relation_type_name`；命名指标留在语义层，
只服务语义模式。

## 治理门禁与不变量

- 写方法统一用 `transaction_scope` 编排事务（DAO 经 ContextVar 复用同一会话），删除/状态迁移等多步写整体回滚，不产生半成功数据。
- 破坏性变更（source binding 变更、主键/标题键变更、关系类型连接对象类型/关联列/基数变更、certified 对象类型降级到 experimental/draft）需 `confirm_destructive=true`；certified→deprecated 由必填废弃原因兜底，不在此列。
- certified 冻结：主键组合、标题键、既有属性禁删；certified 对象类型禁止删除（只能 deprecated）。
- 升级 certified 前置：至少一个标识属性；**source binding 必须非空且覆盖全部标识属性**。
- 对象类型编辑守护：删除/改名属性、变更主键组合时，若会让既有关系类型的 `from_columns`/`to_columns` 悬空则直接拒绝。
- 关系类型状态：新建与软删复活一律按两侧对象类型状态取较低者；活跃编辑只降不升（`min(旧状态, 派生状态)`）。手动迁移端点 `POST .../relation-types/{name}/status` 的上限 = 两侧对象类型较低者，deprecated 仅随对象类型级联不可手动迁移。
- 同名活跃对象类型/关系类型/本体再次创建且未带 `allow_overwrite` → 40073；状态违规 → 40074。
- `deprecated_until` 服务层解析为 datetime（接受 `YYYY-MM-DD HH:MM:SS` / `YYYY-MM-DD`），非法值 40072；本体 API 名限 64 字符（落库列宽）。
- 关系类型 `from_columns` 必须引用 from 对象类型已定义属性；`to_columns` 必须引用 to 对象类型标识属性；`one_to_one` 两侧都要求引用标识属性（from 侧以标识属性保证唯一性），多对多走 junction 对象类型。
- 一致性巡检覆盖物理来源存在性、table/view 类型、属性列映射、属性与物理列类型、关系列和跨数据源关系，详见 `ontology_consistency.py`。

## Action Type 定义与执行（2026-10-22，2026-11-04 补 L2.1/L2.2）

对齐 Palantir Action Type 的「参数 + 编辑 + 提交条件」三段结构：

- `chat_data_ontology_action_type`：动作名、目标对象类型、参数定义 JSON、编辑定义 JSON、
  提交条件 JSON、`config_version`（每次更新自增）、生命周期；
- 参数：`{name, type, required, description}`，类型限内建值类型；
- 编辑：三种**互斥**操作，各对应官方一条 Ontology rule（`action-types/rules.md:19-21`）——
  `set_property`（Modify object：值可引用参数/静态值，标识属性与派生属性禁改，要求
  `write_mode=action_writable/action_created`）、`create_object`（Create object：标识属性
  必填，要求 `write_mode=action_created`）、`delete_object`（Delete object：无参数，要求
  非 `read_only`）；不可混合，因为官方禁止修改/删除本次新建的对象（`rules.md:19,54`）；
- 提交条件 `submission_criteria`：`{logic: all|any, conditions[{subject, operator, value,
  failure_message}]}`，主体支持参数与目标对象属性，算子 is/is_not/gt/gte/lt/lte/in/
  includes_any/is_null/is_not_null；不满足即拒绝提交并返回失败文案（对齐
  `action-types/submission-criteria.md:10,18,103`）。不含 user/execution-context 模板
  （无 multipass 身份体系，属已知差异）；
- 接口：`GET/PUT/DELETE /admin/meta/ontology/action-types...`、`POST .../test-run`、
  `POST .../execute`、`GET .../executions`；
- **test run 只算不写**：可选 `object_key`；传了会读对象并返回
  `proposed_changes`（current vs proposed）/ `execution_log`（metadata → dependency →
  submission criteria → parameter → edits calculation）/ `errors{admin_facing,
  end_user_facing}`（对齐 `action-types/test-run.md:12,38,44,50-53`）。不传则只解析编辑；
- 编辑在 plan 阶段**编译为「每对象一条编辑」**（`action-types/rules.md:52`），
  `compiled_edits` 既进 test run 结果也进执行审计；
- 执行写覆盖层 `chat_data_ontology_object_edit` + 审计
  `chat_data_ontology_action_execution`；审计记 `action_type_version`、
  `edited_object_keys`、`compiled_edits_json`（对齐 `action-types/action-log.md:63-68`）；
- `idempotency_key` 为**本平台扩展**（官方靠内部重试重算，`consistency-guarantees.md:170`）：
  同键重复提交返回既有执行，`idempotent_replay=true`，不再重复写入；
- 对象读取在 `CHAT_DATA_QUERY_MODE=ontology` 且 `CHAT_DATA_ONTOLOGY_ACTION_ENABLED=true`
  时合并**当前实例代际**的覆盖值；
- **删除不是编辑**：`delete_object` 只把对象实例标记为 `deleted`，不删覆盖值；删除后对象
  不可见（与数据源是否仍有该行无关；详情/列表/搜索都过滤，聚合暂不排除），对已删对象再
  执行 Action 会因「对象不存在」失败；
- **重建不继承**：同主键 `create_object` 命中已删除对象时按新实例处理——代际 +1、复用原行，
  旧代际覆盖值保留可追溯但**不参与合并**（对齐 `object-edits/how-edits-applied.md:86`）；
  实例可见性与代际存 `chat_data_ontology_object_instance`，无实例行视为 `active/generation=1`；
- agent 侧只读查询不提供 Action 定义工具（Action 能力延后），
  `ontology_write(operation="execute_action")`（受同一开关门控）与
  `ontology_write(operation="revert_action")`（撤销最近一次，仅执行者本人）；
- **读时冲突两策略**（`conflict_resolution`，对齐 `object-edits/how-edits-applied.md:167-187`）：
  `apply_user_edits`（默认）覆盖值恒胜；`apply_most_recent_value` 比较覆盖 `applied_at` 与源行
  `conflict_timestamp_property` 属性值，仅覆盖更晚才生效；未绑物理列的 edit-only 属性恒生效；
- **提交时写写检测**：test run 返回基线 `baseline.row_hash`，提交时作为 `expected_baseline`
  回传，服务端重算源行指纹比对，不一致拒绝（`conflict_check_level` = `object`/`property`/`off`）。
  基线同时记下被编辑属性的当时有效值，供撤销回填；指纹比**源数据**，不比合并后的值；
  `set_property` / `delete_object` 提交前都校验基线，`create_object` 的基线只作预览凭证；
- **agent 两步提交（闭环）**：提示词要求「`dry_run=true` 看 proposed_changes → 带 baseline 提交」；
  模型漏传 `expected_baseline` 时 `ontology_write(operation="execute_action")` 会**自动补一次只读试运行**再提交
  （`baseline_source=auto_preview`），不让冲突检测静默失效；传了则用调用方的，保留确认窗口。
  管理 API 的该字段仍可选，兼容旧客户端；
- **撤销是追加反向编辑**（对齐 `action-types/action-reverts.md`）：仅执行者本人、仅对象级最近
  一次、仅 `succeeded` 且非撤销记录；追加反向执行 + 反向 edit 并标记原执行 `reverted`。
  `delete_object` 撤销把实例状态改回 `active`（代际不变，不算重建）；`create_object` 撤销把
  对象标为 `deleted`；
- **不直接改源库/语义模型数据**；关系编辑、审批、副作用/Webhook、Action UI 仍未实现，
  设计见 `docs/ontology-action-l2-design.md`。

DDL 见 `next_version.md`「本体 Action Type 定义表」「本体 Action L2.1」「本体 Action L2.2」
「本体 Action L2.2-b」。**CREATE TABLE 已是最终形态，新库只执行 CREATE；所有 ALTER 仅供存量库升级。**
真实 SQL 与端到端闭环见 `tests/unit/test_ontology_action_l2_sql.py`（含「文档 DDL 列 = ORM 列」
全量断言），设计复盘见 `docs/ontology-action-l2-design.md` §20，启动期 schema 自检已移除（§21）。

## 关系查询（2026-11-27 收口：无图引擎）

- 关系一律走对象投影的一跳 links：`get_object` 返回对端引用（身份/标题），`search_around` 返回物理连接列与对端导航；
- `object_detail.links_meta` 返回当前对象参与关系总数、关系展开上限和每条关系的 `has_more`；截断同时写入 `warnings`，调用方不得把部分结果当全量；
- 多跳链路由智能体拆成多轮一跳推进，没有图存储、没有 1~3 跳遍历、没有路径查询；
- Nebula 图查询层（10-24 PoC）已下线：契约保留在设计文档 `docs/ontology-graph-layer-design.md`，代码与同步表均已删除。

## 代码边界（2026-10-24 治理）

- `object_query_builder.py`：对象投影的纯 SQL 构造层（映射/过滤/排序/分页/聚合/关联键查询），不触库、不组装对象；
- `object_projection.py`：投影服务层，负责数据源上下文、执行、关系/派生值组装与对外 API；
- `object_errors.py`：投影错误类型，供构造层与服务层共用；
- `query_mode.QueryModeDecision.degraded_reason`：探测异常时保留真实原因（`is_degraded`），禁止只返回 `probe_failed` 后静默降级。
- `object_projection` 的 `semantic_config_id` 仅为旧客户端兼容参数，物理表/View source binding 是唯一取数路径；
  底层 API 的旧 `filters` 兼容不入工具契约，`agent/tools/ontology_query_tool.py` 新代码只接受 `dsl.where`。

## 对象实例只读投影（MVP，2026-10-22）

在对象存储之前先提供“数据库查询 → 代码组装对象”的只读投影，验证对象契约：

- 接口：`GET /admin/meta/ontology/object-types/{object_type_name}/objects/read?object_key=...`；
- 数据来源：对象类型 source binding 的物理表/View 与属性列映射（`member_datasource_ids` 定位 member）；
- 约束：单对象类型、单 source binding、单标识属性，属性必须同表；对象一跳 links（外键型，单关系最多 20 条）；
- 返回复合 `object_key = member_datasource_id:object_type:local_key`；
- Link 对齐 Palantir：关系类型双向，当前对象既可作 from 也可作 to；只支持 foreign key → primary key 型，many-to-many/join table/backing object 暂不支持；
- 安全：表/列只来自 source binding，值参数化转义，必须复用数据源组成员授权；对象 DSL 路径不执行任意 SQL（只读原生 SQL 走 `object_sql` 的统一守卫通道）；
- 不落对象存储、不做写入；后续复合主键、多列关联、对象存储/图数据库只替换 `object_projection.py` 的实现。

## 消费链路（已实现）

认证/实验态对象类型随 run 启动预物化写入 `.system/semantic/` 下的**本体文件集**（只读），
与语义资产目录严格二选一（选择逻辑见 `query_mode.py`）：

- **多文件结构**：`_catalog.yaml` 是全量轻量根索引（对象名/展示名/状态/绑定物理来源 +
  `file` 详情引用 + `tables` 全部物理表/View 摘要/用途/详情引用 + `relation_types` + `action_types`）；
  索引使用分层 block YAML，`comment` 使用字面量块，便于源码阅读与 `file_read` 分页定位。
  `objects/<对象名>.yaml` 按 `properties` → `source_tables` 存对象详情；
  `source_tables[]` 只保存物理表/View 名、来源类型和 `tables/<table>.yaml` 文件引用，不复制物理字段。
  `tables/<table>.yaml` 是当前数据源组全部物理表/View 的唯一字段详情，无论是否绑定对象类型。
  `properties[].source` 是属性→物理列映射；`properties[].dictionary` 是从该物理列数据字典继承的
  只读快照（`enum_ref` / 已解析 `enum_values` / `unit` / `storage_format`）。全局枚举通过
  `global_enum_service.resolve_column_dicts_async` 统一解析，SQL 过滤必须使用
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
- **状态过滤**：只注入 `certified`/`experimental` 对象类型、关系类型与 Action；`draft`/`deprecated`
  不进目录；软删对象类型/关系类型不注入；域过滤按 source binding 的数据源组。
- **刷新与失效**：每次 run 启动预物化时重渲染目录；领域 bundle 短 TTL 缓存；模式切换时清理
  另一模式的目录与快照，避免读到上一轮陈旧文件。
- **模式与降级**：`CHAT_DATA_QUERY_MODE=semantic|ontology` 控制本体链路；目录物化失败
  只告警，不阻塞会话启动；本体模式下语义模型目录不注入。
- **工具入口**：`agent/tools/ontology_query_tool.py` 的 `ontology_query`（对象查询/关系导航/Action 定义），
  在 `ontology` 模式下自动开放导航和对象读取；`ontology_write` 另受
  `CHAT_DATA_ONTOLOGY_ACTION_ENABLED` 门控。读写工具的参数契约均通过各自的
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
- **状态生命周期**：官方 active/experimental/deprecated/example + 对象类型 promoted；我们是 draft/experimental/certified/deprecated。官方 deprecated 需废弃原因/删除期限/替代资源，我们目前强制原因，期限与替代可选。
- **Action 冲突解决**：已实现官方两种读时策略（`apply_user_edits` / `apply_most_recent_value`），
  并在提交时做对象级/属性级写写检测（`expected_baseline` + `conflict_check_level`）；撤销按官方
  「追加反向编辑」语义实现（仅执行者本人、对象级最近一次）。仍缺：create/delete/link 之外的
  关系编辑写场景、源行物理消失后的孤儿处理、以及官方按用户/组配置的冲突策略粒度。
  **注意 `apply_most_recent_value` 是近似**：官方比的是「对象存储 vs 输入数据源一次 sync 写入」，
  我们没有对象存储、源数据实时读 SQL，只能拿业务表某 timestamp 属性当「源侧最后写入时间」；
  该列若不是行版本时间，策略会退化，配置前必须确认列语义。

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
FROM `chat_data_ontology_relation_type` r
JOIN `chat_data_ontology_object_type` o1 ON o1.id = r.from_object_type_id
JOIN `chat_data_ontology_object_type` o2 ON o2.id = r.to_object_type_id
WHERE r.delete_flag = 0 AND o1.ontology_id <> o2.ontology_id;

-- 回填后是否出现同本体重名关系（有结果先改名，再加唯一键）
SELECT ontology_id, relation_type_name, COUNT(*) AS cnt
FROM `chat_data_ontology_relation_type`
WHERE delete_flag = 0
GROUP BY ontology_id, relation_type_name HAVING cnt > 1;
```

分四步执行，每步独立提交：

```sql
-- 1) 对象表：旧唯一索引存在时才 DROP（见预检第一条），再单独加新唯一键
ALTER TABLE `chat_data_ontology_object_type`
  DROP INDEX `uniq_object_type_name`;

ALTER TABLE `chat_data_ontology_object_type`
  ADD UNIQUE KEY `uniq_ontology_object_type` (`ontology_id`, `object_type_name`);

-- 2) 关系表加归属列（列已存在则跳过本步）
ALTER TABLE `chat_data_ontology_relation_type`
  ADD COLUMN `ontology_id` bigint(20) DEFAULT NULL COMMENT '所属本体ID（chat_data_ontology.id，逻辑关联无外键），NULL=未挂本体' AFTER `id`;

-- 3) 回填（可重复执行）
UPDATE `chat_data_ontology_relation_type` r
  JOIN `chat_data_ontology_object_type` o ON o.id = r.from_object_type_id
  SET r.ontology_id = o.ontology_id;

-- 4) 关系表换唯一键并补二级索引
ALTER TABLE `chat_data_ontology_relation_type`
  DROP INDEX `uniq_relation_type_name`;

ALTER TABLE `chat_data_ontology_relation_type`
  ADD UNIQUE KEY `uniq_ontology_relation_type` (`ontology_id`, `relation_type_name`),
  ADD KEY `idx_relation_ontology_id` (`ontology_id`, `delete_flag`);
```

续跑：任一步报错时先重跑预检确认当前状态，只从未完成的那一步继续，不要整段重跑。
历史上部分环境存在 `idx_object_type_ontology_id`，新结构不再需要：若预检显示它仍在，单独执行
`ALTER TABLE chat_data_ontology_object_type DROP INDEX idx_object_type_ontology_id;`，不要与唯一键变更合并在同一条 ALTER。

迁移完成后校验：对象/关系表的唯一键都应为 `(ontology_id, name)`，旧索引 `uniq_object_type_name` /
`uniq_relation_type_name` 已不存在；`ontology_id` 为 NULL 的存量对象/关系仍由业务层按名字唯一，
建议上线前把历史对象挂到对应本体。
