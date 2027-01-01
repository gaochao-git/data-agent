<script setup lang="ts">
/**
 * 会话列表侧边栏
 * 用于智能问数模式，包含指标和会话两个 tab
 * 看板已提取为独立的 DashboardPanel 组件
 */
import { ref, reactive, computed, watch, onUnmounted, nextTick, type ComponentPublicInstance } from 'vue'
import { ElMessage } from 'element-plus'
import { getSemanticConfigs, updateConversationTitle as apiUpdateConversationTitle, toggleConversationFavorite as apiToggleConversationFavorite } from '../../api'
import type {
  ConversationGroupView,
  ConversationItem,
  SemanticConfigItem,
  SemanticDimension,
  SemanticMetric,
  TableInfo,
} from '../../types'
import { getSemanticConfigTableCount } from '../../utils'
import { findColumnDict, type FieldTooltipSection } from '../../utils/fieldDict'
import {
  buildDimensionTooltip as sharedBuildDimensionTooltip,
  buildMetricTooltip as sharedBuildMetricTooltip,
  metricIconColorClass,
  type SemanticTooltipContext,
} from '../../utils/semanticFieldTooltip'
import { useColumnDictCache } from '../../composables/useColumnDictCache'
import { formatDateTimeValue, formatRelativeConversationTime } from '../../utils'
import { PINNED_GROUP_KEY, shouldLoadMoreConversations } from '../../utils/conversationHistory'
import type { ConversationSortBy, ConversationViewMode } from '../../utils/conversationHistory'
import FieldTypeIcon from '../icons/FieldTypeIcon.vue'

const getRunStatusLabel = (status: ConversationItem['run_status']): string => {
  if (status === 'pending') return '排队中'
  if (status === 'active') return '运行中'
  if (status === 'waiting_user') return '待确认'
  if (status === 'cancelling') return '停止中'
  return ''
}

// waiting_user 是唯一需要用户动手、且不会自己消失的状态，值得占掉右侧时间位给文字徽标；
// 排队/运行/停止中都是瞬时态，只在标题左侧挂图标，避免每行都多一行字挤占标题
const isPersistentRunStatus = (status: ConversationItem['run_status']): boolean => status === 'waiting_user'

const getRunStatusClass = (status: ConversationItem['run_status']): string => {
  if (status === 'cancelling') return 'text-slate-400'
  return 'text-blue-500'
}

const getConversationTimeText = (conv: ConversationItem): string => (
  formatRelativeConversationTime(conv.updated_at || conv.create_time)
)

// 宽侧栏（容器 ≥380px）显示完整时间，便于精确对比会话先后；解析失败返回空串由 CSS 档位自然隐藏
const getConversationFullTimeText = (conv: ConversationItem): string => (
  formatDateTimeValue(conv.updated_at || conv.create_time)
)

// 复制会话 ID：排查定时任务绑定关系等场景用；非 https 环境降级 execCommand
const copyConversationId = async (conversationId: string) => {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(conversationId)
    } else {
      const textarea = document.createElement('textarea')
      textarea.value = conversationId
      textarea.style.position = 'fixed'
      textarea.style.opacity = '0'
      document.body.appendChild(textarea)
      textarea.select()
      document.execCommand('copy')
      textarea.remove()
    }
    ElMessage.success('会话 ID 已复制')
  } catch (err) {
    console.error('复制会话 ID 失败:', err)
    ElMessage.error('复制失败，请手动复制')
  }
}

interface Props {
  activeTab: 'metrics' | 'conversation'
  groupedConversations?: ConversationGroupView[]
  currentConversationId?: string | null
  isLoading?: boolean
  isRefreshing?: boolean
  isLoadingMore?: boolean
  hasMore?: boolean
  showNewConversationButton?: boolean
  conversationViewMode?: 'grouped' | 'flat'
  conversationSortBy?: ConversationSortBy
  datasourceId?: string
  semanticConfigs?: SemanticConfigItem[]
  tables?: TableInfo[]
  loadingConfigs?: boolean
  bootstrapLoading?: boolean
  hideManagement?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  groupedConversations: () => [],
  currentConversationId: null,
  isLoading: false,
  isRefreshing: false,
  isLoadingMore: false,
  hasMore: false,
  showNewConversationButton: true,
  conversationViewMode: 'grouped',
  conversationSortBy: 'updated',
  datasourceId: '',
  semanticConfigs: undefined,
  tables: () => [],
  loadingConfigs: undefined,
  bootstrapLoading: false,
  hideManagement: false
})

const emit = defineEmits<{
  selectConversation: [conversationId: string]
  replayConversation: [conversationId: string]
  newConversation: []
  loadMoreConversations: []
  loadMoreConversationGroup: [groupKey: string]
  updateConversationTitle: [conversationId: string, title: string]
  toggleConversationFavorite: [conversationId: string, isFavorited: boolean]
  updateConversationViewMode: [mode: ConversationViewMode]
  updateConversationSortBy: [sortBy: ConversationSortBy]
  refreshConversations: []
  refreshSemanticConfigs: []
  fillQuestion: [payload: { fieldName: string; fieldType: 'dimension' | 'metric' }]
  openAgentSchedules: []
  openSkillManager: []
}>()

// 每次打开历史弹窗时全部展开；稳定 key 仅用于本次打开期间的折叠状态。
const collapsedGroups = ref<Set<string>>(new Set())

const isConversationGroupCollapsed = (key: string): boolean => collapsedGroups.value.has(key)

const toggleConversationGroup = (key: string) => {
  const next = new Set(collapsedGroups.value)
  if (next.has(key)) {
    next.delete(key)
  } else {
    next.add(key)
  }
  collapsedGroups.value = next
}

// 会话搜索：本地过滤已加载的会话（按标题模糊匹配，不区分大小写）。
// 仅过滤客户端已有数据，不触发额外的服务端查询——如需搜索更早的会话，仍走各分组底部的「加载更多」。
const conversationSearchKeyword = ref('')
const hasConversationSearch = computed(() => conversationSearchKeyword.value.trim().length > 0)

const filteredConversationGroups = computed<ConversationGroupView[]>(() => {
  const keyword = conversationSearchKeyword.value.trim().toLowerCase()
  if (!keyword) return props.groupedConversations
  return props.groupedConversations
    .map(group => ({
      ...group,
      items: group.items.filter(conv => (conv.title || '').toLowerCase().includes(keyword)),
    }))
    .filter(group => group.items.length > 0)
})

// 视图设置弹层：分组方式（按项目分组 / 单列表）+ 排序方式（最近更新 / 创建时间 / 待处理优先）。
// 选中即向父组件上抛并关闭弹层；持久化与列表重载由父组件负责。
const viewSettingsVisible = ref(false)
const toggleViewSettings = () => {
  viewSettingsVisible.value = !viewSettingsVisible.value
}
const closeViewSettings = () => {
  viewSettingsVisible.value = false
}
const groupingOptions: Array<{ value: ConversationViewMode; label: string }> = [
  { value: 'grouped', label: '按项目分组' },
  { value: 'flat', label: '单列表' },
]
const sortOptions: Array<{ value: ConversationSortBy; label: string }> = [
  { value: 'updated', label: '最近更新' },
  { value: 'created', label: '创建时间' },
  { value: 'priority', label: '待处理优先' },
]
const selectGrouping = (mode: ConversationViewMode) => {
  emit('updateConversationViewMode', mode)
  closeViewSettings()
}
const selectSorting = (sortBy: ConversationSortBy) => {
  emit('updateConversationSortBy', sortBy)
  closeViewSettings()
}

// 指标集列表
const internalSemanticConfigs = ref<SemanticConfigItem[]>([])
const internalIsLoadingConfigs = ref(false)
const semanticConfigs = computed(() => props.semanticConfigs ?? internalSemanticConfigs.value)
const isLoadingConfigs = computed(() => props.loadingConfigs ?? internalIsLoadingConfigs.value)
const configSearchKeyword = ref('')
const dimensionSearchKeywords = reactive<Record<string, string>>({})
const metricSearchKeywords = reactive<Record<string, string>>({})
const sectionHeightsByConfig = reactive<Record<string, [number, number]>>({})
const sectionPanelRefs = new Map<string, HTMLElement>()
const sectionResizeState = ref<{
  active: boolean
  configId: string
  startY: number
  startHeights: [number, number]
}>({
  active: false,
  configId: '',
  startY: 0,
  startHeights: [50, 50]
})
const tooltipState = reactive({
  visible: false,
  x: 0,
  y: 0,
  sections: [] as FieldTooltipSection[],
})
const { getColumnDict, loadTablesColumnDicts, resetColumnDictCache } = useColumnDictCache()
let tooltipHideTimer: number | null = null

const clearTooltipHideTimer = () => {
  if (!tooltipHideTimer) return
  window.clearTimeout(tooltipHideTimer)
  tooltipHideTimer = null
}

const showTooltip = (e: MouseEvent, sections: FieldTooltipSection[]) => {
  clearTooltipHideTimer()
  const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
  tooltipState.x = rect.right + 8
  tooltipState.y = rect.top + rect.height / 2
  tooltipState.sections = sections
  tooltipState.visible = true
}

const hideTooltip = () => {
  clearTooltipHideTimer()
  tooltipHideTimer = window.setTimeout(() => {
    tooltipState.visible = false
    tooltipHideTimer = null
  }, 160)
}

const keepTooltipVisible = () => {
  clearTooltipHideTimer()
}

const hideTooltipNow = () => {
  clearTooltipHideTimer()
  tooltipState.visible = false
}

const filteredSemanticConfigs = computed(() => {
  const keyword = configSearchKeyword.value.trim().toLowerCase()
  if (!keyword) return semanticConfigs.value
  return semanticConfigs.value.filter(config => {
    const text = [
      config.name,
      ...(config.metrics || []).map(metric => metric.name),
      ...(config.dimensions || []).map(dimension => dimension.name),
    ].join(' ').toLowerCase()
    return text.includes(keyword)
  })
})

const getConfigSummary = (config: SemanticConfigItem) => {
  return `${getSemanticConfigTableCount(config)}表/${(config.relationships || []).length}关系/${(config.dimensions || []).length}维度/${(config.metrics || []).length}指标`
}

const getConfigOrdinal = (config: SemanticConfigItem) => {
  const index = semanticConfigs.value.findIndex(item => item.id === config.id)
  return index >= 0 ? index + 1 : 0
}

const getConfigDisplayName = (config: SemanticConfigItem) => {
  const ordinal = getConfigOrdinal(config)
  return ordinal > 0 ? `${ordinal}. ${config.name}` : config.name
}

const getConfigScopeLabel = (config: SemanticConfigItem) => {
  return config.scope_type === 'private' ? '个人' : '公共'
}

const getConfigScopeTitle = (config: SemanticConfigItem) => {
  return `${getConfigScopeLabel(config)}语义模型`
}

const getFilteredDimensions = (config: SemanticConfigItem) => {
  const dimensions = config.dimensions || []
  const keyword = (dimensionSearchKeywords[config.id] || '').trim().toLowerCase()
  if (!keyword) return dimensions
  return dimensions.filter(dimension => {
    const text = [
      dimension.name,
      dimension.column,
      dimension.field_name,
      dimension.expression,
      dimension.description,
      dimension.metadata_supplement
    ].join(' ').toLowerCase()
    return text.includes(keyword)
  })
}

const getFilteredMetrics = (config: SemanticConfigItem) => {
  const metrics = config.metrics || []
  const keyword = (metricSearchKeywords[config.id] || '').trim().toLowerCase()
  if (!keyword) return metrics
  return metrics.filter(metric => {
    const text = [
      metric.name,
      metric.field_name,
      metric.expression,
      metric.description,
      metric.metadata_supplement
    ].join(' ').toLowerCase()
    return text.includes(keyword)
  })
}

const getSectionHeights = (configId: string): [number, number] => {
  return sectionHeightsByConfig[configId] || [50, 50]
}

const ensureSectionHeights = (configId: string): [number, number] => {
  if (!sectionHeightsByConfig[configId]) {
    sectionHeightsByConfig[configId] = [50, 50]
  }
  return sectionHeightsByConfig[configId]
}

const getSectionPanelStyle = (config: SemanticConfigItem) => {
  const dimensionCount = config.dimensions?.length || 0
  const metricCount = config.metrics?.length || 0
  if (!dimensionCount || !metricCount) return {}
  const visibleRows = Math.min(dimensionCount, 10) + Math.min(metricCount, 8)
  const height = Math.min(560, Math.max(280, visibleRows * 28 + 96))
  return { height: `${height}px` }
}

const setSectionPanelRef = (configId: string, el: Element | ComponentPublicInstance | null) => {
  if (el instanceof HTMLElement) {
    sectionPanelRefs.set(configId, el)
    return
  }
  sectionPanelRefs.delete(configId)
}

const startSectionResize = (configId: string, e: MouseEvent) => {
  e.preventDefault()
  stopSectionResize()
  sectionResizeState.value = {
    active: true,
    configId,
    startY: e.clientY,
    startHeights: [...ensureSectionHeights(configId)]
  }
  document.addEventListener('mousemove', onSectionResize)
  document.addEventListener('mouseup', stopSectionResize)
}

const onSectionResize = (e: MouseEvent) => {
  if (!sectionResizeState.value.active) return
  const { configId, startY, startHeights } = sectionResizeState.value
  const panel = sectionPanelRefs.get(configId)
  if (!panel) return
  const deltaPercent = ((e.clientY - startY) / Math.max(panel.clientHeight, 1)) * 100
  const minPercent = 16
  const first = Math.min(100 - minPercent, Math.max(minPercent, startHeights[0] + deltaPercent))
  sectionHeightsByConfig[configId] = [first, 100 - first]
}

const stopSectionResize = () => {
  sectionResizeState.value = {
    active: false,
    configId: '',
    startY: 0,
    startHeights: [50, 50]
  }
  document.removeEventListener('mousemove', onSectionResize)
  document.removeEventListener('mouseup', stopSectionResize)
}

// 展开的语义模型节点（展开看维度/指标明细，与提问指定无关）
const expandedConfigIds = ref<Set<string>>(new Set())

const handleConversationScroll = (event: Event) => {
  if (props.conversationViewMode !== 'flat') return
  const target = event.currentTarget as HTMLElement
  if (shouldLoadMoreConversations({
    hasMore: props.hasMore,
    isLoading: props.isLoading || props.isRefreshing,
    isLoadingMore: props.isLoadingMore,
    scrollHeight: target.scrollHeight,
    scrollTop: target.scrollTop,
    clientHeight: target.clientHeight,
  })) {
    emit('loadMoreConversations')
  }
}

const handleConversationGroupScroll = (group: ConversationGroupView, event: Event) => {
  const target = event.currentTarget as HTMLElement
  if (shouldLoadMoreConversations({
    hasMore: Boolean(group.has_more),
    isLoading: false,
    isLoadingMore: Boolean(group.is_loading_more),
    scrollHeight: target.scrollHeight,
    scrollTop: target.scrollTop,
    clientHeight: target.clientHeight,
  })) {
    emit('loadMoreConversationGroup', group.key)
  }
}

// 会话标题编辑状态
const editingConversationId = ref<string | null>(null)
const editingTitle = ref('')
const editingInputRef = ref<HTMLInputElement | null>(null)
const isSavingTitle = ref(false)
const conversationActionMenuId = ref<string | null>(null)

// 会话置顶（收藏）切换状态
const favoritingId = ref<string | null>(null)

// v-for 内的字符串 ref 会被 Vue 3 收集为数组，改用函数 ref 确保拿到单个 DOM 元素
const setEditingInputRef = (el: Element | ComponentPublicInstance | null) => {
  editingInputRef.value = (el as HTMLInputElement) || null
}

const startEditConversationTitle = (conv: ConversationItem) => {
  editingConversationId.value = conv.id
  editingTitle.value = conv.title || ''
  void nextTick(() => {
    editingInputRef.value?.focus()
    editingInputRef.value?.select()
  })
}

const cancelEditConversationTitle = () => {
  editingConversationId.value = null
  editingTitle.value = ''
}

const confirmEditConversationTitle = async (convId: string) => {
  const newTitle = editingTitle.value.trim()
  if (!newTitle || isSavingTitle.value) {
    cancelEditConversationTitle()
    return
  }

  // 找到当前显示标题以判断是否变化
  const currentTitle = props.groupedConversations
    .flatMap(g => g.items)
    .find(c => c.id === convId)?.title

  if (newTitle === currentTitle) {
    cancelEditConversationTitle()
    return
  }

  isSavingTitle.value = true
  try {
    const res = await apiUpdateConversationTitle(convId, newTitle)
    if (res.status === 'success') {
      // 后端会截断标题长度，以返回值为准回显，避免前后端不一致
      emit('updateConversationTitle', convId, res.data?.title ?? newTitle)
      cancelEditConversationTitle()
    } else {
      // 保存失败时保持编辑状态，方便用户重试或取消
      editingInputRef.value?.focus()
    }
  } catch (err) {
    console.error('更新会话标题失败:', err)
    editingInputRef.value?.focus()
  } finally {
    isSavingTitle.value = false
  }
}

const handleEditTitleKeydown = (convId: string, event: KeyboardEvent) => {
  if (event.key === 'Enter') {
    event.preventDefault()
    event.stopPropagation()
    void confirmEditConversationTitle(convId)
  } else if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    cancelEditConversationTitle()
  }
}

// 切换会话置顶（复用后端 is_favorited 收藏能力，置顶 = 收藏并排序到顶部）
const toggleConversationFavoriteState = async (conv: ConversationItem) => {
  if (favoritingId.value === conv.id) return
  favoritingId.value = conv.id
  try {
    const res = await apiToggleConversationFavorite(conv.id)
    if (res.status === 'success') {
      const isFavorited = Boolean(res.data?.is_favorited)
      emit('toggleConversationFavorite', conv.id, isFavorited)
    }
  } catch (err) {
    console.error('切换置顶状态失败:', err)
  } finally {
    favoritingId.value = null
  }
}

const handleConversationAction = (conv: ConversationItem, command: unknown) => {
  conversationActionMenuId.value = null
  const action = String(command)
  if (action === 'pin') {
    void toggleConversationFavoriteState(conv)
  } else if (action === 'rename') {
    startEditConversationTitle(conv)
  } else if (action === 'replay') {
    emit('replayConversation', conv.id)
  } else if (action === 'copy-id') {
    void copyConversationId(conv.id)
  }
}

const handleConversationMenuVisibleChange = (conv: ConversationItem, visible: boolean) => {
  if (visible) {
    conversationActionMenuId.value = conv.id
  } else if (conversationActionMenuId.value === conv.id) {
    conversationActionMenuId.value = null
  }
}

/** 清理失效的展开节点（模型被删除/过滤后收起）。 */
const pruneExpandedConfigIds = () => {
  const configs = semanticConfigs.value
  expandedConfigIds.value = new Set([...expandedConfigIds.value].filter(id => configs.some(c => c.id === id)))
}

// 加载语义配置列表
const loadSemanticConfigs = async () => {
  if (props.semanticConfigs !== undefined) {
    emit('refreshSemanticConfigs')
    return
  }
  if (!props.datasourceId) return
  internalIsLoadingConfigs.value = true
  try {
    const res = await getSemanticConfigs(props.datasourceId)
    if (res.status === 'success') {
      internalSemanticConfigs.value = res.data?.configs || []
      pruneExpandedConfigIds()
    }
  } catch (err) {
    console.error('加载语义配置失败:', err)
  } finally {
    internalIsLoadingConfigs.value = false
  }
}

const getConfigTableNames = (config: SemanticConfigItem) => [
  ...(config.dimensions || []).map(item => item.table),
  ...(config.metrics || []).map(item => item.table),
]

const toggleConfig = (configId: string) => {
  const next = new Set(expandedConfigIds.value)
  if (next.has(configId)) {
    next.delete(configId)
  } else {
    next.add(configId)
    const config = semanticConfigs.value.find(item => item.id === configId)
    if (config) {
      void loadTablesColumnDicts(props.datasourceId, getConfigTableNames(config))
    }
  }
  expandedConfigIds.value = next
}

const getDimensionIconType = (dimension: SemanticDimension): 'string' | 'number' | 'date' => {
  if (dimension.logical_type === 'number') return 'number'
  if (dimension.logical_type === 'date' || dimension.logical_type === 'datetime') return 'date'
  return 'string'
}

const tooltipContext = (): SemanticTooltipContext => ({
  tables: props.tables,
  resolveColumnDict: (tableName, columnName) =>
    getColumnDict(props.datasourceId, tableName || '', columnName || '')
    || findColumnDict(props.tables, tableName, columnName),
})

const buildDimensionTooltip = (dimension: SemanticDimension) => sharedBuildDimensionTooltip(dimension, tooltipContext())
const buildMetricTooltip = (metric: SemanticMetric) => sharedBuildMetricTooltip(metric, tooltipContext())

const handleFillMetric = (metric: SemanticMetric) => {
  emit('fillQuestion', { fieldName: metric.name, fieldType: 'metric' })
}

const handleFillDimension = (dimension: SemanticDimension) => {
  emit('fillQuestion', { fieldName: dimension.name, fieldType: 'dimension' })
}

// 监听数据源变化
watch(() => props.datasourceId, () => {
  expandedConfigIds.value = new Set()
  resetColumnDictCache()
  if (props.semanticConfigs === undefined) {
    loadSemanticConfigs()
    return
  }
  pruneExpandedConfigIds()
}, { immediate: true })

watch(() => props.semanticConfigs, () => {
  if (props.semanticConfigs === undefined) return
  pruneExpandedConfigIds()
}, { immediate: true, deep: true })

onUnmounted(() => {
  clearTooltipHideTimer()
  document.removeEventListener('mousemove', onSectionResize)
  document.removeEventListener('mouseup', stopSectionResize)
})

</script>

<template>
  <div class="conversation-tab-root flex h-full min-h-0 flex-col overflow-hidden">
    <!-- ==================== 会话 Tab ==================== -->
    <template v-if="activeTab === 'conversation'">
      <!-- 会话操作区：主流纵向按钮组（新建任务 / 技能管理 / 定时任务） -->
      <div class="flex shrink-0 flex-col gap-0.5 px-3 pb-2 pt-2">
        <button
          v-if="showNewConversationButton"
          type="button"
          class="flex h-8 items-center gap-2.5 rounded-md px-2 text-xs text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-800"
          @click="emit('newConversation')"
        >
          <i class="fa-solid fa-plus w-3.5 shrink-0 text-center text-[11px]"></i>
          <span class="conversation-toolbar-btn-text flex-1 text-left">新建任务</span>
        </button>
        <button
          type="button"
          class="flex h-8 items-center gap-2.5 rounded-md px-2 text-xs text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-800"
          @click="emit('openSkillManager')"
        >
          <i class="fa-solid fa-wand-magic-sparkles w-3.5 shrink-0 text-center text-[11px]"></i>
          <span class="conversation-toolbar-btn-text flex-1 text-left">技能管理</span>
        </button>
        <button
          type="button"
          class="flex h-8 items-center gap-2.5 rounded-md px-2 text-xs text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-800"
          @click="emit('openAgentSchedules')"
        >
          <i class="fa-regular fa-clock w-3.5 shrink-0 text-center text-[11px]"></i>
          <span class="conversation-toolbar-btn-text flex-1 text-left">定时任务</span>
        </button>
      </div>
      <div class="mx-3 shrink-0 border-t border-slate-100"></div>

      <!-- 会话工具栏：搜索 + 刷新 + 视图设置 -->
      <div class="flex shrink-0 items-center gap-2 px-3 py-2">
        <div class="relative min-w-0 flex-1">
          <i class="fa-solid fa-magnifying-glass absolute left-2 top-1/2 -translate-y-1/2 text-[10px] text-slate-400"></i>
          <input
            v-model="conversationSearchKeyword"
            type="text"
            placeholder="搜索任务"
            class="h-7 w-full rounded-md border border-slate-200 bg-white pl-6 pr-2 text-xs text-gray-700 outline-none transition-colors placeholder:text-slate-400 focus:border-[#1f82d9]/50"
          />
        </div>
        <button
          type="button"
          class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-400 transition-colors hover:border-[#1f82d9]/40 hover:text-[#1f82d9] disabled:cursor-not-allowed disabled:opacity-60"
          title="刷新列表"
          data-testid="conversation-refresh"
          :disabled="props.isLoading || props.isRefreshing"
          @click="emit('refreshConversations')"
        >
          <i class="fa-solid fa-rotate-right text-[10px]" :class="{ 'fa-spin': props.isLoading || props.isRefreshing }"></i>
        </button>
        <div class="relative shrink-0">
          <button
            type="button"
            class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-400 transition-colors hover:border-[#1f82d9]/40 hover:text-[#1f82d9]"
            :class="viewSettingsVisible ? 'border-[#1f82d9]/40 text-[#1f82d9]' : ''"
            title="设置列表分组与排序"
            aria-label="设置列表分组与排序"
            data-testid="conversation-view-settings"
            @click="toggleViewSettings"
          >
            <i class="fa-solid fa-sliders text-[10px]"></i>
          </button>
          <!-- 半透明遮罩兜底点击外部关闭；面板 absolute 挂在按钮容器下，右对齐不溢出侧栏 -->
          <div v-if="viewSettingsVisible" class="fixed inset-0 z-30" @click="closeViewSettings"></div>
          <div
            v-if="viewSettingsVisible"
            data-testid="conversation-view-settings-panel"
            class="absolute right-0 top-full z-40 mt-1 w-44 rounded-lg border border-slate-200 bg-white py-1.5 shadow-lg"
          >
            <div class="px-3 pb-1 pt-1.5 text-[11px] text-slate-400">分组方式</div>
            <button
              v-for="option in groupingOptions"
              :key="option.value"
              type="button"
              class="flex w-full items-center justify-between gap-2 px-3 py-2 text-xs text-gray-700 transition-colors hover:bg-slate-50"
              @click="selectGrouping(option.value)"
            >
              <span>{{ option.label }}</span>
              <i v-if="props.conversationViewMode === option.value" class="fa-solid fa-check text-[11px] text-[#1f82d9]"></i>
            </button>
            <div class="mx-3 my-1 border-t border-slate-100"></div>
            <div class="px-3 pb-1 pt-1.5 text-[11px] text-slate-400">排序方式</div>
            <button
              v-for="option in sortOptions"
              :key="option.value"
              type="button"
              class="flex w-full items-center justify-between gap-2 px-3 py-2 text-xs text-gray-700 transition-colors hover:bg-slate-50"
              @click="selectSorting(option.value)"
            >
              <span>{{ option.label }}</span>
              <i v-if="props.conversationSortBy === option.value" class="fa-solid fa-check text-[11px] text-[#1f82d9]"></i>
            </button>
          </div>
        </div>
      </div>

      <!-- 会话列表：右侧只留 4px（左侧的 16px 由分组缩进线承接），
           让行的 hover 背景与行内操作贴近侧栏右缘，避免右侧一条明显空白带 -->
      <div data-testid="conversation-scroll" class="min-h-0 flex-1 overflow-x-hidden overflow-y-auto pb-4 pl-4 pr-1 scrollbar-thin scrollbar-thumb-black/10" @scroll="handleConversationScroll">
        <div v-if="isLoading" class="flex flex-col items-center justify-center gap-2 p-8 text-gray-400 text-xs">
          <i class="fa-solid fa-spinner fa-spin text-2xl opacity-50"></i>
          <span>加载历史会话...</span>
        </div>

        <div v-else-if="filteredConversationGroups.length === 0" class="flex flex-col items-center justify-center gap-2 p-8 text-gray-400 text-xs">
          <i :class="['text-2xl opacity-50', hasConversationSearch ? 'fa-regular fa-face-frown' : 'fa-regular fa-message']"></i>
          <span>{{ hasConversationSearch ? '未找到匹配的任务' : '暂无会话' }}</span>
        </div>

        <template v-else>
          <template v-for="group in filteredConversationGroups" :key="group.key">
            <div class="mb-1">
              <button
                v-if="group.label"
                type="button"
                class="flex w-full items-center gap-1.5 rounded-md px-1.5 py-2 text-xs font-medium text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-700"
                @click="toggleConversationGroup(group.key)"
              >
                <i
                  class="fa-solid fa-chevron-down shrink-0 text-[9px] text-gray-400 transition-transform duration-150"
                  :class="{ '-rotate-90': isConversationGroupCollapsed(group.key) }"
                ></i>
                <!-- 置顶是状态分组，不是目录：用图钉；数据源分组才用文件夹（与工作区树同一套图标） -->
                <i
                  v-if="group.key === PINNED_GROUP_KEY"
                  class="fa-solid fa-thumbtack shrink-0 text-[11px] text-amber-400"
                ></i>
                <i
                  v-else
                  class="fa-solid shrink-0 text-[11px] text-amber-400"
                  :class="isConversationGroupCollapsed(group.key) ? 'fa-folder' : 'fa-folder-open'"
                ></i>
                <span class="min-w-0 flex-1 truncate text-left">{{ group.label }}</span>
              </button>
              <template v-if="!group.label || !isConversationGroupCollapsed(group.key) || hasConversationSearch">
                <div
                  class="conversation-group-items scrollbar-thin scrollbar-thumb-black/10"
                  :class="group.label ? 'ml-[18px] border-l border-slate-200 pl-3' : ''"
                  :style="group.label && (group.has_more || group.items.length > 8) ? { maxHeight: '320px', overflowY: 'auto' } : undefined"
                  @scroll="handleConversationGroupScroll(group, $event)"
                >
                  <div
                    v-for="conv in group.items"
                    :key="conv.id"
                    class="group flex items-center gap-2 rounded-md py-2.5 cursor-pointer transition-all duration-150"
                    :class="[
                      group.label ? 'px-2' : 'px-1',
                      currentConversationId === conv.id ? 'text-blue-500 font-medium bg-blue-50/60' : 'text-gray-800 hover:text-blue-500 hover:bg-gray-50',
                    ]"
                    @click="emit('selectConversation', conv.id)"
                  >
                    <!-- 标题编辑态 -->
                    <template v-if="editingConversationId === conv.id">
                      <input
                        :ref="setEditingInputRef"
                        v-model="editingTitle"
                        type="text"
                        class="flex-1 min-w-0 text-sm bg-white border border-blue-400 rounded px-1.5 py-0.5 outline-none text-gray-800 leading-relaxed"
                        :disabled="isSavingTitle"
                        placeholder="输入新标题"
                        @click.stop
                        @keydown="handleEditTitleKeydown(conv.id, $event)"
                        @blur="confirmEditConversationTitle(conv.id)"
                      />
                    </template>

                    <!-- 标题展示态 -->
                    <template v-else>
                      <span
                        v-if="conv.has_unread_completion && !getRunStatusLabel(conv.run_status)"
                        data-testid="conversation-unread-completion"
                        title="任务已完成，尚未查看"
                        class="flex shrink-0 items-center"
                      >
                        <i class="fa-solid fa-circle text-[8px] text-emerald-500"></i>
                      </span>
                      <span
                        v-if="getRunStatusLabel(conv.run_status) && !isPersistentRunStatus(conv.run_status)"
                        :class="['flex shrink-0 items-center gap-1 text-[11px]', getRunStatusClass(conv.run_status)]"
                        :title="getRunStatusLabel(conv.run_status)"
                      >
                        <i :class="conv.run_status === 'active' || conv.run_status === 'pending' ? 'fa-solid fa-spinner fa-spin' : 'fa-solid fa-circle'" class="text-[9px]"></i>
                      </span>
                      <span
                        v-if="conv.context_unavailable"
                        data-testid="conversation-context-unavailable"
                        title="关联的项目或数据源已不可用（可能权限失效或被删除）"
                        class="flex shrink-0 items-center"
                      >
                        <i class="fa-solid fa-circle-exclamation text-[11px] text-red-500"></i>
                      </span>
                      <span class="min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap text-sm leading-relaxed">{{ conv.title }}</span>
                      <!-- 右侧角色区：静止态只按时间/待确认徽标的自然宽度占位，不预留操作按钮的空白。 -->
                      <!-- hover 时时间/徽标淡出，同一位置切换成单个「…」入口；点击后才弹出操作菜单。 -->
                      <!-- 操作层静止态 pointer-events-none，点击会穿透到会话行，避免误触功能键。 -->
                      <!-- waiting_user 用「待确认」徽标顶掉时间位：这个状态不看时间、只看要不要动手， -->
                      <!-- 且和瞬时态图标不同，必须一眼读到，所以放右侧而不是标题前面占标题宽度。 -->
                      <div
                        data-testid="conversation-role-zone"
                        class="conversation-role-zone relative flex h-6 min-w-6 shrink-0 items-center justify-end overflow-hidden"
                      >
                        <span
                          v-if="isPersistentRunStatus(conv.run_status)"
                          data-testid="conversation-run-status"
                          class="flex items-center transition-opacity duration-150"
                          :class="conversationActionMenuId === conv.id ? 'opacity-0' : 'group-hover:opacity-0'"
                          :title="getRunStatusLabel(conv.run_status)"
                        >
                          <span class="max-w-full truncate rounded-full bg-amber-50 px-1.5 text-[10px] leading-5 text-amber-600">{{ getRunStatusLabel(conv.run_status) }}</span>
                        </span>
                        <span
                          v-else
                          data-testid="conversation-time"
                          class="conversation-time-text flex max-w-full items-center truncate text-[10px] text-gray-400 transition-opacity duration-150"
                          :class="conversationActionMenuId === conv.id ? 'opacity-0' : 'group-hover:opacity-0'"
                          :title="conv.updated_at || conv.create_time"
                        >
                          <!-- 静止态常显时间：窄档用相对时间（约 40px），≥380px 换完整时间；角色区按内容自适应宽度 -->
                          <span data-testid="conversation-time-short" class="block @min-[380px]:hidden">{{ getConversationTimeText(conv) }}</span>
                          <span data-testid="conversation-time-full" class="hidden @min-[380px]:block">{{ getConversationFullTimeText(conv) }}</span>
                        </span>
                        <div
                          data-testid="conversation-actions"
                          class="absolute inset-y-0 right-0 flex items-center transition-opacity duration-150"
                          :class="conversationActionMenuId === conv.id
                            ? 'pointer-events-auto opacity-100'
                            : 'pointer-events-none opacity-0 group-hover:pointer-events-auto group-hover:opacity-100'"
                          @click.stop
                        >
                          <el-dropdown
                            trigger="click"
                            placement="right-start"
                            popper-class="conversation-action-menu"
                            :show-arrow="false"
                            @command="handleConversationAction(conv, $event)"
                            @visible-change="handleConversationMenuVisibleChange(conv, $event)"
                          >
                            <button
                              type="button"
                              class="flex h-6 w-6 items-center justify-center rounded text-gray-400 transition-colors duration-150 hover:bg-blue-100 hover:text-blue-600"
                              title="更多操作"
                              aria-label="更多操作"
                              data-testid="conversation-more-actions"
                            >
                              <i class="fa-solid fa-ellipsis text-[12px]"></i>
                            </button>
                            <template #dropdown>
                              <el-dropdown-menu>
                                <el-dropdown-item command="pin" :disabled="favoritingId === conv.id">
                                  <i
                                    class="fa-solid fa-thumbtack mr-2 w-4 text-center text-[11px]"
                                    :class="conv.is_favorited ? 'text-amber-500' : 'text-gray-400'"
                                  ></i>
                                  {{ conv.is_favorited ? '取消置顶' : '置顶' }}
                                </el-dropdown-item>
                                <el-dropdown-item command="rename">
                                  <i class="fa-solid fa-pen mr-2 w-4 text-center text-[11px] text-gray-400"></i>
                                  重命名
                                </el-dropdown-item>
                                <el-dropdown-item command="replay" divided>
                                  <i class="fa-regular fa-circle-play mr-2 w-4 text-center text-[11px] text-gray-400"></i>
                                  回放演示
                                </el-dropdown-item>
                                <el-dropdown-item command="copy-id">
                                  <i class="fa-regular fa-copy mr-2 w-4 text-center text-[11px] text-gray-400"></i>
                                  复制会话 ID
                                </el-dropdown-item>
                              </el-dropdown-menu>
                            </template>
                          </el-dropdown>
                        </div>
                      </div>
                    </template>
                  </div>
                  <div v-if="group.is_loading_more" class="flex items-center justify-center gap-2 py-2 text-xs text-gray-400">
                    <i class="fa-solid fa-spinner fa-spin"></i>
                    <span>加载更多...</span>
                  </div>
                  <button
                    v-else-if="group.has_more"
                    type="button"
                    class="flex h-8 w-full items-center justify-center text-xs text-slate-400 transition-colors hover:text-[#1f82d9]"
                    @click="emit('loadMoreConversationGroup', group.key)"
                  >
                    加载更多
                  </button>
                </div>
              </template>
            </div>
          </template>
          <div v-if="conversationViewMode === 'flat' && isLoadingMore" class="flex items-center justify-center gap-2 py-3 text-xs text-gray-400">
            <i class="fa-solid fa-spinner fa-spin"></i>
            <span>加载更多...</span>
          </div>
        </template>
      </div>
    </template>

    <!-- ==================== 指标 Tab ==================== -->
    <template v-else-if="activeTab === 'metrics'">
      <!-- 加载状态 -->
      <div v-if="bootstrapLoading || isLoadingConfigs" class="flex flex-col items-center justify-center gap-2 p-8 text-gray-400 text-xs">
        <i class="fa-solid fa-spinner fa-spin text-2xl opacity-50"></i>
        <span>加载中...</span>
      </div>

      <div v-else-if="semanticConfigs.length === 0" class="flex flex-col items-center justify-center gap-2 p-8 text-gray-400 text-xs">
        <i class="fa-solid fa-database text-2xl opacity-50"></i>
        <span>暂无语义模型</span>
      </div>

      <div v-else class="semantic-config-list flex-1 min-h-0 overflow-y-auto px-2 py-1 scrollbar-thin scrollbar-thumb-black/10">
        <div class="mb-2 px-3">
          <div class="flex h-8 items-center rounded-md border border-[#E5E6EB] bg-white px-2.5 text-[#86909C] transition-colors focus-within:border-[#165DFF]">
            <i class="fa-solid fa-magnifying-glass mr-2 text-[11px]"></i>
            <input
              v-model="configSearchKeyword"
              class="h-full min-w-0 flex-1 border-none bg-transparent p-0 text-[12px] text-[#1D2129] outline-none placeholder:text-[#A8ABB2]"
        placeholder="搜索语义模型、维度、指标"
            />
            <button
              v-if="configSearchKeyword"
              type="button"
              class="ml-1 flex h-5 w-5 items-center justify-center rounded text-[#A8ABB2] transition-colors hover:bg-[#F2F3F5] hover:text-[#4E5969]"
              title="清空搜索"
              @click="configSearchKeyword = ''"
            >
              <i class="fa-solid fa-xmark text-[10px]"></i>
            </button>
            <button
              type="button"
              class="ml-1 flex h-5 w-5 shrink-0 items-center justify-center rounded text-[#86909C] transition-colors hover:bg-[#F2F3F5] hover:text-[#165DFF] disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="isLoadingConfigs"
              title="刷新语义模型"
              @click="loadSemanticConfigs"
            >
              <i :class="['fa-solid fa-rotate-right text-[10px]', isLoadingConfigs ? 'fa-spin' : '']"></i>
            </button>
          </div>
        </div>

        <div
          v-if="filteredSemanticConfigs.length === 0"
          class="px-4 py-5 text-center text-[12px] text-[#A8ABB2]"
        >
          未找到匹配的语义模型
        </div>

        <div v-for="config in filteredSemanticConfigs" :key="config.id" class="mb-0.5">
          <div
            :class="[
              'group flex h-[28px] cursor-pointer items-center rounded px-4 transition-colors duration-100 hover:bg-[#f0f1f3]',
              expandedConfigIds.has(config.id) ? 'text-[#1D2129]' : ''
            ]"
            :title="`${getConfigDisplayName(config)}：${getConfigSummary(config)}`"
            @click="toggleConfig(config.id)"
          >
            <span class="min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap text-[12px] font-semibold leading-[28px] text-[#2E2F32]" :title="getConfigDisplayName(config)">
              {{ getConfigDisplayName(config) }}
            </span>
            <span
              class="semantic-config-summary ml-2 shrink-0 text-[10px] text-[#939495]"
              :title="`${getConfigDisplayName(config)}：${getConfigScopeTitle(config)}，${getConfigSummary(config)}`"
            >
              {{ getConfigSummary(config) }}
            </span>
          </div>

          <div v-if="expandedConfigIds.has(config.id)" class="ml-6 border-l border-[#E5E6EB] pl-1">
            <div
              v-if="(config.dimensions?.length || 0) > 0 || (config.metrics?.length || 0) > 0"
              :ref="(el) => setSectionPanelRef(config.id, el)"
              class="flex min-h-[180px] flex-col overflow-hidden"
              :style="getSectionPanelStyle(config)"
            >
              <div
                v-if="(config.dimensions?.length || 0) > 0"
                class="mt-0.5 flex min-h-0 flex-col overflow-hidden"
                :style="(config.metrics?.length || 0) > 0 ? { height: `${getSectionHeights(config.id)[0]}%` } : { flex: 1 }"
              >
                <div class="mb-1 flex h-[30px] shrink-0 items-center gap-2 px-4">
                  <div class="flex shrink-0 items-center text-[13px] font-semibold text-[#1D2129]">
                    <span>维度</span>
                    <span class="ml-1 text-[10px] font-normal text-[#C0C4CC]">{{ config.dimensions?.length || 0 }}</span>
                  </div>
                  <div class="flex h-[26px] min-w-0 flex-1 items-center rounded border border-[#DDE1E8] bg-white px-2.5 text-[#A8ABB2] focus-within:border-[#165DFF]">
                    <input
                      v-model="dimensionSearchKeywords[config.id]"
                      class="h-full min-w-0 flex-1 border-none bg-transparent p-0 text-[12px] text-[#1D2129] outline-none placeholder:text-[#A8ABB2]"
                      placeholder="搜索维度"
                      @click.stop
                    />
                  </div>
                </div>
                <div class="min-h-0 flex-1 overflow-y-auto pr-1 scrollbar-thin scrollbar-thumb-black/10">
                  <div
                    v-for="dimension in getFilteredDimensions(config)"
                    :key="`dimension-${config.id}-${dimension.name}`"
                    class="group flex h-[28px] items-center rounded px-4 transition-colors duration-100 hover:bg-[#f0f1f3]"
                    @mouseenter="showTooltip($event, buildDimensionTooltip(dimension))"
                    @mouseleave="hideTooltip"
                  >
                    <FieldTypeIcon :type="getDimensionIconType(dimension)" class="mr-1.5 text-[#165DFF]" />
                    <span class="min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap text-[12px] text-[#21252C]">{{ dimension.name }}</span>
                    <button
                      type="button"
                      class="ml-1 flex h-5 w-5 items-center justify-center rounded text-[#165DFF] opacity-0 transition-all duration-150 hover:bg-[#E8F3FF] hover:text-[#0E42D2] group-hover:opacity-100"
                      title="填充到提问框"
                      @click.stop="handleFillDimension(dimension)"
                    >
                      <i class="fa-solid fa-arrow-right text-[10px]"></i>
                    </button>
                  </div>
                  <div v-if="getFilteredDimensions(config).length === 0" class="px-4 py-2 text-[12px] text-[#9CA3AF]">暂无匹配维度</div>
                </div>
              </div>

              <div
                v-if="(config.dimensions?.length || 0) > 0 && (config.metrics?.length || 0) > 0"
                class="relative mx-3 my-1 flex h-[16px] shrink-0 cursor-row-resize select-none items-center justify-center group"
                @mousedown="startSectionResize(config.id, $event)"
              >
                <div class="h-px w-full bg-[#E5E7EB]"></div>
                <div
                  class="absolute h-[4px] w-10 rounded-full bg-[#D1D5DB] transition-colors group-hover:bg-[#9CA3AF]"
                  :class="{ '!bg-[#165DFF]': sectionResizeState.active && sectionResizeState.configId === config.id }"
                ></div>
              </div>

              <div
                v-if="(config.metrics?.length || 0) > 0"
                class="mt-0.5 flex min-h-0 flex-col overflow-hidden"
                :style="(config.dimensions?.length || 0) > 0 ? { height: `${getSectionHeights(config.id)[1]}%` } : { flex: 1 }"
              >
                <div class="mb-1 flex h-[30px] shrink-0 items-center gap-2 px-4">
                  <div class="flex shrink-0 items-center text-[13px] font-semibold text-[#1D2129]">
                    <span>指标</span>
                    <span class="ml-1 text-[10px] font-normal text-[#C0C4CC]">{{ config.metrics?.length || 0 }}</span>
                  </div>
                  <div class="flex h-[26px] min-w-0 flex-1 items-center rounded border border-[#DDE1E8] bg-white px-2.5 text-[#A8ABB2] focus-within:border-[#7C3AED]">
                    <input
                      v-model="metricSearchKeywords[config.id]"
                      class="h-full min-w-0 flex-1 border-none bg-transparent p-0 text-[12px] text-[#1D2129] outline-none placeholder:text-[#A8ABB2]"
                      placeholder="搜索指标"
                      @click.stop
                    />
                  </div>
                </div>
                <div class="min-h-0 flex-1 overflow-y-auto pr-1 scrollbar-thin scrollbar-thumb-black/10">
                  <div
                    v-for="metric in getFilteredMetrics(config)"
                    :key="`metric-${config.id}-${metric.name}`"
                    class="group flex h-[28px] items-center rounded px-4 transition-colors duration-100 hover:bg-[#f0f1f3]"
                    @mouseenter="showTooltip($event, buildMetricTooltip(metric))"
                    @mouseleave="hideTooltip"
                  >
                    <FieldTypeIcon type="number" :class="['mr-1.5', metricIconColorClass(metric)]" />
                    <span class="min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap text-[12px] text-[#21252C]">{{ metric.name }}</span>
                    <button
                      type="button"
                      class="ml-1 flex h-5 w-5 items-center justify-center rounded text-[#7C3AED] opacity-0 transition-all duration-150 hover:bg-[#F3E8FF] hover:text-[#5B21B6] group-hover:opacity-100"
                      title="填充到提问框"
                      @click.stop="handleFillMetric(metric)"
                    >
                      <i class="fa-solid fa-arrow-right text-[10px]"></i>
                    </button>
                  </div>
                  <div v-if="getFilteredMetrics(config).length === 0" class="px-4 py-2 text-[12px] text-[#9CA3AF]">暂无匹配指标</div>
                </div>
              </div>
            </div>
            <div v-if="(config.dimensions?.length || 0) === 0 && (config.metrics?.length || 0) === 0" class="px-4 py-1 text-[12px] text-[#9CA3AF]">
              暂无指标和维度
            </div>
          </div>
        </div>
      </div>

    </template>
  </div>
  <Teleport to="body">
    <div
      v-if="tooltipState.visible"
      class="fixed max-w-[420px] px-3 py-2 bg-[#373839] border border-white/15 rounded text-white text-[12px] z-[var(--z-floating-tip)] whitespace-pre-wrap break-words -translate-y-1/2 shadow-[0_6px_16px_rgba(0,0,0,0.2)] select-text cursor-text"
      :style="{ left: tooltipState.x + 'px', top: tooltipState.y + 'px' }"
      @mouseenter="keepTooltipVisible"
      @mouseleave="hideTooltipNow"
    >
      <div class="absolute top-1/2 -translate-y-1/2" style="left: -10px; width: 10px; height: 16px; background: rgba(255,255,255,0.15); clip-path: polygon(100% 0, 100% 100%, 0 50%);"></div>
      <div class="absolute top-1/2 -translate-y-1/2" style="left: -9px; width: 9px; height: 14px; background: #373839; clip-path: polygon(100% 0, 100% 100%, 0 50%);"></div>
      <div
        v-for="section in tooltipState.sections"
        :key="section.title"
        class="space-y-1 border-t border-white/10 py-1 first:border-t-0 first:pt-0 last:pb-0"
      >
        <div class="text-[12px] font-semibold text-white">{{ section.title }}</div>
        <div v-for="line in section.lines" :key="line" class="leading-relaxed text-white/90">{{ line }}</div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
/* 会话 Tab 作为容器查询上下文：侧栏宽度只影响「时间用相对还是完整格式」，
   不按宽度隐藏时间或“…”操作入口（操作入口悬停时出现）。
   工具栏（新建任务 / 技能管理 / 定时任务）文字始终显示；刷新与视图设置为纯图标按钮：
   侧栏最窄宽度也放得下，需要让位时由「搜索任务」输入框动态伸缩（flex-1 + min-w-0）。 */
.conversation-tab-root {
  container-type: inline-size;
}

/* 会话操作菜单：不用 Element Plus 默认 0.3s 纵向缩放，改成更短的淡入 + 轻微横向位移；
   只作用于本菜单，不影响全局其他下拉/浮层。 */
:global(.conversation-action-menu.el-zoom-in-top-enter-active),
:global(.conversation-action-menu.el-zoom-in-top-leave-active) {
  transform-origin: left center;
  transition:
    opacity 0.16s cubic-bezier(0.22, 1, 0.36, 1),
    transform 0.16s cubic-bezier(0.22, 1, 0.36, 1);
}

:global(.conversation-action-menu.el-zoom-in-top-enter-from),
:global(.conversation-action-menu.el-zoom-in-top-leave-active) {
  opacity: 0;
  transform: translateX(-4px) scale(0.98);
}

/* 时间在静止态始终显示（窄档用相对时间，≥380px 换完整时间），不再按宽度隐藏。
   角色区由时间/状态内容自然撑开，不预留操作按钮的空白；hover 时时间淡出，在同一位置显示
   单个「…」入口，点击后再弹出操作菜单。操作层静止态为 pointer-events-none。 */

/* 更窄（< 260px）时只留图标的历史降级已停用：按钮文字不再随宽度隐藏，
   宽度压力全部交给搜索框。如需恢复「窄侧栏只留图标」，取消下面规则注释即可。
@container (max-width: 259px) {
  .conversation-toolbar-btn-text {
    display: none;
  }
}
*/

.semantic-config-list {
  container-type: inline-size;
}

.semantic-config-summary {
  display: none;
}

@container (min-width: 320px) {
  .semantic-config-summary {
    display: inline;
  }
}
</style>
