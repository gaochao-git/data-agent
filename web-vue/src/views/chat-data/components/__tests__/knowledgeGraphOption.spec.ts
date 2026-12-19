import { describe, expect, it } from 'vitest'
import { buildKnowledgeGraphOption } from '../knowledge/knowledgeGraphOption'
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'

const nodes: KnowledgeGraphNode[] = [
  { id: 'wiki:概念一', label: '概念一', type: 'wiki', status: 'reviewed', degree: 3 },
  { id: 'wiki:概念二', label: '概念二', type: 'wiki', status: 'draft', degree: 1 },
  { id: 'raw:raw-1', label: '原始资料 A', type: 'raw', degree: 2 },
]
const edges: KnowledgeGraphEdge[] = [
  { id: 'cite:wiki:概念一:raw-1', source: 'wiki:概念一', target: 'raw:raw-1', label: '引用' },
  { id: 'link:概念一:概念二', source: 'wiki:概念一', target: 'wiki:概念二', label: '关联' },
  { id: 'broken', source: 'wiki:不存在', target: 'raw:raw-1', label: '无效' },
]

describe('buildKnowledgeGraphOption', () => {
  it('把知识图谱节点/关系转换成 ECharts graph 数据', () => {
    const option = buildKnowledgeGraphOption(nodes, edges)
    const series = (option.series as Array<Record<string, unknown>>)[0]!
    const data = series.data as Array<Record<string, unknown>>
    const links = series.links as Array<Record<string, unknown>>
    expect(series.type).toBe('graph')
    expect(data.map(item => item.name)).toEqual(['wiki:概念一', 'wiki:概念二', 'raw:raw-1'])
    expect(data.map(item => item.category)).toEqual([0, 0, 1])
    expect(data[0]?.itemStyle).toEqual({ borderColor: '#10b981', borderWidth: 2.5 })
    expect(data[1]?.itemStyle).toBeUndefined()
    expect(links).toEqual([
      { source: 'wiki:概念一', target: 'raw:raw-1', name: '引用' },
      { source: 'wiki:概念一', target: 'wiki:概念二', name: '关联' },
    ])
    const categories = series.categories as Array<{ name: string }>
    expect(categories.map(item => item.name)).toEqual(['Wiki 词条', '原始资料'])
    expect(series.roam).toBe(true)
    expect(series.draggable).toBe(true)
  })

  it('没有节点时返回空 option 并过滤断边', () => {
    expect(buildKnowledgeGraphOption([], edges)).toEqual({})
    const option = buildKnowledgeGraphOption(nodes, [edges[2]!])
    const series = (option.series as Array<Record<string, unknown>>)[0]!
    expect(series.links).toEqual([])
  })
})
