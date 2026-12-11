<script setup lang="ts">
/**
 * 工作区本体建模文件预览：把 chatdata.ontology-* YAML（主文件 + 对象文件）解析成图谱，
 * 复用后台本体建模页的图谱组件（OntologySchemaGraph）渲染。
 *
 * bundle 主文件的 objects[].ref 需要读取被引用对象文件才能拼出完整图谱，
 * 由上层传入 loadFileTexts 批量按工作区相对路径取正文（一次请求读回全部对象文件）。
 * 预览内容在工具完成后会被强制重载，重载期间面板给出的文本是占位串：
 * 这里沿用上一次的有效解析结果，避免图谱被卸载又挂回导致的整页抖动。
 */
import { computed, ref, watch } from 'vue'
import type { PropType } from 'vue'
import OntologySchemaGraph from '../ontology/OntologySchemaGraph.vue'
import { parseModelingOntologySchema } from '../ontology/modelingOntologySchema'
import { ontologyGraphEngine, setOntologyGraphEngine } from '../../utils/ontologyGraphEngine'
import type { OntologyObjectTypeItem, OntologyRelationTypeItem } from '../../types'

interface OntologyGraphSchema {
  objects: OntologyObjectTypeItem[]
  relations: OntologyRelationTypeItem[]
}

const props = defineProps({
  content: { type: String, default: '' },
  fileName: { type: String, default: '' },
  /** 当前文件的工作区相对路径，用于解析 ref 的相对目录 */
  filePath: { type: String, default: '' },
  loading: { type: Boolean, default: false },
  loadFileTexts: {
    type: Function as unknown as PropType<((paths: string[]) => Promise<Record<string, string | null>>) | null>,
    default: null,
  },
})

const EMPTY_SCHEMA: OntologyGraphSchema = { objects: [], relations: [] }

const resolvedRefContents = ref<Record<string, string>>({})
const unresolvedRefs = ref<string[]>([])
const refsLoading = ref(false)

const resolveRefPath = (ref: string) => {
  const path = props.filePath || ''
  const index = path.lastIndexOf('/')
  return index >= 0 ? `${path.slice(0, index)}/${ref}` : ref
}

const loadReferencedObjects = async () => {
  const pending = parseModelingOntologySchema(props.content).refs
  if (!pending.length) {
    resolvedRefContents.value = {}
    unresolvedRefs.value = []
    return
  }
  const loader = props.loadFileTexts
  if (typeof loader !== 'function') {
    unresolvedRefs.value = pending
    return
  }
  refsLoading.value = true
  try {
    const next: Record<string, string> = {}
    const targets: Array<{ ref: string; path: string }> = []
    for (const ref of pending) {
      const cached = resolvedRefContents.value[ref]
      if (cached !== undefined) next[ref] = cached
      else targets.push({ ref, path: resolveRefPath(ref) })
    }
    if (targets.length) {
      const loaded = await loader(targets.map(target => target.path))
      for (const target of targets) {
        const text = loaded[target.path]
        if (text) next[target.ref] = text
      }
    }
    resolvedRefContents.value = next
    unresolvedRefs.value = pending.filter(ref => next[ref] === undefined)
  } finally {
    refsLoading.value = false
  }
}

watch(
  () => [props.content, props.filePath],
  () => {
    void loadReferencedObjects()
  },
  { immediate: true },
)

const parsedSchema = computed<OntologyGraphSchema>(() =>
  parseModelingOntologySchema(props.content, Object.values(resolvedRefContents.value)),
)

// 最近一次解析出对象类型的结果：加载中沿用，加载结束后被新结果替换
const lastSchema = ref<OntologyGraphSchema>(EMPTY_SCHEMA)
watch(
  parsedSchema,
  next => {
    if (next.objects.length > 0) lastSchema.value = next
  },
  { immediate: true },
)

const displaySchema = computed<OntologyGraphSchema>(() => {
  if (parsedSchema.value.objects.length > 0) return parsedSchema.value
  return props.loading || refsLoading.value ? lastSchema.value : EMPTY_SCHEMA
})
const hasGraph = computed(() => displaySchema.value.objects.length > 0)
const emptyHint = computed(() => {
  if (unresolvedRefs.value.length > 0) {
    return `缺少 ${unresolvedRefs.value.length} 个被引用对象文件：${unresolvedRefs.value.join('、')}`
  }
  if (props.loading || refsLoading.value) return '本体图谱加载中…'
  return '未从该建模文件解析出对象类型，可切换到源码查看'
})
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col" data-testid="ontology-graph-preview">
    <OntologySchemaGraph
      v-if="hasGraph"
      :objects="displaySchema.objects"
      :relations="displaySchema.relations"
      :ontology-label="fileName"
      :graph-engine="ontologyGraphEngine"
      class="min-h-0 flex-1"
      @change-engine="setOntologyGraphEngine"
    />
    <div
      v-else
      class="flex min-h-0 flex-1 flex-col items-center justify-center gap-2 rounded-md border border-slate-100 bg-white px-6 text-center text-xs text-slate-400"
    >
      <i class="fa-solid fa-diagram-project text-xl text-slate-300"></i>
      <span>{{ emptyHint }}</span>
    </div>
  </div>
</template>
