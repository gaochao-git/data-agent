<script setup lang="ts">
/**
 * 本体对象类型关系图：节点=对象类型，边=关系类型。
 * G6 只负责布局、视口和交互，数据与对象详情仍走平台管理端接口。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type PropType } from 'vue'
import {
  Graph,
  NodeEvent,
  type EdgeData,
  type GraphData,
  type IElementEvent,
  type LayoutOptions,
  type NodeData
} from '@antv/g6'
import { getAdminOntologyObjectType, getAdminOntologyObjectTypes, getAdminOntologyRelationTypes } from '../../api'
import type {
  OntologyObjectTypeItem,
  OntologyObjectTypeStatus,
  OntologyRelationTypeItem
} from '../../types'
import { ONTOLOGY_STATUS_META } from './ontologyMeta'
import {
  buildOntologySchemaGraphModel,
  relationSideLabels,
  type OntologySchemaEdgeMeta,
  type OntologySchemaNodeMeta
} from './ontologySchemaGraphData'
import OntologyGraphEchartsCanvas from './OntologyGraphEchartsCanvas.vue'

const props = defineProps({
  ontologyId: { type: Number, default: undefined },
  ontologyLabel: { type: String, default: '' },
  graphEngine: { type: String as PropType<GraphEngine>, default: 'g6' },
  agentPanelVisible: { type: Boolean, default: false },
  // 外部数据源（如会话工作区里的 .ttl 预览）：传入后不再请求本体管理接口，
  // 节点详情直接从传入数据读取，保持与后台本体图谱同一套渲染与交互。
  objects: { type: Array as PropType<OntologyObjectTypeItem[]>, default: null },
  relations: { type: Array as PropType<OntologyRelationTypeItem[]>, default: null }
})

const emit = defineEmits<{
  select: [objectTypeName: string]
  close: []
  'toggle-agent': []
}>()

const loading = ref(false)
const layouting = ref(false)
const error = ref('')
const objects = ref<OntologyObjectTypeItem[]>([])
const relations = ref<OntologyRelationTypeItem[]>([])
const selectedName = ref('')
const selectedDetail = ref<OntologyObjectTypeItem | null>(null)
const selectedLoading = ref(false)
const selectedError = ref('')
const panelCollapsed = ref(false)
const graphContainerRef = ref<HTMLElement | null>(null)
const zoomPercent = ref(100)
const isFullscreen = ref(false)

interface OntologyGraphCanvasExposed {
  relayout: () => void
  resetView: () => void
  zoomIn: () => void
  zoomOut: () => void
  focusNode: (name: string) => void
}

type GraphEngine = 'g6' | 'echarts'

// 对比期开关：由渲染方传入，默认保持 G6。
const useEchartsGraph = computed(() => props.graphEngine === 'echarts')
const echartsCanvasRef = ref<OntologyGraphCanvasExposed | null>(null)

let graph: Graph | null = null
let resizeObserver: ResizeObserver | null = null
let resizeFrame = 0
let fullscreenFrame = 0
let loadSequence = 0

const graphModel = computed(() => buildOntologySchemaGraphModel(objects.value, relations.value))
const zoomOutDisabled = computed(() => zoomPercent.value <= 20)
const zoomInDisabled = computed(() => zoomPercent.value >= 220)

const NODE_STATUS_STYLE: Record<
  OntologyObjectTypeStatus,
  { fill: string; focusFill: string; stroke: string; focusStroke: string }
> = {
  certified: {
    fill: '#ffffff',
    focusFill: '#eef6ff',
    stroke: '#9db4ce',
    focusStroke: '#4f7cac'
  },
  experimental: {
    fill: '#fffdf7',
    focusFill: '#fff7e6',
    stroke: '#d6a442',
    focusStroke: '#c27a18'
  },
  draft: {
    fill: '#fbfdff',
    focusFill: '#f1f5f9',
    stroke: '#9aa9ba',
    focusStroke: '#64748b'
  },
  deprecated: {
    fill: '#f8fafc',
    focusFill: '#f1f5f9',
    stroke: '#cbd5e1',
    focusStroke: '#94a3b8'
  }
}

const nodeMetaOf = (datum: NodeData) => datum.data as unknown as OntologySchemaNodeMeta
const nodeIsFocus = (meta: OntologySchemaNodeMeta) =>
  meta.objectTypeName === graphModel.value.focusNodeId

const textPixelWidth = (text: string, wideCharWidth: number, narrowCharWidth: number) =>
  Array.from(text).reduce(
    (width, character) =>
      width + (character.charCodeAt(0) > 255 ? wideCharWidth : narrowCharWidth),
    0
  )

const nodeSizeFor = (meta: OntologySchemaNodeMeta): [number, number] => {
  const focus = nodeIsFocus(meta)
  const minWidth = focus ? 190 : meta.degree >= 3 ? 170 : meta.degree >= 1 ? 150 : 136
  const height = focus ? 62 : meta.degree >= 3 ? 56 : meta.degree >= 1 ? 50 : 46
  const contentWidth = textPixelWidth(meta.displayName, 12, 6.5) + 34
  return [Math.min(220, Math.max(minWidth, contentWidth)), height]
}

const selectedRelations = computed(() => {
  if (!selectedName.value) return []
  const displayNameByType = new Map(
    objects.value.map(object => [
      object.object_type_name,
      (object.display_name || object.object_type_name).trim()
    ])
  )
  return relations.value
    .filter(
      relation =>
        relation.from_object_type_name === selectedName.value ||
        relation.to_object_type_name === selectedName.value
    )
    .map(relation => {
      const outgoing = relation.from_object_type_name === selectedName.value
      const fromDisplayName =
        displayNameByType.get(relation.from_object_type_name || '') || relation.from_object_type_name || ''
      const toDisplayName =
        displayNameByType.get(relation.to_object_type_name || '') || relation.to_object_type_name || ''
      const sideLabels = relationSideLabels(relation, fromDisplayName, toDisplayName)
      return {
        name: relation.relation_type_name,
        label: outgoing ? sideLabels.fromSide : sideLabels.toSide,
        target: outgoing ? relation.to_object_type_name : relation.from_object_type_name,
        targetDisplayName: outgoing ? toDisplayName : fromDisplayName
      }
    })
})

const tooltipLine = (text: string, color: string, fontSize: string) => {
  const line = document.createElement('div')
  line.textContent = text
  line.style.color = color
  line.style.fontSize = fontSize
  line.style.lineHeight = '18px'
  line.style.whiteSpace = 'pre-wrap'
  return line
}

const createTooltip = (title: string, subtitle: string, description: string) => {
  const content = document.createElement('div')
  content.style.maxWidth = '320px'
  content.style.padding = '2px 0'
  content.appendChild(tooltipLine(title, '#1e293b', '12px'))
  if (subtitle) content.appendChild(tooltipLine(subtitle, '#64748b', '11px'))
  if (description) {
    const descriptionLine = tooltipLine(description, '#475569', '11px')
    descriptionLine.style.marginTop = '4px'
    content.appendChild(descriptionLine)
  }
  return content
}

const graphTooltipContent = (_event: IElementEvent, items: unknown[]) => {
  const item = items[0] as NodeData | EdgeData | undefined
  if (!item) return ''
  if (_event.targetType === 'edge') {
    const meta = item.data as unknown as OntologySchemaEdgeMeta
    const direction = `${meta.toDisplayName} ⇄ ${meta.fromDisplayName}`
    return createTooltip(meta.label || meta.relationName, `${direction} · ${meta.relationName}`, meta.description)
  }
  if (_event.targetType === 'node') {
    const meta = item.data as unknown as OntologySchemaNodeMeta
    const statusLabel = ONTOLOGY_STATUS_META[meta.status]?.label || meta.status
    const degreeLabel = meta.degree > 0 ? `${meta.degree} 条关联` : '暂无关联'
    return createTooltip(
      meta.displayName || meta.objectTypeName,
      `${meta.objectTypeName} · ${statusLabel} · ${degreeLabel}`,
      meta.description
    )
  }
  return ''
}

type D3ForceGraphLayout = Extract<LayoutOptions, { type: 'd3-force' }>

const createGraphLayout = (): D3ForceGraphLayout => {
  const dense = graphModel.value.nodes.length >= 12
  const container = graphContainerRef.value
  const width = container?.clientWidth || 1100
  const height = container?.clientHeight || 520
  const nodeStrength = dense ? -1250 : -820
  return {
    type: 'd3-force',
    width,
    height,
    linkDistance: dense ? 240 : 190,
    edgeStrength: dense ? 0.32 : 0.48,
    nodeStrength,
    preventOverlap: true,
    collideStrength: 1,
    collideIterations: 4,
    collide: {
      radius: 132,
      strength: 1,
      iterations: 4
    },
    manyBody: {
      strength: nodeStrength,
      distanceMin: 100,
      distanceMax: 1000
    },
    center: {
      x: width / 2,
      y: height / 2,
      strength: 0.025
    },
    iterations: 360,
    alphaDecay: 0.02,
    velocityDecay: 0.32,
    preLayout: true
  }
}

const edgeLabelOffset = (edge: EdgeData) => {
  const id = String(edge.id || '')
  let hash = 0
  for (let index = 0; index < id.length; index += 1) {
    hash = (hash * 31 + id.charCodeAt(index)) | 0
  }
  return hash % 2 === 0 ? 7 : -7
}

const createEdgeStyle = () => {
  const dense = graphModel.value.nodes.length >= 12
  return {
    stroke: dense ? '#afbdcf' : '#9db1c7',
    lineWidth: dense ? 1 : 1.15,
    opacity: dense ? 0.82 : 0.92,
    cursor: 'help' as const,
    endArrow: true,
    endArrowSize: 5,
    endArrowFill: '#8ba0b8',
    label: (datum: EdgeData) => Boolean((datum.data as unknown as OntologySchemaEdgeMeta).label),
    labelText: (datum: EdgeData) => (datum.data as unknown as OntologySchemaEdgeMeta).label,
    // 密集团把标签推向目标节点，避免所有关系名称堆在中心节点附近。
    labelPlacement: dense ? 0.74 : 0.6,
    labelOffsetY: edgeLabelOffset,
    labelFill: '#526174',
    labelFontSize: dense ? 8.5 : 9.5,
    labelFontWeight: 500,
    labelAutoRotate: false,
    labelBackground: true,
    labelBackgroundFill: 'rgba(255, 255, 255, 0.94)',
    labelBackgroundStroke: '#e2e8f0',
    labelBackgroundLineWidth: 1,
    labelBackgroundRadius: 8,
    labelBackgroundPadding: [2, 6],
    labelMaxWidth: dense ? 88 : 112,
    labelWordWrap: true,
    labelMaxLines: 1,
    labelTextOverflow: 'ellipsis'
  }
}

const createGraphEdge = () => ({
  type: 'quadratic',
  style: createEdgeStyle(),
  state: {
    selected: {
      stroke: '#2563eb',
      lineWidth: 2.1,
      endArrowFill: '#2563eb',
      labelFill: '#1d4ed8'
    },
    active: {
      stroke: '#60a5fa',
      lineWidth: 1.6,
      endArrowFill: '#60a5fa',
      labelFill: '#1d4ed8'
    }
  }
})

const updateZoom = (instance: Graph | null = graph) => {
  if (!instance || instance.destroyed) return
  // G6 初始化与销毁交界处可能尚未销毁，但内部 context 已不可用；这是外部库边界检查。
  const viewport = (
    instance as unknown as {
      context?: { viewport?: { getZoom?: () => number } }
    }
  ).context?.viewport
  if (!viewport?.getZoom) return
  const zoom = viewport.getZoom()
  if (Number.isFinite(zoom)) zoomPercent.value = Math.round(zoom * 100)
}

const destroyGraph = () => {
  resizeObserver?.disconnect()
  resizeObserver = null
  if (resizeFrame) cancelAnimationFrame(resizeFrame)
  resizeFrame = 0
  const current = graph
  graph = null
  current?.destroy()
  zoomPercent.value = 100
}

const fitGraph = async (animate = true) => {
  if (useEchartsGraph.value) {
    echartsCanvasRef.value?.resetView()
    return
  }
  if (!graph) return
  await graph.fitView({ when: 'always', direction: 'both' }, animate ? { duration: 180 } : false)
  updateZoom()
}

const syncGraphViewport = async () => {
  await nextTick()
  if (fullscreenFrame) cancelAnimationFrame(fullscreenFrame)
  fullscreenFrame = requestAnimationFrame(() => {
    fullscreenFrame = 0
    if (!graph) return
    graph.resize()
    void fitGraph(false)
  })
}

const setFullscreen = (value: boolean) => {
  isFullscreen.value = value
  void syncGraphViewport()
}

const toggleFullscreen = () => {
  setFullscreen(!isFullscreen.value)
}

const onFullscreenKeydown = (event: KeyboardEvent) => {
  if (event.key !== 'Escape' || !isFullscreen.value) return
  event.preventDefault()
  event.stopPropagation()
  setFullscreen(false)
}

const observeGraphContainer = (container: HTMLElement) => {
  if (typeof ResizeObserver === 'undefined') return
  resizeObserver = new ResizeObserver(() => {
    if (!graph || container.clientWidth === 0 || container.clientHeight === 0) return
    if (resizeFrame) cancelAnimationFrame(resizeFrame)
    resizeFrame = requestAnimationFrame(() => {
      if (!graph) return
      graph.resize()
    })
  })
  resizeObserver.observe(container)
}

// 外部数据模式：图谱数据由调用方给出（例如工作区 .ttl 文件解析结果），不请求本体接口
const externalData = computed(() => Array.isArray(props.objects))

const selectNode = async (objectTypeName: string) => {
  panelCollapsed.value = false
  selectedName.value = objectTypeName
  selectedDetail.value = null
  selectedError.value = ''
  if (externalData.value) {
    selectedDetail.value = objects.value.find(item => item.object_type_name === objectTypeName) ?? null
    selectedLoading.value = false
    await nextTick()
    graph?.resize()
    return
  }
  selectedLoading.value = true
  await nextTick()
  graph?.resize()
  try {
    const res = await getAdminOntologyObjectType(objectTypeName)
    if (res.status === 'success') selectedDetail.value = res.data
    else selectedError.value = res.msg || '加载对象类型属性失败'
  } catch (err) {
    console.error('加载对象类型属性失败:', err)
    selectedError.value = '加载对象类型属性失败'
  } finally {
    selectedLoading.value = false
  }
}

const handleNodeClick = (event: IElementEvent) => {
  void selectNode(String(event.target.id))
}

const initGraph = async () => {
  if (useEchartsGraph.value) {
    destroyGraph()
    return
  }
  await nextTick()
  const container = graphContainerRef.value
  const model = graphModel.value
  if (!container || model.nodes.length === 0) {
    destroyGraph()
    return
  }
  destroyGraph()
  graph = new Graph({
    container,
    data: model as unknown as GraphData,
    autoResize: false,
    autoFit: {
      type: 'view',
      options: { when: 'always', direction: 'both' },
      animation: { duration: 180 }
    },
    padding: 72,
    zoomRange: [0.2, 2.5],
    background: '#f8fafc',
    layout: createGraphLayout(),
    transforms: [{ type: 'process-parallel-edges', mode: 'bundle', distance: 14, loopMode: 'spread' }],
    node: {
      type: 'rect',
      style: {
        size: (datum: NodeData) => nodeSizeFor(nodeMetaOf(datum)),
        radius: 8,
        fill: (datum: NodeData) => {
          const meta = nodeMetaOf(datum)
          const style = NODE_STATUS_STYLE[meta.status] || NODE_STATUS_STYLE.draft
          return nodeIsFocus(meta) ? style.focusFill : style.fill
        },
        stroke: (datum: NodeData) => {
          const meta = nodeMetaOf(datum)
          const style = NODE_STATUS_STYLE[meta.status] || NODE_STATUS_STYLE.draft
          return nodeIsFocus(meta) ? style.focusStroke : style.stroke
        },
        lineWidth: (datum: NodeData) => (nodeIsFocus(nodeMetaOf(datum)) ? 1.6 : 1.1),
        shadowColor: 'rgba(15, 23, 42, 0.07)',
        shadowBlur: (datum: NodeData) => (nodeIsFocus(nodeMetaOf(datum)) ? 14 : 6),
        shadowOffsetY: 2,
        halo: (datum: NodeData) => nodeIsFocus(nodeMetaOf(datum)),
        haloStroke: 'rgba(59, 130, 246, 0.16)',
        haloLineWidth: 7,
        opacity: (datum: NodeData) => (nodeMetaOf(datum).status === 'deprecated' ? 0.68 : 1),
        cursor: 'pointer',
        labelText: (datum: NodeData) => nodeMetaOf(datum).displayName || nodeMetaOf(datum).objectTypeName,
        labelPlacement: 'center',
        labelFill: '#1e293b',
        labelFontSize: (datum: NodeData) => (nodeIsFocus(nodeMetaOf(datum)) ? 12 : 11),
        labelFontWeight: (datum: NodeData) => (nodeIsFocus(nodeMetaOf(datum)) ? 600 : 500),
        labelLineHeight: 16,
        labelTextAlign: 'center',
        labelTextBaseline: 'middle',
        labelMaxWidth: (datum: NodeData) => nodeSizeFor(nodeMetaOf(datum))[0] - 28,
        labelWordWrap: true,
        labelMaxLines: 2
      },
      state: {
        selected: {
          fill: '#e7f2ff',
          stroke: '#2563eb',
          lineWidth: 2.3,
          labelFill: '#1d4ed8',
          halo: true,
          haloStroke: 'rgba(37, 99, 235, 0.2)',
          haloLineWidth: 8
        },
        active: {
          fill: '#f4f9ff',
          stroke: '#60a5fa',
          lineWidth: 1.8
        }
      }
    },
    edge: createGraphEdge(),
    behaviors: [
      {
        type: 'drag-canvas',
        key: 'drag-canvas',
        enable: (event: { targetType: string }) => event.targetType === 'canvas'
      },
      {
        type: 'zoom-canvas',
        key: 'zoom-canvas',
        sensitivity: 1.2
      },
      { type: 'drag-element', key: 'drag-element', hideEdge: 'none' },
      {
        type: 'click-select',
        key: 'click-select',
        enable: (event: { targetType: string }) => event.targetType === 'node',
        degree: 1,
        neighborState: 'active'
      },
      {
        type: 'hover-activate',
        key: 'hover-activate',
        enable: (event: { targetType: string }) => event.targetType !== 'canvas',
        degree: 1
      }
    ],
    plugins: [
      {
        type: 'grid-line',
        key: 'grid-line',
        size: 24,
        stroke: 'rgba(148, 163, 184, 0.14)',
        lineWidth: 1,
        border: false,
        follow: { translate: true, zoom: false }
      },
      {
        type: 'tooltip',
        key: 'tooltip',
        trigger: 'hover',
        getContent: graphTooltipContent
      }
    ]
  })
  graph.on(NodeEvent.CLICK, handleNodeClick)
  const currentGraph = graph
  currentGraph.on('aftertransform', () => {
    // G6 销毁实例时也会异步发 aftertransform；只允许当前实例自己的事件更新缩放状态。
    if (graph !== currentGraph) return
    updateZoom(currentGraph)
  })
  await graph.render()
  await fitGraph(false)
  observeGraphContainer(container)
}

// 应用一份图谱数据集：两端对象都存在的关系统一过滤，选中态与面板状态回到初始
const applyDataset = async (
  nextObjects: OntologyObjectTypeItem[],
  nextRelations: OntologyRelationTypeItem[]
) => {
  const names = new Set(nextObjects.map(item => item.object_type_name))
  objects.value = nextObjects
  relations.value = nextRelations.filter(
    relation => names.has(relation.from_object_type_name || '') && names.has(relation.to_object_type_name || '')
  )
  selectedName.value = ''
  selectedDetail.value = null
  selectedError.value = ''
  panelCollapsed.value = true
  if (objects.value.length > 0) await initGraph()
}

const load = async () => {
  const sequence = ++loadSequence
  loading.value = true
  error.value = ''
  destroyGraph()
  if (externalData.value) {
    await applyDataset(props.objects || [], props.relations || [])
    if (sequence === loadSequence) loading.value = false
    return
  }
  try {
    const [objectRes, relationRes] = await Promise.all([
      getAdminOntologyObjectTypes(props.ontologyId != null ? { ontology_id: props.ontologyId } : {}),
      getAdminOntologyRelationTypes({})
    ])
    if (sequence !== loadSequence) return
    if (objectRes.status === 'success' && relationRes.status === 'success') {
      await applyDataset(objectRes.data.object_types || [], relationRes.data.relation_types || [])
    } else {
      objects.value = []
      relations.value = []
      error.value = objectRes.msg || relationRes.msg || '加载本体图谱失败'
    }
  } catch (err) {
    if (sequence !== loadSequence) return
    console.error('加载本体图谱失败:', err)
    objects.value = []
    relations.value = []
    error.value = '加载本体图谱失败，请稍后重试'
  } finally {
    if (sequence === loadSequence) loading.value = false
  }
}

const zoomIn = async () => {
  if (useEchartsGraph.value) {
    echartsCanvasRef.value?.zoomIn()
    return
  }
  if (!graph) return
  await graph.zoomBy(1.2, { duration: 120 })
  updateZoom()
}

const zoomOut = async () => {
  if (useEchartsGraph.value) {
    echartsCanvasRef.value?.zoomOut()
    return
  }
  if (!graph) return
  await graph.zoomBy(1 / 1.2, { duration: 120 })
  updateZoom()
}

const runAutoLayout = async () => {
  if (useEchartsGraph.value) {
    if (layouting.value) return
    layouting.value = true
    try {
      echartsCanvasRef.value?.relayout()
    } finally {
      layouting.value = false
    }
    return
  }
  if (!graph || layouting.value) return
  layouting.value = true
  try {
    await graph.layout(createGraphLayout())
    await fitGraph()
  } finally {
    layouting.value = false
  }
}

const selectByKey = (name?: string) => {
  if (!name) return
  const object = objects.value.find(item => item.object_type_name === name)
  if (!object) return
  if (useEchartsGraph.value) {
    echartsCanvasRef.value?.focusNode(name)
    void selectNode(name)
    return
  }
  void graph?.focusElement(name, { duration: 180 })
  void selectNode(name)
}

const collapsePanel = async () => {
  panelCollapsed.value = true
  await nextTick()
  graph?.resize()
}

const openSelected = () => {
  if (!selectedName.value) return
  emit('select', selectedName.value)
  emit('close')
}

watch(
  () => props.graphEngine,
  async engine => {
    if (engine === 'echarts') {
      destroyGraph()
      zoomPercent.value = 100
      return
    }
    await initGraph()
  }
)

watch(
  () => props.ontologyId,
  ontologyId => {
    if (ontologyId != null) {
      void load()
      return
    }
    loadSequence += 1
    destroyGraph()
  },
  { immediate: true }
)

// 外部数据变化（切换 .ttl 文件、内容重写）时重新出图，与后台切换本体一致
watch(
  () => [props.objects, props.relations],
  () => {
    if (externalData.value) void load()
  },
  { immediate: true }
)

onMounted(() => {
  document.addEventListener('keydown', onFullscreenKeydown, true)
})

onBeforeUnmount(() => {
  loadSequence += 1
  document.removeEventListener('keydown', onFullscreenKeydown, true)
  if (fullscreenFrame) cancelAnimationFrame(fullscreenFrame)
  fullscreenFrame = 0
  destroyGraph()
})
</script>

<template>
  <section
    :class="{ 'ontology-schema-graph-shell--fullscreen': isFullscreen }"
    class="ontology-schema-graph-shell flex h-full min-h-0 flex-col overflow-hidden rounded-lg border border-slate-200 bg-white"
  >
    <header class="flex shrink-0 items-center gap-2 border-b border-slate-100 px-4 py-2.5">
      <i class="fa-solid fa-diagram-project text-[11px] text-sky-600"></i>
      <span class="min-w-0 truncate text-sm font-medium text-slate-800">本体对象类型关系图</span>
      <span v-if="ontologyLabel" class="graph-header-ontology truncate text-xs text-slate-400">
        {{ ontologyLabel }}
      </span>
      <span class="graph-header-stat ml-1 shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
        {{ graphModel.nodes.length }} 个对象
      </span>
      <span class="graph-header-stat shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
        {{ graphModel.edges.length }} 条关系
      </span>
      <!-- 每个图谱自带 AI 助手入口：针对当前图谱的本体建模对话；工作区 .ttl 预览里不出现（本身就在对话内） -->
      <button
        v-if="!externalData"
        type="button"
        class="ml-auto flex h-7 shrink-0 items-center gap-1.5 rounded-md border px-2 text-xs transition-colors"
        :class="agentPanelVisible
          ? 'border-blue-300 bg-blue-50 text-blue-600'
          : 'border-slate-200 bg-white text-slate-600 hover:border-blue-200 hover:text-blue-600'"
        :aria-pressed="agentPanelVisible"
        :title="`针对「${ontologyLabel || '当前图谱'}」对话建模`"
        @click="emit('toggle-agent')"
      >
        <i class="fa-solid fa-robot text-[10px]"></i>
        <span>AI 建模助手</span>
      </button>
    </header>

    <div v-if="error" class="shrink-0 px-3 pt-3">
      <el-alert :title="error" type="error" :closable="false" show-icon />
    </div>
    <div class="flex min-h-0 flex-1 gap-3 p-3">
      <section
        v-loading="loading"
        class="graph-stage relative min-w-0 flex-1 overflow-hidden rounded-lg border border-slate-200 bg-slate-50"
      >
        <OntologyGraphEchartsCanvas
          v-if="useEchartsGraph"
          ref="echartsCanvasRef"
          :model="graphModel"
          :selected-name="selectedName"
          class="h-full w-full"
          data-testid="ontology-schema-graph"
          @select="selectNode"
          @zoom-change="zoomPercent = $event"
        />
        <div v-else ref="graphContainerRef" class="h-full w-full" data-testid="ontology-schema-graph" />
        <div
          v-if="!loading && !error && graphModel.nodes.length === 0"
          class="absolute inset-0 flex flex-col items-center justify-center gap-2 text-xs text-slate-400"
        >
          <i class="fa-solid fa-diagram-project text-xl text-slate-300"></i>
          <span>暂无对象类型</span>
        </div>
        <div
          v-if="graphModel.nodes.length > 0"
          class="absolute right-3 top-3 z-[2] flex items-center gap-1 rounded-lg border border-slate-200 bg-white/95 p-1 shadow-sm backdrop-blur"
        >
          <el-tooltip content="自动布局" placement="bottom">
            <el-button
              circle
              size="small"
              :loading="layouting"
              aria-label="自动布局"
              @click="runAutoLayout"
            >
              <i v-if="!layouting" class="fa-solid fa-wand-magic-sparkles text-[10px]"></i>
            </el-button>
          </el-tooltip>
          <el-tooltip content="适应画布" placement="bottom">
            <el-button circle size="small" aria-label="适应画布" @click="fitGraph()">
              <i class="fa-solid fa-expand text-[10px]"></i>
            </el-button>
          </el-tooltip>
          <el-tooltip :content="isFullscreen ? '退出全屏' : '全屏'" placement="bottom">
            <el-button
              circle
              size="small"
              :aria-label="isFullscreen ? '退出全屏' : '全屏'"
              :aria-pressed="isFullscreen"
              @click="toggleFullscreen"
            >
              <i
                :class="[
                  'fa-solid text-[10px]',
                  isFullscreen ? 'fa-compress' : 'fa-maximize'
                ]"
              ></i>
            </el-button>
          </el-tooltip>
          <span class="graph-zoom-controls flex items-center gap-1">
            <span class="mx-0.5 h-4 w-px bg-slate-200"></span>
            <el-tooltip content="缩小" placement="bottom">
              <el-button
                circle
                size="small"
                :disabled="zoomOutDisabled"
                aria-label="缩小"
                @click="zoomOut"
              >
                <i class="fa-solid fa-minus text-[9px]"></i>
              </el-button>
            </el-tooltip>
            <span class="min-w-9 text-center text-[10px] tabular-nums text-slate-500">{{ zoomPercent }}%</span>
            <el-tooltip content="放大" placement="bottom">
              <el-button
                circle
                size="small"
                :disabled="zoomInDisabled"
                aria-label="放大"
                @click="zoomIn"
              >
                <i class="fa-solid fa-plus text-[9px]"></i>
              </el-button>
            </el-tooltip>
          </span>
        </div>
        <div
          v-if="graphModel.nodes.length > 0"
          class="graph-legend absolute left-3 top-3 z-[2] flex items-center gap-2 whitespace-nowrap rounded-lg border border-slate-200 bg-white/90 px-2.5 py-1.5 text-[10px] text-slate-500 shadow-sm backdrop-blur"
        >
          <span class="flex items-center gap-1 text-slate-600">
            <i class="fa-solid fa-circle-nodes text-[9px] text-blue-500"></i>
            节点大小反映关联度
          </span>
          <span class="h-3 w-px bg-slate-200"></span>
          <span class="flex items-center gap-1 text-slate-500">
            <i class="fa-solid fa-arrow-right-arrow-left text-[9px] text-slate-400"></i>
            关系双向可遍历
          </span>
        </div>
      </section>

      <aside
        v-if="selectedName && !panelCollapsed"
        class="flex h-full w-[310px] shrink-0 flex-col overflow-hidden rounded-lg border border-slate-200 bg-white"
      >
        <div class="border-b border-slate-100 px-3 py-2.5">
          <div class="flex min-w-0 items-center gap-2">
            <span class="min-w-0 truncate font-mono text-xs font-medium text-slate-800">{{ selectedName }}</span>
            <el-button
              link
              size="small"
              class="ml-auto !p-0 text-slate-400"
              aria-label="收起详情"
              @click="collapsePanel"
            >
              <i class="fa-solid fa-angles-right text-[9px]"></i>
            </el-button>
            <el-button link size="small" type="primary" class="!p-0" @click="openSelected">
              打开
            </el-button>
          </div>
          <div v-if="selectedDetail?.display_name" class="mt-0.5 truncate text-xs text-slate-500">
            {{ selectedDetail.display_name }}
          </div>
        </div>
        <div v-if="selectedLoading" class="px-3 py-4 text-xs text-slate-400">加载属性中…</div>
        <el-alert
          v-else-if="selectedError"
          :title="selectedError"
          type="error"
          :closable="false"
          show-icon
          class="m-2"
        />
        <div v-else class="min-h-0 flex-1 overflow-y-auto px-3 py-2">
          <div class="mb-1 flex items-center gap-2">
            <span class="text-xs font-medium text-slate-600">属性</span>
            <span class="text-[11px] text-slate-400">{{ selectedDetail?.properties?.length || 0 }} 个</span>
          </div>
          <div v-if="(selectedDetail?.properties || []).length === 0" class="text-xs text-slate-400">
            暂无属性
          </div>
          <div
            v-for="prop in selectedDetail?.properties || []"
            :key="prop.property_name"
            class="border-b border-slate-50 py-1.5"
          >
            <div class="flex items-center gap-1.5">
              <span class="font-mono text-[11px] text-slate-700">{{ prop.property_name }}</span>
              <span v-if="prop.display_name" class="truncate text-[11px] text-slate-400">
                {{ prop.display_name }}
              </span>
              <el-tag v-if="prop.is_identifier" size="small" type="warning" effect="plain">主键</el-tag>
              <el-tag v-if="prop.is_title" size="small" type="success" effect="plain">标题</el-tag>
            </div>
            <div class="text-[10px] text-slate-400">
              {{ prop.value_type }}{{ prop.description ? ` · ${prop.description}` : '' }}
            </div>
          </div>

          <div class="mb-1 mt-3 flex items-center gap-2">
            <span class="text-xs font-medium text-slate-600">关系</span>
            <span class="text-[11px] text-slate-400">{{ selectedRelations.length }} 条</span>
          </div>
          <div v-if="selectedRelations.length === 0" class="text-xs text-slate-400">暂无关系</div>
          <button
            v-for="relation in selectedRelations"
            :key="relation.name"
            type="button"
            class="mb-1 block w-full border-0 bg-slate-50 px-2 py-1.5 text-left text-[11px] text-slate-600 hover:bg-blue-50 hover:text-blue-700"
            @click="selectByKey(relation.target)"
          >
            {{ relation.label || relation.name }}
            <span class="text-slate-400"> → {{ relation.targetDisplayName || relation.target }}</span>
          </button>
        </div>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.ontology-schema-graph-shell,
.graph-stage {
  container-type: inline-size;
}

@container (max-width: 480px) {
  .graph-header-ontology,
  .graph-legend {
    display: none;
  }
}

@container (max-width: 360px) {
  .graph-header-stat,
  .graph-zoom-controls {
    display: none;
  }
}

.ontology-schema-graph-shell--fullscreen {
  position: fixed;
  inset: 0;
  z-index: var(--z-fullscreen-layer);
  width: 100vw;
  height: 100vh;
  height: 100dvh;
  min-height: 0;
  max-width: none;
  max-height: none;
  border: 0;
  border-radius: 0;
  background: #ffffff;
}
</style>
