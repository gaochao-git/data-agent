import type { EChartsOption } from 'echarts'
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'

export const FLOW_RELATION_LABELS: Record<string, string> = {
  next: '下一步',
  condition: '条件',
  approval: '审批',
}

const FLOW_RELATION_COLORS: Record<string, string> = {
  next: '#0ea5e9',
  condition: '#f59e0b',
  approval: '#10b981',
}

const FLOW_RELATION_LINE_TYPES: Record<string, 'solid' | 'dashed' | 'dotted'> = {
  next: 'solid',
  condition: 'dashed',
  approval: 'dotted',
}

const escapeHtml = (value: unknown): string => String(value ?? '').replace(
  /[&<>"']/g,
  char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char] ?? char,
)

const shortLabel = (value: unknown): string => {
  const text = String(value ?? '')
  return text.length > 18 ? `${text.slice(0, 18)}…` : text
}

export const isFlowRelation = (relation?: string): boolean => Boolean(relation && FLOW_RELATION_LABELS[relation])

export const filterKnowledgeFlowEdges = (edges: KnowledgeGraphEdge[]): KnowledgeGraphEdge[] => (
  edges.filter(edge => isFlowRelation(edge.relation))
)

interface FlowGraph {
  nodes: KnowledgeGraphNode[]
  edges: KnowledgeGraphEdge[]
}

export const selectKnowledgeFlowGraph = (nodes: KnowledgeGraphNode[], edges: KnowledgeGraphEdge[]): FlowGraph => {
  const nodeMap = new Map(nodes.map(node => [node.id, node]))
  const flowEdges = filterKnowledgeFlowEdges(edges).filter(edge => nodeMap.has(edge.source) && nodeMap.has(edge.target))
  const ids = new Set(flowEdges.flatMap(edge => [edge.source, edge.target]))
  return { nodes: nodes.filter(node => ids.has(node.id)), edges: flowEdges }
}

const computeLevels = (nodeIds: string[], edges: KnowledgeGraphEdge[]): Map<string, number> => {
  const outgoing = new Map<string, string[]>()
  const indegree = new Map(nodeIds.map(id => [id, 0]))
  for (const edge of edges) {
    outgoing.set(edge.source, [...(outgoing.get(edge.source) ?? []), edge.target])
    indegree.set(edge.target, (indegree.get(edge.target) ?? 0) + 1)
  }
  const levels = new Map<string, number>()
  const queue = [...nodeIds].filter(id => indegree.get(id) === 0).sort()
  for (let cursor = 0; cursor < queue.length; cursor += 1) {
    const current = queue[cursor]!
    const currentLevel = levels.get(current) ?? 0
    for (const target of outgoing.get(current) ?? []) {
      levels.set(target, Math.max(levels.get(target) ?? 0, currentLevel + 1))
      indegree.set(target, (indegree.get(target) ?? 0) - 1)
      if (indegree.get(target) === 0) queue.push(target)
    }
  }
  // 环形流程（审批回退等）没有 Kahn 入度为 0 的入口：剩余节点各自占一层，避免重叠。
  let fallback = Math.max(0, ...levels.values()) + 1
  for (const id of [...nodeIds].sort()) {
    if (levels.has(id)) continue
    levels.set(id, fallback)
    fallback += 1
  }
  return levels
}

export const buildKnowledgeFlowOption = (nodes: KnowledgeGraphNode[], edges: KnowledgeGraphEdge[]): EChartsOption => {
  const flow = selectKnowledgeFlowGraph(nodes, edges)
  if (!flow.edges.length) return {}
  const levels = computeLevels(flow.nodes.map(node => node.id), flow.edges)
  const layerMap = new Map<number, string[]>()
  for (const node of flow.nodes) {
    const level = levels.get(node.id) ?? 0
    layerMap.set(level, [...(layerMap.get(level) ?? []), node.id])
  }
  const nodeMap = new Map(flow.nodes.map(node => [node.id, node]))
  const data = flow.nodes.map(node => {
    const level = levels.get(node.id) ?? 0
    const layer = layerMap.get(level) ?? []
    const row = Math.max(0, layer.indexOf(node.id))
    return {
      name: node.id,
      displayName: node.label,
      kind: node.wiki_type || node.type,
      x: level * 250,
      y: (row - (layer.length - 1) / 2) * 100,
      symbol: 'roundRect',
      symbolSize: [Math.min(190, Math.max(90, node.label.length * 13 + 28)), 36],
      itemStyle: { color: '#f0f9ff', borderColor: '#7dd3fc', borderWidth: 1.5 },
      label: { color: '#0c4a6e' },
    }
  })
  const links = flow.edges.map(edge => ({
    source: edge.source,
    target: edge.target,
    name: FLOW_RELATION_LABELS[edge.relation || ''] || edge.relation || '',
    relation: edge.relation,
    evidence: edge.evidence || '',
    lineStyle: {
      color: FLOW_RELATION_COLORS[edge.relation || ''] || '#94a3b8',
      type: FLOW_RELATION_LINE_TYPES[edge.relation || ''] || 'solid',
      width: 1.6,
      opacity: 0.85,
    },
  }))
  return {
    animationDuration: 400,
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: (params: unknown) => {
        const param = (Array.isArray(params) ? params[0] : params) as {
          dataType?: string
          data?: { displayName?: string; relation?: string; evidence?: string; source?: string; target?: string }
        } | undefined
        if (!param?.data) return ''
        if (param.dataType === 'edge') {
          const source = escapeHtml(nodeMap.get(param.data.source || '')?.label || param.data.source || '')
          const target = escapeHtml(nodeMap.get(param.data.target || '')?.label || param.data.target || '')
          const evidence = param.data.evidence ? `<br/>证据：${escapeHtml(param.data.evidence)}` : ''
          return `${source} → ${target}<br/>${escapeHtml(FLOW_RELATION_LABELS[param.data.relation || ''] || '')}${evidence}`
        }
        return `<b>${escapeHtml(param.data.displayName || '')}</b>`
      },
      backgroundColor: 'rgba(255, 255, 255, 0.98)',
      borderColor: '#e2e8f0',
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: '#334155', fontSize: 11 },
      extraCssText: 'box-shadow: 0 6px 20px rgba(15, 23, 42, 0.12); border-radius: 8px;',
    },
    series: [
      {
        type: 'graph',
        layout: 'none',
        roam: true,
        draggable: true,
        zoom: 0.9,
        data,
        links,
        label: {
          show: true,
          position: 'inside',
          color: '#0c4a6e',
          fontSize: 11,
          fontWeight: 500,
          formatter: (params: unknown) => shortLabel((params as { data?: { displayName?: string } }).data?.displayName),
        },
        edgeSymbol: ['none', 'arrow'],
        edgeSymbolSize: 6,
        edgeLabel: {
          show: true,
          formatter: (params: unknown) => (params as { data?: { name?: string } }).data?.name || '',
          color: '#64748b',
          fontSize: 10,
        },
        emphasis: {
          focus: 'adjacency',
          label: { show: true, fontWeight: 600 },
          lineStyle: { width: 2.5, opacity: 1 },
        },
        blur: { itemStyle: { opacity: 0.18 }, lineStyle: { opacity: 0.08 }, label: { opacity: 0.18 } },
      },
    ],
  } as EChartsOption
}
