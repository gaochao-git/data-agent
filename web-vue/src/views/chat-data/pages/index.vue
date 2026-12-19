<script setup lang="ts">
/**
 * ChatData 智能问数主页面
 * 顶部主模式页签 + 各页签工作区容器。
 *
 * 页面只负责：页签可见性、保活挂载、页签之间的跳转，以及后台管理回调后的数据刷新。
 * 数据源组 / 表结构 / 语义模型 / 执行对象 / 看板等状态统一由 `useChatDataWorkspace`
 * 提供，各工作区组件自行消费，避免把同一份状态逐层透传。
 */
import { ref, computed, watch, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
// 会话 markdown 渲染样式（.conversation-markdown）：主对话与子智能体 trail 共用，
// 全局注入但随本模块走，便于整个 chat-data 目录迁移到其它主项目。
import '../styles/markdown.css'
// z-index 层级变量（:root CSS 变量，本模块层级唯一事实来源，定义见文件头注释）
import '../styles/z-index.css'
// 滚动条样式统一（细、低对比；作用域 chat-data 根容器与 EP 弹层）
import '../styles/scrollbars.css'
// 侧栏与上下文选择样式（与对话工作区共用）
import '../styles/conversation-workspace.css'
// 「工作中」九宫格像素动画（流式状态行指示器，定义见文件头注释）
import '../styles/loading-pixel.css'
import useUserStore from '@/store/modules/user'
import type { ChatDataOptions, ViewMode } from '../types'
import type { Dashboard } from '../api/dashboard'
import ChatDataAdminManager from '../components/ChatDataAdminManager.vue'
import OntologyAdminPanel from '../components/ontology/OntologyAdminPanel.vue'
import KnowledgeManagementPanel from '../components/knowledge/KnowledgeManagementPanel.vue'
import ChatDataConversation from '../components/conversation/ChatDataConversation.vue'
import BuilderWorkspace from '../components/workspace/BuilderWorkspace.vue'
import EditorWorkspace from '../components/workspace/EditorWorkspace.vue'
import DashboardWorkspace from '../components/workspace/DashboardWorkspace.vue'
import DatasourceContextDialog from '../components/workspace/DatasourceContextDialog.vue'
import { provideChatDataWorkspace } from '../composables/useChatDataWorkspace'
import { isResizingSidebar } from '../composables/useSidebarLayout'
import ModeTabs from './ModeTabs.vue'
import { resolveVisibleModes } from './viewModes'

// 外部可传入的配置（JSON 对象，方便扩展）
const props = defineProps<{
  options?: ChatDataOptions
}>()
const userStore = useUserStore()

const DEFAULT_MODE_LABELS: Record<ViewMode, string> = {
  conversation: '数据智能体',
  builder: '可视化查询',
  editor: 'SQL查询',
  dashboard: '数据看板',
  admin: '后台管理',
  ontology: '本体建模',
  knowledge: '知识管理',
}

const resolveModeLabels = (): Record<ViewMode, string> => {
  const labels = props.options?.modeLabels
  if (!labels) return DEFAULT_MODE_LABELS
  const required: ViewMode[] = ['conversation', 'builder', 'editor', 'dashboard']
  const allProvided = required.every((key) => typeof labels[key] === 'string' && labels[key].trim() !== '')
  if (!allProvided) {
    console.warn('[ChatData] options.modeLabels 需要完整传入四个模式名称，已回退默认名称')
    return DEFAULT_MODE_LABELS
  }
  return {
    conversation: labels.conversation.trim(),
    builder: labels.builder.trim(),
    editor: labels.editor.trim(),
    dashboard: labels.dashboard.trim(),
    admin: labels.admin?.trim() || DEFAULT_MODE_LABELS.admin,
    ontology: labels.ontology?.trim() || DEFAULT_MODE_LABELS.ontology,
    knowledge: labels.knowledge?.trim() || DEFAULT_MODE_LABELS.knowledge,
  }
}

const modeLabels = computed<Record<ViewMode, string>>(() => resolveModeLabels())

// 后台管理与本体建模页签：与数据看板并列，正文用整页宽度（原侧栏小弹窗空间不足）
const canManageAdmin = computed(() => {
  const permissions = userStore.permissions || []
  return permissions.includes('*:*:*') || permissions.includes('agents:chatData:admin')
})
const canManageDatasource = canManageAdmin

const openDatasourceManager = () => {
  if (!canManageAdmin.value) return
  changeMode('admin')
}

// 无数据源整页空态开关：2026-09-20 起按用户要求改为「页面常显、仅禁查询」——
// 无数据源时仍展示侧栏/各模式页签（SQL 编辑框等场景需要），查询动作在各自入口被守卫拦截，
// 数据源组切换位置显示「请先配置数据源组」。恢复整页空态：把本开关改回 true 即可（模板四处
// isNoDatasourceEmptyPage 条件与空态块随之还原，无需其他改动）。
const SHOW_NO_DATASOURCE_EMPTY_PAGE = false

// 模式列表
const allModes = computed(() => {
  const modes = [
    { key: 'conversation' as ViewMode, label: modeLabels.value.conversation },
    { key: 'builder' as ViewMode, label: modeLabels.value.builder },
    { key: 'editor' as ViewMode, label: modeLabels.value.editor },
    { key: 'dashboard' as ViewMode, label: modeLabels.value.dashboard },
  ]
  // 后台管理与本体建模紧跟数据看板：各自作为独立页签使用整页宽度，不再挤在侧栏弹窗里。
  if (canManageAdmin.value) {
    modes.push({ key: 'admin' as ViewMode, label: modeLabels.value.admin })
    modes.push({ key: 'ontology' as ViewMode, label: modeLabels.value.ontology })
    modes.push({ key: 'knowledge' as ViewMode, label: modeLabels.value.knowledge })
  }
  return modes
})

// 过滤隐藏模式：宿主 hideTabs
const visibleModes = computed(() =>
  resolveVisibleModes(allModes.value, props.options?.hideTabs)
)

const resolveInitialMode = (): ViewMode => {
  const preferred = props.options?.defaultMode || 'conversation'
  const isVisible = visibleModes.value.some(mode => mode.key === preferred)
  return isVisible ? preferred : visibleModes.value[0]!.key
}

// 视图模式
const viewMode = ref<ViewMode>(resolveInitialMode())
// 各页签首次进入后才挂载，之后 v-show 保活（对话页要保留流式 Run，其余页签保留查询状态）
const builderMounted = ref(viewMode.value === 'builder')
const editorMounted = ref(viewMode.value === 'editor')
const dashboardMounted = ref(viewMode.value === 'dashboard')
const adminMounted = ref(viewMode.value === 'admin')
const ontologyMounted = ref(viewMode.value === 'ontology')
const knowledgeMounted = ref(viewMode.value === 'knowledge')

// 页面级共享状态（数据源组 / 表结构 / 语义模型 / 执行对象 / 看板），向下 provide 给各工作区
const workspace = provideChatDataWorkspace(() => props.options, viewMode)
const {
  datasources,
  selectedDatasourceId,
  currentDatasource,
  noMatchedDatasource,
  noMatchedDatasourceTitle,
  noMatchedDatasourceDesc,
  currentUser,
} = workspace

const isNoDatasourceEmptyPage = computed(() => (
  workspace.noMatchedDatasource.value && SHOW_NO_DATASOURCE_EMPTY_PAGE
))
const isManagementMode = computed(() => (
  viewMode.value === 'admin' || viewMode.value === 'ontology' || viewMode.value === 'knowledge'
))

const conversationRef = ref<InstanceType<typeof ChatDataConversation> | null>(null)

// 切换模式
const changeMode = (mode: ViewMode) => {
  if (!visibleModes.value.some(item => item.key === mode)) return
  if (mode === 'admin') adminMounted.value = true
  if (mode === 'ontology') ontologyMounted.value = true
  if (mode === 'knowledge') knowledgeMounted.value = true
  viewMode.value = mode
}

watch(visibleModes, () => {
  if (!visibleModes.value.some(mode => mode.key === viewMode.value)) {
    viewMode.value = visibleModes.value[0]!.key
  }
})

watch(viewMode, (mode) => {
  if (mode === 'builder') {
    builderMounted.value = true
  } else if (mode === 'editor') {
    editorMounted.value = true
  } else if (mode === 'dashboard') {
    dashboardMounted.value = true
  } else if (mode === 'ontology') {
    ontologyMounted.value = true
  } else if (mode === 'knowledge') {
    knowledgeMounted.value = true
  }
  if (mode === 'dashboard') {
    void workspace.ensureDefaultDashboard()
  }
}, { immediate: true })

const handleDashboardCreatedFromConversation = (dashboard: Dashboard) => {
  if (!dashboard?.id) return
  workspace.focusDashboard(dashboard)
  dashboardMounted.value = true
  viewMode.value = 'dashboard'
}

// 数据源管理回调：后台配置更新后重新加载前台授权数据源列表
const handleAdminDatasourcesUpdated = () => {
  void workspace.loadDatasources()
  void workspace.reloadDatasourceSchemaAfterAdminChange()
  // 项目/数据源可能被后台改动，回到智能问数时按最新配置刷新项目列表
  conversationRef.value?.reloadProjects()
}

// storage key 统一前缀改造后的一次性迁移：清掉历史版本的孤儿键，
// 避免旧键里上一个账号的数据永久残留在浏览器
const LEGACY_STORAGE_KEYS = [
  'chat-data:conversation-semantic-config',
  'chat-data:conversation-model',
  'chatdata-conversation-view-mode',
  'chat_data_sql_ai_conversation_history',
]
// 已删除功能按用户/数据源留存的旧前缀；同名键可能带 :user 或 :datasource:user 后缀。
const LEGACY_STORAGE_PREFIXES = [
  'chatdata:conversation-model',
  'chatdata:conversation-semantic-config',
  'chatdata:sql-ai-history',
]
const cleanupLegacyStorageKeys = () => {
  try {
    LEGACY_STORAGE_KEYS.forEach(key => localStorage.removeItem(key))
    // 旧版模型记忆、语义模型选择、SQL 助手会话都已迁移或删除；不清理会在
    // DevTools 里留下看似仍生效的孤立配置，SQL 助手历史还会长期占用体积。
    Object.keys(localStorage)
      .filter(key => LEGACY_STORAGE_PREFIXES.some(prefix => key === prefix || key.startsWith(`${prefix}:`)))
      .forEach(key => localStorage.removeItem(key))
    sessionStorage.removeItem('chatdata-active-run-conversation')
  } catch {
    // storage 不可用（如宿主禁用）时清理失败无影响
  }
}

onMounted(async () => {
  cleanupLegacyStorageKeys()
  // 确保主系统用户信息已加载，后端统一从主系统认证中解析当前用户。
  let userId = String(currentUser.value.id || '').trim()
  let userName = String(currentUser.value.name || '').trim()
  if ((!userId || !userName) && typeof userStore.getInfo === 'function') {
    await userStore.getInfo()
    userId = String(currentUser.value.id || '').trim()
    userName = String(currentUser.value.name || '').trim()
  }
  if (!userId || !userName) {
    ElMessage.error('未获取到当前登录用户')
    return
  }
  await workspace.loadDatasources()
  // 不立即创建会话，等发送第一条消息时才创建
})
</script>

<template>
  <div
    class="chatdata-root flex flex-col w-full"
    style="height: calc(100vh - 82px); background: linear-gradient(to bottom, #F9FAFB 0%, #F3F4F6 100%)"
  >
    <!-- 根节点必须是单个真实 DOM 元素（不能在 template 直下放注释或组件，否则编译成 Fragment 根，宿主项目 transition(mode="out-in") + keep-alive 路由出口会导致页面切换卡死），注释与 el-config-provider 均须置于根 div 内 -->
    <!-- 高度 = 视口 - 主项目头部(导航栏50+标签栏32=82px)，按实际调整 -->
    <el-config-provider :locale="zhCn">
    <!-- 未匹配数据源整页空态（默认关闭，见 SHOW_NO_DATASOURCE_EMPTY_PAGE 注释；页面改为常显+入口守卫） -->
    <div v-if="isNoDatasourceEmptyPage && !isManagementMode" class="flex-1 flex items-center justify-center">
      <div class="text-center text-gray-400">
        <i class="fa-solid fa-database text-4xl mb-4 block"></i>
        <p class="text-sm">{{ noMatchedDatasourceTitle }}</p>
        <p class="text-xs mt-1">{{ noMatchedDatasourceDesc }}</p>
        <button
          v-if="canManageDatasource"
          class="mt-4 inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-4 h-9 text-sm text-slate-700 shadow-sm transition-all hover:bg-slate-50 hover:text-slate-900"
          @click="openDatasourceManager"
        >
          <i class="fa-solid fa-cog text-xs"></i>
          配置数据源
        </button>
      </div>
    </div>

    <!-- 顶部工具栏：无匹配数据源时也保留后台管理/本体建模页签的切换入口 -->
    <ModeTabs
      v-if="!isNoDatasourceEmptyPage || isManagementMode"
      :modes="visibleModes"
      :active="viewMode"
      @select="changeMode"
    />

    <!-- 后台管理：独立页签承载，正文占满整页宽度（原侧栏小弹窗空间不足）。
         与其它页签同口径：通栏贴边，不加页边距、不做卡片，四边留白保持一致 -->
    <div
      v-if="adminMounted"
      v-show="viewMode === 'admin'"
      class="chatdata-tab-panel overflow-hidden bg-white"
      :class="{ 'select-none': isResizingSidebar }"
      style="height: calc(100vh - 130px)"
    >
      <ChatDataAdminManager
        inline
        :model-value="true"
        @datasources-updated="handleAdminDatasourcesUpdated"
      />
    </div>

    <!-- 本体建模：独立页签承载，正文保持左树右详情布局 -->
    <div
      v-if="ontologyMounted"
      v-show="viewMode === 'ontology'"
      class="chatdata-tab-panel overflow-hidden bg-white"
      :class="{ 'select-none': isResizingSidebar }"
      style="height: calc(100vh - 130px)"
    >
      <OntologyAdminPanel class="h-full" />
    </div>

    <!-- 知识管理：独立页签承载，按知识库组织 raw → 人工审核 Markdown Wiki；目录右侧展示 ECharts 知识图谱 -->
    <div
      v-if="knowledgeMounted"
      v-show="viewMode === 'knowledge'"
      class="chatdata-tab-panel overflow-hidden bg-white"
      :class="{ 'select-none': isResizingSidebar }"
      style="height: calc(100vh - 130px)"
    >
      <KnowledgeManagementPanel />
    </div>

    <!-- 智能问数对话工作区（独立组件，保持存活以承载流式 Run） -->
    <ChatDataConversation
      v-if="!isNoDatasourceEmptyPage"
      v-show="viewMode === 'conversation'"
      ref="conversationRef"
      style="height: calc(100vh - 130px)"
      :options="options"
      :datasources="datasources"
      :current-datasource="currentDatasource"
      v-model:datasource-id="selectedDatasourceId"
      :can-manage-datasource="canManageDatasource"
      :no-matched-datasource="noMatchedDatasource"
      @dashboard-created="handleDashboardCreatedFromConversation"
    />

    <!-- 下方内容区（82px 头部 + 48px 工具栏 = 130px）：三个辅助查询工作区共用同一套侧栏外壳。
         chatdata-tab-panel 是页签内容容器的稳定标识：弹窗/悬浮窗模式靠它把高度从视口换算成容器高度 -->
    <div
      v-if="!isNoDatasourceEmptyPage && builderMounted"
      v-show="viewMode === 'builder'"
      class="chatdata-tab-panel overflow-hidden"
      style="height: calc(100vh - 130px)"
    >
      <BuilderWorkspace />
    </div>

    <div
      v-if="!isNoDatasourceEmptyPage && editorMounted"
      v-show="viewMode === 'editor'"
      class="chatdata-tab-panel overflow-hidden"
      style="height: calc(100vh - 130px)"
    >
      <EditorWorkspace />
    </div>

    <div
      v-if="!isNoDatasourceEmptyPage && dashboardMounted"
      v-show="viewMode === 'dashboard'"
      class="chatdata-tab-panel overflow-hidden"
      style="height: calc(100vh - 130px)"
    >
      <DashboardWorkspace />
    </div>

    <DatasourceContextDialog />

    </el-config-provider>
  </div>
</template>

<style>
/* 竖排文字：QueryBuilder 图表面板、语义模型面板都会用到，属模块级公共工具类，
   必须留在页面根样式里（不要随侧栏组件一起搬走） */
.writing-vertical {
  writing-mode: vertical-rl;
  text-orientation: mixed;
}
</style>
