<script setup lang="ts">
/**
 * 本体关系图的 ECharts 渲染内核。
 * 只负责图形绘制、缩放和选中高亮；工具栏、属性面板和全屏由外层 shell 负责。
 */
import { nextTick, onBeforeUnmount, onMounted, ref, watch, type PropType } from 'vue'
import * as echarts from 'echarts'
import { buildOntologyGraphOption } from './ontologyGraphOption'
import type { OntologySchemaGraphModel } from './ontologySchemaGraphData'

const props = defineProps({
  model: { type: Object as PropType<OntologySchemaGraphModel>, required: true },
  selectedName: { type: String, default: '' }
})

const emit = defineEmits(['select', 'zoomChange'])

const containerRef = ref<HTMLDivElement | null>(null)
let chart: echarts.ECharts | null = null
let resizeObserver: ResizeObserver | null = null
let zoom = 1
let programmaticZoomAt = 0

const clampZoom = (value: number) => Math.min(2.5, Math.max(0.2, value))

const notifyZoom = () => emit('zoomChange', Math.round(zoom * 100))

const applySelection = () => {
  if (!chart) return
  chart.dispatchAction({ type: 'downplay', seriesIndex: 0 })
  if (props.selectedName) {
    chart.dispatchAction({ type: 'highlight', seriesIndex: 0, name: props.selectedName })
  }
}

const handleClick = (params: unknown) => {
  const event = params as { dataType?: string; data?: { name?: string } }
  if (event.dataType !== 'node') return
  if (event.data?.name) emit('select', event.data.name)
}

const handleGraphRoam = (params: unknown) => {
  // 程序化缩放已经自行更新过百分比，跳过同一帧内派发的事件，避免重复累乘。
  if (Date.now() - programmaticZoomAt < 120) return
  const event = params as { zoom?: number }
  if (!event.zoom || event.zoom === 1) return
  zoom = clampZoom(zoom * event.zoom)
  notifyZoom()
}

const observeContainer = (container: HTMLElement) => {
  if (typeof ResizeObserver === 'undefined') return
  resizeObserver?.disconnect()
  resizeObserver = new ResizeObserver(() => chart?.resize())
  resizeObserver.observe(container)
}

const renderChart = () => {
  const container = containerRef.value
  if (!container) return
  if (props.model.nodes.length === 0) {
    chart?.clear()
    zoom = 1
    notifyZoom()
    return
  }
  if (!chart) {
    chart = echarts.init(container)
    chart.on('click', handleClick)
    chart.on('graphroam', handleGraphRoam)
    observeContainer(container)
  }
  chart.setOption(buildOntologyGraphOption(props.model, { selectedName: props.selectedName }), true)
  zoom = 1
  notifyZoom()
  applySelection()
}

const zoomBy = (factor: number) => {
  const container = containerRef.value
  if (!chart || !container) return
  zoom = clampZoom(zoom * factor)
  notifyZoom()
  programmaticZoomAt = Date.now()
  chart.dispatchAction({
    type: 'graphRoam',
    seriesIndex: 0,
    zoom: factor,
    originX: container.clientWidth / 2,
    originY: container.clientHeight / 2
  })
}

const focusNode = (name: string) => {
  if (!chart || !name) return
  chart.dispatchAction({ type: 'highlight', seriesIndex: 0, name })
}

defineExpose({
  relayout: renderChart,
  resetView: renderChart,
  zoomIn: () => zoomBy(1.2),
  zoomOut: () => zoomBy(1 / 1.2),
  focusNode
})

watch(() => props.model, renderChart, { deep: true })
watch(() => props.selectedName, applySelection)

onMounted(() => {
  void nextTick(renderChart)
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
  chart?.dispose()
  chart = null
})
</script>

<template>
  <div ref="containerRef" class="h-full w-full"></div>
</template>
