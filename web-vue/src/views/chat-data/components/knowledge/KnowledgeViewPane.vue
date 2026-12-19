<script setup lang="ts">
/** 文件详情右侧的视图区：多视图切换、AI 生成与图表。 */
import { computed, ref, watch, type PropType } from 'vue'
import type { EChartsOption } from 'echarts'
import type { KnowledgeGraphEdge, KnowledgeGraphNode, KnowledgeRawItem, KnowledgeViewRecord } from '../../types/knowledge'
import KnowledgeGraphCanvas from './KnowledgeGraphCanvas.vue'
import KnowledgeArchifyErdView from './KnowledgeArchifyErdView.vue'
import KnowledgeHtmlView from './KnowledgeHtmlView.vue'
import KnowledgeRawPreview from './KnowledgeRawPreview.vue'
import { renderKnowledgeViewArchifyHtml } from '../../api/knowledge'
import { KNOWLEDGE_VIEW_KIND_LABELS } from './knowledgeViewOption'

const props = defineProps({
  viewType: { type: String as PropType<'knowledge' | 'mindmap'>, default: 'knowledge' },
  views: { type: Array as PropType<KnowledgeViewRecord[]>, default: () => [] },
  activeViewId: { type: String, default: '' },
  generatingView: { type: Boolean, default: false },
  showViews: { type: Boolean, default: false },
  nodes: { type: Array as PropType<KnowledgeGraphNode[]>, default: () => [] },
  edges: { type: Array as PropType<KnowledgeGraphEdge[]>, default: () => [] },
  option: { type: Object as PropType<EChartsOption | undefined>, default: undefined },
  hasGraph: { type: Boolean, default: false },
  graphNodeCount: { type: Number, default: 0 },
  graphEdgeCount: { type: Number, default: 0 },
  sourceRaws: { type: Array as PropType<KnowledgeRawItem[]>, default: () => [] },
  knowledgeBaseId: { type: String, default: '' },
})

const emit = defineEmits(['select-node', 'update:activeViewId', 'generate-view'])

const activeView = computed(() => props.views.find(view => view.id === props.activeViewId) || null)
const baseViewTypeLabel = computed(() => KNOWLEDGE_VIEW_KIND_LABELS[props.viewType] || '知识图谱')
const effectiveKind = computed(() => activeView.value?.kind || props.viewType)
const viewTypeLabel = computed(() => KNOWLEDGE_VIEW_KIND_LABELS[effectiveKind.value] || '知识图谱')
const isHtmlView = computed(() => activeView.value?.kind === 'html')
const isErView = computed(() => activeView.value?.kind === 'er')
const archifyErdHtml = ref('')
const archifyErdLoading = ref(false)
let archifyRequestSeq = 0

const loadArchifyErd = async (view: KnowledgeViewRecord | null) => {
  const seq = ++archifyRequestSeq
  archifyErdHtml.value = ''
  archifyErdLoading.value = false
  if (!view || view.kind !== 'er' || !props.knowledgeBaseId) return
  archifyErdLoading.value = true
  try {
    const response = await renderKnowledgeViewArchifyHtml(props.knowledgeBaseId, view.owner_id, view.id)
    if (seq !== archifyRequestSeq) return
    if (response.status === 'success' && response.data?.html) archifyErdHtml.value = response.data.html
  } catch {
    // Archify 不可用（如服务端无 Node）时继续显示下方 ECharts ER，不影响原有能力。
  } finally {
    if (seq === archifyRequestSeq) archifyErdLoading.value = false
  }
}
watch(
  () => [activeView.value?.id, activeView.value?.kind, activeView.value?.updated_at, props.knowledgeBaseId],
  () => { void loadArchifyErd(activeView.value) },
  { immediate: true },
)
const erTables = computed(() => (activeView.value?.kind === 'er' ? activeView.value.data.nodes : []))
const erTableId = ref('')
const selectedErTable = computed(() => (
  erTables.value.find(table => table.id === erTableId.value) || erTables.value[0] || null
))
const selectedErTableId = computed({
  get: () => selectedErTable.value?.id || '',
  set: (id: string) => { erTableId.value = id },
})
const handleGraphSelect = (nodeId: string) => {
  if (activeView.value?.kind === 'er' && erTables.value.some(table => table.id === nodeId)) {
    erTableId.value = nodeId
    return
  }
  emit('select-node', nodeId)
}
const showViewPrompt = ref(false)
const viewPrompt = ref('')
const viewCountBeforeGenerate = ref(0)

const submitViewPrompt = () => {
  const instruction = viewPrompt.value.trim()
  if (!instruction || props.generatingView) return
  viewCountBeforeGenerate.value = props.views.length
  emit('generate-view', instruction)
}

watch(() => props.views.length, count => {
  if (props.generatingView && count > viewCountBeforeGenerate.value) {
    showViewPrompt.value = false
    viewPrompt.value = ''
  }
})
watch(() => props.activeViewId, () => { erTableId.value = '' })

const rightTab = ref<'view' | 'source'>('view')
const sourceId = ref('')
const activeSource = computed(() => props.sourceRaws.find(raw => raw.id === sourceId.value) || props.sourceRaws[0] || null)
const selectedSourceId = computed({
  get: () => activeSource.value?.id || '',
  set: (id: string) => { sourceId.value = id },
})
watch(() => props.sourceRaws.map(raw => raw.id).join('|'), () => {
  sourceId.value = ''
  rightTab.value = 'view'
})
</script>

<template>
  <div class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" data-testid="knowledge-view-pane">
    <div v-if="sourceRaws.length" class="flex shrink-0 items-center gap-1 border-b border-slate-100 px-4 py-1.5 text-[11px]" data-testid="knowledge-view-source-tabs">
      <button type="button" class="rounded-md px-2 py-0.5 font-medium" :class="rightTab !== 'source' ? 'bg-sky-50 text-sky-700' : 'text-slate-500 hover:bg-slate-50'" :aria-pressed="rightTab !== 'source'" data-testid="knowledge-view-tab-view" @click="rightTab = 'view'">视图</button>
      <button type="button" class="rounded-md px-2 py-0.5 font-medium" :class="rightTab === 'source' ? 'bg-sky-50 text-sky-700' : 'text-slate-500 hover:bg-slate-50'" :aria-pressed="rightTab === 'source'" data-testid="knowledge-view-tab-source" @click="rightTab = 'source'">原文</button>
      <select v-if="rightTab === 'source' && sourceRaws.length > 1" v-model="selectedSourceId" class="ml-auto min-w-0 max-w-[240px] rounded border border-slate-200 bg-white px-2 py-0.5 text-[10px] text-slate-600 outline-none" data-testid="knowledge-view-source-select">
        <option v-for="source in sourceRaws" :key="source.id" :value="source.id">{{ source.title }}</option>
      </select>
      <span v-else-if="rightTab === 'source' && activeSource" class="ml-auto min-w-0 truncate text-[10px] text-slate-400" :title="activeSource.source_path || activeSource.title">{{ activeSource.title }}</span>
    </div>
    <template v-if="rightTab !== 'source'">
    <div v-if="showViews" class="flex shrink-0 flex-wrap items-center gap-1 border-b border-slate-100 px-4 py-1.5 text-[10px]" data-testid="knowledge-node-detail-views">
      <span class="mr-1 text-slate-400">视图</span>
      <button v-if="viewType !== 'knowledge'" type="button" class="rounded-md px-2 py-0.5" :class="!activeViewId ? 'bg-sky-50 text-sky-700' : 'text-slate-500 hover:bg-slate-50'" :aria-pressed="!activeViewId" data-testid="knowledge-node-detail-view-recommended" @click="emit('update:activeViewId', '')">推荐 · {{ baseViewTypeLabel }}</button>
      <button v-for="view in views" :key="view.id" type="button" class="max-w-[260px] truncate rounded-md px-2 py-0.5" :class="activeViewId === view.id ? 'bg-sky-50 text-sky-700' : 'text-slate-500 hover:bg-slate-50'" :aria-pressed="activeViewId === view.id" :title="view.title" :data-testid="`knowledge-node-detail-view-${view.id}`" @click="emit('update:activeViewId', view.id)">{{ view.title }}</button>
      <button type="button" class="ml-auto rounded-md border border-sky-200 px-2 py-0.5 text-sky-700 hover:border-sky-300 disabled:cursor-wait disabled:opacity-60" data-testid="knowledge-node-detail-generate-view-toggle" :disabled="generatingView" @click="showViewPrompt = !showViewPrompt">{{ generatingView ? '生成中…' : showViewPrompt ? '收起' : '＋ AI 生成视图' }}</button>
    </div>
    <div v-if="showViews && showViewPrompt" class="flex shrink-0 items-center gap-2 border-b border-slate-100 px-4 py-2" data-testid="knowledge-node-detail-generate-view">
      <input v-model="viewPrompt" type="text" class="min-w-0 flex-1 rounded-md border border-slate-200 px-2 py-1 text-[11px] outline-none focus:border-sky-300" placeholder="描述想要的视图，例如：把正文步骤生成流程图" data-testid="knowledge-node-detail-view-instruction" @keydown.enter.prevent="submitViewPrompt" />
      <button type="button" class="shrink-0 rounded-md bg-sky-600 px-2 py-1 text-[11px] font-medium text-white disabled:opacity-50" :disabled="generatingView || !viewPrompt.trim()" data-testid="knowledge-node-detail-generate-view-submit" @click="submitViewPrompt">{{ generatingView ? '生成中…' : '生成' }}</button>
    </div>
    <div v-if="generatingView" class="flex shrink-0 items-center gap-2 border-b border-sky-100 bg-sky-50/70 px-4 py-2 text-[11px] text-sky-700" role="status" aria-live="polite" data-testid="knowledge-view-generating">
      <i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i>
      <span>AI 正在读取当前页面并生成视图，请稍候…</span>
    </div>
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-2 px-4 py-2 text-[10px] text-slate-400">
      <span v-if="isHtmlView">{{ viewTypeLabel }} · AI 自定义页面</span>
      <span v-else>{{ viewTypeLabel }} · {{ graphNodeCount }} 个节点 · {{ graphEdgeCount }} 条关系</span>
      <div class="flex items-center gap-2">
        <span>{{ isErView ? (archifyErdHtml ? 'Archify ER 图 · 滚轮缩放' : archifyErdLoading ? '正在生成 Archify ER 图…' : '点击表节点看字段 · 滚轮缩放') : isHtmlView ? 'AI 生成的只读 HTML 视图' : '点击节点切换中心' }}</span>
      </div>
    </div>
    <template v-if="isHtmlView">
      <KnowledgeHtmlView v-if="activeView?.data.html" :html="activeView.data.html" />
      <div v-else class="flex min-h-[320px] flex-1 items-center justify-center text-[12px] text-slate-400">该页暂无 HTML 视图数据</div>
    </template>
    <template v-else>
    <KnowledgeArchifyErdView v-if="isErView && archifyErdHtml" :html="archifyErdHtml" />
    <div v-else-if="isErView && archifyErdLoading" class="flex min-h-[320px] flex-1 items-center justify-center text-[12px] text-slate-400" role="status">
      <i class="fa-solid fa-spinner fa-spin mr-1.5" aria-hidden="true"></i>正在生成 Archify ER 图…
    </div>
    <template v-else>
    <KnowledgeGraphCanvas v-if="hasGraph" :nodes="nodes" :edges="edges" :option="option" @select="handleGraphSelect" />
    <div v-else class="flex min-h-[320px] flex-1 items-center justify-center text-[12px] text-slate-400">该页暂无{{ viewTypeLabel }}数据</div>
    <div v-if="activeView?.kind === 'er' && erTables.length" class="flex max-h-[45%] min-h-0 shrink-0 flex-col border-t border-[#e5d8c5] bg-[#fbf6ec] px-4 py-2.5" data-testid="knowledge-er-table-detail">
      <div class="flex shrink-0 flex-wrap items-center gap-2 text-[11px] text-[#6f5a40]">
        <span class="font-medium">ER 表</span>
        <select v-model="selectedErTableId" class="min-w-0 max-w-[240px] rounded border border-[#dccbb4] bg-white/70 px-2 py-0.5 text-[11px] text-[#4c3a27] outline-none" data-testid="knowledge-er-table-select">
          <option v-for="table in erTables" :key="table.id" :value="table.id">{{ table.label }}（{{ table.columns?.length || 0 }} 列）</option>
        </select>
        <span class="ml-auto text-[10px] text-[#9a846b]">{{ erTables.length }} 张表 · {{ activeView?.data.edges.length || 0 }} 条关系</span>
      </div>
      <div v-if="selectedErTable" class="mt-2 min-h-0 flex-1 overflow-auto">
        <div v-if="selectedErTable.summary" class="mb-1 text-[11px] text-[#8b765d]">{{ selectedErTable.summary }}</div>
        <table v-if="(selectedErTable.columns || []).length" class="w-full border-collapse text-left text-[11px]">
          <thead>
            <tr class="text-[10px] text-[#9a846b]">
              <th class="border-b border-[#e6d7c2] px-2 py-1 font-medium">列名</th>
              <th class="border-b border-[#e6d7c2] px-2 py-1 font-medium">类型</th>
              <th class="border-b border-[#e6d7c2] px-2 py-1 font-medium">键</th>
              <th class="border-b border-[#e6d7c2] px-2 py-1 font-medium">可空</th>
              <th class="border-b border-[#e6d7c2] px-2 py-1 font-medium">说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="column in selectedErTable.columns || []" :key="column.name">
              <td class="border-b border-[#f0e4d2] px-2 py-1 font-medium text-[#4c3a27]">{{ column.name }}</td>
              <td class="border-b border-[#f0e4d2] px-2 py-1 text-[#7d6850]">{{ column.type || '—' }}</td>
              <td class="border-b border-[#f0e4d2] px-2 py-1"><span v-if="column.primary_key" class="rounded bg-amber-100 px-1 text-[10px] text-amber-700">PK</span><span v-else class="text-[#b4a38e]">—</span></td>
              <td class="border-b border-[#f0e4d2] px-2 py-1 text-[#7d6850]">{{ column.nullable === false ? 'NOT NULL' : column.nullable === true ? 'NULL' : '—' }}</td>
              <td class="border-b border-[#f0e4d2] px-2 py-1 text-[#7d6850]">{{ column.comment || '' }}</td>
            </tr>
          </tbody>
        </table>
        <div v-else class="text-[11px] text-[#9a846b]">该表暂无字段信息</div>
      </div>
    </div>
    </template>
    </template>
    </template>
    <div v-else class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" data-testid="knowledge-view-source-pane">
      <div v-if="activeSource" class="min-h-0 flex-1 overflow-auto p-4">
        <KnowledgeRawPreview :raw="activeSource" :knowledge-base-id="knowledgeBaseId" />
      </div>
      <div v-else class="flex min-h-[320px] flex-1 items-center justify-center text-[12px] text-slate-400">该 Wiki 还没有引用 raw 原文</div>
    </div>
  </div>
</template>
