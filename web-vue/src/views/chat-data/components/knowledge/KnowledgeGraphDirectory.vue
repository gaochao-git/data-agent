<script setup lang="ts">
/** 目录级只展示引用/双链关系图；脑图、流程图只在节点代表的文件内部展示。 */
import { computed, ref, watch, type PropType } from 'vue'
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'
import KnowledgeGraphCanvas from './KnowledgeGraphCanvas.vue'
import {
  buildKnowledgeDirectoryCrumbs,
  buildKnowledgeDirectoryExpansionGraph,
  filterKnowledgeDirectoryGraphByScope,
} from './knowledgeDirectoryGraph'

const props = defineProps({
  nodes: { type: Array as PropType<KnowledgeGraphNode[]>, default: () => [] },
  edges: { type: Array as PropType<KnowledgeGraphEdge[]>, default: () => [] },
  scope: { type: String, default: '' },
  focusLabel: { type: String, default: '' },
})

const emit = defineEmits(['select', 'clearFocus'])
const showRelated = ref(false)
const activeDirectoryId = ref('')

const scopedGraph = computed(() => {
  if (props.focusLabel || showRelated.value) return { nodes: props.nodes, edges: props.edges }
  const ownType = props.scope === '原始资料' ? 'raw' : props.scope === 'Wiki 知识' ? 'wiki' : ''
  if (!ownType) return { nodes: props.nodes, edges: props.edges }
  const nodes = props.nodes.filter(node => node.type === ownType)
  const nodeIds = new Set(nodes.map(node => node.id))
  return { nodes, edges: props.edges.filter(edge => nodeIds.has(edge.source) && nodeIds.has(edge.target)) }
})
const directoryTree = computed(() => buildKnowledgeDirectoryExpansionGraph(scopedGraph.value.nodes, scopedGraph.value.edges, []))
const allDirectoryIds = computed(() => directoryTree.value.nodes.filter(node => node.type === 'directory').map(node => node.id))
const expandedGraph = computed(() => {
  if (!allDirectoryIds.value.length) return scopedGraph.value
  return buildKnowledgeDirectoryExpansionGraph(scopedGraph.value.nodes, scopedGraph.value.edges, allDirectoryIds.value)
})
const activeCrumbs = computed(() => (
  activeDirectoryId.value ? buildKnowledgeDirectoryCrumbs(activeDirectoryId.value) : []
))
const displayGraph = computed(() => {
  if (props.focusLabel) return { nodes: props.nodes, edges: props.edges }
  if (activeDirectoryId.value) return filterKnowledgeDirectoryGraphByScope(expandedGraph.value, activeDirectoryId.value)
  return expandedGraph.value
})
const countText = computed(() => `${displayGraph.value.nodes.length} 个节点 · ${displayGraph.value.edges.length} 条关系`)
const graphHint = computed(() => (
  activeDirectoryId.value ? '点击子目录继续下钻 · 点击文件节点查看详情' : '点击目录进入 · 拖动画布 · 滚轮缩放'
))

const clearDirectoryScope = () => { activeDirectoryId.value = '' }
const handleGraphSelect = (nodeId: string) => {
  const clicked = displayGraph.value.nodes.find(node => node.id === nodeId)
  if (clicked?.type === 'directory') {
    activeDirectoryId.value = nodeId
    return
  }
  emit('select', nodeId)
}

watch(() => props.scope, () => {
  showRelated.value = false
  activeDirectoryId.value = ''
})
watch(showRelated, () => { activeDirectoryId.value = '' })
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
        <span v-if="displayGraph.nodes.length" class="text-[11px] text-slate-400">{{ countText }}</span>
      </div>
      <div class="flex items-center gap-2">
        <label v-if="scope && !focusLabel && !activeDirectoryId" class="flex items-center gap-1 text-[10px] text-slate-500" title="勾选后显示另一类节点及引用/双链关系">
          <input v-model="showRelated" type="checkbox" class="accent-sky-600" data-testid="knowledge-directory-show-related" />
          关联
        </label>
        <span class="text-[10px] text-slate-400">{{ graphHint }}</span>
      </div>
    </div>

    <div v-if="activeDirectoryId" class="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-slate-100 px-4 py-1.5 text-[10px]" data-testid="knowledge-directory-drill-nav">
      <span class="text-slate-400">目录</span>
      <button type="button" class="rounded px-1.5 py-0.5 text-slate-500 hover:bg-slate-50" data-testid="knowledge-directory-crumb-all" @click="clearDirectoryScope">全部</button>
      <template v-for="(crumb, index) in activeCrumbs" :key="crumb.id">
        <span class="text-slate-300">/</span>
        <button
          type="button"
          class="rounded px-1.5 py-0.5"
          :class="index === activeCrumbs.length - 1 ? 'bg-sky-50 text-sky-700' : 'text-slate-500 hover:bg-slate-50'"
          :data-testid="`knowledge-directory-crumb-${index}`"
          @click="activeDirectoryId = crumb.id"
        >{{ crumb.label }}</button>
      </template>
    </div>

    <KnowledgeGraphCanvas
      v-if="displayGraph.nodes.length"
      :nodes="displayGraph.nodes"
      :edges="displayGraph.edges"
      @select="handleGraphSelect"
    />
    <div v-else class="flex min-h-[360px] flex-1 flex-col items-center justify-center px-6 text-center text-slate-400" data-testid="knowledge-directory-graph-placeholder">
      <i class="fa-solid fa-diagram-project text-2xl text-slate-300" aria-hidden="true"></i>
      <div class="mt-2 text-[13px]">暂无引用/双链数据</div>
      <div class="mt-1 text-[11px]">Wiki 引用 raw、Wiki 之间的双链会显示在这里。</div>
      <slot name="empty-action" />
    </div>
  </div>
</template>
