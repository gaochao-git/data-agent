/**
 * 后台管理主体：左侧分组导航 + 右侧各业务面板。
 *
 * 由「后台管理弹窗」与「后台管理页签」共用：外壳（弹窗/页签容器）在
 * ``ChatDataAdminManager.vue``，本组件只负责导航切换与面板装载，
 * 避免弹窗态和页签态各维护一套面板列表。
 */
<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import DataSourceManager from './DataSourceManager.vue'
import GlobalEnumAdminPanel from './GlobalEnumAdminPanel.vue'
import OntologyAdminPanel from './ontology/OntologyAdminPanel.vue'
import SemanticModelAdminPanel from './SemanticModelAdminPanel.vue'
import GlobalSqlHistory from './GlobalSqlHistory.vue'
import AgentScheduleAdminPanel from './AgentScheduleAdminPanel.vue'
import ModelAdminPanel from './ModelAdminPanel.vue'
import PluginAdminPanel from './PluginAdminPanel.vue'
import ProjectAdminPanel from './ProjectAdminPanel.vue'
import SkillAdminPanel from './SkillAdminPanel.vue'
import SettingAdminPanel from './SettingAdminPanel.vue'
import EvaluationAdminPanel from './EvaluationAdminPanel.vue'
import { getAdminDatasources } from '../api'
import {
  isResizingSidebar,
  isSidebarVisible,
  sidebarWidth,
  startSidebarResize
} from '../composables/useSidebarLayout'
import type { DataSource } from '../types'

type AdminNavKey =
  | 'datasource'
  | 'semantic'
  | 'enum'
  | 'ontology'
  | 'schedule'
  | 'evaluation'
  | 'plugins'
  | 'projects'
  | 'skills'
  | 'setting'
  | 'models'
  | 'sqlHistory'

interface AdminNavItem {
  key: AdminNavKey
  label: string
  icon: string
}

// 左侧分组导航：分组即信息架构（资产/自动化/系统），新增条目先归组
const NAV_GROUPS: Array<{ label: string; items: AdminNavItem[] }> = [
  {
    label: '数据资产',
    items: [
      { key: 'datasource', label: '数据源', icon: 'fa-database' },
      { key: 'enum', label: '枚举值', icon: 'fa-list-check' },
      { key: 'semantic', label: '语义建模', icon: 'fa-sitemap' },
      { key: 'ontology', label: '本体建模', icon: 'fa-cubes' }
    ]
  },
  {
    label: '智能体',
    items: [
      { key: 'projects', label: '项目', icon: 'fa-folder-tree' },
      { key: 'models', label: '大模型', icon: 'fa-microchip' },
      { key: 'schedule', label: '定时任务', icon: 'fa-stopwatch' },
      { key: 'plugins', label: '插件', icon: 'fa-plug' },
      { key: 'skills', label: '技能', icon: 'fa-wand-magic-sparkles' },
      { key: 'evaluation', label: '评测', icon: 'fa-clipboard-check' }
    ]
  },
  {
    label: '系统',
    items: [
      { key: 'setting', label: '运行配置', icon: 'fa-sliders' },
      { key: 'sqlHistory', label: '历史 SQL', icon: 'fa-clock-rotate-left' }
    ]
  }
]

const props = withDefaults(defineProps<{
  /** page：整页页签形态（导航与字号放大）；dialog：原弹窗形态（紧凑）。 */
  variant?: 'dialog' | 'page'
}>(), {
  variant: 'dialog'
})

const isPage = computed(() => props.variant === 'page')

// 弹窗内的紧凑侧栏；整页形态复用主站侧栏的宽度/拖拽/折叠状态（useSidebarLayout），
// 与「数据智能体 / 数据看板」等主模式的侧栏手感保持一致。
const navShellClass = computed(() => 'w-44 shrink-0 p-2')
const navGroupClass = computed(() =>
  isPage.value
    ? 'px-3 text-[11px] font-medium tracking-wide text-slate-400'
    : 'px-2.5 text-[10px] font-medium tracking-wide text-slate-400'
)
const navItemClass = computed(() =>
  isPage.value
    ? 'flex h-9 w-full items-center gap-2.5 rounded-lg px-3 text-[13px] transition-colors'
    : 'flex h-8 w-full items-center gap-2 rounded-md px-2.5 text-xs transition-colors'
)

const emit = defineEmits<{
  'datasources-updated': []
}>()

const activeNav = ref<AdminNavKey>('datasource')
const ontologyMounted = ref(false)
const enumPanelRef = ref<InstanceType<typeof GlobalEnumAdminPanel> | null>(null)
const ontologyPanelRef = ref<InstanceType<typeof OntologyAdminPanel> | null>(null)
const sqlHistoryRef = ref<InstanceType<typeof GlobalSqlHistory> | null>(null)
const schedulePanelRef = ref<InstanceType<typeof AgentScheduleAdminPanel> | null>(null)
const modelPanelRef = ref<InstanceType<typeof ModelAdminPanel> | null>(null)
const pluginPanelRef = ref<InstanceType<typeof PluginAdminPanel> | null>(null)
const projectPanelRef = ref<InstanceType<typeof ProjectAdminPanel> | null>(null)
const skillPanelRef = ref<InstanceType<typeof SkillAdminPanel> | null>(null)
const settingPanelRef = ref<InstanceType<typeof SettingAdminPanel> | null>(null)
const evaluationPanelRef = ref<InstanceType<typeof EvaluationAdminPanel> | null>(null)
const adminDatasourceOptions = ref<DataSource[]>([])
const adminDatasourceOptionsLoaded = ref(false)
const loadingAdminDatasourceOptions = ref(false)

const loadAdminDatasourceOptions = async (force = false) => {
  if (loadingAdminDatasourceOptions.value) return
  if (!force && adminDatasourceOptionsLoaded.value) return
  loadingAdminDatasourceOptions.value = true
  try {
    const res = await getAdminDatasources({ include_tables: false })
    if (res.status === 'success') {
      adminDatasourceOptions.value = res.data.datasources || []
      adminDatasourceOptionsLoaded.value = true
    }
  } catch (err) {
    console.error('加载后台数据源选项失败:', err)
  } finally {
    loadingAdminDatasourceOptions.value = false
  }
}

const handleDatasourcesUpdated = () => {
  adminDatasourceOptionsLoaded.value = false
  void loadAdminDatasourceOptions(true)
  emit('datasources-updated')
}

const switchNav = async (item: AdminNavItem) => {
  activeNav.value = item.key
  if (item.key === 'ontology') ontologyMounted.value = true
  await nextTick()
  if (item.key === 'enum') {
    enumPanelRef.value?.ensureLoaded()
  } else if (item.key === 'ontology') {
    ontologyPanelRef.value?.ensureLoaded()
  } else if (item.key === 'schedule') {
    schedulePanelRef.value?.ensureLoaded()
  } else if (item.key === 'evaluation') {
    evaluationPanelRef.value?.ensureLoaded()
  } else if (item.key === 'plugins') {
    pluginPanelRef.value?.ensureLoaded()
  } else if (item.key === 'projects') {
    projectPanelRef.value?.ensureLoaded()
  } else if (item.key === 'skills') {
    skillPanelRef.value?.ensureLoaded()
  } else if (item.key === 'models') {
    modelPanelRef.value?.ensureLoaded()
  } else if (item.key === 'setting') {
    settingPanelRef.value?.ensureLoaded()
  } else if (item.key === 'sqlHistory') {
    await loadAdminDatasourceOptions()
    sqlHistoryRef.value?.ensureLoaded()
  } else if (item.key === 'semantic') {
    await loadAdminDatasourceOptions()
  }
}

defineExpose({
  /** 页签激活时首次进入：按当前导航键装载需要数据源的面板。 */
  ensureLoaded: async () => {
    if (activeNav.value === 'semantic' || activeNav.value === 'sqlHistory') {
      await loadAdminDatasourceOptions()
    }
  }
})
</script>

<template>
  <div
    :class="[
      'flex h-full min-h-0 overflow-hidden',
      isPage ? 'rounded-lg border border-slate-200 bg-white' : ''
    ]"
  >
    <!-- 整页形态：折叠后与主站侧栏同构的窄条 -->
    <div
      v-if="isPage && !isSidebarVisible"
      class="relative flex w-8 shrink-0 flex-col items-stretch gap-1 border-r border-slate-200 bg-white pt-8"
    >
      <button
        type="button"
        class="absolute right-[-10px] top-1 z-30 flex h-5 w-5 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-400 shadow-sm transition-colors hover:text-slate-600"
        title="展开侧边栏"
        @click="isSidebarVisible = true"
      >
        <i class="fa-solid fa-chevron-right text-[10px]"></i>
      </button>
    </div>

    <!-- 左侧分组导航：整页形态复用主站侧栏宽度/折叠态，与内容区共用一条分界线 -->
    <div
      v-else
      :class="[
        'relative flex shrink-0',
        isPage ? 'border-r border-slate-200 bg-white' : [navShellClass, 'border-r border-slate-100 bg-slate-50/60']
      ]"
      :style="isPage ? { width: `${sidebarWidth}px` } : undefined"
    >
      <div
        :class="[
          'flex h-full min-h-0 w-full flex-col overflow-y-auto',
          isPage ? 'p-2.5' : ''
        ]"
      >
        <div v-for="(group, groupIndex) in NAV_GROUPS" :key="group.label">
          <div
            :class="[
              navGroupClass,
              groupIndex === 0 ? 'pb-1 pt-1' : 'mt-3 border-t border-slate-200/60 pb-1 pt-3'
            ]"
          >
            {{ group.label }}
          </div>
          <button
            v-for="item in group.items"
            :key="item.key"
            type="button"
            :class="[
              navItemClass,
              activeNav === item.key ? 'bg-blue-50 font-medium text-blue-600 shadow-sm' : '',
              activeNav !== item.key ? 'text-slate-600 hover:bg-white/70 hover:text-slate-800' : ''
            ]"
            @click="switchNav(item)"
          >
            <i :class="['fa-solid text-[10px]', item.icon]"></i>
            <span>{{ item.label }}</span>
          </button>
        </div>
      </div>

      <!-- 折叠按钮：与主站侧栏一致，悬挂在侧栏右缘顶部（仅整页形态） -->
      <button
        v-if="isPage"
        type="button"
        class="absolute right-[-10px] top-1 z-30 flex h-5 w-5 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-400 shadow-sm transition-colors hover:text-slate-600"
        title="收起侧边栏"
        @click="isSidebarVisible = false"
      >
        <i class="fa-solid fa-chevron-left text-[10px]"></i>
      </button>
    </div>

    <!-- 拖动分隔条：与主站侧栏同一个控件——8px 热区内居中一条 3px 小竖线，
         hover / 拖拽时变高变蓝（此前只有一条透明热区，用户看不到可拖的「小竖线」） -->
    <div
      v-if="isPage && isSidebarVisible"
      class="group flex w-2 shrink-0 cursor-col-resize items-center justify-center transition-colors duration-150 hover:bg-blue-50"
      :class="isResizingSidebar ? 'bg-blue-50' : ''"
      @mousedown="startSidebarResize"
    >
      <div
        class="h-8 w-[3px] rounded-sm bg-black/[0.15] transition-all duration-150 group-hover:h-12 group-hover:bg-[#1677FF]"
        :class="{ 'h-12 !bg-[#1677FF]': isResizingSidebar }"
      ></div>
    </div>

    <!-- 右侧内容区：面板只按导航键显隐，加载时机由 switchNav 触发 -->
    <div class="min-w-0 flex-1 overflow-hidden">
      <DataSourceManager
        v-show="activeNav === 'datasource'"
        class="h-full"
        @datasources-updated="handleDatasourcesUpdated"
      />
      <SemanticModelAdminPanel
        v-show="activeNav === 'semantic'"
        class="h-full"
        :datasources="adminDatasourceOptions"
      />
      <GlobalEnumAdminPanel v-show="activeNav === 'enum'" ref="enumPanelRef" class="h-full" />
      <OntologyAdminPanel
        v-if="ontologyMounted"
        v-show="activeNav === 'ontology'"
        ref="ontologyPanelRef"
        class="h-full"
      />
      <GlobalSqlHistory
        v-show="activeNav === 'sqlHistory'"
        ref="sqlHistoryRef"
        class="h-full"
        :datasources="adminDatasourceOptions"
      />
      <AgentScheduleAdminPanel v-show="activeNav === 'schedule'" ref="schedulePanelRef" class="h-full" />
      <EvaluationAdminPanel v-show="activeNav === 'evaluation'" ref="evaluationPanelRef" class="h-full" />
      <PluginAdminPanel v-show="activeNav === 'plugins'" ref="pluginPanelRef" class="h-full" />
      <ProjectAdminPanel v-show="activeNav === 'projects'" ref="projectPanelRef" class="h-full" />
      <SkillAdminPanel v-show="activeNav === 'skills'" ref="skillPanelRef" class="h-full" />
      <ModelAdminPanel v-show="activeNav === 'models'" ref="modelPanelRef" class="h-full" />
      <SettingAdminPanel v-show="activeNav === 'setting'" ref="settingPanelRef" class="h-full" />
    </div>
  </div>
</template>
