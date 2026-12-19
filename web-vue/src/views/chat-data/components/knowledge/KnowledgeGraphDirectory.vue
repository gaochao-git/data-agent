<script setup lang="ts">
/** 目录级知识图谱：选中目录（而非具体文件/词条）时展示当前知识库的关系网络。 */
import type { PropType } from 'vue'
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'
import KnowledgeGraphCanvas from './KnowledgeGraphCanvas.vue'

defineProps({
  nodes: { type: Array as PropType<KnowledgeGraphNode[]>, default: () => [] },
  edges: { type: Array as PropType<KnowledgeGraphEdge[]>, default: () => [] },
  scope: { type: String, default: '' },
})

const emit = defineEmits(['select'])
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col rounded-2xl border border-slate-200 bg-white" data-testid="knowledge-directory-graph">
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
      <div class="flex items-baseline gap-2">
        <span class="text-[13px] font-semibold text-slate-700">知识图谱</span>
        <span v-if="scope" class="text-[11px] text-slate-400">{{ scope }}目录</span>
        <span v-if="nodes.length" class="text-[11px] text-slate-400">{{ nodes.length }} 个节点 · {{ edges.length }} 条关系</span>
      </div>
      <span class="text-[10px] text-slate-400">拖动画布 · 滚轮缩放 · 点击节点查看内容</span>
    </div>
    <KnowledgeGraphCanvas v-if="nodes.length" :nodes="nodes" :edges="edges" @select="emit('select', $event)" />
    <div v-else class="flex min-h-[360px] flex-1 flex-col items-center justify-center px-6 text-center text-slate-400" data-testid="knowledge-directory-graph-placeholder">
      <i class="fa-solid fa-diagram-project text-2xl text-slate-300" aria-hidden="true"></i>
      <div class="mt-2 text-[13px]">暂无知识图谱数据</div>
      <div class="mt-1 text-[11px]">先上传原始材料并生成 Wiki，图谱关系会显示在这里。</div>
      <slot name="empty-action" />
    </div>
  </div>
</template>
