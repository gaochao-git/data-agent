<script setup lang="ts">
/** 知识图谱的 ECharts 渲染画布，只负责绘制、视口适配和节点点击。 */
import { nextTick, onBeforeUnmount, onMounted, ref, watch, type PropType } from 'vue'
import * as echarts from 'echarts'
import type { EChartsOption } from 'echarts'
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'
import { buildKnowledgeGraphOption } from './knowledgeGraphOption'

const props = defineProps({
  nodes: { type: Array as PropType<KnowledgeGraphNode[]>, default: () => [] },
  edges: { type: Array as PropType<KnowledgeGraphEdge[]>, default: () => [] },
  option: { type: Object as PropType<EChartsOption>, default: undefined },
  selectable: { type: Boolean, default: true },
})

const emit = defineEmits(['select'])
const containerRef = ref<HTMLDivElement | null>(null)
let chart: echarts.ECharts | null = null
let resizeObserver: ResizeObserver | null = null

const resizeChart = () => chart?.resize()

const handleClick = (params: unknown) => {
  const event = params as { dataType?: string; data?: { name?: string } }
  if (props.selectable && event.dataType === 'node' && event.data?.name) emit('select', event.data.name)
}

const observeContainer = (container: HTMLElement) => {
  if (typeof ResizeObserver === 'undefined') {
    window.addEventListener('resize', resizeChart)
    return
  }
  resizeObserver = new ResizeObserver(resizeChart)
  resizeObserver.observe(container)
}

const renderChart = () => {
  const container = containerRef.value
  if (!container) return
  if (!chart) {
    chart = echarts.init(container)
    chart.on('click', handleClick)
    observeContainer(container)
  }
  chart.setOption(props.option ?? buildKnowledgeGraphOption(props.nodes, props.edges), true)
}

const disposeChart = () => {
  resizeObserver?.disconnect()
  resizeObserver = null
  window.removeEventListener('resize', resizeChart)
  chart?.dispose()
  chart = null
}

watch(() => [props.option, props.nodes, props.edges], renderChart, { deep: true })

onMounted(() => {
  void nextTick(renderChart)
})

onBeforeUnmount(disposeChart)
</script>

<template>
  <div ref="containerRef" class="min-h-[360px] w-full flex-1" data-testid="knowledge-graph-chart"></div>
</template>
