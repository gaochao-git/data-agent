import { describe, expect, it } from 'vitest'
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'
import { buildKnowledgeFlowOption, filterKnowledgeFlowEdges, selectKnowledgeFlowGraph } from '../knowledge/knowledgeFlowOption'

const nodes: KnowledgeGraphNode[] = [
  { id: 'wiki:n1', label: '提交申请', type: 'wiki', degree: 1 },
  { id: 'wiki:n2', label: '审批', type: 'wiki', degree: 2 },
  { id: 'wiki:n3', label: '执行', type: 'wiki', degree: 1 },
  { id: 'wiki:n4', label: '无关节点', type: 'wiki', degree: 0 },
]
const edges: KnowledgeGraphEdge[] = [
  { id: 'flow:n1:n2:next', source: 'wiki:n1', target: 'wiki:n2', label: '下一步', relation: 'next', evidence: '提交后审批' },
  { id: 'flow:n2:n3:condition', source: 'wiki:n2', target: 'wiki:n3', label: '条件', relation: 'condition', evidence: '审批通过后执行' },
  { id: 'cite:n3:n4', source: 'wiki:n3', target: 'wiki:n4', label: '引用', relation: 'cites' },
]

describe('knowledgeFlowOption', () => {
  it('只保留流程关系，按拓扑方向生成 flowchart graph option', () => {
    const flow = selectKnowledgeFlowGraph(nodes, edges)
    expect(flow.edges.map(edge => edge.id)).toEqual(['flow:n1:n2:next', 'flow:n2:n3:condition'])
    expect(flow.nodes.map(node => node.id)).toEqual(['wiki:n1', 'wiki:n2', 'wiki:n3'])
    expect(filterKnowledgeFlowEdges(edges).map(edge => edge.relation)).toEqual(['next', 'condition'])

    const option = buildKnowledgeFlowOption(nodes, edges)
    const series = (option.series as Array<Record<string, unknown>>)[0]!
    expect(series.type).toBe('graph')
    expect(series.layout).toBe('none')
    const data = series.data as Array<Record<string, unknown>>
    const links = series.links as Array<Record<string, unknown>>
    expect(data.map(item => item.name)).toEqual(['wiki:n1', 'wiki:n2', 'wiki:n3'])
    expect(links[0]).toMatchObject({ source: 'wiki:n1', target: 'wiki:n2', name: '下一步' })
    expect(links[0]?.lineStyle).toMatchObject({ type: 'solid', color: '#0ea5e9' })
    expect(links[1]).toMatchObject({ name: '条件' })
    expect(links[1]?.lineStyle).toMatchObject({ type: 'dashed', color: '#f59e0b' })
    expect(buildKnowledgeFlowOption(nodes, [edges[2]!])).toEqual({})
  })
})
