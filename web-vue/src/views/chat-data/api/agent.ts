/**
 * 智能体平台 API：会话/Run/工作区/文件、项目、模型、技能、插件、评测、定时任务与运行配置。
 * 本文件不得 import ChatData 数据查询业务 API/类型。
 */
import request from '@/utils/request'
import { CHATDATA_API_PREFIX } from './constants'
import requestStream from '@/utils/requestStream'
import type { AdminSkillInfo } from '../utils/skillAdmin'
import type {
  ChatDataProject,
  ChatDataProjectAssetDiff,
  ChatDataProjectCreatePayload,
  ChatDataProjectPermission,
  ChatDataProjectPermissionPayload,
  ChatDataProjectSourceSpec,
  ChatDataProjectUpdatePayload,
  ChatDataProjectUpdateResult,
  ChatDataProjectDirectoryEntry,
  ChatDataProjectFileContent,
  ChatDataProjectFileEntry,
} from '../types/project'
import type {
  AgentScheduleItem,
  AgentScheduleOverview,
  AgentSchedulePayload,
  AgentScheduleRunItem,
  ChatDataModelOption,
  ChatDataModelRegistryItem,
  ChatDataRun,
  ChatDataRunInput,
  ChatDataSettingItem,
  ChatDataTokenUsage,
  ConversationGroupPage,
  ConversationItem,
  PluginInfo,
  PluginMcpToolInfo,
  SkillInfo,
  SkillVersionInfo,
  SubagentCompaction,
  SubagentContextUsage,
  SubagentSessionHistoryPage,
  SubagentTaskRecord,
  SubagentTrailItem,
  UserQuestionAnswer,
} from '../types/agent'
import type { ApiResponse } from '../types/shared'

const PROJECT_API_PREFIX = `${CHATDATA_API_PREFIX}/projects`

const ADMIN_PROJECT_API_PREFIX = `${CHATDATA_API_PREFIX}/admin/projects`

// ============ 通用智能体项目 API ============

export interface ProjectOfficeHtmlPreview {
  available: boolean
  reason?: string
  renderer?: 'officecli-html'
  html?: string
  truncated?: boolean
}

/** 公共只读：列出当前用户已授权的项目。 */
export function listProjects(): Promise<ApiResponse<{ projects: ChatDataProject[] }>> {
  return request({
    url: PROJECT_API_PREFIX,
    method: 'get'
  })
}

export function getProject(projectId: string): Promise<ApiResponse<ChatDataProject>> {
  return request({
    url: `${PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}`,
    method: 'get'
  })
}

/** 导出项目文件为 zip（保留完整目录结构）。 */
export function exportProjectZip(projectId: string): Promise<Blob> {
  return request({
    url: `${PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/export`,
    method: 'get',
    responseType: 'blob'
  }) as unknown as Promise<Blob>
}

/** 获取项目内 Office 文件的服务端 HTML 预览。 */
export function getProjectOfficeHtmlPreview(
  projectId: string,
  filePath: string
): Promise<ApiResponse<ProjectOfficeHtmlPreview>> {
  return request({
    url: `${PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files/office-preview`,
    method: 'get',
    params: { file_path: filePath }
  })
}

/** 项目文件清单：只含路径、大小与更新时间。 */
export function getProjectFiles(
  projectId: string
): Promise<ApiResponse<{
  files: ChatDataProjectFileEntry[]
  directories: ChatDataProjectDirectoryEntry[]
}>> {
  return request({
    url: `${PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files`,
    method: 'get'
  })
}

/** 读取单个项目文件正文（文本原文 / 二进制 base64 封装）。 */
export function getProjectFileContent(
  projectId: string,
  filePath: string
): Promise<ApiResponse<ChatDataProjectFileContent>> {
  return request({
    url: `${PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files/content`,
    method: 'get',
    params: { file_path: filePath }
  })
}

// ---------- 后台管理项目 API（全部管理操作） ----------

/** 后台管理：列出全部项目。 */
export function listAdminProjects(): Promise<ApiResponse<{ projects: ChatDataProject[] }>> {
  return request({
    url: ADMIN_PROJECT_API_PREFIX,
    method: 'get'
  })
}

/** 后台管理：项目来源声明与候选列表；来源由业务端口声明，前端不认具体业务概念。 */
export function getAdminProjectSourceSpecs(): Promise<ApiResponse<ChatDataProjectSourceSpec[]>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/source-specs`,
    method: 'get'
  })
}

export function getAdminProject(projectId: string): Promise<ApiResponse<ChatDataProject>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}`,
    method: 'get'
  })
}

export function createProject(
  data: ChatDataProjectCreatePayload
): Promise<ApiResponse<ChatDataProject>> {
  return request({
    url: ADMIN_PROJECT_API_PREFIX,
    method: 'post',
    data
  })
}

export function updateProject(
  projectId: string,
  data: ChatDataProjectUpdatePayload
): Promise<ApiResponse<ChatDataProjectUpdateResult>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}`,
    method: 'put',
    data
  })
}

export function deleteProject(projectId: string): Promise<ApiResponse<null>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}`,
    method: 'delete'
  })
}

/** 后台管理：预览数据源组资产刷新差异（不写文件）。 */
export function previewProjectAssetRefresh(
  projectId: string
): Promise<ApiResponse<ChatDataProjectAssetDiff>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/assets/refresh`,
    method: 'get'
  })
}

/** 后台管理：增量刷新数据源组语义资产；覆盖已有文件与删除文件需显式确认。 */
export function refreshProjectAssets(
  projectId: string,
  payload: { confirm_delete?: boolean; overwrite_conflicts?: boolean }
): Promise<ApiResponse<ChatDataProjectAssetDiff>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/assets/refresh`,
    method: 'post',
    data: payload
  })
}

/** 后台管理：导出项目文件为 zip（保留完整目录结构）。 */
export function exportAdminProjectZip(projectId: string): Promise<Blob> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/export`,
    method: 'get',
    responseType: 'blob'
  }) as unknown as Promise<Blob>
}

export function getAdminProjectPermissions(
  projectId: string
): Promise<ApiResponse<{ permissions: ChatDataProjectPermission[] }>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/permissions`,
    method: 'get'
  })
}

export function replaceProjectPermissions(
  projectId: string,
  permissions: ChatDataProjectPermissionPayload[]
): Promise<ApiResponse<{ permissions: ChatDataProjectPermission[] }>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/permissions`,
    method: 'put',
    data: { permissions }
  })
}

/** 后台管理：获取项目内 Office 文件的服务端 HTML 预览。 */
export function getAdminProjectOfficeHtmlPreview(
  projectId: string,
  filePath: string
): Promise<ApiResponse<ProjectOfficeHtmlPreview>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files/office-preview`,
    method: 'get',
    params: { file_path: filePath }
  })
}

/** 后台管理：项目文件清单。 */
export function getAdminProjectFiles(
  projectId: string
): Promise<ApiResponse<{
  files: ChatDataProjectFileEntry[]
  directories: ChatDataProjectDirectoryEntry[]
}>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files`,
    method: 'get'
  })
}

/** 后台管理：读取单个项目文件正文。 */
export function getAdminProjectFileContent(
  projectId: string,
  filePath: string
): Promise<ApiResponse<ChatDataProjectFileContent>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files/content`,
    method: 'get',
    params: { file_path: filePath }
  })
}

/** 后台管理：写入单个项目文件，只影响该文件。 */
export function putProjectFileContent(
  projectId: string,
  path: string,
  content: string,
  originalPath?: string
): Promise<ApiResponse<ChatDataProjectFileEntry>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files/content`,
    method: 'put',
    data: {
      path,
      content,
      ...(originalPath ? { original_path: originalPath } : {})
    }
  })
}

/** 后台管理：删除单个项目文件。 */
export function deleteProjectFileContent(
  projectId: string,
  filePath: string
): Promise<ApiResponse<null>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files/content`,
    method: 'delete',
    params: { file_path: filePath }
  })
}

/** 后台管理：创建项目目录，可一次创建多级路径。 */
export function createProjectDirectory(
  projectId: string,
  path: string
): Promise<ApiResponse<ChatDataProjectDirectoryEntry>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files/directories`,
    method: 'post',
    data: { path }
  })
}

/** 后台管理：移动或重命名项目文件、目录。 */
export function moveProjectNode(
  projectId: string,
  sourcePath: string,
  targetPath: string
): Promise<ApiResponse<{
  source_path: string
  target_path: string
  node_type: 'file' | 'dir'
}>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files/node`,
    method: 'put',
    data: {
      source_path: sourcePath,
      target_path: targetPath
    }
  })
}

/** 后台管理：递归删除项目目录。 */
export function deleteProjectDirectory(
  projectId: string,
  directoryPath: string
): Promise<ApiResponse<null>> {
  return request({
    url: `${ADMIN_PROJECT_API_PREFIX}/${encodeURIComponent(projectId)}/files/directories`,
    method: 'delete',
    params: { directory_path: directoryPath }
  })
}

// ============ 技能 API ============

export interface ChatDataRuntimeConfig {
  models: ChatDataModelOption[]
  /** 后端 ToolDeclaration 下发的工具展示名；前端本地映射只做兜底。 */
  tool_display_names?: Record<string, string>
  default_row_limit?: number
  query_cache_enabled?: boolean
}

type AdminModeApiOptions = { adminMode?: boolean }

const AGENT_EVALUATION_API_PREFIX = `${CHATDATA_API_PREFIX}/admin/agent-evaluations`

export interface AgentEvaluationCase {
  case_no: string
  question_text: string
  expected_answer: string
  remark_text?: string
  sort_no?: number
}

export interface AgentEvaluationCaseSet {
  case_set_id: string
  case_set_name: string
  case_count?: number
  cases?: AgentEvaluationCase[]
  create_by?: string
  create_by_name?: string
  update_by?: string
  update_by_name?: string
  create_time?: string | null
  update_time?: string | null
}

export type AgentEvaluationTaskStatus = 'not_started' | 'in_progress' | 'completed'

export type AgentEvaluationResultStatus = 'not_run' | 'passed' | 'failed'

export interface AgentEvaluationRunResult {
  case_no: string
  question_text: string
  expected_answer: string
  actual_answer: string
  result_status: AgentEvaluationResultStatus
  fail_reason: string
  sort_no?: number
}

export interface AgentEvaluationRun {
  run_id: string
  case_set_id: string
  task_description: string
  env_description: string
  task_status: AgentEvaluationTaskStatus
  task_result: string
  case_total?: number
  case_tested?: number
  case_passed?: number
  case_failed?: number
  accuracy_rate?: number | null
  results?: AgentEvaluationRunResult[]
  create_by?: string
  create_by_name?: string
  update_by?: string
  update_by_name?: string
  create_time?: string | null
  update_time?: string | null
}

/** 获取智能问数运行时配置 */
export function getChatDataConfig(): Promise<ApiResponse<ChatDataRuntimeConfig>> {
  return request({
    url: `/agents/api/chatdata/config`,
    method: 'get'
  })
}

export function listAgentEvaluationCaseSets(): Promise<ApiResponse<{ case_sets: AgentEvaluationCaseSet[] }>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/case-sets`,
    method: 'get'
  })
}

export function getAgentEvaluationCaseSet(caseSetId: string): Promise<ApiResponse<AgentEvaluationCaseSet>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/case-sets/${caseSetId}`,
    method: 'get'
  })
}

export function saveAgentEvaluationCaseSet(data: {
  case_set_id?: string
  case_set_name: string
  cases: AgentEvaluationCase[]
}): Promise<ApiResponse<AgentEvaluationCaseSet>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/case-sets`,
    method: 'post',
    data
  })
}

export function deleteAgentEvaluationCaseSet(caseSetId: string): Promise<ApiResponse<null>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/case-sets/${caseSetId}`,
    method: 'delete'
  })
}

export function createAgentEvaluationRun(data: {
  case_set_id: string
  task_description: string
}): Promise<ApiResponse<AgentEvaluationRun>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/runs`,
    method: 'post',
    data
  })
}

export function listAgentEvaluationRuns(params?: {
  case_set_id?: string
  page?: number
  page_size?: number
}): Promise<ApiResponse<{ runs: AgentEvaluationRun[]; total: number; page: number; page_size: number }>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/runs`,
    method: 'get',
    params
  })
}

export function getAgentEvaluationRun(runId: string): Promise<ApiResponse<AgentEvaluationRun>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/runs/${runId}`,
    method: 'get'
  })
}

export interface AgentEvaluationRunResultSave {
  case_no: string
  actual_answer: string
  result_status: AgentEvaluationResultStatus
  fail_reason: string
}

export function saveAgentEvaluationRun(runId: string, data: {
  task_description: string
  env_description: string
  task_status: AgentEvaluationTaskStatus
  task_result: string
  results?: AgentEvaluationRunResultSave[]
}): Promise<ApiResponse<AgentEvaluationRun>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/runs/${runId}`,
    method: 'put',
    data
  })
}

export function deleteAgentEvaluationRun(runId: string): Promise<ApiResponse<null>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/runs/${runId}`,
    method: 'delete'
  })
}

/** 切换评测任务状态（未开始 / 进行中 / 已完成） */
export function updateAgentEvaluationTaskStatus(
  runId: string,
  data: { task_status: AgentEvaluationTaskStatus }
): Promise<ApiResponse<AgentEvaluationRun>> {
  return request({
    url: `${AGENT_EVALUATION_API_PREFIX}/runs/${runId}/status`,
    method: 'put',
    data
  })
}

/** 获取专家技能列表 */
export function getSkills(params?: { search?: string; category?: string; scope?: 'all' | 'favorites' | 'mine' | 'system' | 'runtime'; project_id?: string }): Promise<ApiResponse<{ skills: SkillInfo[]; total: number }>> {
  return request({
    url: `/agents/api/chatdata/skills`,
    method: 'get',
    params
  })
}

export function createSkill(data: {
  skill_name?: string
  skill_title: string
  skill_desc?: string
  skill_category?: string
  visibility_type?: 'private' | 'global'
  content?: string
}): Promise<ApiResponse<SkillInfo & { content?: string }>> {
  return request({
    url: `/agents/api/chatdata/skills`,
    method: 'post',
    data
  })
}

export function publishSkill(skillId: string): Promise<ApiResponse<SkillInfo>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/publish`,
    method: 'post'
  })
}

export function updateSkill(skillId: string, data: {
  skill_title: string
  skill_desc?: string
  skill_category?: string
  visibility_type?: 'private' | 'global'
  content?: string
}): Promise<ApiResponse<SkillInfo & { content?: string }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}`,
    method: 'put',
    data
  })
}

export function deleteSkill(skillId: string): Promise<ApiResponse<{ deleted: boolean }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}`,
    method: 'delete'
  })
}

export function copySkill(skillId: string): Promise<ApiResponse<SkillInfo>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/copy`,
    method: 'post'
  })
}

export function getSkillVersions(skillId: string): Promise<ApiResponse<{ versions: SkillVersionInfo[]; total: number }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions`,
    method: 'get'
  })
}

export function getSkillVersion(skillId: string, versionNo: number): Promise<ApiResponse<SkillVersionInfo>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions/${versionNo}`,
    method: 'get'
  })
}

// 平台技能固定目录只有 references 与 assets；scripts（可执行脚本）因安全顾虑已整体移除
export type SkillFileDirName = 'references' | 'assets'

export function getSkillVersionFiles(skillId: string, versionNo: number): Promise<ApiResponse<{ references: string[]; assets: string[] }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions/${versionNo}/files`,
    method: 'get'
  })
}

export function getSkillVersionFile(skillId: string, versionNo: number, params: { dir_name: SkillFileDirName; file_path: string }): Promise<ApiResponse<{ dir_name: string; file_path: string; content: string }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions/${versionNo}/files/content`,
    method: 'get',
    params
  })
}

export function saveSkillVersionFile(skillId: string, versionNo: number, data: { dir_name: SkillFileDirName; file_path: string; content: string }): Promise<ApiResponse<{ saved: boolean; skill_version_no?: number }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions/${versionNo}/files`,
    method: 'put',
    data
  })
}

export function deleteSkillVersionFile(skillId: string, versionNo: number, params: { dir_name: SkillFileDirName; file_path: string }): Promise<ApiResponse<{ deleted: boolean; skill_version_no?: number }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions/${versionNo}/files`,
    method: 'delete',
    params
  })
}

export function uploadSkillVersionFile(skillId: string, versionNo: number, data: { dir_name: SkillFileDirName; file: File }): Promise<ApiResponse<{ dir_name: string; file_path: string; skill_version_no?: number; uploaded: boolean }>> {
  const formData = new FormData()
  formData.append('dir_name', data.dir_name)
  formData.append('file', data.file)
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions/${versionNo}/files/upload`,
    method: 'post',
    data: formData,
    headers: { 'Content-Type': 'multipart/form-data' }
  })
}

/** 读取技能版本原始字节文件（图片/PDF 等二进制预览，返回 Blob）。 */
export function getSkillVersionRawFile(skillId: string, versionNo: number, params: { dir_name: SkillFileDirName; file_path: string }): Promise<Blob> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions/${versionNo}/files/raw`,
    method: 'get',
    params,
    responseType: 'blob'
  }) as unknown as Promise<Blob>
}

export interface SkillOfficeHtmlPreview {
  available: boolean
  reason?: string
  renderer?: 'officecli-html'
  html?: string
  truncated?: boolean
}

/** 获取技能版本 Office 文件的服务端 HTML 预览（复用主对话 OfficeCLI 引擎）。 */
export function getSkillVersionOfficeHtmlPreview(skillId: string, versionNo: number, params: { dir_name: SkillFileDirName; file_path: string }): Promise<ApiResponse<SkillOfficeHtmlPreview>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions/${versionNo}/files/office-preview`,
    method: 'get',
    params
  })
}

export function rollbackSkillVersion(skillId: string, versionNo: number): Promise<ApiResponse<SkillInfo>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/versions/${versionNo}/rollback`,
    method: 'post'
  })
}

export function favoriteSkill(skillId: string): Promise<ApiResponse<{ skill_id: string; favorite: boolean }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/favorite`,
    method: 'post'
  })
}

export function unfavoriteSkill(skillId: string): Promise<ApiResponse<{ skill_id: string; favorite: boolean }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillId}/favorite`,
    method: 'delete'
  })
}

/** 获取专家技能详情 */
export function getSkill(skillName: string): Promise<ApiResponse<SkillInfo & { content?: string; references?: string[] }>> {
  return request({
    url: `/agents/api/chatdata/skills/${skillName}`,
    method: 'get'
  })
}

// ============ 会话 API ============

/** 获取会话列表 */
export function getConversations(
  agentId: string,
  pagination?: {
    page?: number
    page_size?: number
    view?: 'flat' | 'grouped'
    group_key?: string
    cursor?: string
  }
): Promise<ApiResponse<ConversationItem[] | {
  conversations?: ConversationItem[]
  groups?: ConversationGroupPage[]
  page?: number
  page_size?: number
  has_more?: boolean
}>> {
  return request({
    url: '/agents/api/chatdata/conversations',
    method: 'get',
    params: { agent_id: agentId, ...pagination }
  })
}

/** 创建会话 */
export function createConversation(data: {
  agent_id: string
  datasource_id?: string
  project_id?: string
  title?: string
}): Promise<ApiResponse<{ id: string; project_id?: string; conversation?: ConversationItem; create_time?: string }>> {
  return request({
    url: '/agents/api/chatdata/conversations',
    method: 'post',
    data
  })
}

export interface ConversationWorkspaceFile {
  path: string
  relative_path: string
  directory: string
  name: string
  size: number
  mtime: number
  source: string
  artifact_type?: string
  renderer?: string
  artifact_payload?: unknown
  chart_spec?: unknown
  dashboard_spec?: unknown
}

export interface ConversationWorkspaceDirectory {
  path: string
  relative_path: string
  directory: string
  name: string
  mtime: number
  source: string
}

export interface ConversationWorkspaceUsage {
  used_bytes: number
  limit_bytes: number
  limit_mb: number
  percentage: number
}

export interface ConversationWorkspaceFileContent {
  path: string
  relative_path: string
  content: string
  size: number
  mtime: number
}

/** 获取会话工作区文件。 */
export function getConversationWorkspaceFiles(conversationId: string): Promise<ApiResponse<{ files: ConversationWorkspaceFile[]; directories?: ConversationWorkspaceDirectory[]; usage?: ConversationWorkspaceUsage }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/workspace-files`,
    method: 'get'
  })
}

/**
 * 把前端内部使用的相对路径 key（如 workspace/a.md）转成后端唯一接受的
 * 规范形式 /mnt/user-data/workspace/a.md。规范形式直接透传。
 */
export function toCanonicalWorkspacePath(path: string): string {
  const value = String(path || '').trim().replace(/\\/g, '/')
  if (!value || value.startsWith('/mnt/user-data/') || value.startsWith('/mnt/skills/')) return value
  return `/mnt/user-data/${value.replace(/^\/+/, '')}`
}

/** 删除会话工作区中的单个文件。SQL 查询结果需留存审计，后端会拒绝并返回业务错误。 */
export function deleteConversationWorkspaceFile(
  conversationId: string,
  path: string,
): Promise<ApiResponse<{ path: string; type: string; record_cleaned: boolean }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/workspace-files`,
    method: 'delete',
    params: { path: toCanonicalWorkspacePath(path) }
  })
}

/** 读取会话工作区文本文件。 */
export function getConversationWorkspaceFileContent(conversationId: string, path: string, refreshToken?: string): Promise<ApiResponse<ConversationWorkspaceFileContent>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/workspace-files/content`,
    method: 'get',
    params: refreshToken ? { path: toCanonicalWorkspacePath(path), _refresh: refreshToken } : { path: toCanonicalWorkspacePath(path) }
  })
}

/** 批量读取会话工作区文本文件：一次请求取回多个文件正文，缺失的路径进 missing。 */
export function getConversationWorkspaceFileContents(
  conversationId: string,
  paths: string[]
): Promise<ApiResponse<{ contents: Record<string, string>; missing: string[] }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/workspace-files/contents`,
    method: 'post',
    data: { paths }
  })
}

/** 保存会话工作区中已存在的文本文件。 */
export function saveConversationWorkspaceFile(
  conversationId: string,
  path: string,
  content: string,
  expectedMtime: number,
): Promise<ApiResponse<{ path: string; bytes: number; mtime: number; saved: boolean }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/workspace-files/content`,
    method: 'put',
    data: {
      path: toCanonicalWorkspacePath(path),
      content,
      expected_mtime: expectedMtime,
    },
  })
}

/** 读取工作区原始字节文件（PDF/Word 等二进制预览，返回 Blob） */
export function getConversationWorkspaceRawFile(conversationId: string, path: string, refreshToken?: string): Promise<Blob> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/workspace-files/raw`,
    method: 'get',
    params: refreshToken ? { path: toCanonicalWorkspacePath(path), _refresh: refreshToken } : { path: toCanonicalWorkspacePath(path) },
    responseType: 'blob',
  }) as unknown as Promise<Blob>
}

/**
 * 打包下载会话工作区顶层目录（当前仅 outputs），返回 zip Blob。
 * 业务错误（超过压缩包大小上限 / 目录为空 / 无权访问）以 HTTP 200 + JSON 体返回，
 * 调用方需检查 blob.type 后自行解析 msg 提示。
 */
export function getConversationWorkspaceArchive(conversationId: string, directory: string): Promise<Blob> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/workspace-files/archive`,
    method: 'get',
    params: { directory },
    responseType: 'blob',
    timeout: 120000,
  }) as unknown as Promise<Blob>
}

export interface ConversationWorkspaceOfficeHtmlPreview {
  available: boolean
  reason?: string
  renderer?: 'officecli-html'
  html?: string
  truncated?: boolean
}

/** 获取沙箱 OfficeCLI 生成的 Word HTML 预览；不可用时由调用方回退本地渲染。 */
export function getConversationWorkspaceOfficeHtmlPreview(
  conversationId: string,
  path: string,
  refreshToken?: string,
): Promise<ApiResponse<ConversationWorkspaceOfficeHtmlPreview>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/workspace-files/office-html`,
    method: 'get',
    params: refreshToken ? { path: toCanonicalWorkspacePath(path), _refresh: refreshToken } : { path: toCanonicalWorkspacePath(path) },
  })
}

export function importConversationWorkspaceSkill(conversationId: string, data: { skill_dir_path: string }): Promise<ApiResponse<SkillInfo & { content?: string }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/workspace-skills/import`,
    method: 'post',
    data: { skill_dir_path: toCanonicalWorkspacePath(data.skill_dir_path) },
    timeout: 120000, // 目录打包下载，超过全局 30s
  })
}

// ============ 文件上传 ============

export interface UploadedFileInfo {
  file_id: string
  original_filename: string
  file_type: string
  file_size: number
  // 上传后实际存储文件名（去重后可能与 original_filename 不同），用于拼装可访问路径
  storage_dir: string
}

/** 上传文件（落盘到会话工作区 uploads，解析由 agent 按需进行） */
export function uploadFile(conversationId: string, file: File): Promise<ApiResponse<UploadedFileInfo>> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('thread_id', conversationId)
  return request({
    url: '/agents/api/chatdata/uploaded-files/upload',
    method: 'post',
    data: formData,
    headers: { 'Content-Type': 'multipart/form-data' }
  })
}

/** 删除已上传的附件（同时清理 uploads 文件和 uploaded_files 记录） */
export function deleteUploadedFile(fileId: string): Promise<ApiResponse<{ file_id: string }>> {
  return request({
    url: `/agents/api/chatdata/uploaded-files/${fileId}`,
    method: 'delete'
  })
}

/** 修改会话标题（后端仅开放 title 子资源，标题会被截断到 20 字） */
export function updateConversationTitle(
  conversationId: string,
  title: string
): Promise<ApiResponse<{ id: string; title: string }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/title`,
    method: 'put',
    data: { title }
  })
}

/** 生成会话标题 */
export function generateConversationTitle(
  conversationId: string,
  modelId?: string
): Promise<ApiResponse<{ title: string }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/title`,
    method: 'post',
    data: modelId ? { model_id: modelId } : undefined
  })
}

/** 切换会话收藏状态（收藏的会话置顶显示） */
export function toggleConversationFavorite(
  conversationId: string
): Promise<ApiResponse<{ id: string; is_favorited: boolean }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/favorite`,
    method: 'post'
  })
}

export function getConversationQueryResult<T = unknown>(conversationId: string, resultId: string): Promise<ApiResponse<T>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/query-results/${resultId}`,
    method: 'get',
  })
}

// ============ 流式 API (SSE) ============

/** 在会话内创建一次运行（提交本轮用户消息并启动执行）。 */
export function startRun(conversationId: string, data: {
  query: string
  agent_id: string
  options?: Record<string, unknown>
  file_ids?: string[]
  queued_message_id?: string
  preserve_queued_messages?: boolean
  /** 用户点击发送的客户端时刻（epoch 毫秒），服务端作 harness 计时起点 */
  client_timestamp_ms?: number
}, signal?: AbortSignal): Promise<Response> {
  return requestStream({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs`,
    method: 'post',
    data,
    signal
  })
}

/** 向运行中的智能体追加一条输入。 */
export function createRunInput(
  conversationId: string,
  runId: string,
  query: string,
  queueType?: 'next-step' | 'next-turn',
  meta?: { file_selections?: string[]; quoted_snippets?: Array<{ text: string }>; file_ids?: string[] },
): Promise<ApiResponse<ChatDataRunInput>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs/${runId}/inputs`,
    method: 'post',
    data: {
      query,
      ...(queueType ? { queue_type: queueType } : {}),
      // 随行引用/附件快照：服务端存引用，续跑执行时统一校验解析
      ...(meta?.file_selections?.length ? { file_selections: meta.file_selections } : {}),
      ...(meta?.quoted_snippets?.length ? { quoted_snippets: meta.quoted_snippets } : {}),
      ...(meta?.file_ids?.length ? { file_ids: meta.file_ids } : {}),
    },
  })
}

/** 取消当前运行；未消费的排队输入由下一次运行接管。 */
export function cancelRun(
  conversationId: string,
  runId: string,
): Promise<ApiResponse<ChatDataRun>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs/${runId}/cancel`,
    method: 'post',
  })
}

/** 编辑排队中的运行输入内容或切换队列类型。 */
export function updateRunInput(
  conversationId: string,
  runId: string,
  inputId: string,
  payload: { query?: string; queueType?: 'next-step' | 'next-turn' },
): Promise<ApiResponse<ChatDataRunInput>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs/${runId}/inputs/${inputId}`,
    method: 'patch',
    data: {
      ...(payload.query !== undefined ? { query: payload.query } : {}),
      ...(payload.queueType ? { queue_type: payload.queueType } : {}),
    },
  })
}

/** 删除仍在排队等待注入的运行输入。 */
export function deleteRunInput(
  conversationId: string,
  runId: string,
  inputId: string,
): Promise<ApiResponse<{ id: string }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs/${runId}/inputs/${inputId}`,
    method: 'delete',
  })
}

/** 列出会话最近的运行（最新在前），供页面刷新后恢复。 */
export function listRuns(
  conversationId: string,
  limit = 10,
): Promise<ApiResponse<{ runs: ChatDataRun[] }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs`,
    method: 'get',
    params: { limit },
  })
}

/** 读取单个运行的当前状态与恢复信息。 */
export function getRun(
  conversationId: string,
  runId: string,
): Promise<ApiResponse<ChatDataRun>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs/${runId}`,
    method: 'get',
  })
}

/** 列出某个运行排队的输入。 */
export function listRunInputs(
  conversationId: string,
  runId: string,
): Promise<ApiResponse<{ inputs: ChatDataRunInput[] }>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs/${runId}/inputs`,
    method: 'get',
  })
}

/** 读取当前会话的后台子智能体任务；刷新页面后据此恢复任务面板。 */
export async function listSubagentTasks(
  conversationId: string,
  options?: { status?: string; limit?: number; includeActive?: boolean },
): Promise<SubagentTaskRecord[]> {
  const response = await request({
    url: `/agents/api/chatdata/conversations/${conversationId}/subagent-tasks`,
    method: 'get',
    params: {
      ...(options?.status ? { status: options.status } : {}),
      ...(options?.limit ? { limit: options.limit } : {}),
      ...(options?.includeActive ? { include_active: true } : {}),
    },
  })
  return Array.isArray(response.data?.tasks) ? response.data.tasks as SubagentTaskRecord[] : []
}

/** 读取单个任务详情；history 视图不返回过程与用量明细，分别由子会话历史、用量接口补齐。 */
export async function getSubagentTask(
  conversationId: string,
  taskId: string,
  options?: { view?: 'full' | 'history' },
): Promise<SubagentTaskRecord> {
  const response = await request({
    url: `/agents/api/chatdata/conversations/${conversationId}/subagent-tasks/${taskId}`,
    method: 'get',
    params: options?.view ? { view: options.view } : undefined,
  })
  return response.data as SubagentTaskRecord
}

/** 请求取消后台任务；跨 worker 在下一次心跳生效。 */
export async function cancelSubagentTask(conversationId: string, taskId: string): Promise<SubagentTaskRecord> {
  const response = await request({
    url: `/agents/api/chatdata/conversations/${conversationId}/subagent-tasks/${taskId}/cancel`,
    method: 'post',
  })
  return response.data as SubagentTaskRecord
}

export interface CloseSubagentSessionResult {
  task_id: string
  session_id: string
  session_status: 'open' | 'closed'
  session_closed_at: string | null
}

/** 用户关闭终态子智能体会话，释放当前主对话的子智能体额度；历史仍可查看。 */
export async function closeSubagentSession(
  conversationId: string,
  taskId: string,
): Promise<CloseSubagentSessionResult> {
  const response = await request({
    url: `/agents/api/chatdata/conversations/${conversationId}/subagent-tasks/${taskId}/close-session`,
    method: 'post',
  })
  return response.data as CloseSubagentSessionResult
}

export interface SubagentTaskTrailSnapshot {
  available: boolean
  trail?: SubagentTrailItem[]
  compactions?: SubagentCompaction[]
  cursor?: string
}

/** 读取运行中任务的过程快照与续传游标；不可用时返回 available=false，由调用方回退全量重放。 */
export async function getSubagentTaskTrail(
  conversationId: string,
  taskId: string,
): Promise<SubagentTaskTrailSnapshot> {
  const response = await request({
    url: `/agents/api/chatdata/conversations/${conversationId}/subagent-tasks/${taskId}/trail`,
    method: 'get',
  })
  return (response.data || { available: false }) as SubagentTaskTrailSnapshot
}

export interface SubagentTaskUsageDetail {
  subagent_context_usage?: SubagentContextUsage
  subagent_token_usage_detail?: ChatDataTokenUsage
}

/** 按需读取子任务完整用量明细；历史详情只带汇总。 */
export async function getSubagentTaskUsageDetail(
  conversationId: string,
  taskId: string,
): Promise<SubagentTaskUsageDetail> {
  const response = await request({
    url: `/agents/api/chatdata/conversations/${conversationId}/subagent-tasks/${taskId}/token-usage`,
    method: 'get',
  })
  return (response.data || {}) as SubagentTaskUsageDetail
}

/** 订阅后台子智能体的实时过程事件；父 Run 结束后仍可继续接收。 */
export function streamSubagentTaskEvents(
  conversationId: string,
  taskId: string,
  lastEventId = '0-0',
  signal?: AbortSignal,
): Promise<Response> {
  return requestStream({
    url: `/agents/api/chatdata/conversations/${conversationId}/subagent-tasks/${taskId}/events`,
    method: 'get',
    headers: { 'Last-Event-ID': lastEventId },
    signal,
  })
}

/** 订阅后台 Run 的持久化 SSE 事件，支持按序号断线续传。 */
export function streamRunEvents(
  conversationId: string,
  runId: string,
  lastEventId = '0-0',
  signal?: AbortSignal,
): Promise<Response> {
  return requestStream({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs/${runId}/events`,
    method: 'get',
    headers: { 'Last-Event-ID': lastEventId },
    signal,
  })
}

export function answerRunQuestion(
  conversationId: string,
  runId: string,
  questionId: string,
  answers: UserQuestionAnswer[],
  signal?: AbortSignal,
): Promise<Response> {
  return requestStream({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs/${runId}/questions/${questionId}/answers`,
    method: 'post',
    data: { answers },
    signal,
  })
}

export function cancelRunQuestion(
  conversationId: string,
  runId: string,
  questionId: string,
  signal?: AbortSignal,
): Promise<Response> {
  return requestStream({
    url: `/agents/api/chatdata/conversations/${conversationId}/runs/${runId}/questions/${questionId}/cancel`,
    method: 'post',
    signal,
  })
}

/** 获取主对话历史。服务端固定每页 5 轮，用响应中的 next_cursor 向上翻页。 */
export function getConversationHistory(
  conversationId: string,
  options?: { cursor?: string | null },
): Promise<Response> {
  return requestStream({
    url: `/agents/api/chatdata/conversations/${conversationId}/history`,
    params: options?.cursor ? { cursor: options.cursor } : undefined,
  })
}

/** 获取子智能体会话历史；分页与主对话共用同一套游标协议。 */
export async function getSubagentSessionHistory(
  conversationId: string,
  sessionId: string,
  options?: { cursor?: string | null },
): Promise<SubagentSessionHistoryPage> {
  const response = await request({
    url: `/agents/api/chatdata/conversations/${conversationId}/subagents/${sessionId}/history`,
    method: 'get',
    params: options?.cursor ? { cursor: options.cursor } : undefined,
  })
  return response.data as SubagentSessionHistoryPage
}

/** 按需获取会话完整上下文用量明细（timeline 首屏只带摘要）。 */
export function getConversationTokenUsageDetail(conversationId: string): Promise<ApiResponse<ChatDataTokenUsage | null>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/token-usage`,
    method: 'get',
  })
}

/** 获取历史会话绑定的项目/数据源组与实际使用模型。 */
export function getConversationContext(conversationId: string): Promise<ApiResponse<{
  conversation_id: string
  datasource_id?: string | null
  project_id?: string | null
  project_name?: string | null
  model_id?: string | null
}>> {
  return request({
    url: `/agents/api/chatdata/conversations/${conversationId}/context`,
    method: 'get',
  })
}

// ============ 智能体定时任务 API ============

/** 获取当前用户的定时任务分页列表 */
export function getAgentSchedules(params?: { limit?: number; offset?: number }): Promise<ApiResponse<{ jobs: AgentScheduleItem[]; total: number }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/agent-schedules`,
    method: 'get',
    params
  })
}

/** 创建定时任务 */
export function createAgentSchedule(data: AgentSchedulePayload): Promise<ApiResponse<AgentScheduleItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/agent-schedules`,
    method: 'post',
    data
  })
}

/** 更新定时任务（未传字段保持不变） */
export function updateAgentSchedule(jobId: string, data: Partial<AgentSchedulePayload> & { enabled_flag?: number }): Promise<ApiResponse<AgentScheduleItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/agent-schedules/${jobId}`,
    method: 'put',
    data
  })
}

/** 删除定时任务（软删除并停止调度） */
export function deleteAgentSchedule(jobId: string): Promise<ApiResponse<{ job_id: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/agent-schedules/${jobId}`,
    method: 'delete'
  })
}

/** 立即执行定时任务（手动触发一次，便于验证；会话正忙时转后台队列自动重试） */
export function triggerAgentScheduleNow(jobId: string): Promise<ApiResponse<{ trigger_id: number; status: string; run_id: string | null }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/agent-schedules/${jobId}/trigger-now`,
    method: 'post'
  })
}

/** 获取定时任务执行历史分页 */
export function getAgentScheduleRuns(jobId: string, params?: { limit?: number; offset?: number }): Promise<ApiResponse<{ runs: AgentScheduleRunItem[]; total: number }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/agent-schedules/${jobId}/runs`,
    method: 'get',
    params
  })
}

/** 后台：定时任务全局概览统计 */
export function getAgentScheduleAdminOverview(): Promise<ApiResponse<AgentScheduleOverview>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/agent-schedules/overview`,
    method: 'get'
  })
}

/** 后台：全局一键暂停/恢复所有定时任务调度 */
export function setAgentSchedulePaused(data: { paused: boolean; reason?: string }): Promise<ApiResponse<AgentScheduleOverview>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/agent-schedules/pause`,
    method: 'put',
    data
  })
}

/** 后台：全量定时任务分页列表（跨用户，附执行统计） */
export function getAdminAgentSchedules(params?: { keyword?: string; limit?: number; offset?: number; enabled?: boolean; expired?: boolean }): Promise<ApiResponse<{ jobs: AgentScheduleItem[]; total: number }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/agent-schedules`,
    method: 'get',
    params
  })
}

/** 后台：强制启停单个定时任务 */
export function setAdminAgentScheduleEnabled(jobId: string, enabledFlag: number): Promise<ApiResponse<AgentScheduleItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/agent-schedules/${jobId}/enabled`,
    method: 'put',
    data: { enabled_flag: enabledFlag }
  })
}

/** 后台：查看任意定时任务的执行历史分页 */
export function getAdminAgentScheduleRuns(jobId: string, params?: { limit?: number; offset?: number }): Promise<ApiResponse<{ runs: AgentScheduleRunItem[]; total: number }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/agent-schedules/${jobId}/runs`,
    method: 'get',
    params
  })
}

// ============ 插件管理 API（Admin） ============

/** 后台：已安装插件列表（含禁用项） */
export function getAdminPlugins(params?: { limit?: number; offset?: number }): Promise<ApiResponse<{ plugins: PluginInfo[]; total: number }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/plugins`,
    method: 'get',
    params
  })
}

/** 后台：配置变量列表（= 可动态修改变量白名单全量，含生效值与来源徽标） */
export function getAdminSettings(params?: { keyword?: string }): Promise<ApiResponse<{ items: ChatDataSettingItem[]; total: number }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/settings`,
    method: 'get',
    params
  })
}

/** 后台：下载插件模板 zip（plugin.json + 示例技能 + README）。 */
export function downloadPluginTemplate(): Promise<Blob> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/plugins/template`,
    method: 'get',
    responseType: 'blob'
  }) as unknown as Promise<Blob>
}

/** 后台：下载 MCP Server hello-world 模板 zip（Python + streamable_http）。 */
export function downloadMcpServerTemplate(): Promise<Blob> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/plugins/mcp-template`,
    method: 'get',
    responseType: 'blob'
  }) as unknown as Promise<Blob>
}

/** 后台：上传插件 zip 安装（同名插件需先卸载；变更对新会话生效） */
export function installPlugin(file: File): Promise<ApiResponse<{ plugin: PluginInfo; effective: string }>> {
  const formData = new FormData()
  formData.append('file', file)
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/plugins/install`,
    method: 'post',
    data: formData,
    headers: { 'Content-Type': 'multipart/form-data' }
  })
}

/** 后台：探测插件声明的 MCP server 工具（临时连接，不执行工具）。 */
export function probeAdminPluginMcpServerTools(
  pluginId: string,
  serverId: string
): Promise<ApiResponse<{ server_id: string; count: number; tools: PluginMcpToolInfo[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/plugins/${pluginId}/mcp-servers/${serverId}/tools`,
    method: 'get',
    // 探测失败的原因显示在弹窗内，不再弹全局错误提示。
    suppressErrorMessage: true
  })
}

/** 后台：启用/禁用插件（立即影响新会话快照与新装配） */
export function setAdminPluginEnabled(pluginId: string, enabled: boolean): Promise<ApiResponse<{ name: string; enabled: boolean }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/plugins/${pluginId}/enabled`,
    method: 'put',
    data: { enabled }
  })
}

/** 后台：设置插件人员授权（全部用户或指定 username；仅影响插件与插件技能）。 */
export function setAdminPluginPermissions(
  pluginId: string,
  scopeType: 'all' | 'selected',
  userNames: string[]
): Promise<ApiResponse<{ name: string; scope_type: 'all' | 'selected'; user_names: string[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/plugins/${pluginId}/permissions`,
    method: 'put',
    data: { scope_type: scopeType, user_names: userNames }
  })
}

/** 后台：卸载插件并删除其目录 */
export function uninstallPlugin(pluginId: string): Promise<ApiResponse<{ name: string; version: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/plugins/${pluginId}`,
    method: 'delete'
  })
}

/** 后台：覆盖已注册变量（key 限白名单；已重置的 key 自动复用原行恢复） */
export function upsertAdminSetting(settingKey: string, data: { setting_value: string }): Promise<ApiResponse<{ setting_key: string; action: 'created' | 'updated' | 'restored' }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/settings/${settingKey}`,
    method: 'put',
    data
  })
}

/** 后台：重置单个变量（软删覆盖行，回退 env/代码默认值） */
export function deleteAdminSetting(settingKey: string): Promise<ApiResponse<{ setting_key: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/settings/${settingKey}`,
    method: 'delete'
  })
}

/** 后台：全部重置（软删所有覆盖行，所有变量回退 env/代码默认值） */
export function resetAllAdminSettings(): Promise<ApiResponse<{ reset_count: number }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/settings`,
    method: 'delete'
  })
}

// ============ 模型管理 API（Admin：模型注册表） ============

/** 后台：模型注册表列表（api_key_cipher 密文回填，供编辑框带回） */
export function getAdminModels(): Promise<ApiResponse<{ models: ChatDataModelRegistryItem[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/models`,
    method: 'get'
  })
}

/**
 * params.thinking 形状（档位可配置）：
 * efforts 为 [{level, value?}]（value 缺省=发档位名本身；参数值 string/bool/number），
 * 旧 string[] 仍被后端接受；关形态参数值由后端按方言固定兜底（none / enabled:false）。
 */
export type ChatDataModelSaveParams = ChatDataModelRegistryItem['params']

/** 后台：新建模型（注册键服务端自动生成；业务唯一性=提供商+请求名） */
export function createAdminModel(data: {
  model_id: string
  provider?: string
  display_name?: string
  base_url?: string
  api_key?: string
  params?: ChatDataModelSaveParams
  enabled?: boolean
  remark?: string
}): Promise<ApiResponse<ChatDataModelRegistryItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/models`,
    method: 'post',
    data
  })
}

/** 后台：更新模型（注册键走 body，避免 URL 路径编码在网关链路上被重复编码） */
export function updateAdminModel(modelKey: string, data: {
  model_id?: string
  provider?: string
  display_name?: string
  base_url?: string
  api_key?: string
  params?: ChatDataModelSaveParams
  enabled?: boolean
  remark?: string
}): Promise<ApiResponse<ChatDataModelRegistryItem>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/models`,
    method: 'put',
    data: { ...data, model_key: modelKey }
  })
}

/** 后台：启停模型（注册键走 body；停用默认模型不阻断，加载层有首行兜底） */
export function setAdminModelEnabled(modelKey: string, enabled: boolean): Promise<ApiResponse<{ model_key: string; enabled: boolean }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/models/enabled`,
    method: 'patch',
    data: { model_key: modelKey, enabled }
  })
}

/** 后台：设唯一默认模型（注册键走 body，同时启用该行） */
export function setAdminModelDefault(modelKey: string): Promise<ApiResponse<{ model_key: string; is_default: boolean }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/models/default`,
    method: 'patch',
    data: { model_key: modelKey }
  })
}

/** 后台：删除模型（注册键走 query；软删后重加同名模型生成新注册键） */
export function deleteAdminModel(modelKey: string): Promise<ApiResponse<{ model_key: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/models`,
    method: 'delete',
    params: { model_key: modelKey }
  })
}

/** 后台：连接测试（用表单当前值发最小请求验证连通性，不要求已保存） */
export function testAdminModelConnection(data: {
  model_id: string
  base_url?: string
  api_key?: string
  params?: ChatDataModelRegistryItem['params']
}): Promise<ApiResponse<{ success: boolean; latency_ms: number; sample?: string; error?: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/models/test-connection`,
    method: 'post',
    data
  })
}

/** 后台：探测上游 OpenAI 兼容接口的可用模型清单（GET {base_url}/models） */
export function discoverAdminModels(data: {
  base_url: string
  api_key: string
}): Promise<ApiResponse<{ models: string[] }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/models/discover`,
    method: 'post',
    data
  })
}

// ============ 后台技能总览（只读） ============

/** 后台：全部技能总览（系统 / 用户 / 插件，跨用户且含停用），只读 */
export function getAdminSkills(): Promise<ApiResponse<{ skills: AdminSkillInfo[]; total: number }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/skills`,
    method: 'get'
  })
}

/** 后台：任一技能详情（SKILL.md 正文与 references/assets 文件清单），只读 */
export function getAdminSkill(skillName: string): Promise<ApiResponse<SkillInfo & { content?: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/skills/${encodeURIComponent(skillName)}`,
    method: 'get'
  })
}

/** 后台：任一技能版本目录下的文本文件内容，只读；插件技能不提供此能力 */
export function getAdminSkillFile(
  skillId: string,
  params: { dir_name: SkillFileDirName; file_path: string; version_no?: number }
): Promise<ApiResponse<{ dir_name: string; file_path: string; content: string }>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/skills/${encodeURIComponent(skillId)}/files/content`,
    method: 'get',
    params
  })
}

/** 后台管理：读取技能版本原始字节文件（图片/PDF 在线预览，返回 Blob）。 */
export function getAdminSkillVersionRawFile(
  skillId: string,
  params: { dir_name: SkillFileDirName; file_path: string; version_no?: number }
): Promise<Blob> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/skills/${encodeURIComponent(skillId)}/files/raw`,
    method: 'get',
    params,
    responseType: 'blob'
  }) as unknown as Promise<Blob>
}

export interface AdminSkillOfficeHtmlPreview {
  available: boolean
  reason?: string
  html?: string
  truncated?: boolean
}

/** 后台管理：技能版本 Office 文件的服务端 HTML 预览（复用 OfficeCLI 引擎）。 */
export function getAdminSkillOfficeHtmlPreview(
  skillId: string,
  params: { dir_name: SkillFileDirName; file_path: string; version_no?: number }
): Promise<ApiResponse<AdminSkillOfficeHtmlPreview>> {
  return request({
    url: `${CHATDATA_API_PREFIX}/admin/skills/${encodeURIComponent(skillId)}/files/office-preview`,
    method: 'get',
    params
  })
}
