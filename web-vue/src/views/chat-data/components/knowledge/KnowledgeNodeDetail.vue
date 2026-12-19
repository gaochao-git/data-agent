<script setup lang="ts">
/** 笔记详情：左侧正文，右侧当前视图；两栏并排，窄屏上下堆叠。 */
import { computed, type PropType } from 'vue'
import type { EChartsOption } from 'echarts'
import type { KnowledgeGraphEdge, KnowledgeGraphNode, KnowledgeRawItem, KnowledgeViewRecord, KnowledgeWikiItem } from '../../types/knowledge'
import MarkdownFilePreview from '../conversation/MarkdownFilePreview.vue'
import KnowledgeNoteSpread from './KnowledgeNoteSpread.vue'
import KnowledgeViewPane from './KnowledgeViewPane.vue'

const props = defineProps({
  node: { type: Object as PropType<KnowledgeGraphNode | null>, default: null },
  wiki: { type: Object as PropType<KnowledgeWikiItem | null>, default: null },
  raw: { type: Object as PropType<KnowledgeRawItem | null>, default: null },
  nodes: { type: Array as PropType<KnowledgeGraphNode[]>, default: () => [] },
  edges: { type: Array as PropType<KnowledgeGraphEdge[]>, default: () => [] },
  focusDepth: { type: Number, default: 2 },
  viewType: { type: String as PropType<'knowledge' | 'flow' | 'mindmap'>, default: 'knowledge' },
  option: { type: Object as PropType<EChartsOption | undefined>, default: undefined },
  hasGraph: { type: Boolean, default: false },
  graphNodeCount: { type: Number, default: 0 },
  graphEdgeCount: { type: Number, default: 0 },
  flowLoading: { type: Boolean, default: false },
  views: { type: Array as PropType<KnowledgeViewRecord[]>, default: () => [] },
  activeViewId: { type: String, default: '' },
  generatingView: { type: Boolean, default: false },
  sourceRaws: { type: Array as PropType<KnowledgeRawItem[]>, default: () => [] },
  knowledgeBaseId: { type: String, default: '' },
})

const emit = defineEmits(['close', 'select-node', 'open-full', 'extract-flow', 'update:activeViewId', 'generate-view'])

const kindLabel = computed(() => {
  if (!props.node) return ''
  if (props.node.type === 'raw') return '原始资料'
  if (props.node.type === 'step') return '流程步骤'
  if (props.wiki?.wiki_type === 'source') return '资料摘要'
  if (props.wiki?.wiki_type === 'document') return '知识文档'
  return 'Wiki 词条'
})
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col rounded-2xl border border-[#d6c5ac] bg-[#f8f1e6]" data-testid="knowledge-node-detail">
    <div class="flex shrink-0 flex-wrap items-start justify-between gap-3 border-b border-[#e5d6c2] px-4 py-2.5">
      <div class="min-w-0">
        <div class="flex min-w-0 flex-wrap items-center gap-1.5">
          <span class="shrink-0 text-[10px] font-medium uppercase tracking-wide text-[#a28769]">笔记</span>
          <h2 class="max-w-[420px] truncate text-[14px] font-semibold text-[#3f3429]" :title="node?.label">{{ node?.label || '未命名节点' }}</h2>
          <span class="rounded bg-[#eadfcd] px-1.5 py-0.5 text-[10px] text-[#806b52]">{{ kindLabel }}</span>
          <span v-if="node?.group" class="max-w-[180px] truncate rounded bg-[#f0e7d9] px-1.5 py-0.5 text-[10px] text-[#8a7760]" :title="node.group">{{ node.group }}</span>
          <span v-if="node?.type === 'wiki'" class="text-[10px]" :class="node?.status === 'reviewed' ? 'text-emerald-600' : 'text-amber-600'">{{ node?.status === 'reviewed' ? '已审核' : '草稿' }}</span>
        </div>
        <p v-if="node?.summary" class="mt-1 max-w-[720px] truncate text-[11px] text-[#8c7760]" :title="node.summary">{{ node.summary }}</p>
      </div>
      <button type="button" class="rounded px-1.5 py-1 text-[11px] text-[#8c7b67] hover:bg-[#eadfcd] hover:text-[#5d4d3b]" data-testid="knowledge-node-detail-close" @click="emit('close')">关闭</button>
    </div>

    <KnowledgeNoteSpread>
      <template #left>
        <section class="flex min-w-0 flex-col md:min-h-0 md:overflow-hidden" data-testid="knowledge-node-detail-text">
        <div class="flex shrink-0 items-center justify-between gap-2 border-b border-[#e5d8c5] px-4 py-2">
          <div class="text-[11px] text-[#9b856d]">{{ node?.type === 'step' ? '所属 Wiki 正文' : wiki ? '正文' : '原始资料' }}</div>
          <button v-if="raw" type="button" class="shrink-0 rounded-md border border-sky-200 px-2 py-0.5 text-[10px] text-sky-700 hover:border-sky-300" data-testid="knowledge-node-detail-open-full" @click="emit('open-full')">打开原始资料页</button>
        </div>
        <div class="min-h-0 flex-1 overflow-auto p-4">
          <template v-if="wiki">
            <MarkdownFilePreview :content="wiki.content || ''" />
          </template>
          <template v-else-if="raw">
            <h2 class="text-base font-semibold text-slate-800">{{ raw.title }}</h2>
            <div class="mt-2 flex flex-wrap gap-2 text-[10px] text-slate-400">
              <span class="rounded bg-slate-100 px-1.5 py-0.5">{{ raw.source_type }}</span>
              <span v-if="raw.source_path">{{ raw.source_path }}</span>
              <span v-if="raw.file_size">{{ raw.file_size }} bytes</span>
            </div>
            <pre v-if="raw.content" class="mt-3 whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-[12px] leading-6 text-slate-600">{{ raw.content }}</pre>
            <div v-else class="mt-3 rounded-lg border border-dashed border-slate-200 bg-slate-50 p-4 text-[12px] text-slate-500">原始文件的完整内容请在原始资料页查看。</div>
          </template>
          <div v-else class="text-[12px] text-slate-400">该节点没有可查看的文本。</div>
        </div>
        </section>
      </template>

      <template #right>
        <KnowledgeViewPane
          data-testid="knowledge-node-detail-graph"
        :view-type="viewType"
        :views="views"
        :active-view-id="activeViewId"
        :generating-view="generatingView"
        :show-views="Boolean(wiki)"
        :nodes="nodes"
        :edges="edges"
        :option="option"
        :has-graph="hasGraph"
        :graph-node-count="graphNodeCount"
        :graph-edge-count="graphEdgeCount"
        :flow-loading="flowLoading"
        :source-raws="sourceRaws"
        :knowledge-base-id="knowledgeBaseId"
        @update:active-view-id="emit('update:activeViewId', $event)"
        @generate-view="emit('generate-view', $event)"
        @extract-flow="emit('extract-flow')"
          @select-node="emit('select-node', $event)"
        />
      </template>
    </KnowledgeNoteSpread>
  </div>
</template>
