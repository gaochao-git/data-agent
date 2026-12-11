import { describe, expect, it } from 'vitest'
import {
  buildOntologyGraphOption,
  formatOntologyGraphTooltip,
  ONTOLOGY_GRAPH_LABEL_LIMIT
} from '../ontology/ontologyGraphOption'
import type { OntologySchemaGraphModel } from '../ontology/ontologySchemaGraphData'

const model: OntologySchemaGraphModel = {
  nodes: [
    {
      id: 'merchant',
      data: {
        displayName: '特约商户',
        objectTypeName: 'merchant',
        description: '商户主数据',
        status: 'certified',
        degree: 2
      }
    },
    {
      id: 'institution',
      data: {
        displayName: '支付机构',
        objectTypeName: 'institution',
        description: '',
        status: 'experimental',
        degree: 1
      }
    }
  ],
  edges: [
    {
      id: 'merchant_belongs_to_institution',
      source: 'institution',
      target: 'merchant',
      data: {
        relationName: 'supervision_merchant_belongs_to_institution',
        label: '特约商户',
        description: '机构名下商户',
        fromLabel: '名下商户',
        toLabel: '所属机构',
        fromDisplayName: '支付机构',
        toDisplayName: '特约商户'
      }
    }
  ],
  focusNodeId: 'merchant'
}

const firstSeries = (option: ReturnType<typeof buildOntologyGraphOption>) =>
  (option.series as unknown as Record<string, unknown>[])[0] as Record<string, unknown>

describe('ontologyGraphOption', () => {
  it('按状态映射分类和配色，焦点节点尺寸更大', () => {
    const option = buildOntologyGraphOption(model)
    const series = firstSeries(option)
    const nodes = series.data as Record<string, unknown>[]
    const links = series.links as Record<string, unknown>[]
    const categories = series.categories as { name: string; itemStyle: { color: string } }[]

    expect(nodes.map(node => node.name)).toEqual(['merchant', 'institution'])
    expect(nodes[0]).toMatchObject({ displayName: '特约商户', category: 0, value: 2 })
    expect(nodes[1]).toMatchObject({ displayName: '支付机构', category: 1, value: 1 })
    expect(categories.map(category => category.name)).toEqual(['已认证', '试验'])
    expect(links[0]).toMatchObject({ source: 'institution', target: 'merchant', label: '特约商户' })

    const focusSize = Number(nodes[0]?.symbolSize)
    const normalSize = Number(nodes[1]?.symbolSize)
    expect(focusSize).toBeGreaterThan(normalSize)
  })

  it('状态单一时改用身份色并隐藏状态图例', () => {
    const nodes = Array.from({ length: 8 }, (_, index) => ({
      id: `object_${index}`,
      data: {
        displayName: `对象${index}`,
        objectTypeName: `object_${index}`,
        description: '',
        status: 'experimental' as const,
        degree: 0
      }
    }))
    const series = firstSeries(buildOntologyGraphOption({ nodes, edges: [] }))
    const colors = (series.data as Record<string, unknown>[]).map(
      node => (node.itemStyle as { color: string }).color
    )

    expect(series.categories).toEqual([])
    expect(new Set(colors).size).toBeGreaterThan(1)
  })

  it('节点过多时关闭常驻标签', () => {
    const nodes = Array.from({ length: ONTOLOGY_GRAPH_LABEL_LIMIT + 1 }, (_, index) => ({
      id: `object_${index}`,
      data: {
        displayName: `对象${index}`,
        objectTypeName: `object_${index}`,
        description: '',
        status: 'draft' as const,
        degree: 0
      }
    }))
    const series = firstSeries(buildOntologyGraphOption({ nodes, edges: [] }))
    const label = series.label as { show: boolean }

    expect(label.show).toBe(false)
  })

  it('空图谱也能生成可渲染的 option', () => {
    const option = buildOntologyGraphOption({ nodes: [], edges: [] })
    const series = firstSeries(option)

    expect(series.data).toEqual([])
    expect(series.links).toEqual([])
    expect(series.categories).toEqual([])
  })

  it('悬浮信息对业务字段做 HTML 转义', () => {
    const nodeHtml = formatOntologyGraphTooltip({
      dataType: 'node',
      data: {
        displayName: '<script>alert(1)</script>',
        objectTypeName: 'merchant',
        status: 'certified',
        degree: 2,
        description: '<b>注入</b>'
      }
    })
    expect(nodeHtml).toContain('&lt;script&gt;')
    expect(nodeHtml).not.toContain('<script>')
    expect(nodeHtml).toContain('已认证')

    const edgeHtml = formatOntologyGraphTooltip({
      dataType: 'edge',
      data: model.edges[0]?.data as unknown as Record<string, unknown>
    })
    expect(edgeHtml).toContain('支付机构 ⇄ 特约商户')
    expect(edgeHtml).toContain('机构名下商户')
  })
})
