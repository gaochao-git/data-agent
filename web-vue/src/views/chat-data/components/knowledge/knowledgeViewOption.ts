import type { EChartsOption } from 'echarts'
import type {
  KnowledgeGraphEdge,
  KnowledgeGraphNode,
  KnowledgeViewKind,
  KnowledgeViewRecord,
} from '../../types/knowledge'
import { buildKnowledgeErOption } from './knowledgeErOption'
import { buildKnowledgeMindmapOption, type KnowledgeMindmapTree } from './knowledgeMindmapOption'

export const KNOWLEDGE_VIEW_KIND_LABELS: Record<KnowledgeViewKind, string> = {
  mindmap: '脑图',
  knowledge: '知识图谱',
  er: 'ER 图',
  architecture: '系统架构图',
  workflow: '工作流图',
  html: 'HTML 视图',
}

export interface KnowledgeViewRender {
  option: EChartsOption
  nodeCount: number
  edgeCount: number
  hasGraph: boolean
  label: string
}

const asGraph = (view: KnowledgeViewRecord): { nodes: KnowledgeGraphNode[]; edges: KnowledgeGraphEdge[] } => {
  const degree = new Map<string, number>()
  for (const edge of view.data.edges) {
    degree.set(edge.source, (degree.get(edge.source) || 0) + 1)
    degree.set(edge.target, (degree.get(edge.target) || 0) + 1)
  }
  const nodes: KnowledgeGraphNode[] = view.data.nodes.map(node => ({
    id: node.id,
    label: node.label,
    type: 'wiki',
    degree: degree.get(node.id) || 0,
    summary: node.summary,
  }))
  const edges: KnowledgeGraphEdge[] = view.data.edges.map(edge => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    label: edge.label || edge.relation,
    relation: edge.relation,
    evidence: edge.evidence,
  }))
  return { nodes, edges }
}

const buildMindmapTreeFromView = (view: KnowledgeViewRecord): KnowledgeMindmapTree => {
  const nodeById = new Map(view.data.nodes.map(node => [node.id, node]))
  const childIds = new Map<string, string[]>()
  const hasParent = new Set<string>()
  for (const edge of view.data.edges) {
    if (edge.relation !== 'parent_of' || !nodeById.has(edge.source) || !nodeById.has(edge.target)) continue
    childIds.set(edge.source, [...(childIds.get(edge.source) || []), edge.target])
    hasParent.add(edge.target)
  }
  const visited = new Set<string>()
  const build = (id: string): KnowledgeMindmapTree | null => {
    if (visited.has(id)) return null
    const source = nodeById.get(id)
    if (!source) return null
    visited.add(id)
    return {
      name: id,
      displayName: source.label,
      nodeId: id,
      kind: 'group',
      children: (childIds.get(id) || [])
        .map(childId => build(childId))
        .filter((child): child is KnowledgeMindmapTree => child !== null),
    }
  }
  const children = view.data.nodes
    .filter(node => !hasParent.has(node.id))
    .map(node => build(node.id))
    .filter((child): child is KnowledgeMindmapTree => child !== null)
  for (const node of view.data.nodes) {
    if (visited.has(node.id)) continue
    const orphan = build(node.id)
    if (orphan) children.push(orphan)
  }
  if (children.length === 1) return { ...children[0]!, kind: 'root' }
  return { name: `mindmap:view:${view.id}`, displayName: view.title, kind: 'root', children }
}

const buildConceptGraphOption = (view: KnowledgeViewRecord): EChartsOption => {
  const { nodes, edges } = asGraph(view)
  return {
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: (params: unknown) => {
        const param = (Array.isArray(params) ? params[0] : params) as {
          dataType?: string
          data?: { displayName?: string; name?: string; label?: string; evidence?: string; degree?: number }
        } | undefined
        if (!param?.data) return ''
        if (param.dataType === 'edge') {
          return `${param.data.label || param.data.name || ''}${param.data.evidence ? `<br/>证据：${param.data.evidence}` : ''}`
        }
        return `${param.data.displayName || param.data.name || ''}${param.data.degree ? ` · 连接 ${param.data.degree}` : ''}`
      },
    },
    series: [
      {
        type: 'graph',
        layout: 'force',
        roam: true,
        draggable: true,
        zoom: 0.92,
        categories: [{ name: '视图概念' }],
        data: nodes.map(node => ({
          name: node.id,
          displayName: node.label,
          degree: node.degree,
          category: 0,
          symbolSize: Math.min(46, 16 + Math.sqrt(Math.max(0, node.degree)) * 10),
          label: { show: true },
        })),
        links: edges.map(edge => ({
          source: edge.source,
          target: edge.target,
          name: edge.label,
          label: edge.label,
          evidence: edge.evidence,
        })),
        label: {
          position: 'right',
          distance: 6,
          color: '#475569',
          fontSize: 11,
          formatter: (params: unknown) => {
            const label = (params as { data?: { displayName?: string } }).data?.displayName || ''
            return label.length > 24 ? `${label.slice(0, 24)}…` : label
          },
        },
        edgeSymbol: ['none', 'arrow'],
        edgeSymbolSize: 4,
        edgeLabel: { show: true, fontSize: 10, color: '#64748b', formatter: (params: unknown) => String((params as { data?: { name?: string } }).data?.name || '') },
        lineStyle: { color: '#cbd5e1', curveness: 0.1, opacity: 0.7, width: 1 },
        emphasis: { focus: 'adjacency', lineStyle: { width: 2, opacity: 1 } },
        force: { repulsion: 260, edgeLength: [80, 180], gravity: 0.1 },
      },
    ],
  } as EChartsOption
}

export const buildKnowledgeViewRender = (view: KnowledgeViewRecord): KnowledgeViewRender => {
  const label = KNOWLEDGE_VIEW_KIND_LABELS[view.kind] || view.kind
  if (view.kind === 'html' || view.kind === 'architecture' || view.kind === 'workflow') {
    return { option: {}, nodeCount: 0, edgeCount: 0, hasGraph: false, label }
  }
  let option: EChartsOption = {}
  if (view.kind === 'mindmap') {
    option = buildKnowledgeMindmapOption(buildMindmapTreeFromView(view))
  } else if (view.kind === 'er') {
    option = buildKnowledgeErOption(view)
  } else {
    option = buildConceptGraphOption(view)
  }
  return {
    option,
    nodeCount: view.data.nodes.length,
    edgeCount: view.data.edges.length,
    hasGraph: Object.keys(option).length > 0,
    label,
  }
}
