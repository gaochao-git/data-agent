/**
 * ChatData 页面工作区共享状态：数据源组 / 表结构 / 语义模型 / 执行对象 / 看板 / 上下文选择。
 *
 * 由 `pages/index.vue` 创建并 provide，各页签工作区组件 inject 后直接消费，
 * 避免同一份状态在页面容器、侧栏和主内容区之间逐层透传。
 * 状态按页面实例创建（不用模块级单例），弹窗/悬浮窗模式并存的多个实例互不串数据。
 */
import { computed, inject, provide, ref, watch, type ComputedRef, type InjectionKey, type Ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import useUserStore from '@/store/modules/user'
import {
  createSemanticConfig,
  getDatasourceSchema,
  getDatasources,
  getMySemanticConfigs,
  getSemanticConfigs,
} from '../api'
import { listDashboards, type Dashboard } from '../api/dashboard'
import type {
  ChatDataOptions,
  DataSource,
  ExecutionTargetOption,
  SemanticConfigItem,
  TableInfo,
  ViewMode,
} from '../types'
import type { BuilderConfig } from '../components/QuickQueries.vue'
import { normalizeTableInfoList } from '../utils/datasourceSchema'
import { buildExecutionTargets, isSameStringArray } from '../utils/executionTargets'
import { useModelOptions } from './useModelOptions'

export interface ChatDataWorkspace {
  /** 宿主嵌入配置（工作区子组件直接读取 onSqlChange 等回调） */
  options: ComputedRef<ChatDataOptions | undefined>
  currentUser: ComputedRef<{ id: string; name: string }>
  // ---- 数据源组 ----
  datasources: Ref<DataSource[]>
  selectedDatasourceId: Ref<string>
  loadingDatasources: Ref<boolean>
  noMatchedDatasource: Ref<boolean>
  noMatchedDatasourceTitle: ComputedRef<string>
  noMatchedDatasourceDesc: ComputedRef<string>
  currentDatasource: ComputedRef<DataSource | null>
  loadingDatasourceSchema: Ref<boolean>
  tableSchema: ComputedRef<Record<string, string[]>>
  loadDatasources: () => Promise<void>
  loadDatasourceSchema: (datasourceId: string, force?: boolean) => Promise<boolean>
  /** 后台改过表分组/字段字典后，强制刷新当前数据源表结构 */
  reloadDatasourceSchemaAfterAdminChange: () => Promise<void>
  // ---- 语义模型（可视化查询 / 语义模型配置页签） ----
  selectedSemanticConfigId: Ref<string | null>
  enabledSemanticConfigs: ComputedRef<SemanticConfigItem[]>
  currentSemanticConfig: ComputedRef<SemanticConfigItem | null>
  loadingSemanticConfigs: Ref<boolean>
  loadSemanticConfigs: () => Promise<void>
  selectSemanticConfig: (configId: string) => void
  metricSemanticConfigs: Ref<SemanticConfigItem[]>
  metricSelectedSemanticConfigId: Ref<string | null>
  currentMetricSemanticConfig: ComputedRef<SemanticConfigItem | null>
  loadingMetricSemanticConfigs: Ref<boolean>
  creatingMetricConfig: Ref<boolean>
  metricConfigPanelKey: Ref<number>
  metricConfigDatasource: ComputedRef<DataSource | null>
  canCreateUserSemanticModel: ComputedRef<boolean>
  loadMetricSemanticConfigs: () => Promise<void>
  createMetricConfig: () => Promise<void>
  // ---- 执行对象 / 底部上下文 ----
  executionTargets: ComputedRef<ExecutionTargetOption[]>
  selectedMemberDatasourceIds: Ref<string[]>
  showContextBar: ComputedRef<boolean>
  contextSummary: ComputedRef<string>
  showContextSelectorDialog: Ref<boolean>
  draftSelectedDatasourceId: Ref<string>
  draftSelectedMemberDatasourceIds: Ref<string[]>
  draftExecutionTargets: ComputedRef<ExecutionTargetOption[]>
  canChangeDraftDatasource: ComputedRef<boolean>
  datasourceSelectLockReason: ComputedRef<string>
  openContextSelector: () => void
  confirmContextSelector: () => void
  // ---- 数据看板 ----
  dashboards: Ref<Dashboard[]>
  activeDashboardId: Ref<string | null>
  loadingDefaultDashboard: Ref<boolean>
  ensureDefaultDashboard: () => Promise<void>
  /** 会话里新建看板后，把它插入列表并立即打开 */
  focusDashboard: (dashboard: Dashboard) => void
  closeDashboard: () => void
  handleDashboardsChange: (nextDashboards: Dashboard[]) => void
  // ---- 可视化查询初始化配置 ----
  initialBuilderConfig: ComputedRef<BuilderConfig | undefined>
}

const CHAT_DATA_WORKSPACE_KEY: InjectionKey<ChatDataWorkspace> = Symbol('chatdata-workspace')

const createChatDataWorkspace = (
  getOptions: () => ChatDataOptions | undefined,
  viewMode: Ref<ViewMode>,
): ChatDataWorkspace => {
  const route = useRoute()
  const userStore = useUserStore()
  const { userSemanticModelEnabled: canCreateUserSemanticModel } = useModelOptions()
  // 宿主可能在运行期替换 options（如切换嵌入配置），统一走 getter 读取，避免捕获首帧快照
  const options = computed(() => getOptions())

  const currentUser = computed(() => ({
    id: String(userStore.id || '').trim(),
    name: String(userStore.name || '').trim(),
  }))

  const parentComponentName = computed(() => {
    if (options.value?.parentComponentName) return options.value.parentComponentName
    const queryValue = route.query.parentComponentName
    if (Array.isArray(queryValue)) return queryValue[0] || ''
    return typeof queryValue === 'string' ? queryValue : ''
  })

  // ---------------- 数据源组 ----------------
  const allDatasources = ref<DataSource[]>([])
  const datasources = ref<DataSource[]>([])
  const selectedDatasourceId = ref('')
  const loadingDatasources = ref(true)
  const noMatchedDatasource = ref(false)

  const noMatchedDatasourceTitle = computed(() => (
    parentComponentName.value
      ? `当前模块（${parentComponentName.value}）无可用数据源`
      : '当前配置未匹配到数据源'
  ))
  const noMatchedDatasourceDesc = computed(() => (
    parentComponentName.value
      ? '请确认已配置模块映射，且当前用户有可访问的机构权限'
      : '请在数据源管理中添加可用数据源'
  ))

  const applyDatasourceFilters = (items: DataSource[]): DataSource[] => {
    const parentName = parentComponentName.value
    if (!parentName) return []
    return items.filter(ds => ds.mapped_modules?.includes(parentName))
  }

  const resolveDefaultDatasourceId = (items: DataSource[]): string => {
    if (items.length === 0) return ''
    return items.find(ds => ds.is_default)?.id || items[0]?.id || ''
  }

  const loadDatasources = async () => {
    loadingDatasources.value = true
    try {
      const res = await getDatasources({ include_tables: false })
      if (res.status === 'success') {
        allDatasources.value = res.data.datasources || []
        datasources.value = applyDatasourceFilters(allDatasources.value)
        noMatchedDatasource.value = datasources.value.length === 0
        if (datasources.value.length > 0 && !datasources.value.some(ds => ds.id === selectedDatasourceId.value)) {
          selectedDatasourceId.value = resolveDefaultDatasourceId(datasources.value)
        } else if (datasources.value.length === 0) {
          selectedDatasourceId.value = ''
        }
      }
    } catch (err) {
      console.error('加载数据源失败:', err)
    } finally {
      loadingDatasources.value = false
    }
  }

  // ---------------- 表结构 ----------------
  const datasourceSchemaCache = ref<Record<string, TableInfo[]>>({})
  const loadingDatasourceSchema = ref(false)

  const loadDatasourceSchema = async (datasourceId: string, force = false): Promise<boolean> => {
    const normalizedDatasourceId = String(datasourceId || '').trim()
    if (!normalizedDatasourceId) return false
    if (!force && datasourceSchemaCache.value[normalizedDatasourceId]) return true
    loadingDatasourceSchema.value = true
    try {
      const res = await getDatasourceSchema(normalizedDatasourceId)
      if (res.status === 'success') {
        datasourceSchemaCache.value = {
          ...datasourceSchemaCache.value,
          [normalizedDatasourceId]: normalizeTableInfoList(res.data?.tables),
        }
        return true
      }
      return false
    } catch (err) {
      console.error('加载数据源表结构失败:', err)
      return false
    } finally {
      loadingDatasourceSchema.value = false
    }
  }

  const withCachedTables = (datasource: DataSource | null): DataSource | null => {
    if (!datasource) return null
    const cachedTables = datasourceSchemaCache.value[datasource.id]
    if (!cachedTables) return datasource
    return { ...datasource, ds_tables: cachedTables }
  }

  const currentDatasource = computed(() => (
    withCachedTables(datasources.value.find(ds => ds.id === selectedDatasourceId.value) || null)
  ))

  const metricConfigDatasource = computed(() => {
    const datasourceId = selectedDatasourceId.value
    const datasource = allDatasources.value.find(ds => ds.id === datasourceId)
      || datasources.value.find(ds => ds.id === datasourceId)
      || null
    return withCachedTables(datasource)
  })

  // 表结构 schema (用于 SQL 编辑器自动补全)
  const tableSchema = computed(() => {
    if (!currentDatasource.value?.ds_tables) return {}
    const schema: Record<string, string[]> = {}
    currentDatasource.value.ds_tables.forEach(table => {
      schema[table.table_name] = table.columns?.map(col => col.name) || []
    })
    return schema
  })

  // 后台改了表分组/表业务说明/字段字典后，本地 schema 缓存必须失效并重拉，
  // 否则 SQL 查询侧栏仍按旧分组展示，必须手点刷新才能看到。
  const reloadDatasourceSchemaAfterAdminChange = async () => {
    const currentDatasourceId = String(selectedDatasourceId.value || '').trim()
    // 只保留当前数据源的旧缓存，避免重拉期间表列表闪空；其余数据源下次切换时按需重拉
    const currentCachedTables = currentDatasourceId ? datasourceSchemaCache.value[currentDatasourceId] : undefined
    datasourceSchemaCache.value = currentDatasourceId && currentCachedTables
      ? { [currentDatasourceId]: currentCachedTables }
      : {}
    if (!currentDatasourceId) return
    await loadDatasourceSchema(currentDatasourceId, true)
  }

  // ---------------- 语义模型（可视化查询侧栏） ----------------
  const semanticConfigs = ref<SemanticConfigItem[]>([])
  const selectedSemanticConfigId = ref<string | null>(null)
  const loadingSemanticConfigs = ref(false)

  const enabledSemanticConfigs = computed(() => semanticConfigs.value.filter(cfg => cfg.enabled))
  const currentSemanticConfig = computed(() => {
    if (!selectedSemanticConfigId.value) return null
    return enabledSemanticConfigs.value.find(cfg => cfg.id === selectedSemanticConfigId.value) || null
  })

  const loadSemanticConfigs = async () => {
    if (!selectedDatasourceId.value) {
      semanticConfigs.value = []
      selectedSemanticConfigId.value = null
      return
    }
    loadingSemanticConfigs.value = true
    try {
      const res = await getSemanticConfigs(selectedDatasourceId.value)
      if (res.status === 'success') {
        semanticConfigs.value = res.data?.configs || []
        if (selectedSemanticConfigId.value && !semanticConfigs.value.some(c => c.id === selectedSemanticConfigId.value && c.enabled)) {
          selectedSemanticConfigId.value = null
        }
      }
    } catch (err) {
      console.error('加载指标集失败:', err)
      semanticConfigs.value = []
      selectedSemanticConfigId.value = null
    } finally {
      loadingSemanticConfigs.value = false
    }
  }

  const selectSemanticConfig = (configId: string) => {
    const normalizedId = String(configId || '').trim()
    if (!enabledSemanticConfigs.value.some(config => config.id === normalizedId)) return
    selectedSemanticConfigId.value = normalizedId
  }

  // ---------------- 语义模型配置页签（个人语义模型） ----------------
  const metricSemanticConfigs = ref<SemanticConfigItem[]>([])
  const metricSelectedSemanticConfigId = ref<string | null>(null)
  const loadingMetricSemanticConfigs = ref(false)
  const creatingMetricConfig = ref(false)
  const metricConfigPanelKey = ref(0)

  const enabledMetricSemanticConfigs = computed(() => metricSemanticConfigs.value.filter(cfg => cfg.enabled))
  const currentMetricSemanticConfig = computed(() => {
    if (!metricSelectedSemanticConfigId.value) return null
    return metricSemanticConfigs.value.find(cfg => cfg.id === metricSelectedSemanticConfigId.value) || null
  })

  const loadMetricSemanticConfigs = async () => {
    if (!selectedDatasourceId.value) {
      metricSemanticConfigs.value = []
      metricSelectedSemanticConfigId.value = null
      return
    }
    loadingMetricSemanticConfigs.value = true
    try {
      const res = await getMySemanticConfigs(selectedDatasourceId.value)
      if (res.status === 'success') {
        metricSemanticConfigs.value = res.data?.configs || []
        if (metricSelectedSemanticConfigId.value && !metricSemanticConfigs.value.some(c => c.id === metricSelectedSemanticConfigId.value)) {
          metricSelectedSemanticConfigId.value = null
        }
      }
    } catch (err) {
      console.error('加载个人指标集失败:', err)
      metricSemanticConfigs.value = []
      metricSelectedSemanticConfigId.value = null
    } finally {
      loadingMetricSemanticConfigs.value = false
    }
  }

  // B 端策略：语义模型由管理员统一维护，默认不向终端用户开放「自定义语义模型」入口。
  // 开关走后台变量 CHAT_DATA_USER_SEMANTIC_MODEL_ENABLED（「运行配置 → 功能开关」）：
  // 默认关闭；需要存量迁移或临时自助建模时打开即可，创建逻辑与后端接口一直保留。
  // 判定口径（严格 true / fail-closed）在 useModelOptions 内单点实现并可单测。
  const createMetricConfig = async () => {
    if (!selectedDatasourceId.value || creatingMetricConfig.value) return
    let datasetName = ''
    try {
      const { value } = await ElMessageBox.prompt('请输入语义模型名称', '新建语义模型', {
        confirmButtonText: '创建',
        cancelButtonText: '取消',
        inputValue: '',
        inputPlaceholder: '请输入语义模型名称',
        inputPattern: /\S+/,
        inputErrorMessage: '名称不能为空',
        customClass: 'chatdata-message-box',
        modalClass: 'chatdata-message-box-overlay',
      })
      datasetName = String(value || '').trim()
    } catch {
      return
    }
    if (!datasetName) return
    creatingMetricConfig.value = true
    try {
      const res = await createSemanticConfig(selectedDatasourceId.value, {
        name: datasetName,
        enabled: true,
        metrics: [],
        dimensions: [],
        relationships: [],
      })
      if (res.status === 'success' && res.data) {
        metricSemanticConfigs.value = [...metricSemanticConfigs.value, res.data]
        semanticConfigs.value = [...semanticConfigs.value, res.data]
        metricSelectedSemanticConfigId.value = res.data.id
        metricConfigPanelKey.value += 1
        ElMessage.success('创建成功')
      } else {
        ElMessage.error(res.msg || '创建失败')
      }
    } catch {
      ElMessage.error('创建失败')
    } finally {
      creatingMetricConfig.value = false
    }
  }

  const ensureStructuredViewSemanticConfig = () => {
    if (viewMode.value === 'metricConfig') {
      if (metricSelectedSemanticConfigId.value
        && metricSemanticConfigs.value.some(cfg => cfg.id === metricSelectedSemanticConfigId.value)) return
      metricSelectedSemanticConfigId.value = enabledMetricSemanticConfigs.value[0]?.id
        || metricSemanticConfigs.value[0]?.id
        || null
      return
    }
    if (viewMode.value !== 'builder') return
    if (selectedSemanticConfigId.value
      && enabledSemanticConfigs.value.some(cfg => cfg.id === selectedSemanticConfigId.value)) return
    selectedSemanticConfigId.value = enabledSemanticConfigs.value[0]?.id || null
  }

  // ---------------- 执行对象 / 底部上下文 ----------------
  const executionTargets = computed<ExecutionTargetOption[]>(() => (
    buildExecutionTargets({ datasource: currentDatasource.value, fallbackId: currentDatasource.value?.id })
  ))
  const selectedMemberDatasourceIds = ref<string[]>([])

  const resolveSelectedExecutionTargetIds = (
    targets: ExecutionTargetOption[],
    currentIds: string[],
    templateId?: string,
    multiple = true,
    defaultAll = false,
  ): string[] => {
    const availableIds = targets.map(item => item.member_datasource_id)
    if (availableIds.length === 0) return []

    const retainedIds = currentIds.filter(id => availableIds.includes(id))
    if (retainedIds.length > 0) return multiple ? retainedIds : [retainedIds[0]!]

    if (multiple && defaultAll) return [...availableIds]
    if (templateId && availableIds.includes(templateId)) return [templateId]
    return [availableIds[0]!]
  }

  const syncSelectedExecutionTargets = () => {
    const nextIds = resolveSelectedExecutionTargetIds(
      executionTargets.value,
      selectedMemberDatasourceIds.value,
      currentDatasource.value?.template_datasource_id,
      true,
      false,
    )
    if (isSameStringArray(nextIds, selectedMemberDatasourceIds.value)) return
    selectedMemberDatasourceIds.value = nextIds
  }

  watch(
    () => [
      selectedDatasourceId.value,
      currentDatasource.value?.template_datasource_id,
      executionTargets.value.map(item => item.member_datasource_id).join(','),
    ],
    syncSelectedExecutionTargets,
    { immediate: true },
  )

  const selectedExecutionTargetSummary = computed(() => {
    const selectedTargets = executionTargets.value.filter(
      item => selectedMemberDatasourceIds.value.includes(item.member_datasource_id),
    )
    if (selectedTargets.length === 0) return '未选择执行对象'
    if (selectedTargets.length === 1) return selectedTargets[0]?.label || '已选择 1 个执行对象'
    return `${selectedTargets[0]?.label || '已选择'} 等 ${selectedTargets.length} 个`
  })

  const showContextSelectorDialog = ref(false)
  const draftSelectedDatasourceId = ref('')
  const draftSelectedMemberDatasourceIds = ref<string[]>([])
  const draftDefaultAllExecutionTargets = ref(false)

  const draftDatasource = computed(() => {
    const datasourceId = draftSelectedDatasourceId.value || selectedDatasourceId.value
    return datasources.value.find(ds => ds.id === datasourceId) || null
  })

  const draftExecutionTargets = computed<ExecutionTargetOption[]>(() => (
    buildExecutionTargets({ datasource: draftDatasource.value, fallbackId: draftDatasource.value?.id })
  ))

  const canChangeDraftDatasource = computed(() => datasources.value.length > 1)

  // 辅助查询的数据源组下拉只在一项时禁用。
  const datasourceSelectLockReason = computed(() => {
    if (!showContextSelectorDialog.value) return ''
    if (datasources.value.length <= 1) return '当前仅有一个数据源组，无可切换项'
    return ''
  })

  const openContextSelector = () => {
    // 无数据源：不打开选择器（无可选项），提示原因
    if (noMatchedDatasource.value) {
      ElMessage.warning(noMatchedDatasourceDesc.value)
      return
    }
    draftSelectedDatasourceId.value = selectedDatasourceId.value || resolveDefaultDatasourceId(datasources.value)
    draftSelectedMemberDatasourceIds.value = [...selectedMemberDatasourceIds.value]
    draftDefaultAllExecutionTargets.value = false
    showContextSelectorDialog.value = true
  }

  watch(
    () => [
      draftSelectedDatasourceId.value,
      draftDatasource.value?.template_datasource_id,
      draftExecutionTargets.value.map(item => item.member_datasource_id).join(','),
    ],
    () => {
      const nextIds = resolveSelectedExecutionTargetIds(
        draftExecutionTargets.value,
        draftSelectedMemberDatasourceIds.value,
        draftDatasource.value?.template_datasource_id,
        true,
        draftDefaultAllExecutionTargets.value,
      )
      if (isSameStringArray(nextIds, draftSelectedMemberDatasourceIds.value)) return
      draftSelectedMemberDatasourceIds.value = nextIds
    },
  )

  const confirmContextSelector = () => {
    if (draftExecutionTargets.value.length > 0 && draftSelectedMemberDatasourceIds.value.length === 0) {
      ElMessage.warning('请选择执行对象')
      return
    }
    const nextIds = resolveSelectedExecutionTargetIds(
      draftExecutionTargets.value,
      draftSelectedMemberDatasourceIds.value,
      draftDatasource.value?.template_datasource_id,
      true,
      draftDefaultAllExecutionTargets.value,
    )
    const datasourceChanged = Boolean(
      draftSelectedDatasourceId.value && draftSelectedDatasourceId.value !== selectedDatasourceId.value,
    )
    if (datasourceChanged) selectedDatasourceId.value = draftSelectedDatasourceId.value
    selectedMemberDatasourceIds.value = nextIds
    showContextSelectorDialog.value = false
  }

  const contextSummary = computed(() => {
    // 无数据源：数据源组位置直接提示待配置（页面常显方案下这是主要提示位）
    if (noMatchedDatasource.value) return '请先配置数据源组'
    const datasourceName = currentDatasource.value?.group_name || '暂无数据源'
    return `${datasourceName} / ${selectedExecutionTargetSummary.value}`
  })

  const showContextBar = computed(() => (
    noMatchedDatasource.value || datasources.value.length > 0 || executionTargets.value.length > 0
  ))

  // ---------------- 数据看板 ----------------
  const preferredDashboardName = computed(() => (options.value?.defaultDashboardName || '').trim())
  const dashboards = ref<Dashboard[]>([])
  const activeDashboardId = ref<string | null>(null)
  const loadingDefaultDashboard = ref(false)

  const ensureDefaultDashboard = async () => {
    if (viewMode.value !== 'dashboard') return
    if (loadingDefaultDashboard.value) return
    loadingDefaultDashboard.value = true
    try {
      const [mineDashboards, publicDashboards] = await Promise.all([
        listDashboards('mine'),
        listDashboards('public'),
      ])
      const mergedDashboards = [
        ...mineDashboards,
        ...publicDashboards.filter(item => !mineDashboards.some(mine => mine.id === item.id)),
      ]
      dashboards.value = mergedDashboards
      if (viewMode.value === 'dashboard' && !activeDashboardId.value && mergedDashboards.length > 0) {
        const matched = preferredDashboardName.value
          ? mergedDashboards.find(d => (d.name || '').trim() === preferredDashboardName.value)
          : null
        activeDashboardId.value = (matched || mergedDashboards[0])!.id
      }
    } catch (err) {
      console.error('加载默认看板失败:', err)
    } finally {
      loadingDefaultDashboard.value = false
    }
  }

  const focusDashboard = (dashboard: Dashboard) => {
    dashboards.value = [dashboard, ...dashboards.value.filter(item => item.id !== dashboard.id)]
    activeDashboardId.value = dashboard.id
  }

  // 关闭看板编辑器，返回看板页签的空态
  const closeDashboard = () => {
    activeDashboardId.value = null
    viewMode.value = 'dashboard'
  }

  const handleDashboardsChange = (nextDashboards: Dashboard[]) => {
    dashboards.value = nextDashboards
    if (dashboards.value.length === 0) {
      activeDashboardId.value = null
      return
    }
    if (!activeDashboardId.value || !dashboards.value.some(item => item.id === activeDashboardId.value)) {
      activeDashboardId.value = dashboards.value[0]!.id
    }
  }

  // ---------------- 页面级联动 ----------------
  watch(selectedDatasourceId, () => {
    metricSelectedSemanticConfigId.value = null
    metricSemanticConfigs.value = []
    void loadSemanticConfigs()
    if (viewMode.value === 'metricConfig') {
      void loadMetricSemanticConfigs()
    }
  }, { immediate: true })

  watch(viewMode, (mode) => {
    if (mode === 'metricConfig') {
      void loadMetricSemanticConfigs()
    }
  })

  watch(
    [
      viewMode,
      () => semanticConfigs.value.map(cfg => `${cfg.id}:${Number(cfg.enabled)}`).join('|'),
      () => metricSemanticConfigs.value.map(cfg => cfg.id).join('|'),
    ],
    ensureStructuredViewSemanticConfig,
    { immediate: true },
  )

  watch(
    [selectedDatasourceId, viewMode],
    ([datasourceId, mode]) => {
      if (!datasourceId) return
      // conversation 模式下语义模型面板也要用表结构，切换页签后不能省掉 schema 加载
      if (mode === 'builder' || mode === 'editor' || mode === 'metricConfig' || mode === 'conversation') {
        void loadDatasourceSchema(datasourceId)
      }
    },
    { immediate: true },
  )

  return {
    options,
    currentUser,
    datasources,
    selectedDatasourceId,
    loadingDatasources,
    noMatchedDatasource,
    noMatchedDatasourceTitle,
    noMatchedDatasourceDesc,
    currentDatasource,
    loadingDatasourceSchema,
    tableSchema,
    loadDatasources,
    loadDatasourceSchema,
    reloadDatasourceSchemaAfterAdminChange,
    selectedSemanticConfigId,
    enabledSemanticConfigs,
    currentSemanticConfig,
    loadingSemanticConfigs,
    loadSemanticConfigs,
    selectSemanticConfig,
    metricSemanticConfigs,
    metricSelectedSemanticConfigId,
    currentMetricSemanticConfig,
    loadingMetricSemanticConfigs,
    creatingMetricConfig,
    metricConfigPanelKey,
    metricConfigDatasource,
    canCreateUserSemanticModel,
    loadMetricSemanticConfigs,
    createMetricConfig,
    executionTargets,
    selectedMemberDatasourceIds,
    showContextBar,
    contextSummary,
    showContextSelectorDialog,
    draftSelectedDatasourceId,
    draftSelectedMemberDatasourceIds,
    draftExecutionTargets,
    canChangeDraftDatasource,
    datasourceSelectLockReason,
    openContextSelector,
    confirmContextSelector,
    dashboards,
    activeDashboardId,
    loadingDefaultDashboard,
    ensureDefaultDashboard,
    focusDashboard,
    closeDashboard,
    handleDashboardsChange,
    initialBuilderConfig: computed(() => options.value?.initialBuilderConfig as BuilderConfig | undefined),
  }
}

/** 页面根组件调用：创建工作区状态并向下 provide */
export const provideChatDataWorkspace = (
  getOptions: () => ChatDataOptions | undefined,
  viewMode: Ref<ViewMode>,
): ChatDataWorkspace => {
  const workspace = createChatDataWorkspace(getOptions, viewMode)
  provide(CHAT_DATA_WORKSPACE_KEY, workspace)
  return workspace
}

/** 页签工作区子组件调用：读取页面 provide 的共享状态 */
export const useChatDataWorkspace = (): ChatDataWorkspace => {
  const workspace = inject(CHAT_DATA_WORKSPACE_KEY, null)
  if (!workspace) {
    throw new Error('[ChatData] useChatDataWorkspace 只能在 pages/index.vue 提供的工作区内使用')
  }
  return workspace
}
