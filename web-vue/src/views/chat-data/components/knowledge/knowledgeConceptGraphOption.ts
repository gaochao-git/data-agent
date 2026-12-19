import type { EChartsOption } from 'echarts'
import type { KnowledgeConceptGraphEdge, KnowledgeConceptGraphNode } from '../../types/knowledge'

const TYPE_LABELS: Record<string, string> = {
  document: '文档',
  paper: '论文',
  image: '图片',
  code: '代码',
  concept: '概念',
  rationale: '依据',
}

const TYPE_ORDER = ['document', 'paper', 'image', 'code', 'concept', 'rationale']
const TYPE_COLORS = ['#0ea5e9', '#14b8a6', '#f59e0b', '#8b5cf6', '#64748b', '#ec4899', '#84cc16', '#f97316']

interface ConceptTooltipData {
  data?: ConceptTooltipData
  dataType?: string
  name?: string
  displayName?: string
  nodeType?: string
  degree?: number
  community?: string
  sourceFile?: string
  sourceLocation?: string
  relation?: string
  confidence?: string
  confidence_score?: number
  source?: string
  target?: string
}

const escapeHtml = (value: unknown): string => String(value ?? '').replace(
  /[&<>"']/g,
  char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char] ?? char,
)

const nodeTypeLabel = (type: string): string => TYPE_LABELS[type] || type || '其它'

const shortLabel = (value: unknown): string => {
  const text = String(value ?? '')
  return text.length > 28 ? `${text.slice(0, 28)}…` : text
}

const buildTooltip = (nodes: KnowledgeConceptGraphNode[]) => {
  const labels = new Map(nodes.map(node => [node.id, node.label]))
  return (params: unknown): string => {
    const param = (Array.isArray(params) ? params[0] : params) as ConceptTooltipData | undefined
    if (!param) return ''
    const item = param.data ?? param
    if (param.dataType === 'edge') {
      const source = escapeHtml(labels.get(item.source || '') || item.source || '')
      const target = escapeHtml(labels.get(item.target || '') || item.target || '')
      const confidence = [item.confidence, item.confidence_score?.toFixed(2)].filter(Boolean).join(' ')
      return `${source} → ${target}<br/>${escapeHtml(item.relation || '')}${confidence ? ` · ${escapeHtml(confidence)}` : ''}`
    }
    const parts = [
      `<b>${escapeHtml(item.displayName || item.name || '')}</b>`,
      `${escapeHtml(item.nodeType || '')} · 连接 ${item.degree ?? 0}`,
    ]
    if (item.community) parts.push(`主题：${escapeHtml(item.community)}`)
    if (item.sourceFile) parts.push(escapeHtml(`${item.sourceFile}${item.sourceLocation ? ` ${item.sourceLocation}` : ''}`))
    return parts.join('<br/>')
  }
}

export const buildKnowledgeConceptGraphOption = (
  nodes: KnowledgeConceptGraphNode[],
  edges: KnowledgeConceptGraphEdge[],
): EChartsOption => {
  if (!nodes.length) return {}
  const nodeIds = new Set(nodes.map(node => node.id))
  const types = [...new Set(nodes.map(node => node.type || 'concept'))].sort((a, b) => {
    const left = TYPE_ORDER.includes(a) ? TYPE_ORDER.indexOf(a) : TYPE_ORDER.length
    const right = TYPE_ORDER.includes(b) ? TYPE_ORDER.indexOf(b) : TYPE_ORDER.length
    return left - right || a.localeCompare(b)
  })
  const categories = types.map((type, index) => ({
    name: nodeTypeLabel(type),
    itemStyle: { color: TYPE_COLORS[index % TYPE_COLORS.length] },
  }))
  const data = nodes.map(node => ({
    name: node.id,
    displayName: node.label,
    nodeType: nodeTypeLabel(node.type),
    degree: node.degree,
    community: node.community,
    sourceFile: node.source_file,
    sourceLocation: node.source_location,
    category: types.indexOf(node.type || 'concept'),
    symbolSize: Math.min(58, 14 + Math.sqrt(Math.max(0, node.degree)) * 9),
    label: { show: true },
  }))
  const links = edges
    .filter(edge => nodeIds.has(edge.source) && nodeIds.has(edge.target))
    .map(edge => ({
      source: edge.source,
      target: edge.target,
      name: edge.relation,
      relation: edge.relation,
      confidence: edge.confidence,
      confidence_score: edge.confidence_score,
      lineStyle: {
        color: edge.confidence === 'AMBIGUOUS' ? '#fbbf24' : edge.confidence === 'INFERRED' ? '#93c5fd' : '#cbd5e1',
        type: edge.confidence === 'EXTRACTED' || !edge.confidence ? 'solid' : 'dashed',
      },
    }))

  return {
    animationDuration: 500,
    animationDurationUpdate: 300,
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: buildTooltip(nodes),
      backgroundColor: 'rgba(255, 255, 255, 0.98)',
      borderColor: '#e2e8f0',
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: '#334155', fontSize: 11 },
      extraCssText: 'box-shadow: 0 6px 20px rgba(15, 23, 42, 0.12); border-radius: 8px;',
    },
    legend: [
      {
        data: categories.map(category => category.name),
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
        zoom: 0.88,
        categories,
        data,
        links,
        label: {
          position: 'right',
          distance: 6,
          color: '#475569',
          fontSize: 11,
          fontWeight: 500,
          formatter: (params: unknown) => shortLabel((params as { data?: ConceptTooltipData }).data?.displayName),
          backgroundColor: 'rgba(255, 255, 255, 0.82)',
          borderRadius: 4,
          padding: [1, 3],
        },
        labelLayout: { hideOverlap: true },
        edgeSymbol: ['none', 'arrow'],
        edgeSymbolSize: 4,
        lineStyle: { color: '#cbd5e1', curveness: 0.1, opacity: 0.55, width: 1 },
        edgeLabel: {
          show: false,
          formatter: (params: unknown) => (params as { data?: ConceptTooltipData }).data?.relation || '',
        },
        emphasis: {
          focus: 'adjacency',
          scale: 1.1,
          label: { show: true, fontWeight: 600, color: '#1e293b' },
          lineStyle: { width: 2, opacity: 1 },
          edgeLabel: { show: true, color: '#64748b', fontSize: 10 },
        },
        blur: {
          itemStyle: { opacity: 0.16 },
          lineStyle: { opacity: 0.06 },
          label: { opacity: 0.16 },
        },
        force: {
          initLayout: 'circular',
          repulsion: Math.min(900, 260 + Math.max(0, nodes.length) * 4),
          edgeLength: nodes.length > 120 ? [80, 200] : [70, 170],
          gravity: 0.1,
          friction: 0.22,
          layoutAnimation: true,
        },
      },
    ],
  } as EChartsOption
}
