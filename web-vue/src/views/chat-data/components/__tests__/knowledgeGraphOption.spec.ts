import { describe, expect, it } from 'vitest'
import { buildKnowledgeGraphOption } from '../knowledge/knowledgeGraphOption'
import { buildKnowledgeConceptGraphOption } from '../knowledge/knowledgeConceptGraphOption'
import type { KnowledgeConceptGraphEdge, KnowledgeConceptGraphNode, KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'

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
    const categories = series.categories as Array<{ name: string; itemStyle: { color: string } }>
    expect(categories.map(item => item.name)).toEqual(['Wiki 词条', '原始资料'])
    expect(categories.map(item => item.itemStyle.color)).toEqual(['#3b82f6', '#f59e0b'])
    expect(series.roam).toBe(true)
    expect(series.draggable).toBe(true)
    const tooltip = option.tooltip as { formatter: (params: unknown) => string }
    expect(tooltip.formatter({ dataType: 'node', data: data[0] })).toContain('Wiki 词条')
    expect(tooltip.formatter({ dataType: 'edge', data: links[0] })).toContain('引用')
  })

  it('补齐目录与步骤分类色，并按引用/双链/包含关系给边分色', () => {
    const paletteNodes: KnowledgeGraphNode[] = [
      { id: 'wiki:a', label: 'A', type: 'wiki', status: 'draft', degree: 2, group: '主题' },
      { id: 'wiki:b', label: 'B', type: 'wiki', status: 'draft', degree: 1, group: '主题' },
      { id: 'raw:r', label: 'R', type: 'raw', degree: 1, directory: '资料' },
      { id: 'directory:raw:资料', label: '资料', type: 'directory', directoryKind: 'raw', degree: 1, itemCount: 1 },
      { id: 'step:1', label: '步骤', type: 'step', degree: 1 },
    ]
    const paletteEdges: KnowledgeGraphEdge[] = [
      { id: 'c', source: 'wiki:a', target: 'raw:r', label: '引用', relation: 'cites' },
      { id: 'l', source: 'wiki:a', target: 'wiki:b', label: '关联', relation: 'links' },
      { id: 'h', source: 'directory:raw:资料', target: 'raw:r', label: '包含', relation: 'contains' },
    ]
    const option = buildKnowledgeGraphOption(paletteNodes, paletteEdges)
    const series = (option.series as Array<Record<string, unknown>>)[0]!
    const categories = series.categories as Array<{ name: string; itemStyle: { color: string } }>
    expect(categories.map(item => item.name)).toEqual(['Wiki 词条', '原始资料', 'Wiki 目录', '原始资料目录', '流程步骤'])
    expect(categories.map(item => item.itemStyle.color)).toEqual(['#3b82f6', '#f59e0b', '#8b5cf6', '#14b8a6', '#e11d48'])
    const data = series.data as Array<Record<string, unknown>>
    expect(data.find(item => item.name === 'directory:raw:资料')?.category).toBe(3)
    expect(data.find(item => item.name === 'step:1')?.category).toBe(4)
    const links = series.links as Array<{ name: string; lineStyle?: Record<string, unknown> }>
    expect(links.find(link => link.name === '引用')?.lineStyle).toMatchObject({ color: '#60a5fa', width: 1.25 })
    expect(links.find(link => link.name === '关联')?.lineStyle).toMatchObject({ color: '#a78bfa', width: 1.25 })
    expect(links.find(link => link.name === '包含')?.lineStyle).toMatchObject({ color: '#94a3b8', type: 'dashed' })
  })

  it('目录标签优先显示，并在 tooltip 展示完整多层目录路径', () => {
    const directory: KnowledgeGraphNode = {
      id: 'directory:raw:gaochao/非现场管理项目/技能说明', label: '技能说明', type: 'directory',
      directoryKind: 'raw', degree: 0, itemCount: 1,
    }
    const file: KnowledgeGraphNode = {
      id: 'raw:skill', label: '测试2.docx', type: 'raw', degree: 1,
      directory: 'gaochao/非现场管理项目/技能说明',
    }
    const option = buildKnowledgeGraphOption(
      [directory, file],
      [{ id: 'contains-skill', source: directory.id, target: file.id, label: '包含', relation: 'contains' }],
    )
    const series = (option.series as Array<Record<string, unknown>>)[0]!
    const data = series.data as Array<Record<string, unknown>>
    const directoryIndex = data.findIndex(item => item.name === directory.id)
    const fileIndex = data.findIndex(item => item.name === file.id)
    expect(data[directoryIndex]?.directoryPath).toBe('gaochao/非现场管理项目/技能说明')
    const labelLayout = series.labelLayout as (params: { dataIndex?: number }) => { hideOverlap?: boolean }
    expect(labelLayout({ dataIndex: directoryIndex })).toEqual({ hideOverlap: false })
    expect(labelLayout({ dataIndex: fileIndex })).toEqual({ hideOverlap: true })
    const tooltip = option.tooltip as { formatter: (params: unknown) => string }
    expect(tooltip.formatter({ dataType: 'node', data: data[directoryIndex] }))
      .toContain('目录路径：gaochao/非现场管理项目/技能说明')
  })

  it('没有节点时返回空 option 并过滤断边', () => {
    expect(buildKnowledgeGraphOption([], edges)).toEqual({})
    const option = buildKnowledgeGraphOption(nodes, [edges[2]!])
    const series = (option.series as Array<Record<string, unknown>>)[0]!
    expect(series.links).toEqual([])
  })
})


const conceptNodes: KnowledgeConceptGraphNode[] = [
  { id: 'a', label: '概念 A', type: 'document', community: '主题', source_file: 'a.md', source_location: 'L1', degree: 1 },
  { id: 'b', label: '概念 B', type: 'concept', community: '主题', source_file: 'b.md', source_location: '', degree: 1 },
]
const conceptEdges: KnowledgeConceptGraphEdge[] = [
  { source: 'a', target: 'b', relation: 'semantically_similar_to', confidence: 'AMBIGUOUS', confidence_score: 0.4, source_file: 'a.md' },
  { source: 'a', target: 'missing', relation: 'references', confidence: 'EXTRACTED', confidence_score: 1, source_file: 'a.md' },
]

describe('buildKnowledgeConceptGraphOption', () => {
  it('按实体类型分类、按置信度区分关系线，并生成实体/关系 tooltip', () => {
    const option = buildKnowledgeConceptGraphOption(conceptNodes, conceptEdges)
    const series = (option.series as Array<Record<string, unknown>>)[0]!
    const data = series.data as Array<Record<string, unknown>>
    const links = series.links as Array<Record<string, unknown>>
    expect(data.map(item => item.category)).toEqual([0, 1])
    expect((series.categories as Array<{ name: string }>).map(item => item.name)).toEqual(['文档', '概念'])
    expect(links).toHaveLength(1)
    expect(links[0]?.lineStyle).toMatchObject({ type: 'dashed', color: '#fbbf24' })
    const tooltip = option.tooltip as { formatter: (params: unknown) => string }
    expect(tooltip.formatter({ dataType: 'node', data: data[0] })).toContain('文档')
    expect(tooltip.formatter({ dataType: 'edge', data: links[0] })).toContain('semantically_similar_to')
    expect(buildKnowledgeConceptGraphOption([], conceptEdges)).toEqual({})
  })
})
