import { describe, expect, it } from 'vitest'
import type { KnowledgeViewRecord } from '../../types/knowledge'
import { buildKnowledgeViewRender } from '../knowledge/knowledgeViewOption'

const erView: KnowledgeViewRecord = {
  id: 'view-er-1', owner_type: 'wiki', owner_id: 'wiki-er', kind: 'er', title: '订单库 ER',
  status: 'draft', origin: 'llm', created_at: '', updated_at: '',
  data: {
    nodes: [
      {
        id: 'orders', label: 'orders', summary: '订单表',
        columns: [
          { name: 'id', type: 'bigint', primary_key: true, nullable: false },
          { name: 'user_id', type: 'bigint', nullable: false, comment: '下单用户' },
        ],
      },
      { id: 'users', label: 'users', columns: [{ name: 'id', type: 'bigint', primary_key: true }] },
    ],
    edges: [{
      id: 'fk1', source: 'orders', target: 'users', relation: 'many_to_one', label: '下单用户',
      source_columns: ['user_id'], target_columns: ['id'],
    }],
  },
}

describe('knowledgeViewOption ER', () => {
  it('ER view 只渲染表级总览，节点带字段数，边带外键列', () => {
    const render = buildKnowledgeViewRender(erView)
    expect(render.label).toBe('ER 图')
    expect(render.nodeCount).toBe(2)
    expect(render.edgeCount).toBe(1)
    expect(render.hasGraph).toBe(true)
    const series = (render.option.series as Array<Record<string, unknown>>)[0]!
    expect(series.type).toBe('graph')
    expect(series.layout).toBe('force')
    const data = series.data as Array<Record<string, unknown>>
    expect(data[0]).toMatchObject({ name: 'orders', displayName: 'orders', columnCount: 2 })
    const links = series.links as Array<Record<string, unknown>>
    expect(links[0]).toMatchObject({ source: 'orders', target: 'users', sourceColumns: ['user_id'], targetColumns: ['id'] })
  })

  it('超过 40 张表时切换为圆形布局避免大量力导向计算', () => {
    const many = { ...erView, data: { nodes: Array.from({ length: 45 }, (_, i) => ({ id: `t${i}`, label: `表${i}` })), edges: [] } }
    const render = buildKnowledgeViewRender(many)
    const series = (render.option.series as Array<Record<string, unknown>>)[0]!
    expect(series.layout).toBe('circular')
  })
})
