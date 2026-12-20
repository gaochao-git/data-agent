import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import KnowledgeGraphCanvas from '../knowledge/KnowledgeGraphCanvas.vue'
import KnowledgeGraphDirectory from '../knowledge/KnowledgeGraphDirectory.vue'
import { buildKnowledgeGraphOption } from '../knowledge/knowledgeGraphOption'
import { buildKnowledgeDirectoryExpansionGraph } from '../knowledge/knowledgeDirectoryGraph'
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'

vi.mock('echarts', () => ({
  init: vi.fn(() => ({ setOption: vi.fn(), on: vi.fn(), dispose: vi.fn(), resize: vi.fn(), clear: vi.fn() })),
}))

const nodes: KnowledgeGraphNode[] = [
  { id: 'wiki:a', label: '财务 A', type: 'wiki', status: 'draft', degree: 3, group: '财务' },
  { id: 'wiki:b', label: '财务 B', type: 'wiki', status: 'draft', degree: 1, group: '财务' },
  { id: 'wiki:c', label: '孤篇', type: 'wiki', status: 'draft', degree: 1, group: '' },
  { id: 'raw:r1', label: 'SQL 1', type: 'raw', degree: 1, directory: 'ER示例' },
  { id: 'raw:r2', label: 'SQL 2', type: 'raw', degree: 1, directory: 'ER示例' },
  { id: 'raw:root', label: '根目录文件', type: 'raw', degree: 1, directory: '' },
]
const edges: KnowledgeGraphEdge[] = [
  { id: 'cite1', source: 'wiki:a', target: 'raw:r1', label: '引用', relation: 'cites' },
  { id: 'cite2', source: 'wiki:a', target: 'raw:r2', label: '引用', relation: 'cites' },
  { id: 'internal', source: 'wiki:a', target: 'wiki:b', label: '关联', relation: 'links' },
  { id: 'wiki-cross', source: 'wiki:b', target: 'wiki:c', label: '关联', relation: 'links' },
  { id: 'root-cross', source: 'wiki:c', target: 'raw:root', label: '引用', relation: 'cites' },
]

describe('knowledgeDirectoryGraph', () => {
  it('初始按 Wiki group 与 raw directory 显示目录层并合并跨目录边', () => {
    const graph = buildKnowledgeDirectoryExpansionGraph(nodes, edges, [])
    expect(graph.nodes).toHaveLength(4)

    const finance = graph.nodes.find(cluster => cluster.id === 'directory:wiki:财务')
    expect(finance).toMatchObject({ label: '财务', directoryKind: 'wiki', itemCount: 2, internalEdgeCount: 1 })
    expect(graph.nodes.find(cluster => cluster.id === 'directory:wiki:未分组')).toMatchObject({ label: '未分组', itemCount: 1 })
    expect(graph.nodes.find(cluster => cluster.id === 'directory:raw:ER示例')).toMatchObject({ label: 'ER示例', directoryKind: 'raw', itemCount: 2 })
    expect(graph.nodes.find(cluster => cluster.id === 'directory:raw:')).toMatchObject({ label: '根目录', itemCount: 1 })

    const financeNode = graph.nodes.find(node => node.id === 'directory:wiki:财务')
    expect(financeNode).toMatchObject({ type: 'directory', directoryKind: 'wiki', itemCount: 2, internalEdgeCount: 1, degree: 3 })
    const aggregateEdge = graph.edges.find(edge => edge.source === 'directory:wiki:财务' && edge.target === 'directory:raw:ER示例')
    expect(aggregateEdge?.label).toBe('引用 ×2')
    expect(aggregateEdge?.relation).toBe('cites')
    expect(graph.edges).toHaveLength(3)
    expect(graph.edges).not.toContainEqual(expect.objectContaining({ source: 'directory:wiki:财务', target: 'directory:wiki:财务' }))
  })

  it('展开 Wiki 目录簇后保留目录节点、显示其文件并添加包含边', () => {
    const graph = buildKnowledgeDirectoryExpansionGraph(nodes, edges, ['directory:wiki:财务'])
    const members = graph.nodes.filter(node => node.type === 'wiki' && node.id.startsWith('wiki:')).map(node => node.id).sort()
    expect(members).toEqual(['wiki:a', 'wiki:b'])
    expect(graph.nodes.find(node => node.id === 'directory:wiki:财务')?.type).toBe('directory')
    const contains = graph.edges.filter(edge => edge.relation === 'contains')
    expect(contains).toHaveLength(2)
    expect(contains).toEqual(expect.arrayContaining([
      expect.objectContaining({ source: 'directory:wiki:财务', target: 'wiki:a' }),
      expect.objectContaining({ source: 'directory:wiki:财务', target: 'wiki:b' }),
    ]))
    expect(graph.edges.some(edge => edge.source === 'wiki:a' && edge.target === 'wiki:b')).toBe(true)
    expect(graph.edges.some(edge => edge.source === 'wiki:a' && edge.target === 'directory:raw:ER示例')).toBe(true)
  })

  it('目录簇 option 使用目录分类并展示数量和簇内关系 tooltip', () => {
    const graph = buildKnowledgeDirectoryExpansionGraph(nodes, edges, [])
    const option = buildKnowledgeGraphOption(graph.nodes, graph.edges)
    const series = (option.series as Array<Record<string, unknown>>)[0]!
    const data = series.data as Array<Record<string, unknown>>
    const categories = series.categories as Array<{ name: string }>
    expect(categories.map(item => item.name)).toEqual(['Wiki 词条', '原始资料', 'Wiki 目录', '原始资料目录'])
    const finance = data.find(item => item.name === 'directory:wiki:财务')
    expect(finance).toMatchObject({
      displayName: '财务 · 2 项',
      category: 2,
      itemCount: 2,
      internalEdgeCount: 1,
    })
    expect(finance?.symbol).toBeUndefined()
    const tooltip = option.tooltip as { formatter: (params: unknown) => string }
    const text = tooltip.formatter({ dataType: 'node', data: finance })
    expect(text).toContain('Wiki 目录')
    expect(text).toContain('簇内 1 条关系')
    expect(text).toContain('跨目录 3 条关系')
  })
})

const nestedNodes: KnowledgeGraphNode[] = [
  { id: 'raw:promo', label: '晋升材料', type: 'raw', degree: 0, directory: 'gaochao/晋升' },
  { id: 'raw:law', label: '法规材料', type: 'raw', degree: 0, directory: 'gaochao/法律法规' },
  { id: 'raw:project', label: '非现场材料', type: 'raw', degree: 0, directory: 'gaochao/非现场管理项目' },
  { id: 'raw:skill', label: '技能说明', type: 'raw', degree: 0, directory: 'gaochao/非现场管理项目/技能说明' },
  { id: 'wiki:rule', label: '规则', type: 'wiki', degree: 0, group: '知识文档' },
]
const nestedEdges: KnowledgeGraphEdge[] = [
  { id: 'nested-cite-promo', source: 'wiki:rule', target: 'raw:promo', label: '引用' },
  { id: 'nested-cite-law', source: 'wiki:rule', target: 'raw:law', label: '引用' },
]

describe('目录层级展开', () => {
  it('初始展示全部目录层；点目录节点展开其子树文件', () => {
    const initial = buildKnowledgeDirectoryExpansionGraph(nestedNodes, nestedEdges, [])
    expect(initial.nodes.filter(node => node.type === 'directory').map(node => node.label).sort())
      .toEqual(['gaochao', '技能说明', '晋升', '法律法规', '知识文档', '非现场管理项目'].sort())
    expect(initial.nodes.every(node => node.type === 'directory')).toBe(true)
    expect(initial.edges.filter(edge => edge.relation === 'contains')).toHaveLength(4)
    expect(initial.edges.some(edge => edge.source === 'directory:wiki:知识文档' && edge.target === 'directory:raw:gaochao/晋升')).toBe(true)
    expect(initial.edges.some(edge => edge.source === 'directory:wiki:知识文档' && edge.target === 'directory:raw:gaochao/法律法规')).toBe(true)

    const gaochao = buildKnowledgeDirectoryExpansionGraph(nestedNodes, nestedEdges, ['directory:raw:gaochao'])
    expect(gaochao.nodes.filter(node => node.type === 'directory')).toHaveLength(6)
    expect(gaochao.nodes.filter(node => node.type === 'raw').map(node => node.id).sort())
      .toEqual(['raw:law', 'raw:promo', 'raw:project', 'raw:skill'].sort())
    expect(gaochao.edges.filter(edge => edge.relation === 'contains')).toHaveLength(8)
    expect(gaochao.edges).toEqual(expect.arrayContaining([
      expect.objectContaining({ source: 'directory:raw:gaochao/晋升', target: 'raw:promo' }),
      expect.objectContaining({ source: 'directory:raw:gaochao/非现场管理项目/技能说明', target: 'raw:skill' }),
    ]))

    const nonfield = buildKnowledgeDirectoryExpansionGraph(nestedNodes, nestedEdges, ['directory:raw:gaochao/非现场管理项目'])
    expect(nonfield.nodes.filter(node => node.type === 'raw').map(node => node.id).sort()).toEqual(['raw:project', 'raw:skill'])
    expect(nonfield.nodes.filter(node => node.type === 'directory')).toHaveLength(6)

    const skill = buildKnowledgeDirectoryExpansionGraph(nestedNodes, nestedEdges, ['directory:raw:gaochao/非现场管理项目/技能说明'])
    expect(skill.nodes.filter(node => node.type === 'raw').map(node => node.id)).toEqual(['raw:skill'])
  })

  it('默认展示全部目录和文件；点击目录进入只显示该目录子树，面包屑返回全部', async () => {
    const wrapper = mount(KnowledgeGraphDirectory, { props: { nodes: nestedNodes, edges: nestedEdges, scope: '原始资料' } })
    const canvas = wrapper.findComponent(KnowledgeGraphCanvas)
    let shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.filter(node => node.type === 'directory')).toHaveLength(5)
    expect(shown.filter(node => node.type === 'raw').map(node => node.id).sort())
      .toEqual(['raw:law', 'raw:promo', 'raw:project', 'raw:skill'].sort())
    expect(shown.some(node => node.type === 'wiki')).toBe(false)
    expect(wrapper.text()).toContain('9 个节点 · 8 条关系')
    expect(wrapper.find('[data-testid="knowledge-directory-toggle-all"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-directory-drill-nav"]').exists()).toBe(false)

    canvas.vm.$emit('select', 'directory:raw:gaochao/非现场管理项目')
    await nextTick()
    shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.filter(node => node.type === 'directory').map(node => node.id).sort()).toEqual([
      'directory:raw:gaochao/非现场管理项目',
      'directory:raw:gaochao/非现场管理项目/技能说明',
    ].sort())
    expect(shown.filter(node => node.type === 'raw').map(node => node.id).sort()).toEqual(['raw:project', 'raw:skill'])
    expect(wrapper.text()).toContain('4 个节点 · 3 条关系')
    expect(wrapper.find('[data-testid="knowledge-directory-crumb-all"]').text()).toBe('全部')
    expect(wrapper.find('[data-testid="knowledge-directory-crumb-0"]').text()).toBe('gaochao')
    expect(wrapper.find('[data-testid="knowledge-directory-crumb-1"]').text()).toBe('非现场管理项目')
    expect(wrapper.find('[data-testid="knowledge-directory-show-related"]').exists()).toBe(false)
    expect(wrapper.emitted('select')).toBeUndefined()

    canvas.vm.$emit('select', 'directory:raw:gaochao/非现场管理项目/技能说明')
    await nextTick()
    shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.map(node => node.id).sort())
      .toEqual(['directory:raw:gaochao/非现场管理项目/技能说明', 'raw:skill'].sort())
    expect(wrapper.find('[data-testid="knowledge-directory-crumb-2"]').text()).toBe('技能说明')

    await wrapper.find('[data-testid="knowledge-directory-crumb-0"]').trigger('click')
    await nextTick()
    shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.filter(node => node.type === 'directory')).toHaveLength(5)
    expect(shown.filter(node => node.type === 'raw')).toHaveLength(4)

    await wrapper.find('[data-testid="knowledge-directory-crumb-all"]').trigger('click')
    await nextTick()
    shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.filter(node => node.type === 'directory')).toHaveLength(5)
    expect(shown.filter(node => node.type === 'raw')).toHaveLength(4)
    expect(wrapper.find('[data-testid="knowledge-directory-drill-nav"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-directory-show-related"]').exists()).toBe(true)
    wrapper.unmount()
  })
})

describe('KnowledgeGraphDirectory scope 关联过滤', () => {
  it('原始资料默认只显示 raw 自己，勾选关联后显示 Wiki 引用/双链', async () => {
    const wrapper = mount(KnowledgeGraphDirectory, { props: { nodes: nestedNodes, edges: nestedEdges, scope: '原始资料' } })
    const canvas = wrapper.findComponent(KnowledgeGraphCanvas)
    let shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.filter(node => node.type === 'directory' && node.directoryKind === 'raw')).toHaveLength(5)
    expect(shown.filter(node => node.type === 'raw')).toHaveLength(4)
    expect(shown.some(node => node.type === 'wiki')).toBe(false)
    const checkbox = wrapper.find('[data-testid="knowledge-directory-show-related"]')
    expect((checkbox.element as HTMLInputElement).checked).toBe(false)

    await checkbox.setValue(true)
    await nextTick()
    shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.filter(node => node.type === 'directory').some(node => node.label === '知识文档')).toBe(true)
    expect(shown.some(node => node.id === 'wiki:rule')).toBe(true)
    expect((checkbox.element as HTMLInputElement).checked).toBe(true)

    await checkbox.setValue(false)
    await nextTick()
    shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.filter(node => node.type === 'directory').every(node => node.directoryKind === 'raw')).toBe(true)
    expect(shown.some(node => node.type === 'wiki')).toBe(false)
    wrapper.unmount()
  })

  it('Wiki 知识默认只显示 Wiki，勾选关联后才显示原始资料目录', async () => {
    const wrapper = mount(KnowledgeGraphDirectory, { props: { nodes, edges, scope: 'Wiki 知识' } })
    const canvas = wrapper.findComponent(KnowledgeGraphCanvas)
    let shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.filter(node => node.type === 'directory').map(node => node.label).sort()).toEqual(['财务', '未分组'].sort())
    expect(shown.filter(node => node.type === 'wiki')).toHaveLength(3)
    expect(shown.some(node => node.type === 'raw')).toBe(false)

    await wrapper.find('[data-testid="knowledge-directory-show-related"]').setValue(true)
    await nextTick()
    shown = canvas.props('nodes') as KnowledgeGraphNode[]
    expect(shown.filter(node => node.type === 'directory').map(node => node.label).sort())
      .toEqual(['ER示例', '财务', '未分组', '根目录'].sort())
    wrapper.unmount()
  })
})
