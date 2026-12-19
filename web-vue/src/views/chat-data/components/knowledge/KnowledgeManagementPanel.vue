<script setup lang="ts">
/**
 * 知识管理一级页面：独立知识库的 raw 与 Wiki 管理，目录页展示 ECharts 知识图谱。
 * 独立知识库按知识库 ID 管理，Wiki 真源为 knowledge/bases/<id>/wiki/*.md。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { FolderAdd, Sort } from '@element-plus/icons-vue'
import {
  applyGeneratedWiki,
  compileKnowledgeWiki,
  createKnowledgeBase,
  createKnowledgeWiki,
  createKnowledgeWikiDirectory,
  deleteKnowledgeBase,
  deleteKnowledgeRaw,
  deleteKnowledgeRawDirectory,
  deleteKnowledgeWiki,
  deleteKnowledgeWikiGroup,
  extractKnowledgeFlowRelations,
  generateKnowledgeView,
  generateKnowledgeWiki,
  getKnowledgeGenerationProgress,
  getKnowledgeRawFile,
  getKnowledgeRawOfficePreview,
  getKnowledgeState,
  listKnowledgeBases,
  renameKnowledgeBase,
  renameKnowledgeRaw,
  renameKnowledgeRawDirectory,
  renameKnowledgeWikiGroup,
  uploadKnowledgeRaw,
  updateKnowledgeWiki,
} from '../../api/knowledge'
import type { KnowledgeBase, KnowledgeRawItem, KnowledgeState, KnowledgeViewRecord, KnowledgeWikiItem } from '../../types/knowledge'
import MarkdownFilePreview from '../conversation/MarkdownFilePreview.vue'
import OfficePreviewFrame from '../conversation/OfficePreviewFrame.vue'
import { getPreviewFileKind } from '../../utils/filePreview'
import KnowledgeGraphDirectory from './KnowledgeGraphDirectory.vue'
import KnowledgeMethodFlow from './KnowledgeMethodFlow.vue'
import KnowledgeNodeDetail from './KnowledgeNodeDetail.vue'
import KnowledgeNoteSpread from './KnowledgeNoteSpread.vue'
import KnowledgeViewPane from './KnowledgeViewPane.vue'
import { buildKnowledgeFlowOption, isFlowRelation, selectKnowledgeFlowGraph } from './knowledgeFlowOption'
import { buildKnowledgeMindmapOption, buildWikiContentMindmapTree, countKnowledgeMindmapNodes } from './knowledgeMindmapOption'
import { buildKnowledgeViewRender } from './knowledgeViewOption'
import { linkifyWikiMentions, parseWikiLinkHref } from '../../utils/wikiLinks'

type KnowledgeSection = 'raw' | 'wiki'

interface KnowledgeSectionItem {
  key: KnowledgeSection
  label: string
  icon: string
  description: string
}

const sections: KnowledgeSectionItem[] = [
  { key: 'raw', label: '原始资料', icon: 'fa-folder-open', description: '保存文章、论文、代码、PDF 等原始材料，只增不改，并保留来源证据。' },
  { key: 'wiki', label: 'Wiki 知识', icon: 'fa-book-open', description: '面向人阅读和审核的 Markdown 知识页面，是权威知识层。' },
]

const EMPTY_STATE: KnowledgeState = {
  raw: [],
  wiki: [],
  graph: { nodes: [], edges: [] },
  stats: {
    raw_count: 0,
    wiki_count: 0,
    reviewed_count: 0,
    draft_count: 0,
    node_count: 0,
    edge_count: 0,
    uncited_count: 0,
    isolated_count: 0,
  },
}

const knowledgeBases = ref<KnowledgeBase[]>([])
const selectedKnowledgeBaseId = ref('')
const expandedBaseIds = ref<string[]>([])
const expandedTreeSections = ref<string[]>([])
const sidebarCollapsed = ref(false)
const showPrinciples = ref(false)
const sortByName = ref(false)
const displayedKnowledgeBases = computed(() => sortByName.value
  ? [...knowledgeBases.value].sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
  : knowledgeBases.value)
const selectedKnowledgeBase = computed(() => knowledgeBases.value.find(base => base.id === selectedKnowledgeBaseId.value))
const activeSection = ref<KnowledgeSection>('raw')
const state = ref<KnowledgeState>(EMPTY_STATE)
const stateByBase = ref<Record<string, KnowledgeState>>({})
const stateForBase = (baseId: string): KnowledgeState => stateByBase.value[baseId] ?? EMPTY_STATE
const GRAPH_FOCUS_DEPTH = 2
const graphNodeById = computed(() => new Map(state.value.graph.nodes.map(node => [node.id, node])))
/** 目录级只展示引用/双链：排除流程 step 节点和 next/condition/approval 流程边。 */
const relationGraph = computed(() => {
  const nodes = state.value.graph.nodes.filter(node => node.type !== 'step')
  const nodeIds = new Set(nodes.map(node => node.id))
  const edges = state.value.graph.edges.filter(edge => (
    nodeIds.has(edge.source) && nodeIds.has(edge.target) && !isFlowRelation(edge.relation)
  ))
  return { nodes, edges }
})
const graphFocusNodeId = ref('')
const nodeDetailNodeId = ref('')
const nodeDetailViewId = ref('')
const generatingView = ref(false)
const neighborhoodGraph = (graph: KnowledgeState['graph'], focusId: string): KnowledgeState['graph'] => {
  if (!focusId || !graph.nodes.some(node => node.id === focusId)) return graph
  const adjacency = new Map<string, string[]>()
  for (const edge of graph.edges) {
    adjacency.set(edge.source, [...(adjacency.get(edge.source) || []), edge.target])
    adjacency.set(edge.target, [...(adjacency.get(edge.target) || []), edge.source])
  }
  const visited = new Set<string>([focusId])
  let frontier = new Set<string>([focusId])
  for (let depth = 0; depth < GRAPH_FOCUS_DEPTH; depth += 1) {
    const next = new Set<string>()
    for (const current of frontier) {
      for (const neighbor of adjacency.get(current) || []) {
        if (!visited.has(neighbor)) {
          visited.add(neighbor)
          next.add(neighbor)
        }
      }
    }
    frontier = next
  }
  return {
    nodes: graph.nodes.filter(node => visited.has(node.id)),
    edges: graph.edges.filter(edge => visited.has(edge.source) && visited.has(edge.target)),
  }
}
const focusedGraph = computed(() => neighborhoodGraph(relationGraph.value, graphFocusNodeId.value))
const graphFocusLabel = computed(() => {
  const node = graphNodeById.value.get(graphFocusNodeId.value)
  return node && relationGraph.value.nodes.some(item => item.id === node.id) ? node.label : ''
})
const nodeDetailNode = computed(() => graphNodeById.value.get(nodeDetailNodeId.value) || null)
const nodeDetailWiki = computed(() => {
  const node = nodeDetailNode.value
  if (!node) return null
  if (node.type === 'step') return state.value.wiki.find(item => item.id === node.wiki_id) || null
  if (node.type !== 'wiki') return null
  const id = node.id.slice('wiki:'.length)
  return state.value.wiki.find(item => item.id === id) || null
})
const nodeDetailRaw = computed(() => {
  const node = nodeDetailNode.value
  if (!node || node.type !== 'raw') return null
  const id = node.id.slice('raw:'.length)
  return state.value.raw.find(item => item.id === id) || null
})
const nodeDetailViews = computed<KnowledgeViewRecord[]>(() => {
  const wiki = detailWiki.value
  if (!wiki) return []
  return (state.value.views ?? [])
    .filter(view => view.owner_id === wiki.id)
    .sort((left, right) => right.created_at.localeCompare(left.created_at))
})
const nodeDetailHasRecommendedView = computed(() => {
  const node = nodeDetailNode.value
  if (node?.type === 'step') return true
  if (node?.type === 'raw') return false
  const viewType = detailWiki.value?.view_type
  return viewType === 'flow' || viewType === 'mindmap'
})
const nodeDetailActiveView = computed(() => {
  const selectedView = nodeDetailViews.value.find(view => view.id === nodeDetailViewId.value)
  if (selectedView) return selectedView
  return nodeDetailHasRecommendedView.value ? null : nodeDetailViews.value[0] || null
})
const nodeDetailActiveViewId = computed(() => nodeDetailActiveView.value?.id || '')
const nodeDetailViewRender = computed(() => (
  nodeDetailActiveView.value ? buildKnowledgeViewRender(nodeDetailActiveView.value) : null
))
const nodeDetailViewType = computed<'knowledge' | 'flow' | 'mindmap'>(() => {
  const node = nodeDetailNode.value
  if (node?.type === 'step') return 'flow'
  if (node?.type === 'raw') return 'knowledge'
  const value = detailWiki.value?.view_type
  return value === 'flow' || value === 'mindmap' ? value : 'knowledge'
})
const nodeDetailFlowGraph = computed<KnowledgeState['graph'] | null>(() => {
  if (nodeDetailViewType.value !== 'flow' || !detailWiki.value) return null
  const flow = selectKnowledgeFlowGraph(state.value.graph.nodes, state.value.graph.edges)
  const nodeMap = new Map(flow.nodes.map(node => [node.id, node]))
  const wikiId = detailWiki.value.id
  const edges = flow.edges.filter(edge => (
    nodeMap.get(edge.source)?.wiki_id === wikiId && nodeMap.get(edge.target)?.wiki_id === wikiId
  ))
  const ids = new Set(edges.flatMap(edge => [edge.source, edge.target]))
  return { nodes: flow.nodes.filter(node => ids.has(node.id)), edges }
})
const nodeDetailMindmapTree = computed(() => (
  nodeDetailViewType.value === 'mindmap' && detailWiki.value
    ? buildWikiContentMindmapTree(detailWiki.value)
    : null
))
const nodeDetailGraphData = computed<KnowledgeState['graph']>(() => {
  if (nodeDetailViewRender.value) return { nodes: [], edges: [] }
  if (nodeDetailViewType.value === 'flow') return nodeDetailFlowGraph.value ?? { nodes: [], edges: [] }
  return { nodes: [], edges: [] }
})
const nodeDetailGraphOption = computed(() => {
  if (nodeDetailViewRender.value) return nodeDetailViewRender.value.option
  if (nodeDetailViewType.value === 'flow') {
    return buildKnowledgeFlowOption(nodeDetailGraphData.value.nodes, nodeDetailGraphData.value.edges)
  }
  if (nodeDetailViewType.value === 'mindmap') return buildKnowledgeMindmapOption(nodeDetailMindmapTree.value)
  return undefined
})
const nodeDetailGraphNodeCount = computed(() => (
  nodeDetailViewRender.value
    ? nodeDetailViewRender.value.nodeCount
    : nodeDetailViewType.value === 'mindmap'
      ? countKnowledgeMindmapNodes(nodeDetailMindmapTree.value)
      : nodeDetailGraphData.value.nodes.length
))
const nodeDetailGraphEdgeCount = computed(() => (
  nodeDetailViewRender.value
    ? nodeDetailViewRender.value.edgeCount
    : nodeDetailViewType.value === 'mindmap'
      ? Math.max(0, nodeDetailGraphNodeCount.value - 1)
      : nodeDetailGraphData.value.edges.length
))
const nodeDetailGraphHasData = computed(() => {
  if (nodeDetailViewRender.value) return nodeDetailViewRender.value.hasGraph
  if (nodeDetailViewType.value === 'mindmap') return nodeDetailGraphNodeCount.value > 1
  if (nodeDetailViewType.value === 'flow') return nodeDetailGraphData.value.edges.length > 0
  return nodeDetailGraphData.value.nodes.length > 0
})

const clearGraphNodeFocus = () => {
  graphFocusNodeId.value = ''
  nodeDetailNodeId.value = ''
  nodeDetailViewId.value = ''
}
const closeNodeDetail = () => {
  nodeDetailNodeId.value = ''
  nodeDetailViewId.value = ''
  selectedWikiId.value = ''
  selectedRawId.value = ''
  showWikiEditor.value = false
  editingWikiId.value = null
}
const syncBaseCounts = (baseId: string, stateData: KnowledgeState) => {
  const base = knowledgeBases.value.find(item => item.id === baseId)
  if (base) {
    base.raw_count = stateData.stats.raw_count
    base.wiki_count = stateData.stats.wiki_count
  }
}
const loading = ref(false)
const expandingAllKnowledgeTree = ref(false)
const loadError = ref('')
const activeItem = computed(() => sections.find(item => item.key === activeSection.value) || sections[0]!)

const rawFileInputRef = ref<HTMLInputElement | null>(null)
const rawDirectoryInputRef = ref<HTMLInputElement | null>(null)
const uploadingRaw = ref(false)
const compilingRawId = ref('')
const batchCompiling = ref(false)
const batchCompileTotal = ref(0)
const batchCompileDone = ref(0)
const batchCompileCurrent = ref('')
const batchCompileMessage = ref('')

const wikiForm = ref({ title: '', content: '', source_ids: [] as string[], status: 'draft' as 'draft' | 'reviewed', group: '', view_type: 'knowledge' as 'knowledge' | 'flow' | 'mindmap' })
const editingWikiId = ref<string | null>(null)
const showWikiEditor = ref(false)
const savingWiki = ref(false)
const generatingWiki = ref(false)
const extractingFlow = ref(false)
const generatingSeconds = ref(0)
const generatingStage = ref('')
const generatingLogs = ref('')
const generationLogOpen = ref(false)
let generatingTimer: ReturnType<typeof setInterval> | undefined
const selectedWikiId = ref('')
const applyingWikiId = ref('')
const selectedRawId = ref('')

type RawPreviewKind = 'empty' | 'loading' | 'text' | 'markdown' | 'image' | 'pdf' | 'office' | 'binary' | 'error'
interface RawPreviewState {
  kind: RawPreviewKind
  text?: string
  url?: string
  truncated?: boolean
  message?: string
  html?: string
  filePath?: string
  fileName?: string
}
const rawPreview = ref<RawPreviewState>({ kind: 'empty' })
let rawPreviewUrl: string | undefined
const expandedRawDirs = ref<string[]>([])
const SIDEBAR_WIDTH_DEFAULT = 320
const sidebarWidth = ref(SIDEBAR_WIDTH_DEFAULT)
const sidebarResizing = ref(false)
let sidebarResizeStartX = 0
let sidebarResizeStartWidth = SIDEBAR_WIDTH_DEFAULT
const clampSidebarWidth = (width: number) => Math.min(500, Math.max(200, width))
const ROW_CREATOR_MIN_WIDTH = 400
const showRowCreators = computed(() => sidebarWidth.value >= ROW_CREATOR_MIN_WIDTH)

const startSidebarResize = (event: MouseEvent) => {
  event.preventDefault()
  sidebarResizing.value = true
  sidebarResizeStartX = event.clientX
  sidebarResizeStartWidth = sidebarWidth.value
  window.addEventListener('mousemove', moveSidebarResize)
  window.addEventListener('mouseup', stopSidebarResize)
}

const moveSidebarResize = (event: MouseEvent) => {
  if (!sidebarResizing.value) return
  sidebarWidth.value = clampSidebarWidth(sidebarResizeStartWidth + event.clientX - sidebarResizeStartX)
}

const stopSidebarResize = () => {
  sidebarResizing.value = false
  window.removeEventListener('mousemove', moveSidebarResize)
  window.removeEventListener('mouseup', stopSidebarResize)
}

const resetSidebarWidth = () => {
  sidebarWidth.value = SIDEBAR_WIDTH_DEFAULT
}

const rawById = computed(() => new Map(state.value.raw.map(item => [item.id, item])))
// Capability whitelist, mirrored from backend knowledge_wiki_compiler.RAW_UPLOAD_EXTENSIONS:
// compiler-supported text/code/document/image formats plus preview-only css/svg.
const RAW_IMPORT_ALLOWED_EXTENSIONS = new Set([
  'bash', 'bmp', 'c', 'cc', 'cpp', 'cs', 'css', 'csv', 'dart', 'docx', 'gif', 'go', 'h',
  'hpp', 'htm', 'html', 'ini', 'java', 'jpeg', 'jpg', 'js', 'json', 'jsx', 'kt', 'log',
  'lua', 'markdown', 'md', 'pdf', 'php', 'png', 'pptx', 'ps1', 'py', 'pyi', 'r', 'rb',
  'rs', 'rst', 'scala', 'sh', 'sql', 'svg', 'swift', 'toml', 'ts', 'tsx', 'txt', 'vue',
  'webp', 'xlsx', 'xml', 'yaml', 'yml',
])
const RAW_IMPORT_ACCEPT = [...RAW_IMPORT_ALLOWED_EXTENSIONS].map(extension => `.${extension}`).join(',')
const compiledRawIds = computed(() => {
  const ids = new Set<string>()
  for (const wiki of state.value.wiki) {
    if (wiki.origin !== 'llm_wiki') continue
    for (const sourceId of wiki.source_ids || []) ids.add(sourceId)
  }
  return ids
})
const RAW_COMPILE_EXTENSIONS = new Set([...RAW_IMPORT_ALLOWED_EXTENSIONS].filter(extension => extension !== 'css' && extension !== 'svg'))
const rawExtension = (raw: KnowledgeRawItem): string => {
  const name = raw.filename || raw.title || ''
  return name.includes('.') ? name.slice(name.lastIndexOf('.') + 1).toLowerCase() : ''
}
const isCompilableRaw = (raw: KnowledgeRawItem): boolean => RAW_COMPILE_EXTENSIONS.has(rawExtension(raw))
const pendingRawIds = computed(() => state.value.raw
  .filter(raw => !compiledRawIds.value.has(raw.id) && isCompilableRaw(raw))
  .map(raw => raw.id))
const rawIdsInDirectory = (path: string) => state.value.raw
  .filter(raw => isCompilableRaw(raw) && (raw.source_path || raw.filename || '').replace(/^\/+|\/+$/g, '').startsWith(`${path}/`))
  .map(raw => raw.id)
const selectedWiki = computed(() => state.value.wiki.find(item => item.id === selectedWikiId.value))
const detailWiki = computed(() => nodeDetailWiki.value ?? (nodeDetailNode.value ? null : selectedWiki.value))
const selectedRaw = computed(() => state.value.raw.find(item => item.id === selectedRawId.value))
const breadcrumbLeaf = computed(() => {
  if (activeSection.value === 'raw') return selectedRaw.value?.title || ''
  if (activeSection.value === 'wiki') return selectedWiki.value?.title || ''
  return ''
})

const showSectionDescription = computed(() => !breadcrumbLeaf.value && !showWikiEditor.value)
const wikiById = computed(() => new Map(state.value.wiki.map(item => [item.id, item])))
const wikiIdByFileName = computed(() => {
  const result = new Map<string, string>()
  for (const wiki of state.value.wiki) {
    if (wiki.generated_file) result.set(wiki.generated_file, wiki.id)
    result.set(`${wiki.title}.md`, wiki.id)
  }
  return result
})
const linkifiedWikiContent = computed(() => linkifyWikiMentions(selectedWiki.value?.content || ''))
const selectedWikiRelations = computed(() => {
  const current = selectedWiki.value
  if (!current) return { outgoing: [] as KnowledgeWikiItem[], incoming: [] as KnowledgeWikiItem[] }
  const relationEdges = state.value.graph.edges.filter(edge => edge.label === '关联')
  const sourceId = `wiki:${current.id}`
  const toItems = (ids: string[]) => [...new Set(ids)]
    .map(id => wikiById.value.get(id.slice('wiki:'.length)))
    .filter((item): item is KnowledgeWikiItem => Boolean(item))
  return {
    outgoing: toItems(relationEdges.filter(edge => edge.source === sourceId).map(edge => edge.target)),
    incoming: toItems(relationEdges.filter(edge => edge.target === sourceId).map(edge => edge.source)),
  }
})

interface RawTreeFolder {
  name: string
  path: string
  folders: Map<string, RawTreeFolder>
  items: KnowledgeRawItem[]
}

interface RawTreeRow {
  key: string
  name: string
  depth: number
  folder: boolean
  rawId?: string
  path?: string
  creator: string
}

const creatorLabel = (items: Array<{ created_by?: string }>): string => {
  const names = [...new Set(items.map(item => (item.created_by || '').trim()).filter(Boolean))]
  if (!names.length) return ''
  return names.length === 1 ? names[0] ?? '' : '多人'
}

const buildRawTreeRows = (rawItems: KnowledgeRawItem[], expanded: string[]): RawTreeRow[] => {
  const root: RawTreeFolder = { name: '', path: '', folders: new Map(), items: [] }
  for (const item of rawItems) {
    const source = (item.source_path || item.filename || '').replace(/^\/+|\/+$/g, '')
    const parts = source ? source.split('/').filter(Boolean) : []
    let folder = root
    let prefix = ''
    for (const part of parts.slice(0, -1)) {
      prefix = prefix ? `${prefix}/${part}` : part
      if (!folder.folders.has(part)) {
        folder.folders.set(part, { name: part, path: prefix, folders: new Map(), items: [] })
      }
      folder = folder.folders.get(part)!
    }
    folder.items.push(item)
  }
  const rows: RawTreeRow[] = []
  const walk = (folder: RawTreeFolder, depth: number) => {
    const folders = [...folder.folders.values()].sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
    for (const child of folders) {
      const childItems = rawItems.filter(item => (
        (item.source_path || item.filename || '').replace(/^\/+|\/+$/g, '').startsWith(`${child.path}/`)
      ))
      rows.push({
        key: `dir:${child.path}`,
        name: child.name,
        depth,
        folder: true,
        path: child.path,
        creator: creatorLabel(childItems),
      })
      if (expanded.includes(child.path)) walk(child, depth + 1)
    }
    const items = [...folder.items].sort((a, b) => a.title.localeCompare(b.title, 'zh-CN'))
    for (const item of items) {
      rows.push({ key: `raw:${item.id}`, name: item.title, depth, folder: false, rawId: item.id, creator: creatorLabel([item]) })
    }
  }
  walk(root, 0)
  return rows
}

const rawDirectoryPathsFrom = (rawItems: KnowledgeRawItem[]): string[] => {
  const paths = new Set<string>()
  for (const item of rawItems) {
    const source = (item.source_path || item.filename || '').replace(/^\/+|\/+$/g, '')
    const parts = source.split('/').filter(Boolean)
    for (let index = 1; index < parts.length; index += 1) {
      paths.add(parts.slice(0, index).join('/'))
    }
  }
  return [...paths]
}

const rawDirKey = (baseId: string, path: string) => `${baseId}:${path}`

const rawDirectoryPathsForBase = (baseId: string): string[] => (
  rawDirectoryPathsFrom(stateForBase(baseId).raw).map(path => rawDirKey(baseId, path))
)

const rawTreeRowsByBase = computed<Record<string, RawTreeRow[]>>(() => {
  const rowsByBase: Record<string, RawTreeRow[]> = {}
  for (const base of knowledgeBases.value) {
    const prefix = `${base.id}:`
    const expandedPaths = expandedRawDirs.value
      .filter(key => key.startsWith(prefix))
      .map(key => key.slice(prefix.length))
    rowsByBase[base.id] = buildRawTreeRows(stateForBase(base.id).raw, expandedPaths)
  }
  return rowsByBase
})

interface KnowledgeWikiGroup {
  name: string
  label: string
  summary: string
  items: KnowledgeWikiItem[]
  createdBy: string
}

const wikiGroupName = (wiki: KnowledgeWikiItem): string => {
  if (wiki.group?.trim()) return wiki.group.trim()
  const community = wiki.content.match(/\*\*Community:\*\*\s*\[([^\]]+)\]/)
  if (community?.[1]) return community[1].trim()
  return /^Community \d+$/.test(wiki.title) ? wiki.title : '未分组'
}

const wikiGroupRank = (name: string): number => {
  const community = name.match(/^Community (\d+)$/)
  if (community) return Number(community[1])
  return name === '未分组' ? 10000 : 9999
}

const wikiGroupLabel = (name: string): string => {
  const community = name.match(/^Community (\d+)$/)
  if (community) return `主题 ${Number(community[1]) + 1}`
  return name === '未分组' ? '其他词条' : name
}

const breadcrumbDirectories = computed<string[]>(() => {
  if (activeSection.value === 'wiki' && selectedWiki.value) return [wikiGroupLabel(wikiGroupName(selectedWiki.value))]
  if (activeSection.value !== 'raw' || !selectedRaw.value) return []
  const path = selectedRaw.value.source_path || selectedRaw.value.filename || ''
  return path.split('/').filter(Boolean).slice(0, -1)
})

const wikiGroupSummary = (name: string, items: KnowledgeWikiItem[]): string => {
  if (!/^Community \d+$/.test(name)) return ''
  const communityPage = items.find(item => item.title === name)
  const match = communityPage?.content.match(/\*\*([^*\n]+)\*\*/)
  return match?.[1]?.trim() || ''
}

const wikiDisplayTitle = (wiki: KnowledgeWikiItem): string => {
  if (/^Community \d+$/.test(wiki.title)) return '聚类说明'
  return wiki.title === 'Knowledge Graph Index' ? '图谱总览索引' : wiki.title
}

const expandedWikiGroups = ref<string[]>([])

const buildWikiGroups = (stateData: KnowledgeState): KnowledgeWikiGroup[] => {
  const groups = new Map<string, KnowledgeWikiItem[]>()
  for (const wiki of stateData.wiki) {
    const name = wikiGroupName(wiki)
    if (!groups.has(name)) groups.set(name, [])
    groups.get(name)!.push(wiki)
  }
  for (const directory of stateData.wiki_directories || []) {
    if (!groups.has(directory)) groups.set(directory, [])
  }
  return [...groups.entries()]
    .map(([name, items]) => ({
      name,
      label: wikiGroupLabel(name),
      summary: wikiGroupSummary(name, items),
      items: [...items].sort((a, b) => a.title.localeCompare(b.title, 'zh-CN')),
      createdBy: creatorLabel(items),
    }))
    .sort((a, b) => wikiGroupRank(a.name) - wikiGroupRank(b.name) || a.name.localeCompare(b.name, 'zh-CN'))
}

const wikiGroupsByBase = computed<Record<string, KnowledgeWikiGroup[]>>(() => {
  const groupsByBase: Record<string, KnowledgeWikiGroup[]> = {}
  for (const base of knowledgeBases.value) groupsByBase[base.id] = buildWikiGroups(stateForBase(base.id))
  return groupsByBase
})

const loadKnowledgeBases = async () => {
  loadError.value = ''
  try {
    const response = await listKnowledgeBases()
    if (response.status !== 'success') throw new Error(response.msg || '加载知识库失败')
    knowledgeBases.value = response.data.bases || []
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '加载知识库失败'
  }
}

const loadState = async () => {
  if (!selectedKnowledgeBaseId.value) {
    state.value = EMPTY_STATE
    return
  }
  loading.value = true
  loadError.value = ''
  const baseId = selectedKnowledgeBaseId.value
  try {
    const response = await getKnowledgeState(baseId)
    if (response.status !== 'success') throw new Error(response.msg || '加载知识库失败')
    stateByBase.value = { ...stateByBase.value, [baseId]: response.data }
    if (selectedKnowledgeBaseId.value !== baseId) return
    state.value = response.data
    syncBaseCounts(baseId, state.value)
    if (nodeDetailViewId.value && !(state.value.views ?? []).some(view => view.id === nodeDetailViewId.value)) {
      nodeDetailViewId.value = ''
    }
    if (!state.value.wiki.some(wiki => wiki.id === selectedWikiId.value)) selectedWikiId.value = ''
    if (!state.value.raw.some(raw => raw.id === selectedRawId.value)) selectedRawId.value = ''
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '加载知识库失败'
  } finally {
    loading.value = false
  }
}

const chooseRawFile = () => rawFileInputRef.value?.click()
const chooseRawDirectory = () => rawDirectoryInputRef.value?.click()

const formatFileSize = (size: number | undefined) => {
  if (!size) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

const RAW_IMPORT_IGNORED_DIRS = new Set(['node_modules', '__pycache__', 'venv', '__macosx', 'dist', 'build', 'target'])
const RAW_IMPORT_IGNORED_FILES = new Set(['thumbs.db', 'desktop.ini'])

const shouldIgnoreRawImport = (relativePath: string): boolean => {
  const parts = relativePath.replace(/\\/g, '/').split('/').filter(Boolean)
  if (!parts.length) return true
  if (parts.some(part => part.startsWith('.') || RAW_IMPORT_IGNORED_DIRS.has(part.toLowerCase()))) return true
  const name = parts[parts.length - 1]!.toLowerCase()
  if (RAW_IMPORT_IGNORED_FILES.has(name) || name.startsWith('~$')) return true
  const extension = name.includes('.') ? name.slice(name.lastIndexOf('.') + 1) : ''
  return !RAW_IMPORT_ALLOWED_EXTENSIONS.has(extension)
}

const uploadRawFiles = async (event: Event, withPath = false) => {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  if (!files.length) return
  uploadingRaw.value = true
  let uploaded = 0
  let skipped = 0
  try {
    for (const file of files) {
      const relativePath = withPath
        ? ((file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name)
        : file.name
      if (shouldIgnoreRawImport(relativePath)) {
        skipped += 1
        continue
      }
      if (file.size > 50 * 1024 * 1024) {
        ElMessage.warning(`${file.name} 超过 50MB，已跳过`)
        skipped += 1
        continue
      }
      const response = await uploadKnowledgeRaw(selectedKnowledgeBaseId.value, file, relativePath)
      if (response.status !== 'success') throw new Error(response.msg || `${file.name} 上传失败`)
      uploaded += 1
    }
    if (skipped) ElMessage.info(`已跳过 ${skipped} 个不支持或隐藏/缓存/超限文件`)
    if (uploaded) ElMessage.success(`已上传 ${uploaded} 个资料文件`)
    await loadState()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '上传资料失败')
  } finally {
    uploadingRaw.value = false
    input.value = ''
  }
}

const openNewWiki = (group = '') => {
  clearGraphNodeFocus()
  selectedWikiId.value = ''
  editingWikiId.value = null
  wikiForm.value = { title: '', content: '', source_ids: [], status: 'draft', group, view_type: 'knowledge' }
  showWikiEditor.value = true
}

const activateBaseFromTree = (baseId: string, section: KnowledgeSection) => {
  if (selectedKnowledgeBaseId.value === baseId) return
  clearGraphNodeFocus()
  selectedKnowledgeBaseId.value = baseId
  activeSection.value = section
  state.value = stateForBase(baseId)
  selectedWikiId.value = ''
  selectedRawId.value = ''
  showWikiEditor.value = false
  editingWikiId.value = null
  loadError.value = ''
}

const showWikiItem = (wiki: KnowledgeWikiItem, baseId = selectedKnowledgeBaseId.value) => {
  clearGraphNodeFocus()
  activateBaseFromTree(baseId, 'wiki')
  activeSection.value = 'wiki'
  selectedWikiId.value = wiki.id
  editingWikiId.value = null
  showWikiEditor.value = false
}

const handleWikiMarkdownClick = (event: MouseEvent) => {
  const anchor = (event.target as HTMLElement | null)?.closest?.('a')
  if (!anchor) return
  const target = parseWikiLinkHref(anchor.getAttribute('href') || '')
  if (!target) return
  event.preventDefault()
  const targetId = target.title
    ? state.value.wiki.find(wiki => wiki.title === target.title)?.id
    : target.file
      ? wikiIdByFileName.value.get(target.file)
      : undefined
  const targetWiki = targetId ? wikiById.value.get(targetId) : undefined
  if (targetWiki) showWikiItem(targetWiki)
}

const revealSidebarTarget = (baseId: string, wikiId = '', rawId = '') => {
  if (wikiId) {
    const group = (wikiGroupsByBase.value[baseId] || []).find(item => item.items.some(wiki => wiki.id === wikiId))
    if (group && !expandedWikiGroups.value.includes(wikiGroupKey(baseId, group.name))) {
      expandedWikiGroups.value = [...expandedWikiGroups.value, wikiGroupKey(baseId, group.name)]
    }
    void nextTick(() => {
      document.querySelector<HTMLElement>(`[data-testid="knowledge-wiki-node-${wikiId}"]`)?.scrollIntoView?.({ block: 'nearest' })
    })
  } else if (rawId) {
    const raw = state.value.raw.find(item => item.id === rawId)
    if (raw) {
      const keys = rawDirectoryPathsFrom([raw]).map(path => rawDirKey(baseId, path))
      expandedRawDirs.value = [...new Set([...expandedRawDirs.value, ...keys])]
    }
    void nextTick(() => {
      document.querySelector<HTMLElement>(`[data-testid="knowledge-raw-node-${rawId}"]`)?.scrollIntoView?.({ block: 'nearest' })
    })
  }
}

const openGraphNode = (nodeId: string) => {
  const [kind, ...rest] = nodeId.split(':')
  const id = rest.join(':')
  let sidebarWikiId = ''
  let sidebarRawId = ''
  if (kind === 'wiki' && state.value.wiki.some(item => item.id === id)) {
    activeSection.value = 'wiki'
    selectedWikiId.value = id
    selectedRawId.value = ''
    sidebarWikiId = id
    showWikiEditor.value = false
    editingWikiId.value = null
  } else if (kind === 'raw' && state.value.raw.some(item => item.id === id)) {
    activeSection.value = 'raw'
    selectedRawId.value = id
    selectedWikiId.value = ''
    sidebarRawId = id
    showWikiEditor.value = false
    editingWikiId.value = null
  } else if (kind === 'step') {
    const node = state.value.graph.nodes.find(item => item.id === nodeId)
    if (!node) return
    activeSection.value = 'wiki'
    selectedWikiId.value = node.wiki_id || ''
    selectedRawId.value = ''
    sidebarWikiId = node.wiki_id || ''
    showWikiEditor.value = false
    editingWikiId.value = null
  } else {
    return
  }
  if (kind === 'raw') {
    clearGraphNodeFocus()
  } else {
    graphFocusNodeId.value = nodeId
    nodeDetailNodeId.value = nodeId
    nodeDetailViewId.value = ''
  }
  const base = selectedKnowledgeBase.value
  if (base) {
    if (!isBaseExpanded(base.id)) expandedBaseIds.value.push(base.id)
    const key = treeSectionKey(base.id, kind === 'raw' ? 'raw' : 'wiki')
    if (!expandedTreeSections.value.includes(key)) expandedTreeSections.value.push(key)
    revealSidebarTarget(base.id, sidebarWikiId, sidebarRawId)
  }
}

const openNodeFullDetail = () => {
  if (nodeDetailWiki.value) showWikiItem(nodeDetailWiki.value)
  else if (nodeDetailRaw.value) showRawItem(nodeDetailRaw.value.id)
}

const editWiki = (wiki: KnowledgeWikiItem) => {
  clearGraphNodeFocus()
  selectedWikiId.value = wiki.id
  editingWikiId.value = wiki.id
  wikiForm.value = {
    title: wiki.title,
    content: wiki.content,
    source_ids: [...wiki.source_ids],
    status: wiki.status,
    group: wiki.group || '',
    view_type: wiki.view_type || 'knowledge',
  }
  showWikiEditor.value = true
}

const extractFlowRelations = async () => {
  if (!selectedKnowledgeBaseId.value || extractingFlow.value) return
  const baseId = selectedKnowledgeBaseId.value
  extractingFlow.value = true
  try {
    const response = await extractKnowledgeFlowRelations(baseId)
    if (response.status !== 'success') throw new Error(response.msg || '抽取流程关系失败')
    if (selectedKnowledgeBaseId.value === baseId) await loadState()
    if (response.data.created) ElMessage.success(`已抽取 ${response.data.created} 条流程关系`)
    else ElMessage.info('未抽取到有充分证据的流程关系')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '抽取流程关系失败')
  } finally {
    extractingFlow.value = false
  }
}

const generateViewForSelectedWiki = async (instruction: string) => {
  const baseId = selectedKnowledgeBaseId.value
  const wiki = detailWiki.value
  if (!baseId || !wiki || generatingView.value) return
  generatingView.value = true
  try {
    const response = await generateKnowledgeView(baseId, wiki.id, instruction)
    if (response.status !== 'success') throw new Error(response.msg || '生成视图失败')
    if (selectedKnowledgeBaseId.value === baseId) await loadState()
    if (detailWiki.value?.id === wiki.id) nodeDetailViewId.value = response.data.id
    ElMessage.success(`已生成视图：${response.data.title}`)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '生成视图失败')
  } finally {
    generatingView.value = false
  }
}

const compileSelectedRaw = async () => {
  if (!selectedKnowledgeBaseId.value || !selectedRaw.value || compilingRawId.value || batchCompiling.value) return
  const baseId = selectedKnowledgeBaseId.value
  const raw = selectedRaw.value
  compilingRawId.value = raw.id
  try {
    const response = await compileKnowledgeWiki(baseId, raw.id)
    if (response.status !== 'success') throw new Error(response.msg || '编译 Wiki 失败')
    stateByBase.value = { ...stateByBase.value, [baseId]: response.data.state }
    if (selectedKnowledgeBaseId.value === baseId) {
      state.value = response.data.state
      syncBaseCounts(baseId, response.data.state)
    }
    const firstPage = response.data.pages[0]
    if (firstPage && selectedKnowledgeBaseId.value === baseId) {
      activeSection.value = 'wiki'
      selectedWikiId.value = firstPage.id
      selectedRawId.value = ''
      showWikiEditor.value = false
      editingWikiId.value = null
      const sectionKey = treeSectionKey(baseId, 'wiki')
      if (!expandedTreeSections.value.includes(sectionKey)) expandedTreeSections.value.push(sectionKey)
    }
    const skipped = response.data.skipped.length
    if (skipped) ElMessage.warning(`已编译 ${response.data.created} 篇 Wiki 草稿，跳过 ${skipped} 篇同名页面`)
    else ElMessage.success(`已编译 ${response.data.created} 篇 Wiki 草稿，请审核`)
    if (response.data.warnings.length) ElMessage.warning(response.data.warnings[0])
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '编译 Wiki 失败')
  } finally {
    compilingRawId.value = ''
  }
}

const compileRawIds = async (rawIds: string[]) => {
  if (!selectedKnowledgeBaseId.value || batchCompiling.value || compilingRawId.value) return
  const baseId = selectedKnowledgeBaseId.value
  const pending = [...new Set(rawIds)].filter(id => state.value.raw.some(raw => raw.id === id && isCompilableRaw(raw)) && !compiledRawIds.value.has(id))
  if (!pending.length) {
    ElMessage.info('没有可编译且未生成 Wiki 的原始资料')
    return
  }
  batchCompiling.value = true
  batchCompileMessage.value = ''
  batchCompileTotal.value = pending.length
  batchCompileDone.value = 0
  batchCompileCurrent.value = ''
  let createdPages = 0
  let compiledFiles = 0
  const failures: string[] = []
  try {
    for (let index = 0; index < pending.length; index += 1) {
      const rawId = pending[index]!
      const raw = state.value.raw.find(item => item.id === rawId)
      batchCompileCurrent.value = raw?.title || rawId
      compilingRawId.value = rawId
      try {
        const response = await compileKnowledgeWiki(baseId, rawId)
        if (response.status !== 'success') throw new Error(response.msg || '编译 Wiki 失败')
        stateByBase.value = { ...stateByBase.value, [baseId]: response.data.state }
        if (selectedKnowledgeBaseId.value === baseId) {
          state.value = response.data.state
          syncBaseCounts(baseId, response.data.state)
        }
        createdPages += response.data.created
        compiledFiles += 1
      } catch (error) {
        failures.push(`${raw?.title || rawId}：${error instanceof Error ? error.message : '编译失败'}`)
      } finally {
        compilingRawId.value = ''
        batchCompileDone.value = index + 1
      }
    }
  } finally {
    batchCompiling.value = false
    batchCompileCurrent.value = ''
  }
  if (selectedKnowledgeBaseId.value === baseId) await loadState()
  if (failures.length) {
    batchCompileMessage.value = `批量编译完成：成功 ${compiledFiles} 个 raw，新建 ${createdPages} 篇 Wiki，失败 ${failures.length} 个。${failures.join('；')}`
    ElMessage.warning(`批量编译完成，有 ${failures.length} 个文件失败`)
  } else {
    batchCompileMessage.value = `批量编译完成：成功 ${compiledFiles} 个 raw，新建 ${createdPages} 篇 Wiki 草稿`
    ElMessage.success(`已批量编译 ${compiledFiles} 个 raw，新建 ${createdPages} 篇 Wiki 草稿`)
  }
}

const handleGenerationLogToggle = (event: Event) => {
  generationLogOpen.value = (event.target as HTMLDetailsElement).open
}

const refreshGenerationStage = async (baseId: string) => {
  try {
    const response = await getKnowledgeGenerationProgress(baseId)
    if (response.status !== 'success' || !generatingWiki.value) return
    if (typeof response.data?.logs === 'string') generatingLogs.value = response.data.logs
    if (response.data?.status === 'running' && response.data.stage) generatingStage.value = response.data.stage
  } catch {
    // 进度轮询失败不打断正在进行的生成请求
  }
}

const generateWiki = async () => {
  if (!selectedKnowledgeBaseId.value || generatingWiki.value) return
  const baseId = selectedKnowledgeBaseId.value
  generatingWiki.value = true
  generatingSeconds.value = 0
  generatingStage.value = '正在准备输入'
  generatingLogs.value = ''
  generationLogOpen.value = true
  generatingTimer = setInterval(() => {
    generatingSeconds.value += 1
    void refreshGenerationStage(baseId)
  }, 1000)
  void refreshGenerationStage(baseId)
  try {
    const response = await generateKnowledgeWiki(baseId)
    if (response.status !== 'success') throw new Error(response.msg || '生成 Wiki 失败')
    stateByBase.value = { ...stateByBase.value, [baseId]: response.data.state }
    if (selectedKnowledgeBaseId.value === baseId) state.value = response.data.state
    syncBaseCounts(baseId, response.data.state)
    const created = response.data.created ?? response.data.generated
    const updated = response.data.updated ?? 0
    const pendingCount = response.data.state.stats.pending_update_count ?? 0
    if (created + updated === 0 && pendingCount === 0) {
      ElMessage.success('Wiki 已是最新，无需更新')
    } else if (pendingCount > 0) {
      ElMessage.success(`新增 ${created}、更新 ${updated} 个 Wiki；${pendingCount} 个已修改页面有生成更新，已保留旧内容`)
    } else {
      ElMessage.success(`新增 ${created}、更新 ${updated} 个 Wiki 页面`)
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '生成 Wiki 失败')
  } finally {
    generatingWiki.value = false
    generatingSeconds.value = 0
    generatingStage.value = ''
    if (generatingTimer !== undefined) { clearInterval(generatingTimer); generatingTimer = undefined }
  }
}

const applyWikiGeneratedUpdate = async (wiki: KnowledgeWikiItem) => {
  if (!selectedKnowledgeBaseId.value || applyingWikiId.value) return
  applyingWikiId.value = wiki.id
  try {
    const response = await applyGeneratedWiki(selectedKnowledgeBaseId.value, wiki.id)
    if (response.status !== 'success') throw new Error(response.msg || '应用生成更新失败')
    await loadState()
    selectedWikiId.value = wiki.id
    activeSection.value = 'wiki'
    showWikiEditor.value = false
    editingWikiId.value = null
    ElMessage.success('已应用最新生成版本，请重新审核')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '应用生成更新失败')
  } finally {
    applyingWikiId.value = ''
  }
}

const createBase = async () => {
  try {
    const { value } = await ElMessageBox.prompt('请输入知识库名称', '新建知识库', {
      inputPlaceholder: '例如：支付监管知识库',
      inputValidator: (text: string) => text.trim() ? true : '知识库名称不能为空',
    })
    const response = await createKnowledgeBase({ name: value.trim() })
    if (response.status !== 'success') throw new Error(response.msg || '创建知识库失败')
    await loadKnowledgeBases()
    selectedKnowledgeBaseId.value = response.data.id
    expandedBaseIds.value = [response.data.id]
    expandedTreeSections.value = [treeSectionKey(response.data.id, 'raw')]
    activeSection.value = 'raw'
    state.value = EMPTY_STATE
    await loadState()
    ElMessage.success('知识库已创建')
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(error instanceof Error ? error.message : '创建知识库失败')
  }
}

const isBaseExpanded = (baseId: string) => expandedBaseIds.value.includes(baseId)

const treeSectionKey = (baseId: string, section: KnowledgeSection) => `${baseId}:${section}`
const isTreeSectionExpanded = (baseId: string, section: KnowledgeSection) => (
  expandedTreeSections.value.includes(treeSectionKey(baseId, section))
)

const selectKnowledgeSection = async (base: KnowledgeBase, section: KnowledgeSection, expandSection = true) => {
  const changed = selectedKnowledgeBaseId.value !== base.id
  selectedKnowledgeBaseId.value = base.id
  activeSection.value = section
  if (!isBaseExpanded(base.id)) expandedBaseIds.value.push(base.id)
  if (expandSection && (section === 'raw' || section === 'wiki') && !isTreeSectionExpanded(base.id, section)) {
    expandedTreeSections.value.push(treeSectionKey(base.id, section))
  }
  if (changed) {
    state.value = EMPTY_STATE
    selectedWikiId.value = ''
    selectedRawId.value = ''
    showWikiEditor.value = false
    editingWikiId.value = null
    await loadState()
  }
}

const clearKnowledgeLeafSelection = () => {
  selectedRawId.value = ''
  selectedWikiId.value = ''
  showWikiEditor.value = false
  editingWikiId.value = null
  clearGraphNodeFocus()
}

const wikiGroupKey = (baseId: string, name: string) => `${baseId}:${name}`
const isWikiGroupExpanded = (baseId: string, name: string) => expandedWikiGroups.value.includes(wikiGroupKey(baseId, name))

const toggleWikiGroup = (baseId: string, name: string) => {
  const key = wikiGroupKey(baseId, name)
  expandedWikiGroups.value = expandedWikiGroups.value.includes(key)
    ? expandedWikiGroups.value.filter(item => item !== key)
    : [...expandedWikiGroups.value, key]
  clearKnowledgeLeafSelection()
}

const handleKnowledgeSectionClick = async (base: KnowledgeBase, section: KnowledgeSection) => {
  if (section === 'raw' || section === 'wiki') {
    const sameTreeSection = selectedKnowledgeBaseId.value === base.id && activeSection.value === section
    if (sameTreeSection) {
      const key = treeSectionKey(base.id, section)
      expandedTreeSections.value = expandedTreeSections.value.includes(key)
        ? expandedTreeSections.value.filter(item => item !== key)
        : [...expandedTreeSections.value, key]
    } else {
      await selectKnowledgeSection(base, section)
    }
    clearKnowledgeLeafSelection()
    return
  }
  await selectKnowledgeSection(base, section)
}

const toggleKnowledgeBaseExpansion = (baseId: string) => {
  expandedBaseIds.value = expandedBaseIds.value.includes(baseId)
    ? expandedBaseIds.value.filter(id => id !== baseId)
    : [...expandedBaseIds.value, baseId]
}

const toggleKnowledgeBase = async (base: KnowledgeBase) => {
  if (isBaseExpanded(base.id)) {
    toggleKnowledgeBaseExpansion(base.id)
    return
  }
  toggleKnowledgeBaseExpansion(base.id)
  if (selectedKnowledgeBaseId.value !== base.id) await selectKnowledgeSection(base, 'raw', false)
}

const rawDirectorySubtreePaths = (baseId: string, path: string) => (
  rawDirectoryPathsForBase(baseId).filter(key => {
    const localPath = key.slice(baseId.length + 1)
    return localPath === path || localPath.startsWith(`${path}/`)
  })
)

const isRawDirectorySubtreeExpanded = (baseId: string, path: string) => {
  const keys = rawDirectorySubtreePaths(baseId, path)
  return keys.length > 0 && keys.every(key => expandedRawDirs.value.includes(key))
}

const expandRawDirectorySubtree = (baseId: string, path: string) => {
  expandedRawDirs.value = [...new Set([...expandedRawDirs.value, ...rawDirectorySubtreePaths(baseId, path)])]
  clearKnowledgeLeafSelection()
}

const collapseRawDirectorySubtree = (baseId: string, path: string) => {
  const keys = new Set(rawDirectorySubtreePaths(baseId, path))
  expandedRawDirs.value = expandedRawDirs.value.filter(key => !keys.has(key))
  clearKnowledgeLeafSelection()
}

const isSectionSubtreeFullyExpanded = (baseId: string, section: KnowledgeSection) => {
  if (!isTreeSectionExpanded(baseId, section)) return false
  const baseGroups = wikiGroupsByBase.value[baseId] || []
  if (section === 'raw') return rawDirectoryPathsForBase(baseId).every(key => expandedRawDirs.value.includes(key))
  return baseGroups.every(group => expandedWikiGroups.value.includes(wikiGroupKey(baseId, group.name)))
}

const isBaseSubtreeFullyExpanded = (baseId: string) => {
  if (!isBaseExpanded(baseId)) return false
  if (!(['raw', 'wiki'] as KnowledgeSection[]).every(section => isTreeSectionExpanded(baseId, section))) return false
  return (['raw', 'wiki'] as KnowledgeSection[]).every(section => isSectionSubtreeFullyExpanded(baseId, section))
}

const expandBaseSubtree = async (base: KnowledgeBase) => {
  if (selectedKnowledgeBaseId.value !== base.id) await selectKnowledgeSection(base, 'raw', false)
  if (!isBaseExpanded(base.id)) expandedBaseIds.value = [...expandedBaseIds.value, base.id]
  expandedTreeSections.value = [...new Set([
    ...expandedTreeSections.value,
    treeSectionKey(base.id, 'raw'),
    treeSectionKey(base.id, 'wiki'),
  ])]
  expandedRawDirs.value = [...new Set([...expandedRawDirs.value, ...rawDirectoryPathsForBase(base.id)])]
  expandedWikiGroups.value = [...new Set([
    ...expandedWikiGroups.value,
    ...(wikiGroupsByBase.value[base.id] || []).map(group => wikiGroupKey(base.id, group.name)),
  ])]
}

const collapseBaseSubtree = (baseId: string) => {
  expandedBaseIds.value = expandedBaseIds.value.filter(id => id !== baseId)
  expandedTreeSections.value = expandedTreeSections.value.filter(key => !key.startsWith(`${baseId}:`))
  expandedRawDirs.value = expandedRawDirs.value.filter(key => !key.startsWith(`${baseId}:`))
  expandedWikiGroups.value = expandedWikiGroups.value.filter(key => !key.startsWith(`${baseId}:`))
}

const toggleBaseSubtree = async (base: KnowledgeBase) => {
  if (isBaseSubtreeFullyExpanded(base.id)) collapseBaseSubtree(base.id)
  else await expandBaseSubtree(base)
}

const toggleRawDirectorySubtree = (baseId: string, path: string) => {
  if (isRawDirectorySubtreeExpanded(baseId, path)) collapseRawDirectorySubtree(baseId, path)
  else expandRawDirectorySubtree(baseId, path)
}

const expandSectionSubtree = async (base: KnowledgeBase, section: KnowledgeSection) => {
  if (selectedKnowledgeBaseId.value !== base.id) await selectKnowledgeSection(base, section, false)
  const key = treeSectionKey(base.id, section)
  if (!expandedTreeSections.value.includes(key)) expandedTreeSections.value = [...expandedTreeSections.value, key]
  if (section === 'raw') {
    expandedRawDirs.value = [...new Set([...expandedRawDirs.value, ...rawDirectoryPathsForBase(base.id)])]
  } else {
    expandedWikiGroups.value = [...new Set([
      ...expandedWikiGroups.value,
      ...(wikiGroupsByBase.value[base.id] || []).map(group => wikiGroupKey(base.id, group.name)),
    ])]
  }
}

const collapseSectionSubtree = (base: KnowledgeBase, section: KnowledgeSection) => {
  expandedTreeSections.value = expandedTreeSections.value.filter(key => key !== treeSectionKey(base.id, section))
  if (section === 'raw') {
    expandedRawDirs.value = expandedRawDirs.value.filter(key => !key.startsWith(`${base.id}:`))
  } else {
    expandedWikiGroups.value = expandedWikiGroups.value.filter(key => !key.startsWith(`${base.id}:`))
  }
}

const toggleSectionSubtree = async (base: KnowledgeBase, section: KnowledgeSection) => {
  if (selectedKnowledgeBaseId.value !== base.id) await selectKnowledgeSection(base, section, false)
  if (isSectionSubtreeFullyExpanded(base.id, section)) collapseSectionSubtree(base, section)
  else await expandSectionSubtree(base, section)
  clearKnowledgeLeafSelection()
}

const isKnowledgeTreeFullyExpanded = computed(() => {
  if (!knowledgeBases.value.length) return false
  if (knowledgeBases.value.some(base => !stateByBase.value[base.id])) return false
  return knowledgeBases.value.every(base => isBaseSubtreeFullyExpanded(base.id))
})

const collapseAllKnowledgeTree = () => {
  expandedBaseIds.value = []
  expandedTreeSections.value = []
  expandedRawDirs.value = []
  expandedWikiGroups.value = []
}

const loadStatesForAllKnowledgeBases = async () => {
  const missing = knowledgeBases.value.filter(base => !stateByBase.value[base.id])
  if (!missing.length) return
  const results = await Promise.all(missing.map(async base => {
    const response = await getKnowledgeState(base.id)
    if (response.status !== 'success') throw new Error(response.msg || `加载知识库“${base.name}”失败`)
    return [base.id, response.data] as const
  }))
  stateByBase.value = { ...stateByBase.value, ...Object.fromEntries(results) }
  for (const [baseId, data] of results) syncBaseCounts(baseId, data)
}

const expandAllKnowledgeTree = async () => {
  await loadStatesForAllKnowledgeBases()
  expandedBaseIds.value = knowledgeBases.value.map(base => base.id)
  expandedTreeSections.value = knowledgeBases.value.flatMap(base => [
    treeSectionKey(base.id, 'raw'),
    treeSectionKey(base.id, 'wiki'),
  ])
  expandedRawDirs.value = knowledgeBases.value.flatMap(base => rawDirectoryPathsForBase(base.id))
  expandedWikiGroups.value = knowledgeBases.value.flatMap(base => (
    (wikiGroupsByBase.value[base.id] || []).map(group => wikiGroupKey(base.id, group.name))
  ))
}

const toggleKnowledgeTree = async () => {
  if (isKnowledgeTreeFullyExpanded.value) {
    collapseAllKnowledgeTree()
    return
  }
  if (expandingAllKnowledgeTree.value) return
  expandingAllKnowledgeTree.value = true
  try {
    await expandAllKnowledgeTree()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '展开知识库失败')
  } finally {
    expandingAllKnowledgeTree.value = false
  }
}

const toggleKnowledgeSort = () => {
  sortByName.value = !sortByName.value
}

const resetWikiEditor = () => {
  showWikiEditor.value = false
  editingWikiId.value = null
}

const saveWiki = async (status: 'draft' | 'reviewed') => {
  if (!wikiForm.value.title.trim()) {
    ElMessage.warning('请填写 Wiki 标题')
    return
  }
  savingWiki.value = true
  try {
    const payload = {
      title: wikiForm.value.title.trim(),
      content: wikiForm.value.content,
      source_ids: [...wikiForm.value.source_ids],
      status,
      view_type: wikiForm.value.view_type,
    }
    const response = editingWikiId.value
      ? await updateKnowledgeWiki(selectedKnowledgeBaseId.value, editingWikiId.value, payload)
      : await createKnowledgeWiki(selectedKnowledgeBaseId.value, { ...payload, group: wikiForm.value.group.trim() })
    if (response.status !== 'success') throw new Error(response.msg || '保存 Wiki 失败')
    wikiForm.value.status = status
    const savedWikiId = editingWikiId.value || response.data.id
    selectedWikiId.value = savedWikiId
    ElMessage.success(status === 'reviewed' ? 'Wiki 页面已审核通过' : 'Wiki 页面已保存')
    await loadState()
    showWikiEditor.value = false
    editingWikiId.value = null
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存 Wiki 失败')
  } finally {
    savingWiki.value = false
  }
}

const safeUrl = (url: string) => /^https?:\/\//i.test(url.trim()) ? url.trim() : ''

const showRawItem = (rawId: string, baseId = selectedKnowledgeBaseId.value) => {
  clearGraphNodeFocus()
  activateBaseFromTree(baseId, 'raw')
  activeSection.value = 'raw'
  selectedRawId.value = rawId
}

const toggleRawFolder = (baseId: string, path: string) => {
  const key = rawDirKey(baseId, path)
  expandedRawDirs.value = expandedRawDirs.value.includes(key)
    ? expandedRawDirs.value.filter(item => item !== key)
    : [...expandedRawDirs.value, key]
  clearKnowledgeLeafSelection()
}

const clearRawPreview = () => {
  if (rawPreviewUrl) {
    URL.revokeObjectURL(rawPreviewUrl)
    rawPreviewUrl = undefined
  }
  rawPreview.value = { kind: 'empty' }
}

const isRawTextFile = (name: string, mimeType: string): boolean => {
  if (mimeType.startsWith('text/') || ['application/json', 'application/xml', 'application/javascript', 'application/x-yaml'].includes(mimeType)) return true
  return /\.(txt|md|markdown|json|xml|ya?ml|html?|css|js|ts|tsx|jsx|py|java|go|rs|c|cpp|h|sql|csv|log|sh|rb|php)$/i.test(name)
}

const loadRawPreview = async (rawId: string) => {
  clearRawPreview()
  if (!rawId) return
  const raw = state.value.raw.find(item => item.id === rawId)
  if (!raw) return
  if (raw.content) {
    rawPreview.value = { kind: 'text', text: raw.content }
    return
  }
  if (!raw.filename) return
  rawPreview.value = { kind: 'loading' }
  const knowledgeBaseId = selectedKnowledgeBaseId.value
  const name = raw.filename || raw.title
  try {
    if (getPreviewFileKind(name) === 'office') {
      const response = await getKnowledgeRawOfficePreview(knowledgeBaseId, rawId)
      if (selectedRawId.value !== rawId) return
      if (response.status !== 'success') throw new Error(response.msg || 'Office 预览失败')
      const preview = response.data
      if (!preview.available || !preview.html) {
        if (preview.reason === 'preview_too_large') throw new Error('文件过大，暂不支持 Office 预览')
        throw new Error('Office 预览暂不可用')
      }
      rawPreview.value = {
        kind: 'office', html: preview.html, filePath: raw.source_path || name, fileName: name, truncated: preview.truncated,
      }
      return
    }
    const blob = await getKnowledgeRawFile(knowledgeBaseId, rawId)
    if (selectedRawId.value !== rawId) return
    const mimeType = blob.type || raw.mime_type || ''
    if (/\.(md|markdown)$/i.test(name)) {
      rawPreview.value = { kind: 'markdown', text: await blob.text() }
      return
    }
    if (isRawTextFile(name, mimeType)) {
      const limit = 512 * 1024
      const text = await (blob.size > limit ? blob.slice(0, limit) : blob).text()
      rawPreview.value = { kind: 'text', text, truncated: blob.size > limit }
      return
    }
    rawPreviewUrl = URL.createObjectURL(blob)
    if (mimeType.startsWith('image/')) {
      rawPreview.value = { kind: 'image', url: rawPreviewUrl }
    } else if (mimeType === 'application/pdf' || /\.pdf$/i.test(name)) {
      rawPreview.value = { kind: 'pdf', url: rawPreviewUrl }
    } else {
      rawPreview.value = { kind: 'binary', url: rawPreviewUrl, message: '该文件格式暂不支持在线预览，可下载原文件查看。' }
    }
  } catch (error) {
    if (selectedRawId.value === rawId) {
      rawPreview.value = { kind: 'error', message: error instanceof Error ? error.message : '读取原文失败' }
    }
  }
}

watch(selectedKnowledgeBaseId, () => {
  clearGraphNodeFocus()
})

watch(selectedRawId, rawId => { void loadRawPreview(rawId) })

const sourceTitles = (wiki: KnowledgeWikiItem) => wiki.source_ids
  .map(id => rawById.value.get(id)?.title || id)

interface KnowledgeContextMenuItem {
  key: string
  label: string
  icon: string
  danger?: boolean
  handler: () => void | Promise<void>
}

interface KnowledgeDetailField {
  label: string
  value: string
}

interface KnowledgeDetailCardState {
  visible: boolean
  x: number
  y: number
  title: string
  kind: string
  fields: KnowledgeDetailField[]
}

const detailCard = ref<KnowledgeDetailCardState>({
  visible: false,
  x: 0,
  y: 0,
  title: '',
  kind: '',
  fields: [],
})

const contextMenu = ref<{ visible: boolean; x: number; y: number; items: KnowledgeContextMenuItem[] }>({
  visible: false,
  x: 0,
  y: 0,
  items: [],
})

const closeContextMenu = () => {
  contextMenu.value.visible = false
  detailCard.value.visible = false
}

const openContextMenu = (event: MouseEvent, items: KnowledgeContextMenuItem[]) => {
  detailCard.value.visible = false
  contextMenu.value = {
    visible: true,
    x: Math.max(4, Math.min(event.clientX, window.innerWidth - 190)),
    y: Math.max(4, Math.min(event.clientY, window.innerHeight - 100)),
    items,
  }
}

const closeContextMenuOnKey = (event: KeyboardEvent) => {
  if (event.key === 'Escape') closeContextMenu()
}
const formatKnowledgeTime = (value?: string): string => {
  if (!value) return '未记录'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date)
}

const earliestKnowledgeTime = (values: Array<string | undefined>): string => (
  values.filter((value): value is string => Boolean(value)).sort()[0] || ''
)

const latestKnowledgeTime = (values: Array<string | undefined>): string => (
  values.filter((value): value is string => Boolean(value)).sort().slice(-1)[0] || ''
)

const rawItemsInDirectory = (baseId: string, path: string) => stateForBase(baseId).raw.filter(item => (
  (item.source_path || item.filename || '').replace(/^\/+|\/+$/g, '').startsWith(`${path}/`)
))

const closeDetailCard = () => {
  detailCard.value.visible = false
}

const showKnowledgeDetail = (event: MouseEvent, title: string, kind: string, fields: KnowledgeDetailField[]) => {
  closeContextMenu()
  const cardWidth = 288
  const cardHeight = Math.min(360, 76 + fields.length * 26)
  const rect = (event.currentTarget as HTMLElement | null)?.getBoundingClientRect?.()
  const anchorX = rect && rect.width ? rect.right + 8 : event.clientX
  const anchorY = rect && rect.height ? rect.top : event.clientY
  detailCard.value = {
    visible: true,
    x: Math.max(8, Math.min(anchorX, window.innerWidth - cardWidth - 8)),
    y: Math.max(8, Math.min(anchorY, window.innerHeight - cardHeight)),
    title,
    kind,
    fields,
  }
}

const openBaseDetailCard = (event: MouseEvent, base: KnowledgeBase) => {
  showKnowledgeDetail(event, base.name, '知识库', [
    { label: '创建人', value: base.created_by || '未记录' },
    { label: '创建时间', value: formatKnowledgeTime(base.created_at) },
    { label: '修改时间', value: formatKnowledgeTime(base.updated_at) },
    { label: '内容', value: `原始资料 ${base.raw_count ?? 0} · Wiki ${base.wiki_count ?? 0}` },
  ])
}

const openWikiGroupDetailCard = (event: MouseEvent, base: KnowledgeBase, group: KnowledgeWikiGroup) => {
  showKnowledgeDetail(event, group.label, 'Wiki 主题', [
    { label: '创建人', value: group.createdBy || '未记录' },
    {
      label: '创建时间',
      value: formatKnowledgeTime(earliestKnowledgeTime(group.items.map(item => item.created_at))),
    },
    {
      label: '修改时间',
      value: formatKnowledgeTime(latestKnowledgeTime(group.items.map(item => item.updated_at || item.created_at))),
    },
    { label: '词条数', value: `${group.items.length} 个` },
  ])
}

const openWikiDetailCard = (event: MouseEvent, wiki: KnowledgeWikiItem) => {
  showKnowledgeDetail(event, wiki.title, 'Wiki 词条', [
    { label: '状态', value: wiki.status === 'reviewed' ? '已审核' : '草稿' },
    { label: '创建人', value: wiki.created_by || '未记录' },
    { label: '创建时间', value: formatKnowledgeTime(wiki.created_at) },
    { label: '修改时间', value: formatKnowledgeTime(wiki.updated_at) },
    { label: '来源', value: wiki.origin === 'graphify' ? 'Graphify 生成' : '手动创建' },
  ])
}

const openRawRowDetailCard = (event: MouseEvent, base: KnowledgeBase, row: RawTreeRow) => {
  if (row.folder && row.path) {
    const items = rawItemsInDirectory(base.id, row.path)
    showKnowledgeDetail(event, row.name, '原始资料目录', [
      { label: '创建人', value: row.creator || '未记录' },
      {
        label: '创建时间',
        value: formatKnowledgeTime(earliestKnowledgeTime(items.map(item => item.created_at))),
      },
      {
        label: '修改时间',
        value: formatKnowledgeTime(latestKnowledgeTime(items.map(item => item.updated_at || item.created_at))),
      },
      { label: '包含文件', value: `${items.length} 个` },
    ])
    return
  }
  const raw = stateForBase(base.id).raw.find(item => item.id === row.rawId)
  if (!raw) return
  showKnowledgeDetail(event, raw.title, '原始资料文件', [
    { label: '创建人', value: raw.created_by || '未记录' },
    { label: '创建时间', value: formatKnowledgeTime(raw.created_at) },
    { label: '修改时间', value: formatKnowledgeTime(raw.updated_at || raw.created_at) },
    { label: '文件大小', value: formatFileSize(raw.file_size) || '未记录' },
    { label: '资料路径', value: raw.source_path || raw.filename || '未记录' },
  ])
}

const promptManagedName = async (title: string, current: string): Promise<string | null> => {
  try {
    const result = await ElMessageBox.prompt('请输入新名称', title, {
      inputValue: current,
      inputPlaceholder: current,
      inputValidator: (value: string) => {
        const text = value.trim()
        if (!text) return '名称不能为空'
        if (text === '.' || text === '..' || text.includes('/') || text.includes('\\')) return '名称不能包含路径分隔符'
        return true
      },
    })
    return result.value.trim()
  } catch {
    return null
  }
}

const confirmManagedDelete = async (message: string, title: string): Promise<boolean> => {
  try {
    await ElMessageBox.confirm(message, title, {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    return true
  } catch {
    return false
  }
}

const reportActionError = (error: unknown) => {
  ElMessage.error(error instanceof Error ? error.message : '操作失败')
}

const renameBaseItem = async (base: KnowledgeBase) => {
  const name = await promptManagedName('重命名知识库', base.name)
  if (!name || name === base.name) return
  try {
    await renameKnowledgeBase(base.id, name)
    await loadKnowledgeBases()
    ElMessage.success('知识库已重命名')
  } catch (error) {
    reportActionError(error)
  }
}

const deleteBaseItem = async (base: KnowledgeBase) => {
  if (!await confirmManagedDelete(`删除“${base.name}”后，其全部原始资料、Wiki 和图谱都会丢失，且不可恢复。`, '删除知识库')) return
  try {
    const wasSelected = selectedKnowledgeBaseId.value === base.id
    await deleteKnowledgeBase(base.id)
    await loadKnowledgeBases()
    if (wasSelected) {
      selectedKnowledgeBaseId.value = ''
      selectedWikiId.value = ''
      selectedRawId.value = ''
      state.value = EMPTY_STATE
      expandedBaseIds.value = []
      expandedTreeSections.value = []
      const next = displayedKnowledgeBases.value[0]
      if (next) {
        expandedBaseIds.value = [next.id]
        expandedTreeSections.value = [treeSectionKey(next.id, 'raw')]
        selectedKnowledgeBaseId.value = next.id
        await loadState()
      }
    }
    ElMessage.success('知识库已删除')
  } catch (error) {
    reportActionError(error)
  }
}

const renameRawItem = async (rawId: string) => {
  const raw = state.value.raw.find(item => item.id === rawId)
  if (!raw) return
  const name = await promptManagedName('重命名文件', raw.title)
  if (!name || name === raw.title) return
  try {
    await renameKnowledgeRaw(selectedKnowledgeBaseId.value, rawId, name)
    await loadState()
    ElMessage.success('原始资料已重命名')
  } catch (error) {
    reportActionError(error)
  }
}

const deleteRawItem = async (rawId: string) => {
  const raw = state.value.raw.find(item => item.id === rawId)
  if (!raw) return
  if (!await confirmManagedDelete(`删除“${raw.title}”后，原始文件及相关引用将不可恢复。`, '删除原始资料')) return
  try {
    await deleteKnowledgeRaw(selectedKnowledgeBaseId.value, rawId)
    await loadState()
    ElMessage.success('原始资料已删除')
  } catch (error) {
    reportActionError(error)
  }
}

const renameRawDirectoryItem = async (path: string) => {
  const name = await promptManagedName('重命名目录', path.split('/').pop() || path)
  if (!name) return
  try {
    await renameKnowledgeRawDirectory(selectedKnowledgeBaseId.value, path, name)
    expandedRawDirs.value = []
    await loadState()
    ElMessage.success('原始资料目录已重命名')
  } catch (error) {
    reportActionError(error)
  }
}

const deleteRawDirectoryItem = async (path: string) => {
  if (!await confirmManagedDelete(`删除“${path.split('/').pop() || path}”目录后，其中的原始资料文件将不可恢复。`, '删除原始资料目录')) return
  try {
    await deleteKnowledgeRawDirectory(selectedKnowledgeBaseId.value, path)
    await loadState()
    ElMessage.success('原始资料目录已删除')
  } catch (error) {
    reportActionError(error)
  }
}

const renameWikiItem = async (wiki: KnowledgeWikiItem) => {
  const name = await promptManagedName('重命名 Wiki', wiki.title)
  if (!name || name === wiki.title) return
  try {
    await updateKnowledgeWiki(selectedKnowledgeBaseId.value, wiki.id, { title: name })
    showWikiEditor.value = false
    editingWikiId.value = null
    await loadState()
    ElMessage.success('Wiki 页面已重命名')
  } catch (error) {
    reportActionError(error)
  }
}

const deleteWikiItem = async (wiki: KnowledgeWikiItem) => {
  if (!await confirmManagedDelete(`删除“${wiki.title}”后不可恢复；如果它是 Graphify 生成的词条，下次重新生成可能再次出现。`, '删除 Wiki')) return
  try {
    await deleteKnowledgeWiki(selectedKnowledgeBaseId.value, wiki.id)
    await loadState()
    ElMessage.success('Wiki 页面已删除')
  } catch (error) {
    reportActionError(error)
  }
}

const renameWikiGroupItem = async (groupName: string, label: string) => {
  const name = await promptManagedName('重命名主题', label)
  if (!name || name === groupName) return
  try {
    await renameKnowledgeWikiGroup(selectedKnowledgeBaseId.value, groupName, name)
    await loadState()
    ElMessage.success('Wiki 主题已重命名')
  } catch (error) {
    reportActionError(error)
  }
}

const deleteWikiGroupItem = async (groupName: string, label: string, count: number) => {
  if (!await confirmManagedDelete(`删除主题“${label}”下的 ${count} 个 Wiki 后不可恢复；Graphify 生成的词条下次重新生成可能再次出现。`, '删除主题')) return
  try {
    await deleteKnowledgeWikiGroup(selectedKnowledgeBaseId.value, groupName)
    await loadState()
    ElMessage.success('Wiki 主题已删除')
  } catch (error) {
    reportActionError(error)
  }
}

const openBaseContextMenu = (event: MouseEvent, base: KnowledgeBase) => {
  event.preventDefault()
  const expanded = isBaseSubtreeFullyExpanded(base.id)
  openContextMenu(event, [
    { key: 'toggle-base', label: expanded ? '折叠目录' : '展开目录', icon: expanded ? 'fa-chevron-up' : 'fa-chevron-down', handler: () => toggleBaseSubtree(base) },
    { key: 'rename-base', label: '重命名知识库', icon: 'fa-pen', handler: () => renameBaseItem(base) },
    { key: 'delete-base', label: '删除知识库', icon: 'fa-trash', danger: true, handler: () => deleteBaseItem(base) },
  ])
}

const openRawFileContextMenu = (event: MouseEvent, rawId: string, baseId = selectedKnowledgeBaseId.value) => {
  event.preventDefault()
  activateBaseFromTree(baseId, 'raw')
  openContextMenu(event, [
    { key: 'rename-raw', label: '重命名文件', icon: 'fa-pen', handler: () => renameRawItem(rawId) },
    { key: 'delete-raw', label: '删除文件', icon: 'fa-trash', danger: true, handler: () => deleteRawItem(rawId) },
  ])
}

const openRawDirectoryContextMenu = (event: MouseEvent, path: string, baseId = selectedKnowledgeBaseId.value) => {
  event.preventDefault()
  activateBaseFromTree(baseId, 'raw')
  const expanded = isRawDirectorySubtreeExpanded(baseId, path)
  const pendingInDirectory = rawIdsInDirectory(path).filter(id => !compiledRawIds.value.has(id))
  const items: KnowledgeContextMenuItem[] = [
    { key: 'toggle-raw-directory', label: expanded ? '折叠目录' : '展开目录', icon: expanded ? 'fa-chevron-up' : 'fa-chevron-down', handler: () => toggleRawDirectorySubtree(baseId, path) },
    { key: 'rename-raw-directory', label: '重命名目录', icon: 'fa-pen', handler: () => renameRawDirectoryItem(path) },
    { key: 'delete-raw-directory', label: '删除目录', icon: 'fa-trash', danger: true, handler: () => deleteRawDirectoryItem(path) },
  ]
  if (pendingInDirectory.length) {
    items.splice(1, 0, {
      key: 'compile-raw-directory',
      label: `编译此目录为 Wiki（${pendingInDirectory.length}）`,
      icon: 'fa-wand-magic-sparkles',
      handler: () => compileRawIds(pendingInDirectory),
    })
  }
  openContextMenu(event, items)
}

const openWikiContextMenu = (event: MouseEvent, wiki: KnowledgeWikiItem, baseId = selectedKnowledgeBaseId.value) => {
  event.preventDefault()
  activateBaseFromTree(baseId, 'wiki')
  openContextMenu(event, [
    { key: 'rename-wiki', label: '重命名 Wiki', icon: 'fa-pen', handler: () => renameWikiItem(wiki) },
    { key: 'delete-wiki', label: '删除 Wiki', icon: 'fa-trash', danger: true, handler: () => deleteWikiItem(wiki) },
  ])
}

const openWikiGroupContextMenu = (event: MouseEvent, group: KnowledgeWikiGroup, baseId = selectedKnowledgeBaseId.value) => {
  event.preventDefault()
  activateBaseFromTree(baseId, 'wiki')
  const expanded = isWikiGroupExpanded(baseId, group.name)
  openContextMenu(event, [
    { key: 'toggle-wiki-group', label: expanded ? '折叠目录' : '展开目录', icon: expanded ? 'fa-chevron-up' : 'fa-chevron-down', handler: () => toggleWikiGroup(baseId, group.name) },
    { key: 'create-wiki-in-group', label: '新建文件', icon: 'fa-file-circle-plus', handler: () => openNewWiki(group.name) },
    { key: 'rename-wiki-group', label: '重命名主题', icon: 'fa-pen', handler: () => renameWikiGroupItem(group.name, group.label) },
    { key: 'delete-wiki-group', label: '删除主题', icon: 'fa-trash', danger: true, handler: () => deleteWikiGroupItem(group.name, group.label, group.items.length) },
  ])
}

const runContextMenuItem = async (item: KnowledgeContextMenuItem) => {
  closeContextMenu()
  await item.handler()
}
const createWikiDirectoryItem = async () => {
  const name = await promptManagedName('新建 Wiki 目录', '')
  if (!name) return
  try {
    await createKnowledgeWikiDirectory(selectedKnowledgeBaseId.value, name)
    await loadState()
    ElMessage.success('Wiki 目录已创建')
  } catch (error) {
    reportActionError(error)
  }
}

const openKnowledgeSectionContextMenu = (event: MouseEvent, base: KnowledgeBase, section: KnowledgeSection) => {
  event.preventDefault()
  const expanded = isSectionSubtreeFullyExpanded(base.id, section)
  activateBaseFromTree(base.id, section)
  clearKnowledgeLeafSelection()
  const toggleItem: KnowledgeContextMenuItem = {
    key: 'toggle-section',
    label: expanded ? '折叠目录' : '展开目录',
    icon: expanded ? 'fa-chevron-up' : 'fa-chevron-down',
    handler: () => toggleSectionSubtree(base, section),
  }
  if (section === 'raw') {
    const items: KnowledgeContextMenuItem[] = [
      toggleItem,
      { key: 'upload-raw-file', label: '上传文件', icon: 'fa-file-arrow-up', handler: chooseRawFile },
      { key: 'upload-raw-dir', label: '上传目录', icon: 'fa-folder-open', handler: chooseRawDirectory },
    ]
    if (pendingRawIds.value.length) {
      items.push({
        key: 'compile-all-pending-raw',
        label: `编译全部待编译 raw（${pendingRawIds.value.length}）`,
        icon: 'fa-wand-magic-sparkles',
        handler: () => compileRawIds(pendingRawIds.value),
      })
    }
    openContextMenu(event, items)
    return
  }
  openContextMenu(event, [
    toggleItem,
    { key: 'create-wiki-dir', label: '新建目录', icon: 'fa-folder-plus', handler: createWikiDirectoryItem },
    { key: 'create-wiki-file', label: '新建文件', icon: 'fa-file-circle-plus', handler: () => openNewWiki() },
  ])
}

const openKnowledgeBaseRoot = async () => {
  const base = selectedKnowledgeBase.value
  if (!base) return
  await selectKnowledgeSection(base, 'raw')
  clearKnowledgeLeafSelection()
}

const openKnowledgeSectionRoot = async () => {
  const base = selectedKnowledgeBase.value
  if (!base) return
  await selectKnowledgeSection(base, activeSection.value)
  clearKnowledgeLeafSelection()
}

onMounted(async () => {
  document.addEventListener('click', closeContextMenu)
  window.addEventListener('scroll', closeContextMenu, true)
  window.addEventListener('keydown', closeContextMenuOnKey)
  await loadKnowledgeBases()
  const first = knowledgeBases.value[0]
  if (first) {
    selectedKnowledgeBaseId.value = first.id
    await loadState()
  }
})

onBeforeUnmount(() => {
  document.removeEventListener('click', closeContextMenu)
  window.removeEventListener('scroll', closeContextMenu, true)
  window.removeEventListener('keydown', closeContextMenuOnKey)
  window.removeEventListener('mousemove', moveSidebarResize)
  window.removeEventListener('mouseup', stopSidebarResize)
  clearRawPreview()
})
</script>

<template>
  <div class="flex h-full min-h-0 flex-col bg-slate-50" :class="sidebarResizing ? 'cursor-col-resize select-none' : ''" data-testid="knowledge-management-page" @contextmenu="closeContextMenu">
    <div class="flex min-h-0 flex-1">
      <div v-if="sidebarCollapsed" class="relative flex w-8 shrink-0 flex-col items-stretch gap-1 border-r border-slate-200 bg-white pb-3 pt-8">
        <button type="button" class="absolute right-[-10px] top-1 z-30 flex h-5 w-5 cursor-pointer items-center justify-center rounded-full border border-slate-200 bg-white text-gray-400 shadow-sm transition-all duration-200 hover:border-slate-300 hover:text-gray-600" title="展开侧边栏" aria-label="展开侧边栏" data-testid="knowledge-expand-sidebar" @click="sidebarCollapsed = false"><i class="fa-solid fa-chevron-right text-[10px]" aria-hidden="true"></i></button>
        <button type="button" class="absolute right-[-22px] top-7 z-30 h-5 rounded-full border border-slate-200 bg-white px-1.5 text-[10px] font-medium text-slate-500 shadow-sm transition-colors hover:border-sky-300 hover:text-sky-700" :class="showPrinciples ? 'border-sky-300 text-sky-700' : ''" title="查看知识库原理" aria-label="知识库原理" data-testid="knowledge-principle-toggle-collapsed" @click="showPrinciples = true">原理</button>
      </div>
      <aside v-show="!sidebarCollapsed" class="relative flex shrink-0 flex-col border-r border-slate-200 bg-[#fafaf8] p-2.5" :style="{ width: `${sidebarWidth}px` }">
        <button type="button" class="absolute right-[-10px] top-1 z-30 flex h-5 w-5 cursor-pointer items-center justify-center rounded-full border border-slate-200 bg-white text-gray-400 shadow-sm transition-all duration-200 hover:border-slate-300 hover:text-gray-600" title="收起侧边栏" aria-label="收起侧边栏" data-testid="knowledge-toggle-sidebar" @click="sidebarCollapsed = true"><i class="fa-solid fa-chevron-left text-[10px]" aria-hidden="true"></i></button>
        <button type="button" class="absolute right-3 top-1 z-20 h-5 rounded-full border border-slate-200 bg-white px-2 text-[10px] font-medium text-slate-500 shadow-sm transition-colors hover:border-sky-300 hover:text-sky-700" :class="showPrinciples ? 'border-sky-300 text-sky-700' : ''" title="查看知识库原理" aria-label="知识库原理" data-testid="knowledge-principle-toggle" @click="showPrinciples = true">原理</button>
        <div class="flex items-center justify-center gap-1 px-1 pb-1.5 text-slate-400">
          <button type="button" class="flex h-6 w-6 items-center justify-center rounded hover:bg-slate-100 hover:text-slate-600" title="新建知识库" aria-label="新建知识库" data-testid="knowledge-create-base" @click="createBase"><FolderAdd class="h-[14px] w-[14px]" aria-hidden="true" /></button>
          <button type="button" class="flex h-6 w-6 items-center justify-center rounded hover:bg-slate-100 hover:text-slate-600" :title="sortByName ? '恢复默认排序' : '按名称排序'" :aria-label="sortByName ? '恢复默认排序' : '按名称排序'" data-testid="knowledge-toggle-sort" @click="toggleKnowledgeSort"><Sort class="h-[14px] w-[14px]" aria-hidden="true" /></button>
          <button type="button" class="flex h-6 w-6 items-center justify-center rounded hover:bg-slate-100 hover:text-slate-600" :title="isKnowledgeTreeFullyExpanded ? '全部折叠' : '全部展开'" :aria-label="isKnowledgeTreeFullyExpanded ? '全部折叠' : '全部展开'" data-testid="knowledge-toggle-all" @click="toggleKnowledgeTree"><svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m7 15 5 5 5-5" /><path d="m7 9 5-5 5 5" /></svg></button>
        </div>
        <nav class="flex min-h-0 flex-1 flex-col gap-0.5 overflow-auto" aria-label="知识库目录" @click="showPrinciples = false">
          <div v-for="base in displayedKnowledgeBases" :key="base.id" class="flex flex-col">
            <button
              type="button"
              class="flex min-w-0 items-center gap-1 rounded-md px-1 py-1 text-left text-[13px] text-slate-700 hover:bg-slate-100"
              :class="base.id === selectedKnowledgeBaseId ? 'font-medium text-slate-900' : ''"
              :aria-expanded="isBaseExpanded(base.id)"
              :data-testid="`knowledge-base-folder-${base.id}`"
              @click="toggleKnowledgeBase(base)"
              @mouseenter="openBaseDetailCard($event, base)"
              @mouseleave="closeDetailCard"
              @contextmenu.prevent.stop="openBaseContextMenu($event, base)"
            >
              <i class="fa-solid w-2.5 text-[9px] text-slate-400" :class="isBaseExpanded(base.id) ? 'fa-chevron-down' : 'fa-chevron-right'" aria-hidden="true"></i>
              <span class="truncate">{{ base.name }}</span>
              <span v-if="showRowCreators && base.created_by" class="ml-auto max-w-[72px] shrink-0 truncate text-[10px] font-normal text-slate-400" :title="`创建人：${base.created_by}`">{{ base.created_by }}</span>
            </button>
            <div v-if="isBaseExpanded(base.id)" class="ml-3 flex flex-col gap-0.5 border-l border-slate-200/70 pl-1.5">
              <template v-for="item in sections" :key="item.key">
                <button
                  type="button"
                  class="flex items-center gap-1.5 rounded-md px-1.5 py-1 text-left text-[12px] transition-colors"
                  :aria-expanded="item.key === 'raw' || item.key === 'wiki' ? isTreeSectionExpanded(base.id, item.key) : undefined"
                  :class="base.id === selectedKnowledgeBaseId && item.key === activeSection
                    ? 'bg-slate-200/50 font-medium text-slate-900'
                    : 'text-slate-600 hover:bg-slate-100'"
                  :aria-current="base.id === selectedKnowledgeBaseId && item.key === activeSection ? 'page' : undefined"
                  :data-testid="`knowledge-section-${base.id}-${item.key}`"
                  @click="handleKnowledgeSectionClick(base, item.key)"
                  @contextmenu.prevent.stop="openKnowledgeSectionContextMenu($event, base, item.key)"
                >
                  <i v-if="item.key === 'raw' || item.key === 'wiki'" class="fa-solid w-2.5 text-[9px] text-slate-400" :class="isTreeSectionExpanded(base.id, item.key) ? 'fa-chevron-down' : 'fa-chevron-right'" aria-hidden="true"></i>
                  <span>{{ item.label }}</span>
                  <span class="ml-auto text-[10px] text-slate-400">
                    {{ item.key === 'raw' ? (base.raw_count ?? 0) : (base.wiki_count ?? 0) }}
                  </span>
                </button>
                <div v-if="item.key === 'wiki' && isTreeSectionExpanded(base.id, 'wiki') && (wikiGroupsByBase[base.id] || []).length" class="ml-3 border-l border-slate-100 pl-1" data-testid="knowledge-wiki-tree">
                  <div v-for="group in wikiGroupsByBase[base.id] || []" :key="group.name" class="py-0.5">
                    <button type="button" class="flex w-full items-center gap-1 rounded px-1 py-0.5 text-left text-[12px] text-slate-600 hover:bg-slate-100 hover:text-slate-800" :data-testid="`knowledge-wiki-group-${group.name}`" :aria-expanded="isWikiGroupExpanded(base.id, group.name)" :title="group.summary ? `主题聚类：${group.summary}` : group.name" @click="toggleWikiGroup(base.id, group.name)" @mouseenter="openWikiGroupDetailCard($event, base, group)" @mouseleave="closeDetailCard" @contextmenu.prevent.stop="openWikiGroupContextMenu($event, group, base.id)">
                      <i class="fa-solid w-2.5 text-[9px] text-slate-400" :class="isWikiGroupExpanded(base.id, group.name) ? 'fa-chevron-down' : 'fa-chevron-right'" aria-hidden="true"></i>
                      <span class="font-medium">{{ group.label }}</span>
                      <span class="ml-1 text-[10px] text-slate-400">{{ group.items.length }}</span>
                      <span v-if="showRowCreators && group.createdBy" class="ml-auto max-w-[72px] shrink-0 truncate text-[10px] font-normal text-slate-400" :title="`创建人：${group.createdBy}`">{{ group.createdBy }}</span>
                    </button>
                    <div v-if="isWikiGroupExpanded(base.id, group.name)" class="ml-2 flex flex-col gap-0.5 border-l border-slate-100 pl-1">
                      <button
                        v-for="wiki in group.items"
                        :key="wiki.id"
                        type="button"
                        class="flex min-w-0 items-center gap-1 rounded px-1.5 py-1 text-left text-[12px] transition-colors"
                        :class="base.id === selectedKnowledgeBaseId && wiki.id === selectedWikiId && activeSection === 'wiki' ? 'bg-slate-200/50 font-medium text-slate-900' : 'text-slate-600 hover:bg-slate-100'"
                        :data-testid="`knowledge-wiki-node-${wiki.id}`"
                        :title="wiki.title"
                        @click="showWikiItem(wiki, base.id)"
                        @mouseenter="openWikiDetailCard($event, wiki)"
                        @mouseleave="closeDetailCard"
                        @contextmenu.prevent.stop="openWikiContextMenu($event, wiki, base.id)"
                      >
                        <span class="truncate">{{ wikiDisplayTitle(wiki) }}</span>
                        <span v-if="wiki.has_pending_update" class="ml-1 shrink-0 text-[10px] text-amber-500" title="有新生成版本">●</span>
                        <span v-if="showRowCreators && wiki.created_by" class="ml-auto max-w-[64px] shrink-0 truncate text-[10px] font-normal text-slate-400" :title="`创建人：${wiki.created_by}`">{{ wiki.created_by }}</span>
                      </button>
                    </div>
                  </div>
                </div>
                <div v-if="item.key === 'raw' && isTreeSectionExpanded(base.id, 'raw') && stateForBase(base.id).raw.length" class="ml-3 border-l border-slate-100 pl-1" data-testid="knowledge-raw-tree">
                  <div
                    v-for="row in rawTreeRowsByBase[base.id] || []"
                    :key="row.key"
                    class="flex items-center"
                    :style="{ paddingLeft: `${row.depth * 10}px` }"
                  >
                    <button
                      v-if="row.folder"
                      type="button"
                      class="flex min-w-0 flex-1 items-center gap-1 rounded px-1 py-0.5 text-left text-[12px] text-slate-600 hover:bg-slate-100"
                      :data-testid="`knowledge-raw-folder-${row.path}`"
                      @click="toggleRawFolder(base.id, row.key.slice(4))"
                      @mouseenter="openRawRowDetailCard($event, base, row)"
                      @mouseleave="closeDetailCard"
                      @contextmenu.prevent.stop="row.path && openRawDirectoryContextMenu($event, row.path, base.id)"
                    >
                      <i class="fa-solid w-2.5 text-[9px] text-slate-400" :class="expandedRawDirs.includes(rawDirKey(base.id, row.key.slice(4))) ? 'fa-chevron-down' : 'fa-chevron-right'" aria-hidden="true"></i>
                      <span class="truncate">{{ row.name }}</span>
                      <span v-if="showRowCreators && row.creator" class="ml-auto max-w-[72px] shrink-0 truncate text-[10px] text-slate-400" :title="`创建人：${row.creator}`">{{ row.creator }}</span>
                    </button>
                    <button
                      v-else
                      type="button"
                      class="flex min-w-0 flex-1 items-center gap-1 rounded px-1.5 py-0.5 text-left text-[12px]"
                      :class="base.id === selectedKnowledgeBaseId && row.rawId === selectedRawId ? 'bg-slate-200/50 font-medium text-slate-900' : 'text-slate-600 hover:bg-slate-100'"
                      :data-testid="`knowledge-raw-node-${row.rawId}`"
                      @click="row.rawId && showRawItem(row.rawId, base.id)"
                      @mouseenter="openRawRowDetailCard($event, base, row)"
                      @mouseleave="closeDetailCard"
                      @contextmenu.prevent.stop="row.rawId && openRawFileContextMenu($event, row.rawId, base.id)"
                    >
                      <span class="mr-1 inline-block h-1 w-1 shrink-0 rounded-full bg-slate-300"></span>
                      <span class="truncate">{{ row.name }}</span>
                      <span v-if="showRowCreators && row.creator" class="ml-auto max-w-[64px] shrink-0 truncate text-[10px] text-slate-400" :title="`创建人：${row.creator}`">{{ row.creator }}</span>
                    </button>
                  </div>
                </div>
              </template>
            </div>
          </div>
          <div v-if="!knowledgeBases.length" class="px-2 py-3 text-[11px] leading-5 text-slate-400">还没有知识库，先输入名称创建一个。</div>
        </nav>
        <div class="mt-auto border-t border-slate-100 px-2 pt-3 text-[10px] leading-4 text-slate-400">
          wiki/*.md 是权威层；图谱由引用与双链派生。
        </div>
      </aside>

      <div
        v-show="!sidebarCollapsed"
        role="separator"
        aria-orientation="vertical"
        aria-label="调整知识库侧边栏宽度"
        tabindex="0"
        class="group relative z-30 flex w-2 shrink-0 cursor-col-resize touch-none items-center justify-center transition-colors duration-150 hover:bg-blue-50"
        :class="sidebarResizing ? 'bg-blue-50' : ''"
        data-testid="knowledge-sidebar-resizer"
        title="左右拖动调整侧边栏宽度；双击恢复默认"
        @mousedown="startSidebarResize"
        @dblclick="resetSidebarWidth"
      >
        <div
          class="h-8 w-[3px] rounded-sm bg-black/[0.15] transition-all duration-150 group-hover:h-12 group-hover:bg-[#1677FF]"
          :class="{ 'h-12 !bg-[#1677FF]': sidebarResizing }"
          aria-hidden="true"
        ></div>
      </div>

      <main class="flex min-w-0 flex-1 flex-col overflow-auto px-4 pb-4 pt-2">
        <div v-if="showPrinciples" class="mx-auto flex min-h-0 w-full max-w-[1600px] flex-1 flex-col">
          <KnowledgeMethodFlow @back="showPrinciples = false" />
        </div>
        <div v-else class="mx-auto flex min-h-0 w-full max-w-[1600px] flex-1 flex-col">
          <div v-if="!selectedKnowledgeBaseId" class="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-14 text-center">
            <div class="text-sm font-medium text-slate-600">还没有知识库</div>
            <div class="mt-1 text-[12px] text-slate-400">输入知识库名称，创建一个独立的知识库后开始管理原始材料。</div>
            <button type="button" class="mt-4 rounded-lg bg-sky-600 px-3 py-1.5 text-[12px] font-medium text-white hover:bg-sky-700" @click="createBase">新建知识库</button>
          </div>
          <template v-else>
          <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
            <div class="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-0.5">
              <nav class="flex min-w-0 max-w-full items-center gap-1.5 text-[12px] font-semibold" aria-label="面包屑导航">
                <span class="shrink-0 text-slate-400">知识库</span>
                <span class="shrink-0 text-slate-300" aria-hidden="true">/</span>
                <button type="button" class="min-w-0 truncate text-slate-500 hover:text-sky-700" :title="selectedKnowledgeBase?.name" @click="openKnowledgeBaseRoot">{{ selectedKnowledgeBase?.name || '未命名知识库' }}</button>
                <span class="shrink-0 text-slate-300" aria-hidden="true">/</span>
                <button type="button" class="shrink-0 text-slate-500 hover:text-sky-700" :aria-current="breadcrumbLeaf ? undefined : 'page'" @click="openKnowledgeSectionRoot">{{ activeItem.label }}</button>
                <template v-for="(directory, index) in breadcrumbDirectories" :key="`${directory}-${index}`">
                  <span class="shrink-0 text-slate-300" aria-hidden="true">/</span>
                  <button type="button" class="min-w-0 truncate text-slate-500 hover:text-sky-700" @click="openKnowledgeSectionRoot">{{ directory }}</button>
                </template>
                <template v-if="breadcrumbLeaf">
                  <span class="shrink-0 text-slate-300" aria-hidden="true">/</span>
                  <span class="min-w-0 truncate text-slate-800" aria-current="page" :title="breadcrumbLeaf">{{ breadcrumbLeaf }}</span>
                </template>
              </nav>
              <p v-if="showSectionDescription" class="min-w-0 flex-1 truncate text-[11px] text-slate-400" :title="activeItem.description">{{ activeItem.description }}</p>
            </div>
            <template v-if="activeSection === 'wiki'">
              <div v-if="selectedWiki && !showWikiEditor" class="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
                <span
                  class="rounded px-1.5 py-0.5 text-[10px]"
                  :class="selectedWiki.status === 'reviewed' ? 'bg-emerald-50 text-emerald-600' : 'bg-amber-50 text-amber-600'"
                  :title="selectedWiki.id"
                >{{ selectedWiki.status === 'reviewed' ? '已审核' : '草稿' }}</span>
                <span v-if="selectedWiki.has_pending_update" class="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-600">有新生成版本</span>
                <span v-if="selectedWiki.manually_edited" class="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">已人工修改</span>
                <button v-if="selectedWiki.has_pending_update" type="button" class="rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-[12px] font-medium text-amber-700 hover:border-amber-300 disabled:opacity-50" :disabled="applyingWikiId === selectedWiki.id" data-testid="knowledge-apply-generated-wiki" @click="applyWikiGeneratedUpdate(selectedWiki)">
                  {{ applyingWikiId === selectedWiki.id ? '应用中…' : '应用生成更新' }}
                </button>
                <button type="button" class="shrink-0 rounded-lg border border-sky-200 px-3 py-1.5 text-[12px] text-sky-700 hover:border-sky-300" data-testid="knowledge-wiki-edit" @click="editWiki(selectedWiki)">修改</button>
              </div>
            </template>
          </div>

          <details v-if="generatingWiki || generatingLogs" :open="generationLogOpen" class="mt-2 overflow-hidden rounded-xl border border-slate-700 bg-slate-900 text-slate-100" data-testid="knowledge-generation-logs" @toggle="handleGenerationLogToggle">
            <summary class="flex cursor-pointer items-center justify-between gap-2 px-3 py-1.5 text-[11px] font-medium text-slate-300 hover:bg-slate-800/70">
              <span>Graphify 输出日志</span>
              <span class="text-[10px] text-slate-400">{{ generatingWiki ? `${generatingStage || '生成中'} · ${generatingSeconds}s` : '已结束' }}</span>
            </summary>
            <pre class="max-h-40 overflow-auto whitespace-pre-wrap break-all border-t border-slate-700/70 px-3 py-2 font-mono text-[10px] leading-4 text-slate-300">{{ generatingLogs || '等待 Graphify 输出…' }}</pre>
          </details>

          <div v-if="loadError" class="mt-4 flex items-center justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-[12px] text-rose-700">
            <span>{{ loadError }}</span>
            <button type="button" class="shrink-0 text-[11px] underline hover:text-rose-900" :disabled="loading" @click="loadState">{{ loading ? '重试中…' : '重试' }}</button>
          </div>

          <template v-if="activeSection === 'raw'">
            <div class="flex shrink-0 items-center gap-2">
                <input
                  ref="rawFileInputRef"
                  type="file"
                  multiple
                  class="hidden"
                  aria-label="上传原始资料文件"
                  :accept="RAW_IMPORT_ACCEPT"
                  data-testid="knowledge-raw-file-input"
                  @change="uploadRawFiles"
                />
                <input
                  ref="rawDirectoryInputRef"
                  type="file"
                  multiple
                  webkitdirectory
                  class="hidden"
                  aria-label="上传原始资料目录"
                  data-testid="knowledge-raw-directory-input"
                  @change="uploadRawFiles($event, true)"
                />
                <button v-if="pendingRawIds.length || batchCompiling" type="button" class="ml-auto rounded-md border border-sky-200 bg-white px-2.5 py-1 text-[11px] font-medium text-sky-700 hover:border-sky-300 disabled:opacity-50" :disabled="batchCompiling || Boolean(compilingRawId)" data-testid="knowledge-batch-compile-raw" @click="compileRawIds(pendingRawIds)">
                  {{ batchCompiling ? `批量编译中 ${batchCompileDone}/${batchCompileTotal}` : `批量编译未生成 Wiki（${pendingRawIds.length}）` }}
                </button>
            </div>

            <div v-if="batchCompiling || batchCompileMessage" class="mt-2 flex items-start gap-2 rounded-xl border border-sky-100 bg-sky-50/70 px-3 py-2 text-[11px] text-sky-800" data-testid="knowledge-batch-compile-status" role="status" aria-live="polite">
              <i v-if="batchCompiling" class="fa-solid fa-spinner fa-spin mt-0.5" aria-hidden="true"></i>
              <span class="min-w-0 flex-1 break-words">{{ batchCompiling ? `正在批量编译 Wiki：${Math.min(batchCompileDone + 1, batchCompileTotal)} / ${batchCompileTotal} · ${batchCompileCurrent}` : batchCompileMessage }}</span>
              <button v-if="!batchCompiling" type="button" class="shrink-0 text-[10px] text-sky-600 underline hover:text-sky-800" @click="batchCompileMessage = ''">关闭</button>
            </div>

            <div class="mt-2 flex min-h-0 flex-1 flex-col" data-testid="knowledge-raw-content">
              <KnowledgeNodeDetail v-if="nodeDetailNode" :node="nodeDetailNode" :wiki="nodeDetailWiki" :raw="nodeDetailRaw" :nodes="nodeDetailGraphData.nodes" :edges="nodeDetailGraphData.edges" :focus-depth="GRAPH_FOCUS_DEPTH" :view-type="nodeDetailViewType" :option="nodeDetailGraphOption" :has-graph="nodeDetailGraphHasData" :graph-node-count="nodeDetailGraphNodeCount" :graph-edge-count="nodeDetailGraphEdgeCount" :flow-loading="extractingFlow" :views="nodeDetailViews" :active-view-id="nodeDetailActiveViewId" :generating-view="generatingView" @update:active-view-id="nodeDetailViewId = $event" @generate-view="generateViewForSelectedWiki" @extract-flow="extractFlowRelations" @select-node="openGraphNode" @close="closeNodeDetail" @open-full="openNodeFullDetail" />
              <section v-else-if="selectedRaw" class="rounded-xl border border-slate-200 bg-white p-4" data-testid="knowledge-raw-detail">
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0">
                    <div class="flex flex-wrap items-center gap-2 text-[10px] text-slate-400">
                      <span class="rounded bg-slate-100 px-1.5 py-0.5">{{ selectedRaw.source_type }}</span>
                      <span v-if="selectedRaw.file_size">{{ formatFileSize(selectedRaw.file_size) }}</span>
                      <span>{{ selectedRaw.created_at.replace('T', ' ').slice(0, 19) }}</span>
                    </div>
                  </div>
                  <div class="flex shrink-0 items-center gap-2">
                    <button type="button" class="rounded-lg border border-sky-200 bg-white px-2.5 py-1 text-[11px] font-medium text-sky-700 hover:border-sky-300 disabled:opacity-50" :disabled="Boolean(compilingRawId)" :title="compilingRawId === selectedRaw.id ? '正在用 LLM 编译 Wiki' : '将这份原始资料编译为 Wiki 草稿'" data-testid="knowledge-compile-wiki" @click="compileSelectedRaw">{{ compilingRawId === selectedRaw.id ? 'LLM 编译中…' : '编译为 Wiki' }}</button>
                  </div>
                </div>
                <a v-if="safeUrl(selectedRaw.source_url)" :href="safeUrl(selectedRaw.source_url)" target="_blank" rel="noopener noreferrer" class="mt-2 block truncate text-[11px] text-sky-600 hover:underline">{{ selectedRaw.source_url }}</a>
                <div class="mt-4" data-testid="knowledge-raw-preview">
                  <div v-if="rawPreview.kind === 'loading'" class="rounded-lg bg-slate-50 px-3 py-8 text-center text-[12px] text-slate-400">正在读取原文…</div>
                  <MarkdownFilePreview v-else-if="rawPreview.kind === 'markdown'" :content="rawPreview.text || ''" />
                  <pre v-else-if="rawPreview.kind === 'text'" class="max-h-[70vh] overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-[12px] leading-6 text-slate-600" data-testid="knowledge-raw-text">{{ rawPreview.text }}</pre>
                  <img v-else-if="rawPreview.kind === 'image'" :src="rawPreview.url" :alt="selectedRaw.title" class="max-h-[70vh] max-w-full rounded-lg border border-slate-200" />
                  <iframe v-else-if="rawPreview.kind === 'pdf'" :src="rawPreview.url" class="h-[70vh] w-full rounded-lg border border-slate-200" title="原始资料 PDF 预览"></iframe>
                  <OfficePreviewFrame v-else-if="rawPreview.kind === 'office'" data-testid="knowledge-raw-office-preview" class="h-[70vh]" :html="rawPreview.html || ''" :file-path="rawPreview.filePath || ''" :file-name="rawPreview.fileName || ''" :annotations-enabled="false" :hide-document-title="true" />
                  <div v-else-if="rawPreview.kind === 'binary'" class="rounded-lg border border-dashed border-slate-200 bg-slate-50 p-4 text-[12px] text-slate-500">
                    <div>{{ rawPreview.message }}</div>
                    <a v-if="rawPreview.url" :href="rawPreview.url" :download="selectedRaw.filename || selectedRaw.title" class="mt-2 inline-block text-sky-600 hover:underline">下载原文件</a>
                  </div>
                  <div v-else-if="rawPreview.kind === 'error'" class="rounded-lg bg-rose-50 p-4 text-[12px] text-rose-600">{{ rawPreview.message }}</div>
                  <div v-else class="rounded-lg bg-slate-50 p-4 text-[12px] text-slate-400">选择文件后在这里查看原文。</div>
                  <div v-if="rawPreview.truncated" class="mt-1 text-[10px] text-amber-600">{{ rawPreview.kind === 'office' ? '文档较大，预览内容已截断。' : '原文较大，仅显示前 512KB 内容。' }}</div>
                </div>
              </section>
              <KnowledgeGraphDirectory v-else class="min-h-0 flex-1" :nodes="focusedGraph.nodes" :edges="focusedGraph.edges" :focus-label="graphFocusLabel" scope="原始资料" @select="openGraphNode" @clear-focus="clearKnowledgeLeafSelection">
                <template #empty-action>
                  <div v-if="!state.raw.length" class="mt-3 flex flex-wrap items-center justify-center gap-2">
                    <button type="button" class="rounded-lg bg-sky-600 px-3 py-1.5 text-[12px] font-medium text-white hover:bg-sky-700 disabled:opacity-50" :disabled="uploadingRaw" :title="uploadingRaw ? '正在导入原始材料' : '支持一次选择多个文件'" data-testid="knowledge-import-raw" @click="chooseRawFile">{{ uploadingRaw ? '上传中…' : '导入文件' }}</button>
                    <button type="button" class="rounded-lg border border-sky-200 bg-sky-50 px-3 py-1.5 text-[12px] font-medium text-sky-700 hover:border-sky-300 hover:bg-sky-100 disabled:opacity-50" :disabled="uploadingRaw" :title="uploadingRaw ? '正在导入原始材料' : '导入整个目录，保留相对路径'" data-testid="knowledge-import-raw-directory" @click="chooseRawDirectory">导入目录</button>
                  </div>
                </template>
              </KnowledgeGraphDirectory>
            </div>
          </template>

          <template v-else-if="activeSection === 'wiki'">
            <KnowledgeNodeDetail v-if="nodeDetailNode" :node="nodeDetailNode" :wiki="nodeDetailWiki" :raw="nodeDetailRaw" :nodes="nodeDetailGraphData.nodes" :edges="nodeDetailGraphData.edges" :focus-depth="GRAPH_FOCUS_DEPTH" :view-type="nodeDetailViewType" :option="nodeDetailGraphOption" :has-graph="nodeDetailGraphHasData" :graph-node-count="nodeDetailGraphNodeCount" :graph-edge-count="nodeDetailGraphEdgeCount" :flow-loading="extractingFlow" :views="nodeDetailViews" :active-view-id="nodeDetailActiveViewId" :generating-view="generatingView" @update:active-view-id="nodeDetailViewId = $event" @generate-view="generateViewForSelectedWiki" @extract-flow="extractFlowRelations" @select-node="openGraphNode" @close="closeNodeDetail" @open-full="openNodeFullDetail" />
            <div v-else class="mt-2 flex min-h-0 flex-1 flex-col" data-testid="knowledge-wiki-browser">

              <section class="flex min-h-0 min-w-0 flex-1 flex-col" :class="showWikiEditor ? 'rounded-xl border border-slate-200 bg-white p-4' : ''" data-testid="knowledge-wiki-detail">
                <form v-if="showWikiEditor" class="flex min-h-0 flex-1 flex-col" data-testid="knowledge-wiki-form" @submit.prevent="saveWiki('draft')">
                  <div class="flex items-center justify-between gap-2">
                    <span class="text-[11px] font-semibold text-slate-500">修改模式</span>
                    <button type="button" class="text-[11px] text-slate-400 hover:text-slate-600" data-testid="knowledge-cancel-wiki-edit" @click="resetWikiEditor">取消，返回查看</button>
                  </div>
                  <div v-if="!editingWikiId && wikiForm.group" class="mt-2 text-[11px] text-slate-400">所属目录：{{ wikiGroupLabel(wikiForm.group) }}</div>
                  <label class="mt-2 flex items-center gap-2 text-[11px] text-slate-500">
                    <span class="shrink-0">图谱类型</span>
                    <select v-model="wikiForm.view_type" class="rounded border border-slate-200 bg-white px-2 py-1 text-[11px] text-slate-600 outline-none focus:border-sky-300" aria-label="Wiki 图谱类型" data-testid="knowledge-wiki-view-type">
                      <option value="knowledge">知识图谱</option>
                      <option value="flow">流程图</option>
                      <option value="mindmap">脑图</option>
                    </select>
                  </label>
                  <input v-if="!editingWikiId" v-model="wikiForm.title" class="mt-2 min-w-0 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm font-medium outline-none focus:border-sky-300" placeholder="Wiki 标题，必填" aria-label="Wiki 标题" />
                  <textarea v-model="wikiForm.content" rows="16" class="mt-3 min-h-[320px] w-full flex-1 resize-y rounded-lg border border-slate-200 px-3 py-2 text-sm leading-6 outline-none focus:border-sky-300" placeholder="Wiki 正文，可用 [[另一个 Wiki 标题]] 建立关联" aria-label="Wiki 正文"></textarea>
                  <div class="mt-3">
                    <div class="text-[11px] font-medium text-slate-500">引用 raw 来源</div>
                    <div v-if="state.raw.length" class="mt-2 flex flex-wrap gap-2">
                      <label v-for="source in state.raw" :key="source.id" class="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-600">
                        <input v-model="wikiForm.source_ids" type="checkbox" :value="source.id" />
                        <span class="truncate">{{ source.title }}</span>
                      </label>
                    </div>
                    <div v-else class="mt-1 text-[11px] text-slate-400">还没有 raw 资料，可以先创建 Wiki 草稿。</div>
                  </div>
                  <div class="mt-3 flex items-center justify-end gap-2">
                    <button type="submit" class="rounded-lg border border-slate-200 px-3 py-1.5 text-[12px] text-slate-600 hover:border-sky-300" :disabled="savingWiki">
                      {{ savingWiki ? '保存中…' : '保存草稿' }}
                    </button>
                    <button type="button" class="rounded-lg bg-sky-600 px-3 py-1.5 text-[12px] font-medium text-white hover:bg-sky-700 disabled:opacity-50" :disabled="savingWiki" data-testid="knowledge-save-reviewed" @click="saveWiki('reviewed')">
                      保存并审核通过
                    </button>
                  </div>
                </form>

                <template v-else-if="selectedWiki">
                  <KnowledgeNoteSpread>
                    <template #left>
                      <div class="min-h-0 flex-1 overflow-auto p-4" data-testid="knowledge-wiki-view" @click="handleWikiMarkdownClick">
                      <MarkdownFilePreview :content="linkifiedWikiContent" />
                      <div v-if="sourceTitles(selectedWiki).length" class="mt-2 flex flex-wrap gap-1 text-[10px] text-slate-400">
                        <span v-for="title in sourceTitles(selectedWiki)" :key="title" class="rounded bg-slate-50 px-1.5 py-0.5">{{ title }}</span>
                      </div>
                      <div v-if="selectedWikiRelations.outgoing.length || selectedWikiRelations.incoming.length" class="mt-4 border-t border-slate-100 pt-3 text-[11px]" data-testid="knowledge-wiki-relations">
                        <div v-if="selectedWikiRelations.outgoing.length" class="flex flex-wrap items-center gap-1.5">
                          <span class="font-medium text-slate-500">关联 Wiki</span>
                          <button v-for="wiki in selectedWikiRelations.outgoing" :key="`out-${wiki.id}`" type="button" class="rounded-md bg-sky-50 px-2 py-0.5 text-sky-700 hover:bg-sky-100" @click="showWikiItem(wiki)">{{ wiki.title }}</button>
                        </div>
                        <div v-if="selectedWikiRelations.incoming.length" class="mt-2 flex flex-wrap items-center gap-1.5">
                          <span class="font-medium text-slate-500">反向链接</span>
                          <button v-for="wiki in selectedWikiRelations.incoming" :key="`in-${wiki.id}`" type="button" class="rounded-md bg-slate-100 px-2 py-0.5 text-slate-600 hover:bg-slate-200" @click="showWikiItem(wiki)">{{ wiki.title }}</button>
                        </div>
                      </div>
                      </div>
                    </template>
                    <template #right>
                      <KnowledgeViewPane
                        class="min-h-0 min-w-0 overflow-hidden"
                        data-testid="knowledge-wiki-view-graph"
                        :view-type="nodeDetailViewType"
                        :views="nodeDetailViews"
                        :active-view-id="nodeDetailActiveViewId"
                        :generating-view="generatingView"
                        :show-views="true"
                        :nodes="nodeDetailGraphData.nodes"
                        :edges="nodeDetailGraphData.edges"
                        :option="nodeDetailGraphOption"
                        :has-graph="nodeDetailGraphHasData"
                        :graph-node-count="nodeDetailGraphNodeCount"
                        :graph-edge-count="nodeDetailGraphEdgeCount"
                        :flow-loading="extractingFlow"
                        @update:active-view-id="nodeDetailViewId = $event"
                        @generate-view="generateViewForSelectedWiki"
                        @extract-flow="extractFlowRelations"
                          @select-node="openGraphNode"
                      />
                    </template>
                  </KnowledgeNoteSpread>
                </template>
                <KnowledgeGraphDirectory v-else class="min-h-0 flex-1" :nodes="focusedGraph.nodes" :edges="focusedGraph.edges" :focus-label="graphFocusLabel" scope="Wiki 知识" @select="openGraphNode" @clear-focus="clearKnowledgeLeafSelection" />
              </section>
            </div>
          </template>

          </template>
        </div>
      </main>
    </div>
    <Teleport to="body">
      <div
        v-if="contextMenu.visible"
        class="fixed z-[var(--z-floating-tip)] w-56 rounded-lg border border-slate-200 bg-white py-1.5 shadow-[0_8px_20px_rgba(0,0,0,0.14)]"
        :style="{ left: `${contextMenu.x}px`, top: `${contextMenu.y}px` }"
        data-testid="knowledge-context-menu"
        @contextmenu.prevent
      >
        <button
          v-for="item in contextMenu.items"
          :key="item.key"
          type="button"
          class="flex h-9 w-full cursor-pointer items-center gap-2.5 border-0 bg-transparent px-3.5 text-left text-[13px] transition-colors"
          :class="item.danger ? 'text-red-600 hover:bg-red-50' : 'text-slate-700 hover:bg-slate-100'"
          @click="runContextMenuItem(item)"
        >
          <i :class="['fa-solid text-[11px]', item.icon]" aria-hidden="true"></i>
          <span>{{ item.label }}</span>
        </button>
      </div>
      <div
        v-if="detailCard.visible"
        role="dialog"
        aria-label="节点详情"
        class="pointer-events-none fixed z-[var(--z-floating-tip)] max-h-[70vh] w-72 overflow-auto rounded-xl border border-slate-200 bg-white p-3 shadow-[0_8px_24px_rgba(0,0,0,0.14)]"
        :style="{ left: `${detailCard.x}px`, top: `${detailCard.y}px` }"
        data-testid="knowledge-detail-card"
        @click.stop
      >
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0">
            <div class="truncate text-[12px] font-semibold text-slate-700" :title="detailCard.title">{{ detailCard.title }}</div>
            <div class="mt-0.5 text-[10px] text-slate-400">{{ detailCard.kind }}</div>
          </div>
        </div>
        <dl class="mt-2.5 space-y-1.5 border-t border-slate-100 pt-2.5">
          <div v-for="field in detailCard.fields" :key="field.label" class="flex items-start justify-between gap-3 text-[11px]">
            <dt class="shrink-0 text-slate-400">{{ field.label }}</dt>
            <dd class="min-w-0 truncate text-right text-slate-600" :title="field.value">{{ field.value }}</dd>
          </div>
        </dl>
      </div>
    </Teleport>
  </div>
</template>
