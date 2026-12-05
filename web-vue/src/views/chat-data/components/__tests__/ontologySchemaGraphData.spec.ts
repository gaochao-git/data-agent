import { describe, expect, it } from 'vitest'
import type { OntologyObjectTypeItem, OntologyRelationTypeItem } from '../../types'
import {
  buildOntologySchemaGraphModel,
  relationLabel,
  relationSideLabels
} from '../ontology/ontologySchemaGraphData'

const objectType = (name: string, displayName: string): OntologyObjectTypeItem => ({
  object_type_name: name,
  display_name: displayName,
  description: '',
  status: 'certified',
  ontology_id: 1,
  deprecation_reason: '',
  deprecated_until: '',
  successor_object_type_name: ''
})

const relationType = (
  name: string,
  from: string,
  to: string,
  overrides: Partial<OntologyRelationTypeItem> = {}
): OntologyRelationTypeItem => ({
  relation_type_name: name,
  from_object_type_name: from,
  to_object_type_name: to,
  from_columns: ['from_key'],
  to_columns: ['to_key'],
  multiplicity: 'many_to_one',
  from_display_name: '',
  to_display_name: '',
  from_verbalize: '',
  to_verbalize: '',
  description: '',
  status: 'certified',
  ...overrides
})

describe('ontologySchemaGraphData', () => {
  it('过滤悬空关系，补齐节点展示信息并保证重复关系 ID 唯一', () => {
    const model = buildOntologySchemaGraphModel(
      [objectType('merchant', '特约商户'), objectType('institution', '支付机构')],
      [
        relationType('supervision_merchant_belongs_to_institution', 'merchant', 'institution'),
        relationType('supervision_merchant_belongs_to_institution', 'merchant', 'institution'),
        relationType('dangling', 'merchant', 'missing')
      ]
    )

    expect(model.nodes.map(node => node.data)).toEqual([
      {
        displayName: '特约商户',
        objectTypeName: 'merchant',
        description: '',
        status: 'certified',
        degree: 2
      },
      {
        displayName: '支付机构',
        objectTypeName: 'institution',
        description: '',
        status: 'certified',
        degree: 2
      }
    ])
    expect(model.edges.map(edge => edge.id)).toEqual([
      'supervision_merchant_belongs_to_institution',
      'supervision_merchant_belongs_to_institution__2'
    ])
    expect(model.edges[0]).toMatchObject({
      source: 'institution',
      target: 'merchant'
    })
    expect(model.edges[0]?.data.label).toBe('特约商户')
  })

  it('两侧导航名按各自出发方向解释，缺省时使用目的地对象名', () => {
    expect(
      relationSideLabels(
        relationType('supervision_terminal_belongs_to_merchant', 'terminal', 'merchant', {
          from_display_name: '所属商户',
          to_display_name: '名下终端'
        }),
        '支付终端',
        '特约商户'
      )
    ).toEqual({ fromSide: '所属商户', toSide: '名下终端' })
    expect(
      relationSideLabels(
        relationType('supervision_terminal_belongs_to_merchant', 'terminal', 'merchant'),
        '支付终端',
        '特约商户'
      )
    ).toEqual({ fromSide: '特约商户', toSide: '支付终端' })
    expect(
      relationLabel(
        relationType('supervision_terminal_belongs_to_merchant', 'terminal', 'merchant'),
        '支付终端',
        '特约商户'
      )
    ).toBe('支付终端')
  })

  it('选择连接度最高的对象作为放射布局中心', () => {
    const model = buildOntologySchemaGraphModel(
      [
        objectType('institution', '支付机构'),
        objectType('merchant', '特约商户'),
        objectType('terminal', '支付终端'),
        objectType('customer', '客户'),
        objectType('isolated', '孤立对象')
      ],
      [
        relationType('merchant_belongs_to_institution', 'merchant', 'institution'),
        relationType('terminal_belongs_to_institution', 'terminal', 'institution'),
        relationType('customer_belongs_to_institution', 'customer', 'institution'),
        relationType('terminal_belongs_to_merchant', 'terminal', 'merchant')
      ]
    )

    expect(model.focusNodeId).toBe('institution')
    expect(model.nodes.find(node => node.id === 'institution')?.data.degree).toBe(3)
  })

  it('存在并列核心或全是孤立对象时，不随意指定视觉中心', () => {
    const tied = buildOntologySchemaGraphModel(
      [objectType('merchant', '特约商户'), objectType('institution', '支付机构')],
      [relationType('merchant_belongs_to_institution', 'merchant', 'institution')]
    )
    const isolated = buildOntologySchemaGraphModel(
      [objectType('merchant', '特约商户'), objectType('terminal', '支付终端')],
      []
    )

    expect(tied.focusNodeId).toBeUndefined()
    expect(isolated.focusNodeId).toBeUndefined()
    expect(isolated.nodes.every(node => node.data.degree === 0)).toBe(true)
  })

  it('把关系描述和正反向业务语义带入悬浮信息', () => {
    const model = buildOntologySchemaGraphModel(
      [objectType('order', '订单'), objectType('customer', '客户')],
      [
        relationType('order_belongs_to_customer', 'order', 'customer', {
          description: '订单归属客户',
          from_verbalize: '订单下单客户',
          to_verbalize: '客户名下订单'
        })
      ]
    )

    expect(model.edges[0]?.data.description).toBe(
      [
        '订单归属客户',
        '从 订单：订单下单客户 → 客户',
        '从 客户：客户名下订单 → 订单',
        '正向表达：订单下单客户',
        '反向表达：客户名下订单',
        '一条关系类型双向可遍历'
      ].join('\n')
    )
  })
})
