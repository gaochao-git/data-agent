/**
 * ChatData 数据查询业务类型：数据源、语义、看板、SQL、枚举、本体与宿主集成配置。
 * 只依赖 ./shared / Agent 公共类型；不得被 Agent 域反向依赖。
 */

export type { AggregatedQueryStatus, MemberQueryResult, MemberQueryStatus, QueryResult, QueryResultPanelItem } from './query'

/** Ossie 语义模型 yaml 文件载荷（展示名 + 文本内容）：会话工作区「一键导入」与导入弹窗装载共用 */
export interface SemanticYamlFile {
  name: string
  content: string
}

// 表信息
export interface TableIndex {
  name: string
  columns: string[]
  source?: 'physical' | 'manual'
}

export type DatasourceTableIndexType = 'primary' | 'unique' | 'secondary'

export interface DatasourceTableIndexItem {
  index_type: DatasourceTableIndexType
  index_name: string
  columns: string[]
  source?: 'manual'
}

export interface TableInfo {
  table_name: string
  description: string
  table_type?: 'table' | 'view'
  business_desc?: string
  columns: ColumnInfo[]
  primary_keys?: string[][]
  unique_indexes?: TableIndex[]
  indexes?: TableIndex[]
  manual_indexes?: DatasourceTableIndexItem[]
  groups?: Array<{
    table_group_name: string
  }>
}

// 列信息
export interface DatasourceColumnDictInfo {
  enum_values?: Array<{
    value: string
    label?: string
  }>
  storage_format?: string
  unit?: string
}

export interface ColumnInfo {
  name: string
  type: string
  mysql_type?: string
  hive_type?: string
  description: string
  primary_key?: boolean
  unique_key?: boolean
  index_key?: boolean
  nullable?: boolean
  column_dict?: DatasourceColumnDictInfo
}

// 数据源
export interface DataSource {
  id: string
  group_name: string
  ds_description: string
  query_context?: string
  recommended_questions?: string[]
  ds_tables: TableInfo[]
  is_default?: boolean
  source_type?: string
  query_executor_type?: 'direct' | 'http'
  source_config?: Record<string, unknown>
  create_time?: string
  update_time?: string
  create_by?: string
  update_by?: string
  create_by_name?: string
  update_by_name?: string
  mapped_modules?: string[]
  member_datasource_ids?: string[]
  member_sources?: Array<{
    member_datasource_id?: string
    org_name?: string
    org_code?: string
    source_type?: string
    query_executor_type?: 'direct' | 'http'
    host?: string
    port?: number
    database: string
  }>
  template_datasource_id?: string
}

export interface ExecutionTargetOption {
  member_datasource_id: string
  label: string
  org_code?: string
  org_name?: string
  source_type?: string
  host?: string
  port?: number
  database?: string
}

// 表选择信息
export interface TableSelectionInfo {
  selected_tables: string[]
  reasoning: string
}

// NL2SQL 元数据
export interface NL2SQLMetadata {
  table_selection: TableSelectionInfo
  table_schemas: Record<string, TableInfo>
}

// NL2SQL 结果
export interface NL2SQLResult {
  sql: string
  tables_used: string[]
  explanation: string
  estimated_complexity: 'simple' | 'medium' | 'complex' | 'unknown'
  metadata?: NL2SQLMetadata
  is_qa?: boolean
}

export interface SqlHistoryItem {
  id: number | string
  execution_id?: string
  task_id?: string
  datasource_id?: string
  member_datasource_id?: string
  member_name?: string
  title?: string
  query: string
  query_type?: string
  task_status?: 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'partial_success'
  sql_status?: 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'timeout' | 'kill_failed'
  last_used?: string | null
  executed_at?: string | null
  started_time?: string | null
  finished_time?: string | null
  execution_time_ms?: number | null
  result_row_count?: number | null
  has_result?: boolean
  success_flag?: number
  error_message?: string | null
  user_id?: string | null
  operator_name?: string | null
  source?: string
  panel_execution_plan?: Record<string, {
    mode?: 'single' | 'multi'
    member_datasource_ids?: string[]
    primary_member_datasource_id?: string
  }> | null
}

// 视图模式
export type ViewMode = 'conversation' | 'builder' | 'editor' | 'dashboard' | 'admin' | 'ontology'

export type ChatDataModeLabels = Record<Exclude<ViewMode, 'admin' | 'ontology'>, string> &
  Partial<Record<'admin' | 'ontology', string>>

export interface ChatDataSqlChangePayload {
  mode: 'editor' | 'builder'
  sql: string
  builderConfig?: Record<string, unknown>
}

// 对外嵌入配置（ChatDataDialog / ChatDataFloat 统一使用）
// 嵌入前提：宿主项目需已安装并注册 vue-router 与 pinia（页面使用 useRoute 与 user store）
export interface ChatDataOptions {
  /** 调用方组件/模块名称，用于标识来源 */
  parentComponentName?: string
  /** 初始视图模式 */
  defaultMode?: ViewMode
  /** 默认打开的看板名称（仅 dashboard 模式生效，不传则默认第一个） */
  defaultDashboardName?: string
  /** 主模式自定义名称（后台管理与本体建模可选，不传使用默认名称） */
  modeLabels?: ChatDataModeLabels
  /** SQL 查询模式初始化 SQL */
  initialSql?: string
  /** 可视化查询初始化配置 */
  initialBuilderConfig?: Record<string, unknown>
  /** SQL 手动保存回调（SQL查询/可视化查询） */
  onSqlChange?: (payload: ChatDataSqlChangePayload) => void
  /** 隐藏指定模式（支持传模式 key 或当前展示名称） */
  hideTabs?: Array<ViewMode | string>
  /** 隐藏可视化查询中部“图表/分析”面板 */
  hideBuilderChartPanel?: boolean
}

// 侧边栏 Tab
export type SidebarTab = 'dashboards' | 'config' | 'history'

// 语义层配置
// 派生指标的统计周期；kind 为 between 时使用 start/end，last_n_days 时使用 n
export interface DerivedMetricPeriod {
  kind: 'today' | 'yesterday' | 'last_n_days' | 'this_week' | 'this_month' | 'between'
  n?: number
  start?: string
  end?: string
  time_dimension: string
}

// 派生指标的修饰词过滤（值支持 IN/BETWEEN 的数组形态）
export interface DerivedMetricFilter {
  dimension: string
  operator?: string
  value?: string | number | boolean | Array<string | number>
}

export interface SemanticMetric {
  name: string
  field_name?: string
  expression: string
  table: string
  table_alias?: string
  data_type?: string
  filter?: string
  description?: string
  metadata_supplement?: string
  // 派生指标：原子指标 + 固定周期 + 修饰词；配置后 expression/table 由基础指标决定
  metric_kind?: 'derived' | 'composite'
  base_metric?: string
  period?: DerivedMetricPeriod
  filters?: DerivedMetricFilter[]
  // 复合指标：{指标名} 占位公式（如 "{销售额} / {订单数}"）；配置后 expression/table 由成员指标决定
  formula?: string
}

export interface SemanticDimension {
  name: string
  field_name?: string
  column: string
  expression?: string
  table: string
  table_alias?: string
  logical_type?: 'text' | 'number' | 'date' | 'datetime' | 'enum'
  description?: string
  metadata_supplement?: string
  mapping?: Record<string, string>
  allowed_operators?: string[]
  allowed_values?: string[]
}

export interface SemanticRelationship {
  left_table: string
  left_alias?: string
  right_table: string
  right_alias?: string
  left_column: string
  right_column: string
  join_conditions?: Array<{
    left_column: string
    right_column: string
  }>
  relationship_type: 'one_to_one' | 'one_to_many' | 'many_to_one'
  join_type: 'inner' | 'left' | 'right'
}

export interface SemanticQualityFinding {
  code: string
  severity: 'error' | 'warning' | 'info'
  category: string
  message: string
  targets?: string[]
}

/** 保存前校验（dry-run）结果 */
export interface SemanticConfigValidateResult {
  /** 结构校验错误消息；空串表示通过 */
  structure_error: string
  quality_findings: SemanticQualityFinding[]
}

export interface SemanticConfigItem {
  id: string
  name: string
  description?: string
  business_notes?: string
  scope_type?: 'public' | 'private'
  can_manage?: boolean
  enabled: boolean
  metrics: SemanticMetric[]
  dimensions: SemanticDimension[]
  relationships: SemanticRelationship[]
  create_time?: string
  update_time?: string
  create_by?: string
  update_by?: string
  create_by_name?: string
  update_by_name?: string
}

// QueryBuilder 相关类型
export interface JoinConfig {
  id: string
  leftTable?: string
  leftAlias?: string
  rightTable: string
  rightAlias?: string
  leftColumn: string
  rightColumn: string
  joinType: 'LEFT' | 'RIGHT' | 'INNER' | 'FULL'
  joinConditions?: Array<{
    leftTable?: string
    leftAlias?: string
    leftColumn: string
    rightColumn: string
  }>
}

export type DateTransform = 'raw' | 'year' | 'quarter' | 'month' | 'week' | 'day' | 'weekday'

export interface DimensionItem {
  id: string
  table: string
  tableAlias?: string
  column: string
  alias?: string
  transform?: DateTransform
}

export interface AggregationItem {
  id: string
  func: 'COUNT' | 'SUM' | 'AVG' | 'MAX' | 'MIN' | 'COUNT_DISTINCT'
  table: string
  tableAlias?: string
  column: string
  alias?: string
}

export interface FilterItem {
  id: string
  table: string
  tableAlias?: string
  column: string
  operator: string
  value: string
  logic: 'AND' | 'OR'
  rightTable?: string
  rightTableAlias?: string
  rightColumn?: string
}

export interface OrderByItem {
  id: string
  table: string
  tableAlias?: string
  column: string
  direction: 'ASC' | 'DESC'
}

// QueryBuilder 拖拽载荷：表
export interface BuilderDragTableData {
  name: string
  alias: string
  label: string
}

// 语义配置-扩展聚合指标选项
export interface MetricExpandOption {
  aggFunc: string
  label: string
  fieldName: string
  displayName: string
  expression: string
  exists: boolean
  selected: boolean
}

// 语义配置-新增字段表单；mode 为 derived/composite 时（派生/复合指标）不使用物理表/字段，口径由 baseMetric+period+filters 或 formula 决定
export interface AddFieldForm {
  tableAlias: string
  column: string
  fieldName: string
  // 原子指标模式：聚合表达式（如 SUM(`amount`)）；字段名由系统自动生成
  expression?: string
  // 原子指标模式：字段备注（派生/复合指标的备注由弹窗内部 ref 管理，不经此模型）
  description?: string
  displayName: string
  mode: 'dimension' | 'metric' | 'derived' | 'composite'
}

// 语义配置-新增字段弹窗的表选项
export interface AddFieldTableOption {
  alias: string
  table: string
  description?: string
  columns: Array<{ name: string; description?: string }>
}

// QueryBuilder 拖拽载荷：字段（数据表字段或语义维度/指标）
export interface BuilderDragFieldData {
  table: string
  tableAlias?: string
  tableLabel?: string
  column: string
  label?: string
  semanticName?: string
  expression?: string
  displayName?: string
  aggFunc?: string
  type?: string
  // 逻辑口径指标（派生/复合）：无物理表字段，后端按 semanticName 解析
  metricKind?: 'derived' | 'composite'
}

// ============ 元数据管理（全局枚举） ============
// 全局枚举值项（value 入库真实值，label 用户可读含义）
export interface MetaGlobalEnumValueItem {
  value: string
  label: string
}

// 全局枚举条目（全系统枚举值域唯一权威，跨数据源跨环境共享；不同业务域同名枚举互相隔离）
export interface MetaGlobalEnum {
  business_domain: string
  enum_name: string
  enum_desc: string
  enum_items: MetaGlobalEnumValueItem[]
  ref_count?: number
  create_time?: string
  update_time?: string
  update_by_name?: string
}

// 全局枚举的数据字典引用方定位（数据源组 / 表 / 列）
export interface MetaGlobalEnumRef {
  group_id: string
  group_name?: string
  table_name: string
  column_name: string
}

// ============ 本体后台管理（移植自 feat/ontology-rebuild） ============

// 本体对象实例只读投影
export interface OntologyObjectInstance {
  object_type: string
  object_key: string
  properties: Record<string, unknown>
  links: Record<string, unknown[]>
  warnings?: string[]
}

export interface OntologyObjectListItem {
  object_type: string
  object_key: string
  properties: Record<string, unknown>
}

export type OntologyObjectFilterOperator = 'eq' | 'ne' | 'contains' | 'gt' | 'gte' | 'lt' | 'lte' | 'in'

export interface OntologyObjectFilter {
  property: string
  operator: OntologyObjectFilterOperator
  value?: string
  values?: string[]
}

export interface OntologyObjectSort {
  property: string
  direction: 'asc' | 'desc'
}

export interface OntologyObjectSearchResult extends OntologyObjectListResult {
  total: number
}

export interface OntologyObjectListResult {
  objects: OntologyObjectListItem[]
  has_more: boolean
  limit: number
  offset: number
  title_property: string
  properties: string[]
}

// ============ 元数据管理（本体 Ontology） ============

// 本体对象类型状态机：draft → experimental → certified；deprecated 为终态不可逆
export type OntologyObjectTypeStatus = 'draft' | 'experimental' | 'certified' | 'deprecated'

// 本体属性项（属性一等实体，随对象类型表单整体提交）
export interface OntologyDerivationFilter {
  property: string
  operator: 'eq' | 'ne' | 'contains' | 'gt' | 'gte' | 'lt' | 'lte' | 'in'
  value?: string
  values?: string[]
}

export interface OntologyDerivationPeriod {
  days: number
  time_property: string
}

export interface OntologyPropertyDerivation {
  // expression=当前对象行内标量计算；aggregate/select=历史关系型派生，仅只读兼容
  kind: 'expression' | 'aggregate' | 'select'
  expression?: string
  relation_type_name?: string
  operator?: 'count' | 'count_distinct' | 'sum' | 'avg' | 'min' | 'max' | ''
  target_property?: string
  filters?: OntologyDerivationFilter[]
  period?: OntologyDerivationPeriod | null
}

export interface OntologyPropertyDictionary {
  enum_ref?: string
  enum_values?: Array<{
    value: string
    label?: string
  }>
  unit?: string
  storage_format?: string
}

export interface OntologyPropertyDictionarySource {
  datasource_id: string
  table: string
  column: string
}

export interface OntologyPropertyItem {
  property_name: string
  display_name: string
  description: string
  value_type: 'String' | 'Integer' | 'Decimal' | 'Boolean' | 'Date' | 'DateTime' | 'enum'
  // 历史兼容字段；value_type=enum 的枚举值以映射物理列的数据字典为准，物化时解析全局枚举
  enum_ref: string
  // 管理端详情只读快照；来自属性映射的物理列数据字典
  dictionary?: OntologyPropertyDictionary | null
  // 管理端详情中的物理列来源；点击字典时定位到 ColumnDictEditDialog
  dictionary_source?: OntologyPropertyDictionarySource | null
  render_hints: Record<string, boolean>
  // 标识属性：参与对象类型主键组合（业务主键，禁自增行号）；标题属性：对象类型标题键（至多一个）
  is_identifier: boolean
  is_title: boolean
  // 派生属性推导定义（只读、查询时计算、不映射物理列）；null/undefined 表示普通存储属性
  derivation?: OntologyPropertyDerivation | null
}

// 本体（对位 Palantir ontology，纯语义容器不绑数据源组；对象类型取数后端由各自映射决定）
// 2026-10-20 由「领域」更名（OntologyDomainItem → OntologyItem，字段 domain_* → ontology_*）
export interface OntologyItem {
  id: number
  ontology_name: string
  display_name: string
  description: string
  // 服务端按 ONTOLOGY_MCP_SERVER_BASE_URL + /ontology/{ontology_name}/mcp 组装的展示地址
  mcp_server_url?: string
  create_time?: string
  update_time?: string
  update_by_name?: string
}

// 本体对象类型（列表行含 mappings_count；详情同构且含完整 properties 与 mappings）
export interface OntologyObjectTypeItem {
  id?: number
  object_type_name: string
  display_name: string
  description: string
  status: OntologyObjectTypeStatus
  // 所属本体（纯导航归属，不约束映射的组）
  ontology_id: number | null
  successor_object_type_name: string
  source_binding?: OntologySourceBinding | null
  properties?: OntologyPropertyItem[]
  create_time?: string
  update_time?: string
  update_by_name?: string
}

// 本体关系项（关系状态 = 两侧对象状态的较低者，降级自动级联、升级手动）
export interface OntologyRelationTypeItem {
  id?: number
  relation_type_name: string
  // 关系类型归属本体（= 起始侧对象类型的本体，后端写入口径）
  ontology_id?: number | null
  from_object_type_name?: string
  to_object_type_name?: string
  // 两端对象类型所属本体：名字只在本体内唯一，归组/判跨本体必须用这两个 id
  from_object_type_ontology_id?: number | null
  to_object_type_ontology_id?: number | null
  from_columns: string[]
  to_columns: string[]
  multiplicity: 'many_to_one' | 'one_to_one' | 'many_to_many'
  relation_kind?: 'foreign_key' | 'backing_object'
  backing_object_type_id?: number | null
  backing_object_type_name?: string
  left_to_backing_link_type_id?: number | null
  left_to_backing_link_type_name?: string
  backing_to_right_link_type_id?: number | null
  backing_to_right_link_type_name?: string
  from_display_name: string
  to_display_name: string
  from_verbalize: string
  to_verbalize: string
  description: string
  status: OntologyObjectTypeStatus
  create_time?: string
  update_time?: string
  update_by_name?: string
}

export interface OntologySourceBinding {
  datasource_group_id: string
  physical_table: string
  source_kind: 'table' | 'view'
  member_datasource_ids?: string[]
  member_count?: number
  column_types?: Record<string, string>
  column_mappings: Record<string, string>
}
