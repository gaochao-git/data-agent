<script setup lang="ts">
/**
 * chat-data 左侧栏外壳：折叠/展开、宽度拖拽、右缘竖排 Tab。
 * 对话工作区与辅助查询工作区共用，保证两种布局的侧栏行为一致。
 */
import { computed } from 'vue'
import { isResizingSidebar, isSidebarVisible, sidebarWidth, startSidebarResize } from '../../composables/useSidebarLayout'

export interface SidebarTabItem {
  key: string
  label: string
}

const props = withDefaults(defineProps<{
  tabs: SidebarTabItem[]
  activeTab: string
  showFooter?: boolean
}>(), {
  showFooter: false,
})

const emit = defineEmits<{
  'update:activeTab': [value: string]
}>()

// 侧栏宽度与折叠态在模块级共享：切换模式不重置用户调整结果。
const showVerticalTabRail = computed(() => props.tabs.length > 1)
const collapseButtonOffsetClass = 'right-[-10px]'

const setActiveTab = (key: string) => {
  emit('update:activeTab', key)
}
</script>

<template>
  <div class="flex h-full min-h-0">
    <!-- 折叠态：窄条 -->
    <div v-if="!isSidebarVisible" class="relative flex flex-col items-stretch gap-1 bg-white border-r border-slate-200 shrink-0 w-8 pt-8 pb-3">
      <button
        type="button"
        class="absolute right-[-10px] top-1 z-30 w-5 h-5 flex items-center justify-center rounded-full border border-slate-200 bg-white text-gray-400 shadow-sm cursor-pointer transition-all duration-200 hover:text-gray-600 hover:border-slate-300"
        title="展开侧边栏"
        @click="isSidebarVisible = true"
      >
        <i class="fa-solid fa-chevron-right text-[10px]"></i>
      </button>
      <div
        v-for="tab in tabs"
        :key="tab.key"
        :class="[
          'writing-vertical w-full text-xs py-3 px-1 cursor-pointer transition-all duration-200 select-none',
          activeTab === tab.key ? 'text-blue-500 font-medium bg-blue-50' : 'text-gray-400 hover:text-gray-600 hover:bg-gray-50'
        ]"
        @click="setActiveTab(tab.key); isSidebarVisible = true"
      >{{ tab.label }}</div>
    </div>

    <!-- 展开态 -->
    <div v-show="isSidebarVisible" class="relative flex bg-slate-50 border-r border-slate-200 shrink-0" :style="{ width: `${sidebarWidth}px` }">
      <button
        type="button"
        class="absolute top-1 z-30 w-5 h-5 flex items-center justify-center rounded-full border border-slate-200 bg-white text-gray-400 shadow-sm cursor-pointer transition-all duration-200 hover:text-gray-600 hover:border-slate-300"
        :class="collapseButtonOffsetClass"
        data-collapse-btn="true"
        title="收起侧边栏"
        @click="isSidebarVisible = false"
      >
        <i class="fa-solid fa-chevron-left text-[10px]"></i>
      </button>

      <div class="flex min-w-0 flex-1 flex-col">
        <div class="flex-1 overflow-hidden flex flex-col bg-white min-h-0">
          <slot />
        </div>

        <div v-if="showFooter" class="px-3 py-2.5 border-t border-slate-200 bg-slate-50 shrink-0">
          <slot name="footer" />
        </div>
      </div>

      <!-- 右缘竖排 Tab 轨道 -->
      <div
        v-if="showVerticalTabRail"
        class="pointer-events-none absolute right-[-32px] top-0 z-40 flex h-full w-8 flex-col items-stretch gap-1 pt-8 pb-3"
      >
        <div
          v-for="tab in tabs"
          :key="tab.key"
          :class="[
            'writing-vertical w-full pointer-events-auto text-xs py-3 px-1 cursor-pointer transition-all duration-200 select-none',
            activeTab === tab.key ? 'text-blue-500 font-medium bg-blue-50' : 'text-gray-400 hover:text-gray-600 hover:bg-gray-100'
          ]"
          :title="tab.label"
          @click="setActiveTab(tab.key)"
        >{{ tab.label }}</div>
      </div>
    </div>

    <!-- 拖动分隔条 -->
    <div
      v-show="isSidebarVisible"
      class="w-2 cursor-col-resize flex items-center justify-center transition-colors duration-150 shrink-0 hover:bg-blue-50 group relative z-30"
      :class="isResizingSidebar ? 'bg-blue-50' : ''"
      @mousedown="startSidebarResize"
    >
      <div
        class="h-8 w-[3px] rounded-sm bg-black/[0.15] transition-all duration-150 group-hover:h-12 group-hover:bg-[#1677FF]"
        :class="{ 'h-12 !bg-[#1677FF]': isResizingSidebar }"
      ></div>
    </div>
  </div>
</template>

<style scoped>
.writing-vertical {
  writing-mode: vertical-rl;
  text-orientation: mixed;
}
</style>
