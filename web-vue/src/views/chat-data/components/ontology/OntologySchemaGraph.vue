<script setup lang="ts">
/**
 * 本体对象类型关系图：节点=对象类型，边=关系类型。
 * 数据与对象详情走平台管理端接口；渲染层由 ECharts / 3D 两个可切换内核承担。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch, type PropType } from 'vue'
import { getAdminOntologyObjectType, getAdminOntologyObjectTypes, getAdminOntologyRelationTypes } from '../../api'
import type { OntologyObjectTypeItem, OntologyRelationTypeItem } from '../../types'
import { buildOntologySchemaGraphModel, relationSideLabels } from './ontologySchemaGraphData'
import OntologyGraphEchartsCanvas from './OntologyGraphEchartsCanvas.vue'
import OntologyGraph3DCanvas from './OntologyGraph3DCanvas.vue'

const props = defineProps({
  ontologyId: { type: Number, default: undefined },
  ontologyLabel: { type: String, default: '' },
  graphEngine: { type: String as PropType<GraphEngine>, default: '3d' },
  // 外部数据源（如会话工作区里的本体建模 YAML 预览）：传入后不再请求本体管理接口，
  // 节点详情直接从传入数据读取，保持与后台本体图谱同一套渲染与交互。
  objects: { type: Array as PropType<OntologyObjectTypeItem[]>, default: null },
  relations: { type: Array as PropType<OntologyRelationTypeItem[]>, default: null }
})

const emit = defineEmits<{
  select: [objectTypeName: string]
  close: []
  'change-engine': [engine: GraphEngine]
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
const zoomPercent = ref(100)
const isFullscreen = ref(false)

interface OntologyGraphCanvasExposed {
  relayout: () => void
  resetView: () => void
  zoomIn: () => void
  zoomOut: () => void
  focusNode: (name: string) => void
}

type GraphEngine = 'echarts' | '3d'

/** 渲染引擎切换项：给评审现场对比用，标签保持短，完整说明放 title */
const GRAPH_ENGINE_OPTIONS: { id: GraphEngine; label: string; hint: string }[] = [
  { id: '3d', label: '3D', hint: '3D 星系视图：可旋转缩放的深空关系图' },
  { id: 'echarts', label: 'ECharts', hint: 'ECharts 力导向图：圆形节点，整体更轻' }
]

// 渲染引擎：由调用方传入，默认 3D。
const useSpatialGraph = computed(() => props.graphEngine === '3d')
const echartsCanvasRef = ref<OntologyGraphCanvasExposed | null>(null)
const spatialCanvasRef = ref<OntologyGraphCanvasExposed | null>(null)

let loadSequence = 0

const graphModel = computed(() => buildOntologySchemaGraphModel(objects.value, relations.value))
const zoomOutDisabled = computed(() => zoomPercent.value <= 20)
const zoomInDisabled = computed(() => zoomPercent.value >= 220)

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

const fitGraph = () => {
  if (useSpatialGraph.value) spatialCanvasRef.value?.resetView()
  else echartsCanvasRef.value?.resetView()
}

const setFullscreen = (value: boolean) => {
  isFullscreen.value = value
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

// 外部数据模式：图谱数据由调用方给出（例如工作区本体建模 YAML 解析结果），不请求本体接口
const externalData = computed(() => Array.isArray(props.objects))

const selectNode = async (objectTypeName: string) => {
  panelCollapsed.value = false
  selectedName.value = objectTypeName
  selectedDetail.value = null
  selectedError.value = ''
  if (externalData.value) {
    selectedDetail.value = objects.value.find(item => item.object_type_name === objectTypeName) ?? null
    selectedLoading.value = false
    return
  }
  selectedLoading.value = true
  try {
    const res = await getAdminOntologyObjectType(objectTypeName, props.ontologyId)
    if (res.status === 'success') selectedDetail.value = res.data
    else selectedError.value = res.msg || '加载对象类型属性失败'
  } catch (err) {
    console.error('加载对象类型属性失败:', err)
    selectedError.value = '加载对象类型属性失败'
  } finally {
    selectedLoading.value = false
  }
}

// 应用一份图谱数据集：两端对象都存在的关系统一过滤，选中态与面板状态回到初始
const applyDataset = (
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
}

const load = async () => {
  const sequence = ++loadSequence
  loading.value = true
  error.value = ''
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

const zoomIn = () => {
  if (useSpatialGraph.value) spatialCanvasRef.value?.zoomIn()
  else echartsCanvasRef.value?.zoomIn()
}

const zoomOut = () => {
  if (useSpatialGraph.value) spatialCanvasRef.value?.zoomOut()
  else echartsCanvasRef.value?.zoomOut()
}

const runAutoLayout = () => {
  if (layouting.value) return
  layouting.value = true
  try {
    if (useSpatialGraph.value) spatialCanvasRef.value?.relayout()
    else echartsCanvasRef.value?.relayout()
  } finally {
    layouting.value = false
  }
}

const selectByKey = (name?: string) => {
  if (!name) return
  const object = objects.value.find(item => item.object_type_name === name)
  if (!object) return
  if (useSpatialGraph.value) spatialCanvasRef.value?.focusNode(name)
  else echartsCanvasRef.value?.focusNode(name)
  void selectNode(name)
}

const collapsePanel = () => {
  panelCollapsed.value = true
}

const openSelected = () => {
  if (!selectedName.value) return
  emit('select', selectedName.value)
  emit('close')
}

// 切换渲染引擎：新内核挂载后会通过 zoom-change 上报真实缩放，这里先把显示归位
watch(
  () => props.graphEngine,
  () => {
    zoomPercent.value = 100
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
  },
  { immediate: true }
)

// 外部数据变化（切换建模文件、内容重写）时重新出图，与后台切换本体一致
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
      <!-- 引擎切换：同一份数据换渲染方式，便于现场对比选型 -->
      <div
        class="graph-engine-switch ml-auto flex shrink-0 items-center gap-0.5 rounded-md border border-slate-200 bg-slate-50 p-0.5"
        role="group"
        aria-label="切换图谱渲染引擎"
      >
        <span class="graph-engine-switch-label px-1 text-[10px] text-slate-400">渲染</span>
        <button
          v-for="option in GRAPH_ENGINE_OPTIONS"
          :key="option.id"
          type="button"
          class="h-6 rounded px-1.5 text-[11px] transition-colors"
          :class="graphEngine === option.id
            ? 'bg-white font-medium text-blue-600 shadow-sm'
            : 'text-slate-500 hover:text-slate-700'"
          :aria-pressed="graphEngine === option.id"
          :title="option.hint"
          @click="emit('change-engine', option.id)"
        >
          {{ option.label }}
        </button>
      </div>
    </header>

    <div v-if="error" class="shrink-0 px-3 pt-3">
      <el-alert :title="error" type="error" :closable="false" show-icon />
    </div>
    <div class="flex min-h-0 flex-1 gap-3 p-3">
      <section
        v-loading="loading"
        class="graph-stage relative min-w-0 flex-1 overflow-hidden rounded-lg border border-slate-200 bg-slate-50"
      >
        <OntologyGraph3DCanvas
          v-if="useSpatialGraph"
          ref="spatialCanvasRef"
          :model="graphModel"
          :selected-name="selectedName"
          class="h-full w-full"
          data-testid="ontology-schema-graph"
          @select="selectNode"
          @zoom-change="zoomPercent = $event"
        />
        <OntologyGraphEchartsCanvas
          v-else
          ref="echartsCanvasRef"
          :model="graphModel"
          :selected-name="selectedName"
          class="h-full w-full"
          data-testid="ontology-schema-graph"
          @select="selectNode"
          @zoom-change="zoomPercent = $event"
        />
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
  .graph-engine-switch-label,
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
