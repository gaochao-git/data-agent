import { describe, expect, it } from 'vitest'
import { parseTtlOntologySchema } from '../ontology/ttlOntologySchema'

const SAMPLE_TTL = `@prefix rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix xsd:  <http://www.w3.org/2001/XMLSchema#> .
@prefix :     <https://chatdata.local/ontology/orders#> .

<https://chatdata.local/ontology/orders> a owl:Ontology ;
    rdfs:label "订单域本体"@zh .

:Order a owl:Class ;
    rdfs:label "订单"@zh ;
    rdfs:comment "一笔成交的订单" ;
    owl:hasKey ( :order_id ) .

:Customer a owl:Class ;
    rdfs:label "客户"@zh .

:order_id a owl:DatatypeProperty ;
    rdfs:label "订单号"@zh ;
    rdfs:domain :Order ;
    rdfs:range xsd:string .

:amount a owl:DatatypeProperty ;
    rdfs:label "订单金额"@zh ;
    rdfs:domain :Order ;
    rdfs:range xsd:decimal .

:placedBy a owl:ObjectProperty ;
    rdfs:label "下单客户"@zh ;
    rdfs:domain :Order ;
    rdfs:range :Customer ;
    owl:inverseOf :placedOrders .

:placedOrders a owl:ObjectProperty ;
    rdfs:label "该客户的订单"@zh ;
    rdfs:domain :Customer ;
    rdfs:range :Order .

:orphanRelation a owl:ObjectProperty ;
    rdfs:domain :Order ;
    rdfs:range :Missing .
`

describe('parseTtlOntologySchema', () => {
  it('把 owl:Class 解析成对象类型并带上属性', () => {
    const schema = parseTtlOntologySchema(SAMPLE_TTL)
    const order = schema.objects.find(item => item.object_type_name === 'Order')
    expect(order?.display_name).toBe('订单')
    expect(order?.description).toBe('一笔成交的订单')
    expect(order?.properties?.map(property => property.property_name)).toEqual(['order_id', 'amount'])
  })

  it('标识属性与值类型按 TTL 声明还原', () => {
    const schema = parseTtlOntologySchema(SAMPLE_TTL)
    const properties = schema.objects.find(item => item.object_type_name === 'Order')?.properties || []
    expect(properties.find(property => property.property_name === 'order_id')?.is_identifier).toBe(true)
    expect(properties.find(property => property.property_name === 'amount')?.value_type).toBe('Decimal')
  })

  it('对象属性解析成关系，跳过 inverseOf 反向声明与两端缺失的关系', () => {
    const schema = parseTtlOntologySchema(SAMPLE_TTL)
    expect(schema.relations.map(relation => relation.relation_type_name)).toEqual(['placedBy'])
    expect(schema.relations[0]).toMatchObject({
      from_object_type_name: 'Order',
      to_object_type_name: 'Customer',
      from_display_name: '下单客户'
    })
  })

  it('注释与前后空白不影响解析，空文本返回空结构', () => {
    const commented = `# 注释行\n${SAMPLE_TTL}\n`
    expect(parseTtlOntologySchema(commented).objects.length).toBe(2)
    expect(parseTtlOntologySchema('')).toEqual({ objects: [], relations: [] })
  })
})
