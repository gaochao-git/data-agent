import type { EChartsOption } from 'echarts'
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'

const CATEGORY_NAMES = ['Wiki 词条', '原始资料']

interface GraphTooltipData {
  dataType?: string
  name?: string
  displayName?: string
  nodeType?: string
  degree?: number
}

const graphLabel = (params: unknown): string => {
  const data = (params as { data?: GraphTooltipData }).data
  const label = data?.displayName || data?.name || ''
  return label.length > 24 ? `${label.slice(0, 24)}…` : label
}

const graphTooltip = (params: unknown): string => {
  const param = (Array.isArray(params) ? params[0] : params) as (GraphTooltipData & { data?: GraphTooltipData }) | undefined
  if (!param) return ''
  const item = param.data ?? param
  if (param.dataType === 'edge') return String(item.name || '')
  const typeName = item.nodeType === 'wiki' ? 'Wiki 词条' : item.nodeType === 'step' ? '流程步骤' : '原始资料'
  return `${item.displayName || item.name || ''}<br/>${typeName} · 连接 ${item.degree ?? 0}`
}

export const buildKnowledgeGraphOption = (
  nodes: KnowledgeGraphNode[],
  edges: KnowledgeGraphEdge[],
): EChartsOption => {
  if (!nodes.length) return {}
  const nodeIds = new Set(nodes.map(node => node.id))
  const hasStep = nodes.some(node => node.type === 'step')
  const categoryNames = hasStep ? [...CATEGORY_NAMES, '流程步骤'] : CATEGORY_NAMES
  const categories = categoryNames.map((name, index) => ({
    name,
    itemStyle: { color: index === 0 ? '#0ea5e9' : index === 1 ? '#94a3b8' : '#7c3aed' },
  }))
  const data = nodes.map(node => {
    const reviewed = node.type === 'wiki' && node.status === 'reviewed'
    return {
      name: node.id,
      displayName: node.label,
      nodeType: node.type,
      degree: node.degree,
      category: node.type === 'wiki' ? 0 : node.type === 'raw' ? 1 : 2,
      symbolSize: Math.min(56, 16 + Math.sqrt(Math.max(0, node.degree)) * 10),
      itemStyle: reviewed ? { borderColor: '#10b981', borderWidth: 2.5 } : undefined,
      label: { show: true },
    }
  })
  const links = edges
    .filter(edge => nodeIds.has(edge.source) && nodeIds.has(edge.target))
    .map(edge => ({ source: edge.source, target: edge.target, name: edge.label }))

  return {
    animationDuration: 500,
    animationDurationUpdate: 300,
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: graphTooltip,
      backgroundColor: 'rgba(255, 255, 255, 0.98)',
      borderColor: '#e2e8f0',
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: '#334155', fontSize: 11 },
      extraCssText: 'box-shadow: 0 6px 20px rgba(15, 23, 42, 0.12); border-radius: 8px;',
    },
    legend: [
      {
        data: categoryNames,
        top: 10,
        right: 14,
        itemWidth: 10,
        itemHeight: 10,
        textStyle: { color: '#64748b', fontSize: 11 },
      },
    ],
    series: [
      {
        type: 'graph',
        layout: 'force',
        roam: true,
        draggable: true,
        zoom: 0.92,
        categories,
        data,
        links,
        label: {
          position: 'right',
          distance: 6,
          color: '#475569',
          fontSize: 11,
          fontWeight: 500,
          formatter: graphLabel,
          backgroundColor: 'rgba(255, 255, 255, 0.82)',
          borderRadius: 4,
          padding: [1, 3],
        },
        labelLayout: { hideOverlap: true },
        edgeSymbol: ['none', 'arrow'],
        edgeSymbolSize: 4,
        lineStyle: { color: '#cbd5e1', curveness: 0.1, opacity: 0.55, width: 1 },
        emphasis: {
          focus: 'adjacency',
          scale: 1.1,
          label: { show: true, fontWeight: 600, color: '#1e293b' },
          lineStyle: { width: 2, opacity: 1 },
        },
        blur: {
          itemStyle: { opacity: 0.16 },
          lineStyle: { opacity: 0.06 },
          label: { opacity: 0.16 },
        },
        force: {
          initLayout: 'circular',
          repulsion: nodes.length > 40 ? 420 : 300,
          edgeLength: [80, 180],
          gravity: 0.1,
          friction: 0.22,
          layoutAnimation: true,
        },
      },
    ],
  } as EChartsOption
}
