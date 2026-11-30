<script setup lang="ts">
/**
 * 任务计划胶囊：折叠态只占一个小胶囊，点击后在浮层里展开 write_todos 的任务清单。
 * 任务全部完成时由父组件隐藏；完整清单仍保留在历史工具卡片中，可回看。
 */
import { computed } from 'vue'
import type { PropType } from 'vue'
import type { AnalysisTodosState } from '../../utils/analysisTodos'

const props = defineProps({
  todos: { type: Object as PropType<AnalysisTodosState>, required: true },
  visible: { type: Boolean, default: false },
})
const emit = defineEmits<{ 'update:visible': [value: boolean] }>()

// 由父级统一控制展开态，保证任务胶囊和子智能体胶囊的弹层互斥。
const visibleModel = computed({
  get: () => props.visible,
  set: (value: boolean) => emit('update:visible', value),
})

const totalCount = computed(() => props.todos.items.length)
const completedCount = computed(() => props.todos.items.filter(item => item.status === 'completed').length)
const remainingCount = computed(() => totalCount.value - completedCount.value)
// 胶囊只放最短口径，完整分状态在浮层里看
const statusText = computed(() => {
  if (!totalCount.value) return ''
  if (props.todos.finished) return `${completedCount.value}/${totalCount.value} 已完成`
  return `待处理 ${remainingCount.value}/${totalCount.value}`
})
</script>

<template>
  <el-popover
    v-model:visible="visibleModel"
    placement="top"
    :width="320"
    trigger="click"
    :teleported="true"
    :persistent="false"
  >
    <template #reference>
      <button
        type="button"
        class="flex w-fit items-center gap-1.5 whitespace-nowrap rounded-full border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-600 shadow-sm transition-colors hover:border-slate-300 hover:bg-slate-50 focus:outline-none"
        title="查看任务计划"
        aria-haspopup="dialog"
        :aria-expanded="visibleModel"
      >
        <i class="fa-solid fa-list-check text-[11px] text-slate-500"></i>
        <span>{{ statusText }}</span>
      </button>
    </template>
    <div class="max-h-[240px] overflow-y-auto">
      <div class="mb-1 text-[11px] font-medium text-slate-400">任务计划</div>
      <div class="flex flex-col gap-1.5">
        <div v-for="(item, index) in todos.items" :key="index" class="flex items-center gap-2 text-[13px]">
          <i v-if="item.status === 'completed'" class="fa-solid fa-circle-check shrink-0 text-xs text-emerald-500"></i>
          <i v-else-if="item.status === 'in_progress'" class="fa-solid fa-spinner fa-spin shrink-0 text-xs text-[#1677FF]"></i>
          <span v-else class="h-3 w-3 shrink-0 rounded-full border border-dashed border-slate-300"></span>
          <span :class="[
            item.status === 'completed' ? 'text-slate-400 line-through' : '',
            item.status === 'in_progress' ? 'font-medium text-slate-800' : '',
            item.status === 'pending' ? 'text-slate-500' : '',
          ]" class="min-w-0 truncate" :title="item.content">{{ item.content }}</span>
        </div>
      </div>
    </div>
  </el-popover>
</template>
