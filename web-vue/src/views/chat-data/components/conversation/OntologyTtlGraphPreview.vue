<script setup lang="ts">
/**
 * 工作区 .ttl 本体文件预览：把 Turtle 解析成对象类型/关系类型，
 * 直接复用后台本体建模页的图谱组件（OntologySchemaGraph）渲染。
 *
 * 预览内容在工具完成后会被强制重载，重载期间面板给出的文本是占位串。
 * 这里在 loading 期间沿用上一次的有效解析结果，避免图谱被卸载又挂回导致的整页抖动；
 * 真正解析不出对象类型时（且不在加载中）才回退到空态提示。
 */
import { computed, ref, watch } from 'vue'
import OntologySchemaGraph from '../ontology/OntologySchemaGraph.vue'
import { parseTtlOntologySchema, type TtlOntologySchema } from '../ontology/ttlOntologySchema'

const props = defineProps({
  content: { type: String, default: '' },
  fileName: { type: String, default: '' },
  loading: { type: Boolean, default: false }
})

const EMPTY_SCHEMA: TtlOntologySchema = { objects: [], relations: [] }

const parsed = computed<TtlOntologySchema>(() => parseTtlOntologySchema(props.content))
// 最近一次解析出对象类型的结果：加载中沿用，加载结束后被新结果替换
const lastSchema = ref<TtlOntologySchema>(EMPTY_SCHEMA)
watch(
  parsed,
  next => {
    if (next.objects.length > 0) lastSchema.value = next
  },
  { immediate: true }
)

const displaySchema = computed<TtlOntologySchema>(() => {
  if (parsed.value.objects.length > 0) return parsed.value
  return props.loading ? lastSchema.value : EMPTY_SCHEMA
})
const hasGraph = computed(() => displaySchema.value.objects.length > 0)
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col" data-testid="ttl-ontology-graph-preview">
    <OntologySchemaGraph
      v-if="hasGraph"
      :objects="displaySchema.objects"
      :relations="displaySchema.relations"
      :ontology-label="fileName"
      graph-engine="echarts"
      class="min-h-0 flex-1"
    />
    <div
      v-else
      class="flex min-h-0 flex-1 flex-col items-center justify-center gap-2 rounded-md border border-slate-100 bg-white text-xs text-slate-400"
    >
      <i class="fa-solid fa-diagram-project text-xl text-slate-300"></i>
      <span>{{ loading ? '本体图谱加载中…' : '未从该 TTL 中解析出对象类型，可切换到文本查看' }}</span>
    </div>
  </div>
</template>
