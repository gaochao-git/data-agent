import { describe, expect, it } from 'vitest'
import {
  isModelingOntologyDocument,
  parseModelingObjectDocument,
  parseModelingOntologySchema,
} from '../ontology/modelingOntologySchema'

const MAIN_YAML = `format: chatdata.ontology-modeling
schema_version: 1
datasource_group_name: mysql-fxcjg_ai
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
objects:
  - ref: objects/customer.yaml
  - import_mode: create
    object_type_name: sales_order
    display_name: 订单
    description: 销售订单
    physical_source:
      source_type: mysql
      database: fxcjg_ai
      table: orders
    identifier_properties: [order_id]
    title_property: order_id
    properties:
      - property_name: order_id
        display_name: 订单号
        value_type: Integer
        physical_column: order_id
relations:
  - import_mode: create
    relation_type_name: order_of_customer
    from_object_type_name: sales_order
    to_object_type_name: customer
    from_columns: [customer_id]
    to_columns: [customer_id]
`

const CUSTOMER_YAML = `format: chatdata.ontology-object
schema_version: 1
object:
  import_mode: create
  object_type_name: customer
  display_name: 客户
  physical_source:
    source_type: mysql
    database: fxcjg_ai
    table: customers
  identifier_properties: [customer_id]
  properties:
    - property_name: customer_id
      display_name: 客户编号
      value_type: String
      physical_column: customer_id
    - property_name: customer_name
      display_name: 客户名称
      value_type: String
      physical_column: name
`

describe('modelingOntologySchema', () => {
  it('detects only chatdata ontology YAML documents', () => {
    expect(isModelingOntologyDocument(MAIN_YAML)).toBe(true)
    expect(isModelingOntologyDocument(CUSTOMER_YAML)).toBe(true)
    expect(isModelingOntologyDocument('name: 普通配置文件\nversion: 1')).toBe(false)
  })

  it('keeps refs unresolved until object files are supplied', () => {
    const schema = parseModelingOntologySchema(MAIN_YAML)

    expect(schema.refs).toEqual(['objects/customer.yaml'])
    expect(schema.objects.map(item => item.object_type_name)).toEqual(['sales_order'])
    expect(schema.relations).toEqual([])
  })

  it('merges referenced object files and resolves relations', () => {
    const schema = parseModelingOntologySchema(MAIN_YAML, [CUSTOMER_YAML])

    expect(schema.objects.map(item => item.object_type_name)).toEqual(['sales_order', 'customer'])
    expect(schema.relations).toHaveLength(1)
    expect(schema.relations[0]?.relation_type_name).toBe('order_of_customer')
  })

  it('maps identifier and title flags onto properties', () => {
    const schema = parseModelingOntologySchema(MAIN_YAML, [CUSTOMER_YAML])
    const salesOrder = schema.objects.find(item => item.object_type_name === 'sales_order')

    expect(salesOrder?.properties?.[0]).toMatchObject({
      property_name: 'order_id',
      display_name: '订单号',
      value_type: 'Integer',
      is_identifier: true,
      is_title: true,
    })
  })

  it('returns empty schema for non ontology YAML and broken YAML', () => {
    expect(parseModelingOntologySchema('name: other').objects).toEqual([])
    expect(parseModelingOntologySchema('format: chatdata.ontology-modeling\nobjects: [').objects).toEqual([])
  })

  it('parses a single object document', () => {
    const object = parseModelingObjectDocument(CUSTOMER_YAML)

    expect(object?.object_type_name).toBe('customer')
    expect(object?.properties?.map(item => item.property_name)).toEqual(['customer_id', 'customer_name'])
    expect(parseModelingObjectDocument(MAIN_YAML)).toBeNull()
  })
})
