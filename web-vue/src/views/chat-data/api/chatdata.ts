/**
 * ChatData 数据查询业务 API：数据源、语义、看板、SQL 历史/收藏、全局枚举与本体等。
 * 可依赖共享类型或 Agent 公共类型；不得被 Agent API 反向 import。
 */
import request from '@/utils/request'
import { CHATDATA_API_PREFIX } from './constants'
import type { Dashboard } from './dashboard'
import type { ApiResponse, DashboardSpecPayload } from '../types/shared'
import type {
  DataSource,
  DatasourceTableIndexItem,
  MetaGlobalEnum,
  MetaGlobalEnumRef,
  MetaGlobalEnumValueItem,
  SemanticConfigItem,
  SemanticConfigValidateResult,
  SemanticDimension,
  SemanticMetric,
  SemanticRelationship,
  SqlHistoryItem,
  TableInfo,
} from '../types/chatdata'

export * from './query'

// 看板 API 统一复用 ./dashboard 实现，避免重复维护
export {
  listDashboards,
  getDashboard,
  createDashboard,
  updateDashboard,
  deleteDashboard,
  addPanel,
  updatePanel,
  deletePanel,
  updateLayout,
  executePanel,
  executePanelsBatch,
} from './dashboard'

// ============ 数据源 API ============

const DATASOURCE_API_PREFIX = `${CHATDATA_API_PREFIX}/datasources`

const ADMIN_DATASOURCE_API_PREFIX = `${CHATDATA_API_PREFIX}/admin/datasources`

type DatasourceListParams = { include_tables?: boolean }

type SemanticConfigCreatePayload = Omit<
  Partial<SemanticConfigItem>,
  'id' | 'scope_type' | 'can_manage' | 'create_time' | 'update_time' | 'create_by' | 'update_by'
>

type DbTablesRequestPayload = {
  source_type: string
  query_executor_type?: 'direct' | 'http'
  org_code?: string
  org_name?: string
  host?: string
  port?: number
  database: string
}

type DatasourceGroupPayload = {
  group_name: string
  group_desc?: string
  query_context?: string
  recommended_questions?: string[]
  source_type: 'mysql' | 'hive'
  template_source: {
    org_name: string
    org_code: string
    data_zone?: 'external' | 'internal'
    query_executor_type: 'direct' | 'http'
    host?: string
    port?: number
    database: string
  }
  member_sources?: Array<{
    org_name: string
    org_code: string
    data_zone?: 'external' | 'internal'
    query_executor_type: 'direct' | 'http'
    host?: string
    port?: number
    database: string
  }>
}

type DatasourceGroupMetadataSyncPayload = { template_table_names: string[] }

/** 根据 AI 看板规格创建看板 */
export function createDashboardFromSpec(data: {
  dashboard_spec: DashboardSpecPayload['dashboard_spec']
  datasource_id?: string | null
  conversation_id?: string | null
}): Promise<ApiResponse<{ dashboard: Dashboard; panels: unknown[]; warnings: string[] }>> {
  return request({
    url: `/agents/api/chatdata/dashboards/from-spec`,
    method: 'post',
    data,
    timeout: 180000 // 最多 12 张卡片需要并发预执行 SQL
  })
}

/** 获取数据源列表 */
export function getDatasources(params?: DatasourceListParams): Promise<ApiResponse<{ datasources: DataSource[] }>> {
  return request({
    url: DATASOURCE_API_PREFIX,
    method: 'get',
    params
  })
}

/** 获取后台数据源列表 */
export function getAdminDatasources(params?: DatasourceListParams): Promise<ApiResponse<{ datasources: DataSource[] }>> {
  return request({
    url: ADMIN_DATASOURCE_API_PREFIX,
    method: 'get',
    params
  })
}

/** 获取后台数据源下的表列表（含表/视图类型） */
export function getAdminDatasourceTables(
  datasourceId: string
): Promise<ApiResponse<{ datasource_id: string; tables: TableInfo[] }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${encodeURIComponent(datasourceId)}/tables`,
    method: 'get'
  })
}

/** 删除数据源 */
export function deleteAdminDatasource(id: string): Promise<ApiResponse<null>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${id}`,
    method: 'delete'
  })
}

/** 获取数据库表列表（用于同步前选择表） */
export function getAdminDbTables(data: DbTablesRequestPayload): Promise<ApiResponse<{ tables: string[] }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/db-tables`,
    method: 'post',
    data
  })
}

/** 设置默认数据源 */
export function setAdminDefaultDatasource(dsId: string): Promise<ApiResponse<null>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${dsId}/set-default`,
    method: 'post'
  })
}

/** 取消默认数据源 */
export function unsetAdminDefaultDatasource(dsId: string): Promise<ApiResponse<null>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${dsId}/set-default`,
    method: 'delete'
  })
}

/** 更新数据源映射模块 */
export function updateAdminMappedModules(datasourceId: string, mappedModules: string[]): Promise<ApiResponse<null>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/mapped-modules`,
    method: 'patch',
    data: { mapped_modules: mappedModules }
  })
}

export interface DatasourceTableGroupItem {
  table_group_name: string
  table_names: string[]
}

export interface DatasourceColumnDictEnumItem {
  value: string
  label: string
}

export interface DatasourceColumnDictPayload {
  // 引用全局枚举名；非空时 enum_values 必须为空（二选一），缺省为本地枚举
  enum_ref?: string
  enum_values: DatasourceColumnDictEnumItem[]
  storage_format: string
  unit: string
}

export function getAdminDatasourceTableGroups(datasourceId: string): Promise<ApiResponse<{ datasource_id: string; groups: DatasourceTableGroupItem[] }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/table-groups`,
    method: 'get'
  })
}

export function updateAdminDatasourceTableGroups(datasourceId: string, groups: DatasourceTableGroupItem[]): Promise<ApiResponse<{ datasource_id: string; groups: DatasourceTableGroupItem[] }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/table-groups`,
    method: 'put',
    data: { groups }
  })
}

export function getAdminDatasourceTableIndexes(
  datasourceId: string,
  tableName: string,
): Promise<ApiResponse<{ datasource_id: string; table_name: string; indexes: DatasourceTableIndexItem[] }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/tables/${encodeURIComponent(tableName)}/indexes`,
    method: 'get',
  })
}

export function updateAdminDatasourceTableIndexes(
  datasourceId: string,
  tableName: string,
  indexes: DatasourceTableIndexItem[],
): Promise<ApiResponse<{ datasource_id: string; table_name: string; indexes: DatasourceTableIndexItem[] }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/tables/${encodeURIComponent(tableName)}/indexes`,
    method: 'put',
    data: { indexes },
  })
}

export function getDatasourceColumnDict(
  datasourceId: string,
  tableName: string,
  columnName: string
): Promise<ApiResponse<{ datasource_id: string; table_name: string; column_name: string; dict: DatasourceColumnDictPayload }>> {
  return request({
    url: `${DATASOURCE_API_PREFIX}/${datasourceId}/tables/${encodeURIComponent(tableName)}/columns/${encodeURIComponent(columnName)}/dict`,
    method: 'get'
  })
}

export function getDatasourceTableColumnDicts(
  datasourceId: string,
  tableName: string
): Promise<ApiResponse<{ datasource_id: string; table_name: string; dicts: Record<string, DatasourceColumnDictPayload> }>> {
  return request({
    url: `${DATASOURCE_API_PREFIX}/${datasourceId}/tables/${encodeURIComponent(tableName)}/column-dicts`,
    method: 'get'
  })
}

export function getAdminDatasourceColumnDict(
  datasourceId: string,
  tableName: string,
  columnName: string
): Promise<ApiResponse<{ datasource_id: string; table_name: string; column_name: string; dict: DatasourceColumnDictPayload }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/tables/${encodeURIComponent(tableName)}/columns/${encodeURIComponent(columnName)}/dict`,
    method: 'get'
  })
}

export function getAdminDatasourceTableColumnDicts(
  datasourceId: string,
  tableName: string
): Promise<ApiResponse<{ datasource_id: string; table_name: string; dicts: Record<string, DatasourceColumnDictPayload> }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/tables/${encodeURIComponent(tableName)}/column-dicts`,
    method: 'get'
  })
}

export function updateAdminDatasourceColumnDict(
  datasourceId: string,
  tableName: string,
  columnName: string,
  dict: DatasourceColumnDictPayload
): Promise<ApiResponse<{ datasource_id: string; table_name: string; column_name: string; dict: DatasourceColumnDictPayload }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/tables/${encodeURIComponent(tableName)}/columns/${encodeURIComponent(columnName)}/dict`,
    method: 'put',
    data: { dict }
  })
}

export function generateAdminDatasourceColumnDict(
  datasourceId: string,
  tableName: string,
  columnName: string,
  text: string
): Promise<ApiResponse<{ datasource_id: string; table_name: string; column_name: string; dict: DatasourceColumnDictPayload }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/tables/${encodeURIComponent(tableName)}/columns/${encodeURIComponent(columnName)}/dict/generate`,
    method: 'post',
    data: { text },
    timeout: 120000, // LLM 生成，超过全局 30s
  })
}

export function updateAdminDatasourceTableBusinessDesc(
  datasourceId: string,
  tableName: string,
  businessDesc: string
): Promise<ApiResponse<{ datasource_id: string; table: DataSource['ds_tables'][number] }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/tables/${encodeURIComponent(tableName)}/business-desc`,
    method: 'put',
    data: { business_desc: businessDesc }
  })
}

export interface SemanticHealthIssue {
  level: 'error' | 'warning'
  type: string
  message: string
  target: string
  config_id?: string
  config_name?: string
}

export interface SemanticHealthConfigResult {
  config_id: string
  config_name: string
  status: 'ok' | 'warning' | 'invalid'
  issues: SemanticHealthIssue[]
}

export interface DatasourceSchemaHealthResult {
  status: 'ok' | 'warning' | 'invalid'
  summary: {
    cached_table_count: number
    physical_table_count: number
    issue_count: number
    error_count: number
    warning_count: number
  }
  issues: SemanticHealthIssue[]
}

export interface DatasourceSemanticHealthResult {
  datasource_id: string
  group_name: string
  status: 'ok' | 'warning' | 'invalid'
  summary: {
    config_count: number
    issue_count: number
    error_count: number
    warning_count: number
  }
  configs: SemanticHealthConfigResult[]
  issues: SemanticHealthIssue[]
  schema?: DatasourceSchemaHealthResult
  semantic?: {
    datasource_id: string
    group_name: string
    status: 'ok' | 'warning' | 'invalid'
    summary: DatasourceSemanticHealthResult['summary']
    configs: SemanticHealthConfigResult[]
    issues: SemanticHealthIssue[]
  }
}

export function getAdminDatasourceSemanticHealth(datasourceId: string): Promise<ApiResponse<DatasourceSemanticHealthResult>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-health`,
    method: 'get'
  })
}

/** 创建数据源组 */
export function createAdminDatasourceGroup(data: DatasourceGroupPayload): Promise<ApiResponse<DataSource>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/groups`,
    method: 'post',
    data
  })
}

/** 更新数据源组 */
export function updateAdminDatasourceGroup(datasourceId: string, data: DatasourceGroupPayload): Promise<ApiResponse<DataSource>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/group-config`,
    method: 'put',
    data
  })
}

/** 同步数据源组模板元数据 */
export function syncAdminDatasourceMetadata(
  datasourceId: string,
  data: DatasourceGroupMetadataSyncPayload
): Promise<ApiResponse<{ datasource: DataSource; table_count: number }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/metadata-sync`,
    method: 'post',
    data,
    timeout: 120000, // 回源拉全量表结构，慢数据源可能超全局 30s
  })
}

// ============ 语义配置 API ============

/** 获取语义配置列表 */
export function getSemanticConfigs(datasourceId: string): Promise<ApiResponse<{ configs: SemanticConfigItem[] }>> {
  return request({
    url: `/agents/api/chatdata/datasources/${datasourceId}/semantic-configs`,
    method: 'get'
  })
}

/** 后台获取可维护的公共语义配置列表 */
export function getAdminSemanticConfigs(datasourceId: string): Promise<ApiResponse<{ configs: SemanticConfigItem[] }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs`,
    method: 'get'
  })
}

/** 后台创建公共语义配置 */
export function createAdminSemanticConfig(datasourceId: string, data: SemanticConfigCreatePayload): Promise<ApiResponse<SemanticConfigItem>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs`,
    method: 'post',
    data
  })
}

export interface GenerateBasicSemanticConfigsResult {
  created: number
  skipped: number
  failed: number
  items: Array<{
    table: string
    status: 'created' | 'skipped' | 'failed'
    semantic_config_id?: string
    reason?: string
  }>
}

/** 后台为尚未建模的物理表批量创建公共基础模型（默认启用） */
export function generateAdminBasicSemanticConfigs(datasourceId: string): Promise<ApiResponse<GenerateBasicSemanticConfigsResult>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs/generate-basic`,
    method: 'post'
  })
}

// ============ Ossie 语义模型导入 API（仅管理端） ============

/** 校验清单单行：{group, name, status, message}，由后端从既有判定结果确定性映射 */
export interface OssieChecklistRow {
  /** 检查分组：schema（OSSI 校验）/ mapping（结构映射）/ physical（物理校验）/ quality（质量规则）/ dict（数据字典仅填空） */
  group: 'schema' | 'mapping' | 'physical' | 'quality' | 'dict'
  name: string
  /** pass=通过 warn=警告（不阻断） fail=未通过（阻断导入） skip=跳过（未执行） */
  status: 'pass' | 'warn' | 'fail' | 'skip'
  message: string
}

/** 导入预览的质量检查结果：只透出触发的 findings，不输出评分 */
export interface OssieImportQualitySummary {
  findings: OssieQualityFinding[]
}

/** Ossie 导入预览：单个语义模型的映射草稿与问题清单 */
export interface OssieImportModelPreview {
  name: string
  description?: string
  business_notes?: string
  metrics: SemanticMetric[]
  dimensions: SemanticDimension[]
  relationships: SemanticRelationship[]
  /** 源文件的 CHAT_DATA 扩展里记录的配置 ID（round-trip 提示用，不用于更新） */
  source_config_id?: string
  /** 阻断性问题：存在任一条则该模型不可导入 */
  errors: string[]
  /** 非阻断提示：推断、快照角色等，人工确认时参考 */
  warnings: string[]
  importable: boolean
  /** 校验清单：四组检查项逐行状态（schema / mapping / physical / quality） */
  checklist?: OssieChecklistRow[]
  /** 质量检查触发的规则明细：仅可导入的模型附带 */
  quality?: OssieImportQualitySummary
  /** 数据源组内同名活跃配置摘要：存在时导入需选择 replace/skip */
  existing_config?: OssieExistingConfig | null
  /** 存在同名但当前不可操作的配置（如他人私有配置）：不允许 replace，导入时强制跳过；
   *  该配置的元信息（config_id 等）不返回，故不提供替换/跳过选择 */
  conflict_locked?: boolean
}

/** 同名冲突的已有配置摘要 */
export interface OssieExistingConfig {
  config_id: string
  name: string
  enabled: boolean
}

/** 语义质量检查：单条聚合问题 */
export interface OssieQualityFinding {
  code: string
  severity: 'error' | 'warning' | 'info'
  category: string
  message: string
  targets: string[]
}

/** 语义质量检查：单配置报告（与后端 semantic_quality_checker 同口径） */
export interface OssieQualityReport {
  score: number
  grade: string
  stats: Record<string, number>
  findings: OssieQualityFinding[]
}

export interface OssieImportPreviewData {
  models: OssieImportModelPreview[]
}

export interface OssieImportCreatedItem {
  config_id: string
  name: string
}

export interface OssieImportData {
  created: OssieImportCreatedItem[]
  /** 替换的同名配置：保留原 config_id 全量覆盖内容，启用状态保持不变 */
  replaced?: OssieImportCreatedItem[]
  /** 因同名冲突被跳过的模型：无操作权限的同名配置（他人私有）不带 config_id，故为可选 */
  skipped?: Array<{ name: string; config_id?: string; reason: string }>
  models?: OssieImportModelPreview[]
}

/** 解析 Ossie 语义模型 YAML，预览导入草稿与问题清单（不落库） */
export function previewAdminOssieSemanticImport(
  datasourceId: string,
  yamlContent: string
): Promise<ApiResponse<OssieImportPreviewData>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs/ossie-import/preview`,
    method: 'post',
    data: { yaml_content: yamlContent },
    timeout: 120000, // 大 YAML 解析 + 质量检查，超过全局 30s
  })
}

/**
 * 导入 Ossie 语义模型：逐模型创建公共配置（全有或全无），新模型默认启用。
 * conflictActions：模型名 → replace（覆盖同名配置内容，启用状态保持不变）/ skip（跳过）；
 * 同名冲突缺省按 skip 处理。
 */
export function importAdminOssieSemanticConfigs(
  datasourceId: string,
  yamlContent: string,
  conflictActions: Record<string, 'replace' | 'skip'> = {}
): Promise<ApiResponse<OssieImportData>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs/ossie-import`,
    method: 'post',
    data: { yaml_content: yamlContent, conflict_actions: conflictActions },
    timeout: 120000, // 导入落库 + 跨模型校验，超过全局 30s
  })
}

// ============ 语义质量检查 API（仅管理端） ============

/** 语义质量检查：数据源级汇总 */
export interface SemanticQualityOverall {
  config_count: number
  avg_score: number
  grade: string
  table_total: number
  table_modeled: number
  unmodeled_tables: string[]
  unmodeled_table_count: number
  inventory_available: boolean
}

/** 语义质量检查：单配置报告（含配置标识） */
export interface SemanticQualityConfigReport extends OssieQualityReport {
  config_id: string
  config_name: string
  enabled: boolean
}

export interface SemanticQualityCheckData {
  configs: SemanticQualityConfigReport[]
  overall: SemanticQualityOverall
}

/** 对数据源下全部语义配置执行质量检查（评分 + 问题清单 + 汇总） */
export function checkAdminSemanticConfigQuality(datasourceId: string): Promise<ApiResponse<SemanticQualityCheckData>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs/quality-check`,
    method: 'get'
  })
}

/** 后台更新公共语义配置 */
export function updateAdminSemanticConfig(datasourceId: string, configId: string, data: Partial<SemanticConfigItem>): Promise<ApiResponse<SemanticConfigItem>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs/${configId}`,
    method: 'put',
    data
  })
}

/** 后台公共语义配置保存前校验（dry-run，不落库） */
export function validateAdminSemanticConfig(
  datasourceId: string,
  data: Partial<SemanticConfigItem>,
  excludeConfigId?: string
): Promise<ApiResponse<SemanticConfigValidateResult>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs/validate`,
    method: 'post',
    params: excludeConfigId ? { exclude_config_id: excludeConfigId } : undefined,
    data,
    timeout: 120000, // 物理字段校验实时回源拉全量表结构，超过全局 30s
  })
}

/** 后台删除公共语义配置 */
export function deleteAdminSemanticConfig(datasourceId: string, configId: string): Promise<ApiResponse<null>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs/${configId}`,
    method: 'delete'
  })
}

/** 后台切换公共语义配置启用状态 */
export function toggleAdminSemanticConfig(datasourceId: string, configId: string, enabled: boolean): Promise<ApiResponse<SemanticConfigItem>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs/${configId}/toggle`,
    method: 'patch',
    params: { enabled }
  })
}

/** 批量切换启用状态结果：成功 / 无权限跳过 / 不存在 的 ID 明细 */
export interface SemanticConfigBatchToggleResult {
  updated_ids: string[]
  skipped_ids: string[]
  not_found_ids: string[]
  updated_count: number
}

/** 后台批量切换公共语义配置启用状态 */
export function batchToggleAdminSemanticConfig(datasourceId: string, configIds: string[], enabled: boolean): Promise<ApiResponse<SemanticConfigBatchToggleResult>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/semantic-configs/batch-toggle`,
    method: 'patch',
    data: { config_ids: configIds, enabled }
  })
}

/** 获取数据源表结构 */
export function getAdminDatasourceSchema(datasourceId: string): Promise<ApiResponse<{ tables: Array<{ table_name: string; description?: string; business_desc?: string; columns?: Array<{ name: string; type: string; mysql_type?: string; description?: string }> }> }>> {
  return request({
    url: `${ADMIN_DATASOURCE_API_PREFIX}/${datasourceId}/schema`,
    method: 'get'
  })
}

export function getDatasourceSchema(datasourceId: string): Promise<ApiResponse<{ tables: Array<{ table_name: string; description?: string; business_desc?: string; columns?: Array<{ name: string; type: string; mysql_type?: string; description?: string }> }> }>> {
  return request({
    url: `/agents/api/chatdata/datasources/${datasourceId}/schema`,
    method: 'get'
  })
}

/** 获取收藏查询 */
export function getQueryFavorites(params: {
  datasource_id: string
  limit?: number
  query_type?: 'sql' | 'builder'
}): Promise<ApiResponse<{ queries: unknown[] }>> {
  return request({
    url: '/agents/api/chatdata/query-favorites',
    method: 'get',
    params
  })
}

/** 获取 SQL 查询历史 */
export function getQueryHistory(params: {
  datasource_id: string
  page?: number
  page_size?: number
  source?: 'all' | 'sql' | 'agent' | 'builder' | 'dashboard'
  status?: 'all' | 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'timeout' | 'kill_failed'
  start_time?: string
  end_time?: string
}): Promise<ApiResponse<{ queries: SqlHistoryItem[]; total: number; page: number; page_size: number }>> {
  return request({
    url: '/agents/api/chatdata/query-history',
    method: 'get',
    params
  })
}

/** 获取全局 SQL 查询历史 */
export function getGlobalQueryHistory(params: {
  datasource_id?: string
  semantic_config_id?: string
  user_id?: string
  username?: string
  keyword?: string
  page?: number
  page_size?: number
  source?: 'all' | 'sql' | 'agent' | 'builder' | 'dashboard'
  status?: 'all' | 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'timeout' | 'kill_failed'
  start_time?: string
  end_time?: string
}): Promise<ApiResponse<{ queries: SqlHistoryItem[]; total: number; page: number; page_size: number }>> {
  return request({
    url: '/agents/api/chatdata/admin/query-history',
    method: 'get',
    params
  })
}

/** 创建收藏查询 */
export function createQueryFavorite(data: {
  datasource_id: string
  query_type: 'sql' | 'builder'
  favorite_title: string
  query_text: string
  builder_config?: Record<string, unknown>
  semantic_config_id?: string
}): Promise<ApiResponse<Record<string, unknown>>> {
  return request({
    url: '/agents/api/chatdata/query-favorites',
    method: 'post',
    data
  })
}

/** 更新收藏查询 */
export function updateQueryFavorite(id: number | string, data: {
  favorite_title?: string
  query_text?: string
  builder_config?: Record<string, unknown>
  semantic_config_id?: string
}): Promise<ApiResponse<Record<string, unknown>>> {
  return request({
    url: `/agents/api/chatdata/query-favorites/${id}`,
    method: 'put',
    data
  })
}

/** 删除收藏查询 */
export function deleteQueryFavorite(id: number | string): Promise<ApiResponse<{ id: number | string }>> {
  return request({
    url: `/agents/api/chatdata/query-favorites/${id}`,
    method: 'delete'
  })
}

// ============ 元数据管理 API（Admin：全局枚举） ============

/** 后台：全局枚举列表（keyword 按名称/说明模糊过滤；businessDomain 按域过滤，不传返回全部域） */
export function getAdminMetaEnums(params?: { keyword?: string; business_domain?: string }): Promise<ApiResponse<MetaGlobalEnum[]>> {
  // business_domain 空串表示「仅通用域」，全局 tansParams 会丢弃空串参数，这里显式拼查询串保留空值
  const query = new URLSearchParams()
  if (params?.keyword) query.set('keyword', params.keyword)
  if (params?.business_domain !== undefined) query.set('business_domain', params.business_domain)
  const queryString = query.toString()
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/enums${queryString ? `?${queryString}` : ''}`,
    method: 'get'
  })
}

/** 后台：已有全局枚举的业务域去重清单（供域选择器） */
export function getAdminMetaEnumDomains(): Promise<ApiResponse<{ domains: string[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/enums/domains`,
    method: 'get'
  })
}

/** 后台：全局枚举详情（按业务域 + 枚举名定位） */
export function getAdminMetaEnum(enumName: string, businessDomain?: string): Promise<ApiResponse<MetaGlobalEnum>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/enums/${encodeURIComponent(enumName)}`,
    method: 'get',
    params: businessDomain ? { business_domain: businessDomain } : undefined
  })
}

/** 后台：查询全局枚举的数据字典引用方（删除前确认引用范围） */
export function getAdminMetaEnumRefs(
  enumName: string,
  businessDomain?: string
): Promise<ApiResponse<{ business_domain: string; enum_name: string; refs: MetaGlobalEnumRef[]; ref_count: number }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/enums/${encodeURIComponent(enumName)}/refs`,
    method: 'get',
    params: businessDomain ? { business_domain: businessDomain } : undefined
  })
}

/** 后台：按 (business_domain, enum_name) 创建/更新全局枚举（软删行自动复用恢复）。
 * allow_overwrite 仅编辑既有枚举时传 true；新建/存为模板保持 false，同域同名活跃枚举已存在时后端拒绝。 */
export function upsertAdminMetaEnum(
  enumName: string,
  data: { business_domain?: string; enum_desc: string; enum_items: MetaGlobalEnumValueItem[]; allow_overwrite?: boolean }
): Promise<ApiResponse<MetaGlobalEnum>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/enums/${encodeURIComponent(enumName)}`,
    method: 'put',
    data
  })
}

/** 后台：删除全局枚举（软删；仍被引用时后端拒绝并返回引用位置） */
export function deleteAdminMetaEnum(enumName: string, businessDomain?: string): Promise<ApiResponse<{ business_domain: string; enum_name: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/enums/${encodeURIComponent(enumName)}`,
    method: 'delete',
    params: businessDomain ? { business_domain: businessDomain } : undefined
  })
}

/** 后台：从文本提取全局枚举值候选（复用字段字典生成链路），不直接保存 */
export function generateAdminMetaEnumItems(text: string): Promise<ApiResponse<{ enum_items: MetaGlobalEnumValueItem[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/enums/generate`,
    method: 'post',
    data: { text },
    timeout: 120000 // LLM 生成，超过全局 30s
  })
}

export * from './ontology'
