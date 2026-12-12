<script setup lang="ts">
/**
 * 辅助查询工作区外壳：左侧栏（折叠窄条 / 拖拽调宽 / 竖排 Tab）+ 右侧主内容区。
 * 可视化查询、SQL 查询、数据看板共用，保证三种模式的侧栏手感与分界线完全一致。
 */
import { computed } from 'vue'
import ChatDataSidebarShell from '../layout/ChatDataSidebarShell.vue'
import { isResizingSidebar } from '../../composables/useSidebarLayout'

const props = withDefaults(defineProps<{
  /** 侧栏 Tab（当前三种模式各只有一个，保留数组以便恢复多 Tab） */
  tabs: Array<{ key: string; label: string }>
  activeTab: string
  /** 底栏是否展示数据源组 / 执行对象上下文条 */
  showFooter?: boolean
  /** 底栏按钮文案 */
  contextSummary?: string
}>(), {
  showFooter: false,
  contextSummary: '',
})

const emit = defineEmits<{
  'open-context': []
}>()

const footerVisible = computed(() => props.showFooter && Boolean(props.contextSummary))
</script>

<template>
  <div class="flex h-full min-h-0" :class="{ 'select-none': isResizingSidebar }">
    <ChatDataSidebarShell
      :tabs="tabs"
      :active-tab="activeTab"
      :show-footer="footerVisible"
    >
      <slot />

      <template #footer>
        <div class="flex min-w-0 flex-1 items-stretch overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm">
          <button
            class="flex h-9 min-w-0 flex-1 items-center gap-2 px-3 text-left transition-colors hover:bg-slate-50"
            :title="contextSummary"
            @click="emit('open-context')"
          >
            <span class="min-w-0 flex-1 truncate text-[13px] font-medium text-slate-800">{{ contextSummary }}</span>
            <i class="fa-solid fa-chevron-down shrink-0 text-[10px] text-slate-400"></i>
          </button>
        </div>
      </template>
    </ChatDataSidebarShell>

    <div class="flex min-w-0 flex-1 flex-col overflow-hidden bg-white">
      <div class="relative min-h-0 flex-1 overflow-hidden">
        <slot name="content" />
      </div>
    </div>
  </div>
</template>
