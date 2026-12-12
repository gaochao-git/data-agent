/**
 * 本体后台管理 API
 * 与 admin/meta/ontology 路由一一对应；从 index.ts 拆出以控制单文件行数。
 */

import request from '@/utils/request'
import { CHATDATA_API_PREFIX } from './constants'
import type {
  ApiResponse,
  OntologyActionExecutionItem,
  OntologyActionTypeItem,
  OntologyActionTypePayload,
  OntologyActionTypeTestRunResult,
  OntologyItem,
  OntologyObjectInstance,
  OntologySourceBinding,
  OntologyObjectFilter,
  OntologyObjectListResult,
  OntologyObjectSearchResult,
  OntologyObjectSort,
  OntologyObjectTypeItem,
  OntologyObjectTypeStatus,
  OntologyPropertyItem,
  OntologyRelationTypeItem,
} from '../types'

// ============ 元数据管理 API（Admin：本体 Ontology） ============

/** 后台：本体一致性检查结果条目（与后端 findings 同构，category 恒为 ontology） */
export interface OntologyConsistencyFinding {
  code: string
  severity: 'error' | 'warning' | 'info'
  category: 'ontology'
  message: string
  targets: string[]
}

/** 后台：本体一致性健康巡检报告 */
export interface OntologyConsistencyReport {
  group_count: number
  object_type_count: number
  findings: OntologyConsistencyFinding[]
  summary: { error: number; warning: number; info: number }
  healthy: boolean
}

export interface OntologyModelingIssue {
  code: string
  subject: string
  message: string
}

export interface OntologyModelingPreviewResult {
  digest: string
  format: string
  schema_version: number
  ontology: {
    ontology_name: string
    display_name: string
    /** 整包导入模式：本体不存在为 create（整包新建），已存在为 update（整包覆盖更新） */
    action: 'create' | 'update' | string
    exists: boolean
  }
  scope: {
    datasource_group_name: string
    datasource_group_id: string
    source_type: string
    database: string
    /** 主文件是否声明并解析到数据源组；false 表示先建模、后续在对象编辑中绑定 */
    bound: boolean
  }
  summary: {
    object_count: number
    relation_count: number
    physical_source_count: number
    object_actions: Record<string, number>
    relation_actions: Record<string, number>
    blocking_issue_count: number
    warning_count: number
  }
  objects: Array<{
    action: 'create' | 'update' | string
    object_type_name: string
    display_name: string
    physical_source: {
      source_type: string
      database: string
      table: string
    } | null
    /** bound 已绑定；unbound 未声明物理来源（导入后绑定）；unresolved 声明了但解析不到表 */
    binding_status: 'bound' | 'unbound' | 'unresolved' | string
    physical_table: string
    source_kind: string
    exists: boolean
    status: string
    property_count: number
  }>
  relations: Array<{
    action: 'create' | 'update' | string
    relation_type_name: string
    from_object_type_name: string
    to_object_type_name: string
    multiplicity: string
    exists: boolean
  }>
  blocking_issues: OntologyModelingIssue[]
  warnings: OntologyModelingIssue[]
  can_apply: boolean
}

export interface OntologyModelingApplyResult {
  digest: string
  ontology: {
    ontology_name: string
    action: 'create' | 'update' | string
  }
  objects: Array<{
    object_type_name: string
    status: 'applied' | string
  }>
  relations: Array<{
    relation_type_name: string
    status: 'applied' | string
  }>
  readback: {
    objects: Array<{
      object_type_name: string
      physical_table: string
      source_kind: string
      property_count: number
    }>
    relations: Array<{
      relation_type_name: string
      from_object_type_name: string
      to_object_type_name: string
    }>
  }
}

/** 后台：本体物理来源一致性健康巡检（手动触发，只巡检不阻断） */
export function checkAdminOntologyConsistency(
  ontologyId?: number
): Promise<ApiResponse<OntologyConsistencyReport>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/consistency-check`,
    method: 'get',
    params: ontologyId != null ? { ontology_id: ontologyId } : undefined
  })
}

/** 后台：上传建模 zip，按主文件声明的数据源组预览物理源本体建模文件。 */
export function previewAdminOntologyModelingZip(
  file: File
): Promise<ApiResponse<OntologyModelingPreviewResult>> {
  const form = new FormData()
  form.append('file', file)
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/modeling/preview-zip`,
    method: 'post',
    data: form,
    headers: { 'Content-Type': 'multipart/form-data' }
  })
}

/** 后台：上传建模 zip，使用预览摘要确认后在单事务内应用。 */
export function applyAdminOntologyModelingZip(
  file: File,
  expectedDigest: string
): Promise<ApiResponse<OntologyModelingApplyResult>> {
  const form = new FormData()
  form.append('file', file)
  form.append('expected_digest', expectedDigest)
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/modeling/apply-zip`,
    method: 'post',
    data: form,
    headers: { 'Content-Type': 'multipart/form-data' }
  })
}

/** 后台：本体列表（本体=对象类型容器，纯语义容器不绑数据源组） */
export function getAdminOntologies(): Promise<ApiResponse<{ ontologies: OntologyItem[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/ontologies`,
    method: 'get'
  })
}

/** 后台：创建/编辑本体（不绑数据源组；编辑活跃本体需 allow_overwrite=true） */
export function upsertAdminOntology(
  ontologyName: string,
  data: {
    display_name?: string
    description?: string
    allow_overwrite?: boolean
  }
): Promise<ApiResponse<OntologyItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/ontologies/${encodeURIComponent(ontologyName)}`,
    method: 'put',
    data
  })
}

/** 后台：删除本体（软删；挂有活跃对象时拒绝） */
export function deleteAdminOntology(ontologyName: string): Promise<ApiResponse<{ ontology_name: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/ontologies/${encodeURIComponent(ontologyName)}`,
    method: 'delete'
  })
}

/** 后台：本体对象类型列表（keyword 按名称/展示名/描述模糊过滤；status/ontology_id 精确过滤） */
export function getAdminOntologyObjectTypes(params?: {
  keyword?: string
  status?: string
  ontology_id?: number
}): Promise<ApiResponse<{ object_types: OntologyObjectTypeItem[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types`,
    method: 'get',
    params
  })
}

/** 后台：对象实例分页列表（标题键/主键搜索） */
export function listAdminOntologyObjects(
  objectType: string,
  params: { keyword?: string; limit?: number; offset?: number } = {}
): Promise<ApiResponse<OntologyObjectListResult>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types/${encodeURIComponent(objectType)}/objects`,
    method: 'get',
    params
  })
}

/** 后台：通用对象实例查询（关键词 + 属性过滤 + 排序 + 分页） */
export function searchAdminOntologyObjects(
  objectType: string,
  payload: {
    keyword?: string
    filters?: OntologyObjectFilter[]
    sort?: OntologyObjectSort[]
    limit?: number
    offset?: number
    member_datasource_ids?: string[]
    semantic_config_id?: string
    include_derived_properties?: string[]
  } = {}
): Promise<ApiResponse<OntologyObjectSearchResult>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types/${encodeURIComponent(objectType)}/objects/search`,
    method: 'post',
    data: payload
  })
}

/** 后台：Action Type 定义列表 */
export function getAdminOntologyActionTypes(objectType?: string): Promise<ApiResponse<{ action_types: OntologyActionTypeItem[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/action-types`,
    method: 'get',
    params: objectType ? { object_type: objectType } : undefined
  })
}

/** 后台：Action Type 定义详情 */
export function getAdminOntologyActionType(name: string): Promise<ApiResponse<OntologyActionTypeItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/action-types/${encodeURIComponent(name)}`,
    method: 'get'
  })
}

/** 后台：创建/编辑 Action Type 定义 */
export function upsertAdminOntologyActionType(
  name: string,
  data: OntologyActionTypePayload
): Promise<ApiResponse<OntologyActionTypeItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/action-types/${encodeURIComponent(name)}`,
    method: 'put',
    data
  })
}

/** 后台：删除 Action Type 定义（软删） */
export function deleteAdminOntologyActionType(name: string): Promise<ApiResponse<{ action_type_name: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/action-types/${encodeURIComponent(name)}`,
    method: 'delete'
  })
}

/** 后台：试运行 Action Type（只校验参数，不写对象） */
export function testRunAdminOntologyActionType(
  name: string,
  parameters: Record<string, unknown>
): Promise<ApiResponse<OntologyActionTypeTestRunResult>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/action-types/${encodeURIComponent(name)}/test-run`,
    method: 'post',
    data: { parameters }
  })
}

/** 后台：Action Type 执行审计（Observability） */
export function getAdminOntologyActionTypeExecutions(
  name: string,
  objectKey = '',
  limit = 50
): Promise<ApiResponse<{ executions: OntologyActionExecutionItem[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/action-types/${encodeURIComponent(name)}/executions`,
    method: 'get',
    params: { object_key: objectKey || undefined, limit }
  })
}

/** 后台：执行 Action Type（写对象覆盖层 + 审计） */
export function executeAdminOntologyActionType(
  name: string,
  objectKey: string,
  parameters: Record<string, unknown>
): Promise<ApiResponse<{ execution: Record<string, unknown>; object_type_name: string; object_key: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/action-types/${encodeURIComponent(name)}/execute`,
    method: 'post',
    data: { object_key: objectKey, parameters }
  })
}

/** 后台：按对象主键读取对象实例（数据库只读投影） */
export function readAdminOntologyObject(
  objectTypeName: string,
  objectKey: string,
  memberDatasourceIds: string[] = [],
  semanticConfigId?: string
): Promise<ApiResponse<OntologyObjectInstance>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types/${encodeURIComponent(objectTypeName)}/objects/read`,
    method: 'get',
    params: {
      object_key: objectKey,
      ...(memberDatasourceIds[0] ? { member_datasource_id: memberDatasourceIds[0] } : {}),
      ...(semanticConfigId ? { semantic_config_id: semanticConfigId } : {})
    }
  })
}

/** 后台：本体对象类型详情（含属性集与绑定） */
export function getAdminOntologyObjectType(objectTypeName: string): Promise<ApiResponse<OntologyObjectTypeItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types/${encodeURIComponent(objectTypeName)}`,
    method: 'get'
  })
}

/** 后台：创建/整体编辑本体对象类型（元数据 + 属性集 + 映射一次性提交）。
 * 编辑既有活跃对象类型 allow_overwrite=true；映射/主键/标题键等破坏性变更需 confirm_destructive=true。 */
export function upsertAdminOntologyObjectType(
  objectTypeName: string,
  data: {
    display_name: string
    description?: string
    write_mode?: 'read_only' | 'action_writable' | 'action_created'
    ontology_id?: number | null
    properties: OntologyPropertyItem[]
    allow_overwrite?: boolean
    confirm_destructive?: boolean
  }
): Promise<ApiResponse<OntologyObjectTypeItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types/${encodeURIComponent(objectTypeName)}`,
    method: 'put',
    data
  })
}

/** 后台：删除本体对象类型（软删；certified 拒绝，级联软删属性与关系类型） */
export function deleteAdminOntologyObjectType(objectTypeName: string): Promise<ApiResponse<{ object_type_name: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types/${encodeURIComponent(objectTypeName)}`,
    method: 'delete'
  })
}

/** 后台：本体对象类型状态迁移（升级/降级/废弃；关系类型状态按对象类型自动级联降级，升级手动） */
export function changeAdminOntologyObjectTypeStatus(
  objectTypeName: string,
  data: {
    status: OntologyObjectTypeStatus
    deprecation_reason?: string
    deprecated_until?: string
    successor_object_type_name?: string
    confirm_destructive?: boolean
  }
): Promise<ApiResponse<OntologyObjectTypeItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types/${encodeURIComponent(objectTypeName)}/status`,
    method: 'post',
    data
  })
}

/** 后台：对象本体归属变更（拖拽换本体窄写路径；ontologyId=null 表示移出本体） */
export function changeAdminOntologyObjectTypeOntology(
  objectTypeName: string,
  ontologyId: number | null
): Promise<ApiResponse<OntologyObjectTypeItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types/${encodeURIComponent(objectTypeName)}/ontology`,
    method: 'post',
    data: { ontology_id: ontologyId }
  })
}

/** 后台：本体关系列表（keyword 模糊过滤；from_object_type/to_object_type 按对象 API 名过滤） */
export function getAdminOntologyRelationTypes(params?: {
  keyword?: string
  from_object_type?: string
  to_object_type?: string
}): Promise<ApiResponse<{ relation_types: OntologyRelationTypeItem[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/relation-types`,
    method: 'get',
    params
  })
}

/** 后台：创建/编辑本体关系类型（连接对象类型/关联列/基数变更属破坏性，需 confirm_destructive=true） */
export function upsertAdminOntologyRelationType(
  relationTypeName: string,
  data: {
    from_object_type_name: string
    to_object_type_name: string
    multiplicity?: 'many_to_one' | 'one_to_one'
    from_columns: string[]
    to_columns: string[]
    from_display_name?: string
    to_display_name?: string
    from_verbalize?: string
    to_verbalize?: string
    description?: string
    allow_overwrite?: boolean
    confirm_destructive?: boolean
  }
): Promise<ApiResponse<OntologyRelationTypeItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/relation-types/${encodeURIComponent(relationTypeName)}`,
    method: 'put',
    data
  })
}

/** 后台：删除本体关系（软删） */
export function deleteAdminOntologyRelationType(relationTypeName: string): Promise<ApiResponse<{ relation_type_name: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/relation-types/${encodeURIComponent(relationTypeName)}`,
    method: 'delete'
  })
}

/** 后台：本体关系状态手动迁移（上限=两侧对象状态的较低者；deprecated 仅随对象级联不可手动迁移） */
export function changeAdminOntologyRelationTypeStatus(
  relationTypeName: string,
  data: { status: Exclude<OntologyObjectTypeStatus, 'deprecated'> }
): Promise<ApiResponse<OntologyRelationTypeItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/relation-types/${encodeURIComponent(relationTypeName)}/status`,
    method: 'post',
    data
  })
}

/** 后台：对象类型直接绑定数据源组物理表或 View */
export function setAdminOntologySourceBinding(
  objectTypeName: string,
  data: OntologySourceBinding
): Promise<ApiResponse<OntologySourceBinding>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/meta/ontology/object-types/${encodeURIComponent(objectTypeName)}/source-binding`,
    method: 'put',
    data
  })
}
