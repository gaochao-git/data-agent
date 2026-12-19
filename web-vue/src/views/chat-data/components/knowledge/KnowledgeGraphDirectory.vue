<script setup lang="ts">
/** 目录级只展示引用/双链关系图；脑图、流程图只在节点代表的文件内部展示。 */
import { type PropType } from 'vue'
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'
import KnowledgeGraphCanvas from './KnowledgeGraphCanvas.vue'

const props = defineProps({
  nodes: { type: Array as PropType<KnowledgeGraphNode[]>, default: () => [] },
  edges: { type: Array as PropType<KnowledgeGraphEdge[]>, default: () => [] },
  scope: { type: String, default: '' },
  focusLabel: { type: String, default: '' },
})

const emit = defineEmits(['select', 'clearFocus'])
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col rounded-2xl border border-slate-200 bg-white" data-testid="knowledge-directory-graph">
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-[13px] font-semibold text-slate-700">引用/双链</span>
        <span v-if="scope" class="text-[11px] text-slate-400">{{ scope }}目录</span>
        <span v-if="focusLabel" class="flex items-center gap-1 rounded-full bg-sky-50 px-2 py-0.5 text-[11px] text-sky-700">
          <span class="max-w-[260px] truncate" :title="focusLabel">节点子图 · {{ focusLabel }}</span>
          <button type="button" class="shrink-0 underline hover:text-sky-900" data-testid="knowledge-graph-clear-focus" @click="emit('clearFocus')">返回全局</button>
        </span>
        <span v-if="props.nodes.length" class="text-[11px] text-slate-400">{{ props.nodes.length }} 个节点 · {{ props.edges.length }} 条关系</span>
      </div>
      <span class="text-[10px] text-slate-400">拖动画布 · 滚轮缩放 · 点击节点查看详情</span>
    </div>

    <KnowledgeGraphCanvas v-if="props.nodes.length" :nodes="props.nodes" :edges="props.edges" @select="emit('select', $event)" />
    <div v-else class="flex min-h-[360px] flex-1 flex-col items-center justify-center px-6 text-center text-slate-400" data-testid="knowledge-directory-graph-placeholder">
      <i class="fa-solid fa-diagram-project text-2xl text-slate-300" aria-hidden="true"></i>
      <div class="mt-2 text-[13px]">暂无引用/双链数据</div>
      <div class="mt-1 text-[11px]">Wiki 引用 raw、Wiki 之间的双链会显示在这里。</div>
      <slot name="empty-action" />
    </div>
  </div>
</template>
