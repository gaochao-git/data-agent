import type { EChartsOption } from 'echarts'
import type {
  OntologySchemaEdgeMeta,
  OntologySchemaGraphModel,
  OntologySchemaNodeMeta
} from './ontologySchemaGraphData'
import { ONTOLOGY_STATUS_META } from './ontologyMeta'

/** 节点数超过该阈值时隐藏常驻标签，避免力导向布局下文字互相遮挡。 */
export const ONTOLOGY_GRAPH_LABEL_LIMIT = 60

export const ONTOLOGY_GRAPH_STATUS_ORDER = ['certified', 'experimental', 'draft', 'deprecated'] as const
export type OntologyGraphStatus = (typeof ONTOLOGY_GRAPH_STATUS_ORDER)[number]

export const ONTOLOGY_GRAPH_STATUS_STYLE: Record<OntologyGraphStatus, { color: string; label: string }> = {
  certified: { color: '#3b82f6', label: ONTOLOGY_STATUS_META.certified.label },
  experimental: { color: '#f59e0b', label: ONTOLOGY_STATUS_META.experimental.label },
  draft: { color: '#64748b', label: ONTOLOGY_STATUS_META.draft.label },
  deprecated: { color: '#cbd5e1', label: ONTOLOGY_STATUS_META.deprecated.label }
}

// 全部对象状态相同时，状态色会让整张图只剩一种颜色；此时退化为稳定的身份色，保证节点可区分。
const ONTOLOGY_GRAPH_IDENTITY_PALETTE = [
  '#3b82f6',
  '#0ea5e9',
  '#14b8a6',
  '#22c55e',
  '#f59e0b',
  '#f97316',
  '#ec4899',
  '#8b5cf6'
]

export interface OntologyGraphOptionOptions {
  selectedName?: string
}

export interface OntologyGraphTooltipParams {
  dataType?: string
  data?: Record<string, unknown>
}

const HTML_ESCAPE: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;'
}

const escapeHtml = (value: unknown) => String(value ?? '').replace(/[&<>"']/g, char => HTML_ESCAPE[char] || char)

const statusOf = (meta: OntologySchemaNodeMeta): OntologyGraphStatus => {
  return ONTOLOGY_GRAPH_STATUS_ORDER.includes(meta.status as OntologyGraphStatus)
    ? (meta.status as OntologyGraphStatus)
    : 'draft'
}

const nodeSymbolSize = (meta: OntologySchemaNodeMeta, focus: boolean) => {
  const base = 12 + Math.min(meta.degree, 6) * 1.6
  return Math.round(focus ? base + 4 : base)
}

/** 身份色：按节点 id 稳定取色。多状态时颜色表达状态，单状态时它负责区分对象（3D 内核共用同一口径）。 */
export const ontologyGraphIdentityColor = (name: string) => {
  let hash = 0
  for (let index = 0; index < name.length; index += 1) {
    hash = (hash * 31 + name.charCodeAt(index)) | 0
  }
  return (
    ONTOLOGY_GRAPH_IDENTITY_PALETTE[Math.abs(hash) % ONTOLOGY_GRAPH_IDENTITY_PALETTE.length] ?? '#3b82f6'
  )
}

const tooltipLine = (text: unknown, color: string, fontSize: string, marginTop = 0) => {
  if (!text) return ''
  const margin = marginTop ? `margin-top:${marginTop}px;` : ''
  return `<div style="color:${color};font-size:${fontSize};line-height:18px;white-space:pre-wrap;${margin}">${escapeHtml(text)}</div>`
}

export const formatOntologyGraphTooltip = (params: OntologyGraphTooltipParams): string => {
  const data = params.data || {}
  if (params.dataType === 'edge') {
    const meta = data as unknown as OntologySchemaEdgeMeta
    const title = meta.label || meta.relationName
    const direction = `${meta.fromDisplayName || ''} ⇄ ${meta.toDisplayName || ''}`
    return [
      '<div style="max-width:320px;padding:2px 0">',
      tooltipLine(title, '#1e293b', '12px'),
      tooltipLine(`${direction} · ${meta.relationName || ''}`, '#64748b', '11px'),
      tooltipLine(meta.description, '#475569', '11px', 4),
      '</div>'
    ].join('')
  }
  if (params.dataType === 'node') {
    const meta = data as unknown as OntologySchemaNodeMeta
    const statusLabel = ONTOLOGY_STATUS_META[meta.status]?.label || meta.status
    const degreeLabel = meta.degree > 0 ? `${meta.degree} 条关联` : '暂无关联'
    return [
      '<div style="max-width:320px;padding:2px 0">',
      tooltipLine(meta.displayName || meta.objectTypeName, '#1e293b', '12px'),
      tooltipLine(`${meta.objectTypeName} · ${statusLabel} · ${degreeLabel}`, '#64748b', '11px'),
      tooltipLine(meta.description, '#475569', '11px', 4),
      '</div>'
    ].join('')
  }
  return ''
}

const buildNodeData = (model: OntologySchemaGraphModel, selection: string) => {
  const usedStatuses = ONTOLOGY_GRAPH_STATUS_ORDER.filter(status =>
    model.nodes.some(node => statusOf(node.data) === status)
  )
  const categoryIndex = new Map(usedStatuses.map((status, index) => [status, index]))
  const multiStatus = usedStatuses.length > 1
  const labelVisible = model.nodes.length <= ONTOLOGY_GRAPH_LABEL_LIMIT
  const nodes = model.nodes.map((node) => {
    const meta = node.data
    const status = statusOf(meta)
    const color = multiStatus ? ONTOLOGY_GRAPH_STATUS_STYLE[status].color : ontologyGraphIdentityColor(node.id)
    const focus = node.id === model.focusNodeId
    const selected = node.id === selection
    return {
      name: node.id,
      displayName: meta.displayName || meta.objectTypeName,
      objectTypeName: meta.objectTypeName,
      description: meta.description,
      status,
      degree: meta.degree,
      category: multiStatus ? categoryIndex.get(status) ?? 0 : undefined,
      value: meta.degree,
      symbolSize: nodeSymbolSize(meta, focus || selected),
      itemStyle: {
        color,
        borderColor: '#ffffff',
        borderWidth: selected ? 3 : 2,
        shadowBlur: selected || focus ? 12 : 6,
        shadowColor: `${color}44`,
        opacity: status === 'deprecated' ? 0.55 : 1
      },
      label: { show: labelVisible || selected }
    }
  })
  return { nodes, usedStatuses, multiStatus, labelVisible }
}

/**
 * 本体对象类型关系图 → ECharts graph option。
 * 数据口径与其它渲染内核保持一致，仅负责视觉呈现，不做业务过滤。
 */
export const buildOntologyGraphOption = (
  model: OntologySchemaGraphModel,
  options: OntologyGraphOptionOptions = {}
): EChartsOption => {
  const selection = options.selectedName || ''
  const { nodes, usedStatuses, multiStatus, labelVisible } = buildNodeData(model, selection)
  const dense = model.nodes.length >= 24
  const links = model.edges.map(edge => ({
    source: edge.source,
    target: edge.target,
    relationName: edge.data.relationName,
    label: edge.data.label,
    description: edge.data.description,
    fromDisplayName: edge.data.fromDisplayName,
    toDisplayName: edge.data.toDisplayName
  }))
  const categories = multiStatus
    ? usedStatuses.map(status => ({
        name: ONTOLOGY_GRAPH_STATUS_STYLE[status].label,
        itemStyle: { color: ONTOLOGY_GRAPH_STATUS_STYLE[status].color }
      }))
    : []

  const series = {
    type: 'graph',
    layout: 'force',
    roam: true,
    draggable: true,
    zoom: 0.92,
    symbol: 'circle',
    data: nodes,
    links,
    categories,
    label: {
      show: labelVisible,
      position: 'right',
      distance: 8,
      color: '#334155',
      fontSize: 11,
      fontWeight: 500,
      backgroundColor: 'rgba(255, 255, 255, 0.88)',
      padding: [2, 4],
      borderRadius: 4,
      formatter: (params: unknown) => {
        const data = (params as OntologyGraphTooltipParams).data
        return String(data?.displayName || data?.name || '')
      }
    },
    labelLayout: { hideOverlap: true },
    edgeSymbol: ['none', 'arrow'],
    edgeSymbolSize: 4,
    lineStyle: {
      color: multiStatus ? 'source' : '#cbd5e1',
      curveness: 0.12,
      opacity: 0.55,
      width: 1
    },
    emphasis: {
      focus: 'adjacency',
      scale: 1.1,
      label: { show: true, fontWeight: 600, color: '#1e293b' },
      lineStyle: { width: 2.2, opacity: 1 }
    },
    blur: {
      itemStyle: { opacity: 0.18 },
      lineStyle: { opacity: 0.08 },
      label: { opacity: 0.2 }
    },
    force: {
      initLayout: 'circular',
      repulsion: dense ? 320 : 260,
      edgeLength: dense ? [70, 140] : [60, 120],
      gravity: 0.15,
      friction: 0.22,
      layoutAnimation: true
    }
  }

  return {
    animationDuration: 500,
    animationDurationUpdate: 300,
    tooltip: {
      trigger: 'item',
      confine: true,
      backgroundColor: 'rgba(255, 255, 255, 0.97)',
      borderColor: '#e2e8f0',
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: '#334155', fontSize: 11 },
      extraCssText: 'box-shadow: 0 6px 20px rgba(15, 23, 42, 0.12); border-radius: 8px;',
      formatter: (params: unknown) => formatOntologyGraphTooltip(params as OntologyGraphTooltipParams)
    },
    legend: categories.length
      ? [
          {
            data: categories.map(category => category.name),
            bottom: 2,
            icon: 'circle',
            itemWidth: 8,
            itemHeight: 8,
            itemGap: 12,
            textStyle: { color: '#64748b', fontSize: 10 }
          }
        ]
      : [],
    series: [series] as unknown as EChartsOption['series']
  }
}
