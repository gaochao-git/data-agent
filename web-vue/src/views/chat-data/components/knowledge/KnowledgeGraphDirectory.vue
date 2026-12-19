<script setup lang="ts">
/** 目录级知识图谱：支持在引用/双链图与 Graphify 实体概念图之间切换。 */
import { computed, type PropType } from 'vue'
import type { KnowledgeConceptGraph, KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'
import KnowledgeGraphCanvas from './KnowledgeGraphCanvas.vue'
import { buildKnowledgeConceptGraphOption } from './knowledgeConceptGraphOption'

const props = defineProps({
  nodes: { type: Array as PropType<KnowledgeGraphNode[]>, default: () => [] },
  edges: { type: Array as PropType<KnowledgeGraphEdge[]>, default: () => [] },
  scope: { type: String, default: '' },
  graphView: { type: String as PropType<'relations' | 'concept'>, default: 'relations' },
  conceptGraph: { type: Object as PropType<KnowledgeConceptGraph | null>, default: null },
  conceptLoading: { type: Boolean, default: false },
})

const emit = defineEmits(['select', 'update:graphView'])

const isConceptView = computed(() => props.graphView === 'concept')
const activeNodeCount = computed(() => (
  isConceptView.value ? props.conceptGraph?.nodes.length ?? 0 : props.nodes.length
))
const activeEdgeCount = computed(() => (
  isConceptView.value ? props.conceptGraph?.edges.length ?? 0 : props.edges.length
))
const conceptOption = computed(() => (
  props.conceptGraph ? buildKnowledgeConceptGraphOption(props.conceptGraph.nodes, props.conceptGraph.edges) : {}
))
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col rounded-2xl border border-slate-200 bg-white" data-testid="knowledge-directory-graph">
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-[13px] font-semibold text-slate-700">知识图谱</span>
        <div class="inline-flex items-center rounded-md bg-slate-100 p-0.5 text-[11px]" role="tablist" aria-label="图谱视图">
          <button type="button" role="tab" :aria-selected="!isConceptView" class="rounded px-2 py-0.5" :class="!isConceptView ? 'bg-white text-slate-700 shadow-sm' : 'text-slate-400 hover:text-slate-600'" data-testid="knowledge-graph-tab-relations" @click="emit('update:graphView', 'relations')">引用/双链</button>
          <button type="button" role="tab" :aria-selected="isConceptView" class="rounded px-2 py-0.5" :class="isConceptView ? 'bg-white text-slate-700 shadow-sm' : 'text-slate-400 hover:text-slate-600'" data-testid="knowledge-graph-tab-concept" @click="emit('update:graphView', 'concept')">Graphify 概念图</button>
        </div>
        <span v-if="scope" class="text-[11px] text-slate-400">{{ scope }}目录</span>
        <span v-if="activeNodeCount" class="text-[11px] text-slate-400">{{ activeNodeCount }} 个节点 · {{ activeEdgeCount }} 条关系</span>
        <span v-if="isConceptView && conceptGraph?.stats.truncated" class="text-[10px] text-amber-600" :title="`Graphify 共 ${conceptGraph.stats.total_node_count} 个节点、${conceptGraph.stats.total_edge_count} 条关系，当前按连接度显示前 ${activeNodeCount} 个`">已按连接度截断</span>
      </div>
      <span class="text-[10px] text-slate-400">{{ isConceptView ? '拖动画布 · 滚轮缩放 · 悬停查看实体与关系' : '拖动画布 · 滚轮缩放 · 点击节点查看内容' }}</span>
    </div>

    <template v-if="isConceptView">
      <div v-if="conceptLoading" class="flex min-h-[360px] flex-1 flex-col items-center justify-center px-6 text-center text-slate-400" data-testid="knowledge-concept-graph-loading">
        <i class="fa-solid fa-diagram-project text-2xl text-slate-300" aria-hidden="true"></i>
        <div class="mt-2 text-[13px]">正在加载 Graphify 概念图…</div>
      </div>
      <KnowledgeGraphCanvas v-else-if="conceptGraph?.nodes.length" :option="conceptOption" :selectable="false" />
      <div v-else class="flex min-h-[360px] flex-1 flex-col items-center justify-center px-6 text-center text-slate-400" data-testid="knowledge-concept-graph-placeholder">
        <i class="fa-solid fa-diagram-project text-2xl text-slate-300" aria-hidden="true"></i>
        <div class="mt-2 text-[13px]">暂无 Graphify 概念图谱</div>
        <div class="mt-1 text-[11px]">先从 raw 生成 Wiki，Graphify 抽取的实体和关系会显示在这里。</div>
      </div>
    </template>

    <template v-else>
      <KnowledgeGraphCanvas v-if="nodes.length" :nodes="nodes" :edges="edges" @select="emit('select', $event)" />
      <div v-else class="flex min-h-[360px] flex-1 flex-col items-center justify-center px-6 text-center text-slate-400" data-testid="knowledge-directory-graph-placeholder">
        <i class="fa-solid fa-diagram-project text-2xl text-slate-300" aria-hidden="true"></i>
        <div class="mt-2 text-[13px]">暂无知识图谱数据</div>
        <div class="mt-1 text-[11px]">先上传原始材料并生成 Wiki，图谱关系会显示在这里。</div>
        <slot name="empty-action" />
      </div>
    </template>
  </div>
</template>
