<script setup lang="ts">
/**
 * 智能问数对话工作区（可独立嵌入页面）。
 *
 * 组成：会话历史侧栏 + 对话区 + 会话上下文选择 + 右侧控制台开关 + 会话相关弹窗。
 * 外部只需提供数据源上下文（datasources / datasourceId），会话列表、项目、模型、
 * 上传/审批/子智能体等全部由本组件内部消化。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type PropType } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
// 独立嵌入时的样式依赖：与主页面共用同一批 css，打包时自动去重。
import '../../styles/markdown.css'
import '../../styles/z-index.css'
import '../../styles/scrollbars.css'
import '../../styles/loading-pixel.css'
import '../../styles/conversation-workspace.css'
import useUserStore from '@/store/modules/user'
import { createConversation, getConversationContext, getDatasources, listProjects } from '../../api'
import type { Dashboard } from '../../api/dashboard'
import type { ChatDataOptions, DataSource, ExecutionTargetOption, SemanticYamlFile } from '../../types'
import type { ChatDataProject } from '../../types/project'
import { buildExecutionTargets, isSameStringArray } from '../../utils/executionTargets'
import {
  isArchivedConversation,
  parseStoredConversationSelection,
  serializeConversationSelection,
  type ConversationGroupSource,
  type ConversationSortBy,
  type ConversationViewMode,
} from '../../utils/conversationHistory'
import { readLocalStorage, writeLocalStorage } from '../../utils'
import {
  isConversationContextSwitch,
  resolveConversationContextMode,
  shouldAutoSelectFirstProject,
} from '../../utils/conversationContext'
import { useConversationHistoryBrowser } from '../../composables/useConversationHistoryBrowser'
import { useModelOptions } from '../../composables/useModelOptions'
import { useSaveToPanel } from '../../composables/useSaveToPanel'
import { sidebarWidth } from '../../composables/useSidebarLayout'
import Conversation from './Conversation.vue'
import ConversationSidebar from '../sidebars/ConversationSidebar.vue'
import ChatDataSidebarShell from '../layout/ChatDataSidebarShell.vue'
import AgentScheduleManager from '../AgentScheduleManager.vue'
import OssieImportDialog from '../semantic/OssieImportDialog.vue'
import SaveToPanelModal from '../SaveToPanelModal.vue'

/**
 * 运行时 props 声明：ChatData 目录会被拷贝到未安装 typescript 的内网宿主，
 * 不在 defineProps<T>() 中引用跨文件类型，避免 @vue/compiler-sfc 加载 TypeScript。
 */
const props = defineProps({
  /** 嵌入配置（来源标识、模式名称等） */
  options: { type: Object as PropType<ChatDataOptions>, default: undefined },
  /** 当前用户可见的数据源组列表；不传时组件按 parentComponentName 自行加载 */
  datasources: { type: Array as PropType<DataSource[]>, default: undefined },
  /** 当前选中的数据源组；不传时按当前选中 ID 从列表推导 */
  currentDatasource: { type: Object as PropType<DataSource | null>, default: null },
  /** 当前选中的数据源组 ID；不传时组件内部维护 */
  datasourceId: { type: String, default: undefined },
  /** 是否可进入后台管理/导入语义模型；不传时按用户权限判断 */
  canManageDatasource: { type: Boolean, default: undefined },
  /** 当前模块无可用数据源 */
  noMatchedDatasource: { type: Boolean, default: false },
})

const emit = defineEmits<{
  'update:datasourceId': [value: string]
  'dashboard-created': [dashboard: Dashboard]
}>()

const route = useRoute()
const userStore = useUserStore()

const currentUser = computed(() => ({
  id: String(userStore.id || '').trim(),
  name: String(userStore.name || '').trim(),
}))

const canManage = computed(() => {
  if (props.canManageDatasource !== undefined) return props.canManageDatasource
  const permissions = userStore.permissions || []
  return permissions.includes('*:*:*') || permissions.includes('agents:chatData:admin')
})

const parentComponentName = computed(() => {
  if (props.options?.parentComponentName) return props.options.parentComponentName
  const queryValue = route.query.parentComponentName
  if (Array.isArray(queryValue)) return queryValue[0] || ''
  return typeof queryValue === 'string' ? queryValue : ''
})

// 数据源上下文：宿主传入时完全受控；不传时组件自行加载并维护选中项。
const internalDatasources = ref<DataSource[]>([])
const internalDatasourceId = ref('')
const resolvedDatasources = computed(() => props.datasources ?? internalDatasources.value)

const selectedDatasourceId = computed({
  get: () => props.datasourceId ?? internalDatasourceId.value,
  set: (value: string) => {
    internalDatasourceId.value = value
    emit('update:datasourceId', value)
  },
})

const resolvedCurrentDatasource = computed(() => (
  props.currentDatasource
  ?? resolvedDatasources.value.find(ds => ds.id === selectedDatasourceId.value)
  ?? null
))
const hasNoDatasource = computed(() => props.noMatchedDatasource || resolvedDatasources.value.length === 0)

const loadOwnDatasources = async () => {
  if (props.datasources !== undefined) return
  try {
    const res = await getDatasources({ include_tables: false })
    if (res.status !== 'success') return
    const parentName = parentComponentName.value
    const all = res.data.datasources || []
    internalDatasources.value = parentName
      ? all.filter(ds => ds.mapped_modules?.includes(parentName))
      : []
    if (internalDatasources.value.length === 0) {
      internalDatasourceId.value = ''
      return
    }
    const defaultDatasource = internalDatasources.value.find(ds => ds.is_default) || internalDatasources.value[0]
    internalDatasourceId.value = defaultDatasource?.id || ''
  } catch (err) {
    console.error('加载数据源失败:', err)
  }
}

// 项目上下文
const allProjects = ref<ChatDataProject[]>([])
const selectedProjectId = ref('')
const loadingProjects = ref(true)
const PROJECTLESS_CONTEXT_SESSION_KEY = 'chatdata.preserve-projectless-context'
const readPreserveProjectlessContext = (): boolean => {
  try {
    return sessionStorage.getItem(PROJECTLESS_CONTEXT_SESSION_KEY) === '1'
  } catch {
    return false
  }
}
const preserveProjectlessContext = ref(readPreserveProjectlessContext())
const setPreserveProjectlessContext = (value: boolean) => {
  preserveProjectlessContext.value = value
  try {
    if (value) sessionStorage.setItem(PROJECTLESS_CONTEXT_SESSION_KEY, '1')
    else sessionStorage.removeItem(PROJECTLESS_CONTEXT_SESSION_KEY)
  } catch {
    // storage 被宿主禁用时只丢失本次页面偏好，不影响普通对话。
  }
}
const selectableProjects = computed(() => allProjects.value)
// 与侧栏 footer 内的触发框同宽：去掉侧栏左右各 12px padding，避免弹层宽出侧栏。
const projectContextPopoverWidth = computed(() => Math.max(160, sidebarWidth.value - 24))
const currentProject = computed(() => (
  selectableProjects.value.find(project => project.project_id === selectedProjectId.value) || null
))

const loadProjects = async () => {
  loadingProjects.value = true
  try {
    const res = await listProjects()
    if (res.status !== 'success') {
      allProjects.value = []
      selectedProjectId.value = ''
      return
    }
    allProjects.value = res.data.projects || []
    const available = allProjects.value
    if (selectedProjectId.value && !available.some(project => project.project_id === selectedProjectId.value)) {
      selectedProjectId.value = ''
    }
    if (shouldAutoSelectFirstProject({
      selectedProjectId: selectedProjectId.value,
      preserveProjectlessContext: preserveProjectlessContext.value,
      availableProjectCount: available.length,
    })) {
      selectedProjectId.value = available[0]!.project_id
    }
  } catch (err) {
    console.error('加载项目失败:', err)
    allProjects.value = []
  } finally {
    loadingProjects.value = false
  }
}

// 会话状态
const currentConversationId = ref<string | null>(null)
const currentConversationTitle = ref<string>('新会话')
const currentConversationDatasourceId = ref<string | null>(null)
const currentConversationProjectId = ref<string | null>(null)
const conversationContextMode = computed(() => resolveConversationContextMode({
  selectedProjectId: selectedProjectId.value,
  conversationDatasourceId: currentConversationDatasourceId.value,
}))
const conversationPageSize = 20
const conversationKey = ref(0)

const SELECTED_MODEL_SESSION_KEY = 'chatdata.current_window_model_id'
const readCachedModelId = (): string => {
  try {
    return sessionStorage.getItem(SELECTED_MODEL_SESSION_KEY) || ''
  } catch {
    return ''
  }
}
const rememberCachedModelId = (value: string) => {
  try {
    if (value) sessionStorage.setItem(SELECTED_MODEL_SESSION_KEY, value)
    else sessionStorage.removeItem(SELECTED_MODEL_SESSION_KEY)
  } catch {
    // storage 被宿主禁用时只丢失记忆，不影响功能
  }
}
const selectedConversationModelId = ref(readCachedModelId())
let conversationSelectionSeq = 0

// 刷新恢复当前会话：按窗口记在 sessionStorage，并绑定用户，避免切换账号误恢复他人会话
const SELECTED_CONVERSATION_SESSION_KEY = 'chatdata.current_window_conversation'
const readStoredConversationId = (): string => {
  try {
    return parseStoredConversationSelection(
      sessionStorage.getItem(SELECTED_CONVERSATION_SESSION_KEY),
      currentUser.value.id,
    )
  } catch {
    return ''
  }
}
const rememberStoredConversationId = (conversationId: string | null) => {
  try {
    if (conversationId) {
      sessionStorage.setItem(
        SELECTED_CONVERSATION_SESSION_KEY,
        serializeConversationSelection(currentUser.value.id, conversationId),
      )
    } else {
      sessionStorage.removeItem(SELECTED_CONVERSATION_SESSION_KEY)
    }
  } catch {
    // storage 被宿主禁用时只丢失刷新恢复能力，不影响功能
  }
}
watch(currentConversationId, (conversationId) => {
  rememberStoredConversationId(conversationId)
})

const conversationRef = ref<InstanceType<typeof Conversation> | null>(null)
const conversationConsoleVisible = ref(false)

const toggleConsolePanel = () => {
  conversationRef.value?.toggleConsolePanel()
}
const openSkillManager = () => {
  conversationRef.value?.openSkillManager()
}

const { load: loadModelOptions } = useModelOptions()

// 会话列表
const CONVERSATION_VIEW_MODE_KEY = 'chatdata:view-mode'
const CONVERSATION_SORT_BY_KEY = 'chatdata:sort-by'
const conversationViewMode = ref<ConversationViewMode>(
  readLocalStorage(CONVERSATION_VIEW_MODE_KEY) === 'flat' ? 'flat' : 'grouped',
)
const storedConversationSortBy = readLocalStorage(CONVERSATION_SORT_BY_KEY)
const conversationSortBy = ref<ConversationSortBy>(
  storedConversationSortBy === 'created' || storedConversationSortBy === 'priority'
    ? storedConversationSortBy
    : 'updated',
)

const projectGroupSources = computed<ConversationGroupSource[]>(() =>
  selectableProjects.value.map(project => ({ id: project.project_id, group_name: project.project_name })),
)
const conversationContextSources = computed<ConversationGroupSource[]>(() => {
  const byId = new Map<string, ConversationGroupSource>()
  projectGroupSources.value.forEach(source => byId.set(source.id, source))
  resolvedDatasources.value.forEach(datasource => byId.set(datasource.id, {
    id: datasource.id,
    group_name: datasource.group_name,
  }))
  return [...byId.values()]
})

const {
  conversations,
  groupedConversations,
  isLoadingConversations,
  isRefreshingConversations,
  isLoadingMoreConversations,
  hasMoreConversations,
  ensureConversationsLoaded,
  refreshConversationsPreservingPages,
  loadMoreConversations,
  loadMoreConversationGroup,
  updateConversationTitle: updateHistoryConversationTitle,
  updateConversationRunStatus: updateHistoryConversationRunStatus,
  markConversationRead: markHistoryConversationRead,
  upsertConversation: upsertHistoryConversation,
  refreshAfterFavorite,
  invalidateInactiveView,
} = useConversationHistoryBrowser({
  agentId: 'chat_data',
  pageSize: conversationPageSize,
  viewMode: conversationViewMode,
  groupSources: projectGroupSources,
  contextSources: conversationContextSources,
  sortBy: conversationSortBy,
  currentUserId: computed(() => currentUser.value.id),
})

const currentConversationArchived = computed(() => {
  const current = conversations.value.find(item => item.id === currentConversationId.value)
  return current ? isArchivedConversation(current, projectGroupSources.value) : false
})

const setConversationViewMode = (mode: ConversationViewMode) => {
  if (conversationViewMode.value === mode) return
  conversationViewMode.value = mode
  writeLocalStorage(CONVERSATION_VIEW_MODE_KEY, mode)
  void ensureConversationsLoaded()
}

const setConversationSortBy = (sortBy: ConversationSortBy) => {
  if (conversationSortBy.value === sortBy) return
  conversationSortBy.value = sortBy
  writeLocalStorage(CONVERSATION_SORT_BY_KEY, sortBy)
}

const handleRefreshConversations = () => {
  void refreshConversationsPreservingPages()
}

const resetConversationDraft = () => {
  conversationSelectionSeq++
  currentConversationId.value = null
  currentConversationTitle.value = '新会话'
  currentConversationDatasourceId.value = null
  currentConversationProjectId.value = null
  conversationKey.value++
  selectedConversationModelId.value = readCachedModelId()
  loadModelOptions(true)
}

const handleNewConversation = () => {
  resetConversationDraft()
}

const loadConversationContext = async (
  conversationId: string,
): Promise<{ datasourceId: string | null; projectId: string | null; modelId: string | null } | undefined> => {
  try {
    const response = await getConversationContext(conversationId)
    if (response.status !== 'success') {
      throw new Error(response.msg || '读取历史会话上下文失败')
    }
    return {
      datasourceId: String(response.data?.datasource_id || '').trim() || null,
      projectId: String(response.data?.project_id || '').trim() || null,
      modelId: String(response.data?.model_id || '').trim() || null,
    }
  } catch (error) {
    console.error('读取历史会话上下文失败:', error)
    return undefined
  }
}

const syncConversationModelFromContext = async (conversationId: string): Promise<void> => {
  const context = await loadConversationContext(conversationId)
  if (currentConversationId.value === conversationId && context?.modelId) {
    selectedConversationModelId.value = context.modelId
  }
}

const ensureConversationId = async (): Promise<string | null> => {
  if (currentConversationId.value) {
    return currentConversationId.value
  }
  try {
    const projectId = currentConversationProjectId.value || selectedProjectId.value || undefined
    const res = await createConversation({ agent_id: 'chat_data', project_id: projectId })
    if (res.status === 'success' && res.data?.id) {
      currentConversationId.value = res.data.id
      currentConversationTitle.value = '新会话'
      currentConversationDatasourceId.value = null
      currentConversationProjectId.value = res.data.project_id || projectId || null
      upsertHistoryConversation({
        id: res.data.id,
        title: '新会话',
        agent_id: 'chat_data',
        datasource_id: projectId || '',
        project_id: projectId || '',
        create_time: res.data.create_time || new Date().toISOString(),
        updated_at: res.data.create_time || new Date().toISOString(),
        is_favorited: false,
        run_status: null,
      })
      return res.data.id
    }
  } catch (err) {
    console.error('创建会话失败:', err)
  }
  return null
}

const ensureBoundDatasource = async (): Promise<boolean> => {
  if (hasNoDatasource.value) {
    ElMessage.warning('请先配置数据源组')
    return false
  }
  const boundDatasourceId = currentConversationDatasourceId.value
  if (boundDatasourceId) {
    if (!resolvedDatasources.value.some(datasource => datasource.id === boundDatasourceId)) {
      ElMessage.warning('该历史会话关联的数据源组已不可用，无法继续提问')
      return false
    }
    selectedDatasourceId.value = boundDatasourceId
    return true
  }
  if (!currentConversationId.value) return true
  const currentDatasourceName = resolvedCurrentDatasource.value?.group_name || '当前数据源组'
  try {
    await ElMessageBox.confirm(
      `该历史会话未记录数据源组。继续提问将绑定到当前数据源组“${currentDatasourceName}”。`,
      '确认数据源组',
      { confirmButtonText: '确认继续', cancelButtonText: '取消', type: 'warning' },
    )
    return true
  } catch {
    return false
  }
}

const ensureConversationContext = async (): Promise<boolean> => {
  if (currentConversationArchived.value) {
    ElMessage.warning('该历史会话已归档，仅可查看，不能继续提问')
    return false
  }
  if (currentConversationProjectId.value) {
    if (!selectableProjects.value.some(project => project.project_id === currentConversationProjectId.value)) {
      ElMessage.warning('该历史会话关联的项目已不可用，无法继续提问')
      return false
    }
    selectedProjectId.value = currentConversationProjectId.value
    setPreserveProjectlessContext(false)
    return true
  }
  if (currentConversationId.value) {
    if (currentConversationDatasourceId.value) return ensureBoundDatasource()
    selectedProjectId.value = ''
    currentConversationDatasourceId.value = null
    setPreserveProjectlessContext(true)
    return true
  }
  if (selectedProjectId.value) {
    if (!currentProject.value) {
      ElMessage.warning('当前项目不可用，请重新选择')
      return false
    }
    currentConversationProjectId.value = selectedProjectId.value
    setPreserveProjectlessContext(false)
    return true
  }
  currentConversationProjectId.value = null
  currentConversationDatasourceId.value = null
  setPreserveProjectlessContext(true)
  return true
}

type ConversationContext = Awaited<ReturnType<typeof loadConversationContext>>

const applyConversationSelection = (
  id: string,
  context: NonNullable<ConversationContext>,
  title?: string,
) => {
  const conversationDatasourceId = context.datasourceId
  const conversationProjectId = context.projectId
  const knownProjectId = conversationProjectId
    && selectableProjects.value.some(project => project.project_id === conversationProjectId)
    ? conversationProjectId
    : null
  const knownDatasourceId = !knownProjectId && conversationDatasourceId
    && resolvedDatasources.value.some(datasource => datasource.id === conversationDatasourceId)
    ? conversationDatasourceId
    : null
  if (knownProjectId) {
    setPreserveProjectlessContext(false)
    selectedProjectId.value = knownProjectId
  } else {
    setPreserveProjectlessContext(true)
    selectedProjectId.value = ''
    if (knownDatasourceId) {
      selectedDatasourceId.value = knownDatasourceId
    }
  }
  currentConversationId.value = id
  currentConversationTitle.value = title || '会话'
  currentConversationDatasourceId.value = knownDatasourceId
  currentConversationProjectId.value = conversationProjectId || null
  selectedConversationModelId.value = context.modelId || ''
  markHistoryConversationRead(id)
  conversationKey.value++
}

const selectConversation = async (id: string): Promise<boolean> => {
  const conv = conversations.value.find(c => c.id === id)
  if (!conv) return false
  const selectionSeq = ++conversationSelectionSeq
  const context = await loadConversationContext(id)
  if (selectionSeq !== conversationSelectionSeq) return false
  if (context === undefined) {
    ElMessage.error('读取历史会话上下文失败')
    return false
  }
  applyConversationSelection(id, context, conv.title || '会话')
  return true
}

/** 刷新后恢复上次打开的会话；会话已失效（删除/无权限）则清掉记录回到新建态。 */
const restoreStoredConversation = async () => {
  const storedId = readStoredConversationId()
  if (!storedId || currentConversationId.value) return
  const selectionSeq = ++conversationSelectionSeq
  const context = await loadConversationContext(storedId)
  if (selectionSeq !== conversationSelectionSeq || currentConversationId.value) return
  if (context === undefined) {
    rememberStoredConversationId(null)
    return
  }
  const conv = conversations.value.find(c => c.id === storedId)
  applyConversationSelection(storedId, context, conv?.title || '会话')
}

const handleHistoryConversationSelect = async (id: string) => {
  await selectConversation(id)
}

const handleReplayConversation = async (conversationId: string) => {
  if (conversationId === currentConversationId.value) {
    conversationRef.value?.requestReplay()
    return
  }
  await handleHistoryConversationSelect(conversationId)
  await nextTick()
  conversationRef.value?.requestReplay()
}

const handleUpdateConversationTitle = (conversationId: string, title: string) => {
  updateHistoryConversationTitle(conversationId, title)
  if (currentConversationId.value === conversationId) {
    currentConversationTitle.value = title
  }
}

const CONVERSATION_TITLE_PLACEHOLDERS = new Set(['', '新会话', '未命名会话'])
const syncCurrentConversationTitleFromList = () => {
  const conversationId = currentConversationId.value
  if (!conversationId) return
  const title = conversations.value.find(item => item.id === conversationId)?.title?.trim() || ''
  if (title && !CONVERSATION_TITLE_PLACEHOLDERS.has(title)) currentConversationTitle.value = title
}

const handleConversationRunStatusChanged = (
  conversationId: string,
  status: 'pending' | 'active' | 'cancelling' | 'interrupting' | 'waiting_user' | null,
) => {
  updateHistoryConversationRunStatus(conversationId, status)
  if (status === null) {
    if (conversationId === currentConversationId.value) markHistoryConversationRead(conversationId)
    void refreshConversationsPreservingPages().then(syncCurrentConversationTitleFromList)
  }
}

const handleToggleConversationFavorite = async (conversationId: string, isFavorited: boolean) => {
  await refreshAfterFavorite(conversationId, isFavorited)
}

const ACTIVE_CONVERSATION_RUN_STATUSES = new Set(['pending', 'active', 'cancelling', 'interrupting'])
const hasActiveConversationRun = computed(() => conversations.value.some(item => (
  item.run_status ? ACTIVE_CONVERSATION_RUN_STATUSES.has(item.run_status) : false
)))
let runStatusPollTimer: ReturnType<typeof setInterval> | null = null
let runStatusPollInFlight = false
let runStatusPollIntervalMs = 0

const stopRunStatusPolling = () => {
  if (runStatusPollTimer !== null) {
    clearInterval(runStatusPollTimer)
    runStatusPollTimer = null
  }
  runStatusPollIntervalMs = 0
}

const pollRunStatuses = async () => {
  if (runStatusPollInFlight || document.hidden) return
  runStatusPollInFlight = true
  try {
    await refreshConversationsPreservingPages()
    syncCurrentConversationTitleFromList()
    const currentId = currentConversationId.value
    const currentRunStatus = conversations.value.find(item => item.id === currentId)?.run_status
    if (
      currentId
      && currentRunStatus
      && (ACTIVE_CONVERSATION_RUN_STATUSES.has(currentRunStatus) || currentRunStatus === 'waiting_user')
    ) {
      await syncConversationModelFromContext(currentId)
    }
  } finally {
    runStatusPollInFlight = false
  }
}

const startRunStatusPolling = (intervalMs: number) => {
  if (runStatusPollTimer !== null && runStatusPollIntervalMs === intervalMs) return
  stopRunStatusPolling()
  runStatusPollIntervalMs = intervalMs
  runStatusPollTimer = setInterval(() => { void pollRunStatuses() }, intervalMs)
}

watch(hasActiveConversationRun, (active) => {
  startRunStatusPolling(active ? 5000 : 30000)
}, { immediate: true })

onBeforeUnmount(stopRunStatusPolling)

const handleFirstMessageStarted = (convId: string) => {
  const fallbackTitle = currentConversationTitle.value || '新会话'
  upsertHistoryConversation({
    id: convId,
    title: fallbackTitle,
    updated_at: new Date().toISOString(),
  })
  invalidateInactiveView()
  void loadConversationContext(convId).then(context => {
    const boundProjectId = context?.projectId
      && selectableProjects.value.some(project => project.project_id === context.projectId)
      ? context.projectId
      : null
    const boundDatasourceId = !boundProjectId && context?.datasourceId
      && resolvedDatasources.value.some(datasource => datasource.id === context.datasourceId)
      ? context.datasourceId
      : null
    if (currentConversationId.value === convId && boundProjectId) {
      currentConversationProjectId.value = boundProjectId
      currentConversationDatasourceId.value = null
    }
    if (currentConversationId.value === convId && boundDatasourceId) {
      currentConversationProjectId.value = null
      currentConversationDatasourceId.value = boundDatasourceId
    }
    if (currentConversationId.value === convId && context?.modelId) {
      selectedConversationModelId.value = context.modelId
    }
    if (boundProjectId || boundDatasourceId) {
      upsertHistoryConversation({
        id: convId,
        datasource_id: boundProjectId || boundDatasourceId || '',
        project_id: boundProjectId || '',
        updated_at: new Date().toISOString(),
      })
    }
    void refreshConversationsPreservingPages().then(syncCurrentConversationTitleFromList)
  })
}

// 会话执行对象（与辅助查询模式各自独立）
const conversationMemberDatasourceIds = ref<string[]>([])
const conversationExecutionTargets = computed<ExecutionTargetOption[]>(() => (
  buildExecutionTargets({ datasource: resolvedCurrentDatasource.value, fallbackId: resolvedCurrentDatasource.value?.id })
))

// 保存到看板：业务弹窗留在 ChatData 适配层，Conversation 只发出保存意图
const {
  showSaveModal,
  saveSql,
  saveChartType,
  saveMemberDatasourceId,
  saveMemberDatasourceIds,
  handleSaveToDashboard,
} = useSaveToPanel({ getFallbackChartType: () => 'table' })
const saveSourceConversationId = ref<string | undefined>(undefined)
const handleConversationSaveToDashboard = (payload: {
  sql: string
  chartType: string
  memberDatasourceId?: string
  memberDatasourceIds?: string[]
  conversationId?: string | null
}) => {
  saveSourceConversationId.value = payload.conversationId || currentConversationId.value || undefined
  handleSaveToDashboard(payload.sql, payload.chartType, payload.memberDatasourceId, payload.memberDatasourceIds)
}

const resolveSelectedExecutionTargetIds = (
  targets: ExecutionTargetOption[],
  currentIds: string[],
  templateId?: string,
  multiple = true,
  defaultAll = false
): string[] => {
  const availableIds = targets.map(item => item.member_datasource_id)
  if (availableIds.length === 0) {
    return []
  }
  const retainedIds = currentIds.filter(id => availableIds.includes(id))
  if (retainedIds.length > 0) {
    return multiple ? retainedIds : [retainedIds[0]!]
  }
  if (multiple && defaultAll) {
    return [...availableIds]
  }
  if (templateId && availableIds.includes(templateId)) {
    return [templateId]
  }
  return [availableIds[0]!]
}

const syncConversationExecutionTargets = () => {
  const nextIds = resolveSelectedExecutionTargetIds(
    conversationExecutionTargets.value,
    conversationMemberDatasourceIds.value,
    resolvedCurrentDatasource.value?.template_datasource_id,
    true,
    true
  )
  if (isSameStringArray(nextIds, conversationMemberDatasourceIds.value)) return
  conversationMemberDatasourceIds.value = nextIds
}

watch(
  () => [
    selectedProjectId.value,
    selectedDatasourceId.value,
    resolvedCurrentDatasource.value?.template_datasource_id,
    conversationExecutionTargets.value.map(item => item.member_datasource_id).join(','),
  ],
  syncConversationExecutionTargets,
  { immediate: true }
)

// 上下文选择（项目）
const showProjectPopover = ref(false)
const draftSelectedProjectId = ref('')
const draftProject = computed(() => (
  selectableProjects.value.find(project => project.project_id === draftSelectedProjectId.value) || null
))
const isProjectSwitchNewTask = computed(() => (
  isConversationContextSwitch({
    hasConversation: Boolean(currentConversationId.value),
    draftProjectId: draftSelectedProjectId.value,
    currentProjectId: currentConversationProjectId.value,
    currentDatasourceId: currentConversationDatasourceId.value,
  })
))

const handleProjectPopoverShow = () => {
  if (loadingProjects.value) {
    showProjectPopover.value = false
    ElMessage.info('项目加载中，请稍后')
    return
  }
  draftSelectedProjectId.value = selectedProjectId.value
}

const handleConfirmProjectContext = () => {
  const projectId = String(draftSelectedProjectId.value || '').trim()
  const project = projectId ? draftProject.value : null
  if (projectId && !project) {
    ElMessage.warning('当前项目不可用，请重新选择')
    return
  }
  if (isProjectSwitchNewTask.value) {
    resetConversationDraft()
  }
  selectedProjectId.value = project?.project_id || ''
  currentConversationProjectId.value = project?.project_id || null
  currentConversationDatasourceId.value = null
  setPreserveProjectlessContext(!project)
  showProjectPopover.value = false
}

const handleProjectPopoverSelect = (projectId: string) => {
  draftSelectedProjectId.value = String(projectId || '').trim()
  handleConfirmProjectContext()
}

const currentContextSummary = computed(() => {
  if (selectedProjectId.value) {
    return currentProject.value?.project_name || `未知项目（${selectedProjectId.value}）`
  }
  if (currentConversationDatasourceId.value) {
    const datasource = resolvedDatasources.value.find(item => item.id === currentConversationDatasourceId.value)
    return datasource?.group_name || `未知数据源（${currentConversationDatasourceId.value}）`
  }
  if (loadingProjects.value && !preserveProjectlessContext.value) return '项目加载中'
  return '普通对话'
})

// 定时任务与会话工作区语义模型导入
const showAgentScheduleModal = ref(false)
const handleOpenAgentSchedules = () => {
  showAgentScheduleModal.value = true
}
const handleOpenScheduledConversation = (conversationId: string) => {
  showAgentScheduleModal.value = false
  void handleHistoryConversationSelect(conversationId)
}

const conversationOssieImportVisible = ref(false)
const conversationOssieImportDatasourceId = ref('')
const conversationOssieImportDialogRef = ref<InstanceType<typeof OssieImportDialog> | null>(null)

const handleImportSemanticYamlFromConversation = (files: SemanticYamlFile[]) => {
  if (!canManage.value || !files?.length) return
  const datasourceId = currentConversationDatasourceId.value || selectedDatasourceId.value
  if (!datasourceId) {
    ElMessage.warning('未找到会话绑定的数据源组，无法导入')
    return
  }
  conversationOssieImportDatasourceId.value = datasourceId
  conversationOssieImportDialogRef.value?.openWithFiles(files)
}

const handleDashboardCreated = (dashboard: Dashboard) => {
  emit('dashboard-created', dashboard)
}

const sidebarTabs = [{ key: 'conversation', label: '对话历史' }]
const activeSidebarTab = ref('conversation')

onMounted(async () => {
  void loadModelOptions()
  await Promise.all([loadProjects(), loadOwnDatasources()])
  await ensureConversationsLoaded()
  await restoreStoredConversation()
})

defineExpose({
  toggleConsolePanel,
  openSkillManager,
  requestReplay: () => conversationRef.value?.requestReplay(),
  reloadProjects: () => { void loadProjects() },
})
</script>

<template>
  <div class="chatdata-root flex h-full min-h-0">
    <ChatDataSidebarShell
      :tabs="sidebarTabs"
      :active-tab="activeSidebarTab"
      show-footer
      @update:active-tab="activeSidebarTab = $event"
    >
      <div class="sidebar-unified-shell sidebar-unified-shell--conversation h-full">
        <ConversationSidebar
          active-tab="conversation"
          :grouped-conversations="groupedConversations"
          :current-conversation-id="currentConversationId"
          :is-loading="isLoadingConversations"
          :is-refreshing="isRefreshingConversations"
          :is-loading-more="isLoadingMoreConversations"
          :has-more="hasMoreConversations"
          :conversation-view-mode="conversationViewMode"
          :conversation-sort-by="conversationSortBy"
          :hide-management="!!parentComponentName"
          @select-conversation="handleHistoryConversationSelect"
          @replay-conversation="handleReplayConversation"
          @new-conversation="handleNewConversation"
          @load-more-conversations="loadMoreConversations"
          @load-more-conversation-group="loadMoreConversationGroup"
          @update-conversation-title="handleUpdateConversationTitle"
          @toggle-conversation-favorite="handleToggleConversationFavorite"
          @update-conversation-view-mode="setConversationViewMode"
          @update-conversation-sort-by="setConversationSortBy"
          @refresh-conversations="handleRefreshConversations"
          @open-agent-schedules="handleOpenAgentSchedules"
          @open-skill-manager="openSkillManager"
        />
      </div>

      <template #footer>
        <div class="flex items-stretch overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm">
          <el-popover
            v-model:visible="showProjectPopover"
            placement="top-start"
            trigger="click"
            :width="projectContextPopoverWidth"
            :show-arrow="false"
            popper-class="project-context-popover"
            @show="handleProjectPopoverShow"
          >
            <template #reference>
              <button
                class="flex h-9 min-w-0 flex-1 items-center gap-2 px-3 text-left transition-colors hover:bg-slate-50"
                :title="currentContextSummary"
                :aria-expanded="showProjectPopover ? 'true' : 'false'"
              >
                <span class="min-w-0 flex-1 truncate text-[13px] font-medium text-slate-800">{{ currentContextSummary }}</span>
                <i class="fa-solid fa-chevron-down text-[10px] text-slate-400 shrink-0"></i>
              </button>
            </template>

            <div class="p-1">
              <div class="px-2 pb-2 text-[11px] text-slate-500">选择本次对话的上下文</div>
              <div class="max-h-72 space-y-1 overflow-y-auto">
                <button
                  type="button"
                  class="project-context-option"
                  :class="{ 'is-selected': !draftSelectedProjectId }"
                  :aria-pressed="!draftSelectedProjectId"
                  @click="handleProjectPopoverSelect('')"
                >
                  <i class="fa-regular fa-comment-dots shrink-0 text-[12px]"></i>
                  <span class="min-w-0 flex-1 truncate text-[13px] font-medium">普通对话</span>
                  <i v-if="!draftSelectedProjectId" class="fa-solid fa-check shrink-0 text-[11px] text-blue-600"></i>
                </button>
                <div v-if="selectableProjects.length > 0" class="mt-2 border-t border-slate-100 pt-2"></div>
                <el-tooltip
                  v-for="project in selectableProjects"
                  :key="project.project_id"
                  :content="project.description || '暂无项目描述'"
                  placement="right-start"
                  effect="dark"
                  :show-after="250"
                  popper-class="project-context-tooltip"
                >
                  <button
                    type="button"
                    class="project-context-option"
                    :class="{ 'is-selected': draftSelectedProjectId === project.project_id }"
                    :aria-pressed="draftSelectedProjectId === project.project_id"
                    @click="handleProjectPopoverSelect(project.project_id)"
                  >
                    <span class="min-w-0 flex-1 truncate text-[13px] font-medium">{{ project.project_name }}</span>
                    <i v-if="draftSelectedProjectId === project.project_id" class="fa-solid fa-check shrink-0 text-[11px] text-blue-600"></i>
                  </button>
                </el-tooltip>
              </div>
            </div>
          </el-popover>
        </div>
      </template>
    </ChatDataSidebarShell>

    <div class="flex-1 flex flex-col min-w-0 overflow-hidden bg-white">
      <div class="relative flex-1 min-h-0 overflow-hidden">
        <Conversation
          ref="conversationRef"
          :key="conversationKey"
          :datasource="resolvedCurrentDatasource"
          :project-id="selectedProjectId"
          :context-mode="conversationContextMode"
          :conversation-id="currentConversationId"
          :archived-read-only="currentConversationArchived"
          :selected-datasource-id="selectedDatasourceId"
          :ensure-conversation-id="ensureConversationId"
          :ensure-conversation-context="ensureConversationContext"
          :execution-targets="conversationExecutionTargets"
          :execution-target-multiple="true"
          :selected-member-datasource-ids="conversationMemberDatasourceIds"
          v-model:selected-model-id="selectedConversationModelId"
          @model-picked="rememberCachedModelId"
          :can-import-semantic-model="canManage"
          @import-semantic-yaml="handleImportSemanticYamlFromConversation"
          class="h-full"
          @first-message-started="handleFirstMessageStarted"
          @run-status-changed="handleConversationRunStatusChanged"
          @conversation-title-changed="handleUpdateConversationTitle"
          @console-visibility-changed="conversationConsoleVisible = $event"
          @update:selected-member-datasource-ids="conversationMemberDatasourceIds = $event"
          @dashboard-created="handleDashboardCreated"
          @save-to-dashboard="handleConversationSaveToDashboard"
        />

        <button
          class="absolute right-3 top-2 z-10 w-8 h-8 flex shrink-0 items-center justify-center rounded-lg border-0 bg-transparent text-slate-500 cursor-pointer transition-colors hover:bg-slate-200/70 hover:text-slate-700"
          :title="conversationConsoleVisible ? '收起右侧栏' : '展开右侧栏'"
          :aria-label="conversationConsoleVisible ? '收起右侧栏' : '展开右侧栏'"
          :aria-expanded="conversationConsoleVisible"
          data-conversation-console-toggle="true"
          @click="toggleConsolePanel"
        >
          <!-- 面板 + 折叠箭头（与主流产品的侧栏开关同形）：面板近正方、细描边，
               箭头为线性 chevron（非实心三角），展开时朝左、收起时朝右。 -->
          <svg class="h-[18px] w-[18px]" viewBox="0 0 16 16" aria-hidden="true">
            <rect x="1.75" y="1.75" width="12.5" height="12.5" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.2" />
            <line x1="5.9" y1="1.75" x2="5.9" y2="14.25" stroke="currentColor" stroke-width="1.2" />
            <path
              v-if="conversationConsoleVisible"
              d="M9.9 5.6 7.5 8l2.4 2.4"
              fill="none"
              stroke="currentColor"
              stroke-width="1.2"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
            <path
              v-else
              d="M7.5 5.6 9.9 8l-2.4 2.4"
              fill="none"
              stroke="currentColor"
              stroke-width="1.2"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
        </button>
      </div>
    </div>

    <AgentScheduleManager
      v-model="showAgentScheduleModal"
      :conversation-id="currentConversationId || ''"
      :project-id="selectedProjectId || ''"
      @open-conversation="handleOpenScheduledConversation"
    />

    <OssieImportDialog
      ref="conversationOssieImportDialogRef"
      v-model:visible="conversationOssieImportVisible"
      :datasource-id="conversationOssieImportDatasourceId"
    />

    <SaveToPanelModal
      v-model:visible="showSaveModal"
      :sql="saveSql"
      :chart-type="saveChartType"
      :source-thread-id="saveSourceConversationId"
      :datasource-id="selectedDatasourceId || resolvedCurrentDatasource?.id || ''"
      :member-datasource-id="saveMemberDatasourceId"
      :member-datasource-ids="saveMemberDatasourceIds"
      :execution-targets="conversationExecutionTargets"
    />
  </div>
</template>
