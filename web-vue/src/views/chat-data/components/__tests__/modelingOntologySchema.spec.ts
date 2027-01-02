import { describe, expect, it } from 'vitest'
import {
  isModelingOntologyDocument,
  parseModelingObjectDocument,
  parseModelingOntologySchema,
} from '../ontology/modelingOntologySchema'

const MAIN_YAML = `format: chatdata.ontology-modeling
schema_version: 1
ontology:
  ontology_name: ecommerce
  display_name: 电商本体
objects:
  - ref: objects/customer.yaml
  - object_type_name: sales_order
    display_name: 订单
    description: 销售订单
    identifier_properties: [order_id]
    title_property: order_id
    properties:
      - property_name: order_id
        display_name: 订单号
        value_type: Integer
relations:
  - relation_type_name: order_of_customer
    from_object_type_name: sales_order
    to_object_type_name: customer
    from_columns: [customer_id]
    to_columns: [customer_id]
`

const CUSTOMER_YAML = `format: chatdata.ontology-object
schema_version: 1
object:
  object_type_name: customer
  display_name: 客户
  identifier_properties: [customer_id]
  properties:
    - property_name: customer_id
      display_name: 客户编号
      value_type: String
    - property_name: customer_name
      display_name: 客户名称
      value_type: String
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

describe('modelingOntologySchema backing relations', () => {
  it('parses backing_object kind, many_to_many multiplicity and backing fields', () => {
    const yaml = `format: chatdata.ontology-modeling
objects:
  - object_type_name: doctor
  - object_type_name: patient
  - object_type_name: visit
relations:
  - relation_type_name: doctor_patients
    relation_kind: backing_object
    from_object_type_name: doctor
    to_object_type_name: patient
    multiplicity: many_to_many
    backing_object_type_name: visit
    left_to_backing_link_type_name: visit_doctor
    backing_to_right_link_type_name: visit_patient
  - relation_type_name: visit_doctor
    from_object_type_name: visit
    to_object_type_name: doctor
    multiplicity: one_to_one
    from_columns: [doctor_id]
    to_columns: [id]
`
    const schema = parseModelingOntologySchema(yaml)

    expect(schema.relations[0]).toMatchObject({
      relation_type_name: 'doctor_patients',
      relation_kind: 'backing_object',
      multiplicity: 'many_to_many',
      backing_object_type_name: 'visit',
      left_to_backing_link_type_name: 'visit_doctor',
      backing_to_right_link_type_name: 'visit_patient',
      from_columns: [],
      to_columns: [],
    })
    expect(schema.relations[1]).toMatchObject({
      relation_kind: 'foreign_key',
      multiplicity: 'one_to_one',
    })
  })

  it('defaults omitted relation_kind to foreign_key and multiplicity to many_to_one', () => {
    const schema = parseModelingOntologySchema(MAIN_YAML, [CUSTOMER_YAML])
    expect(schema.relations[0]).toMatchObject({
      relation_kind: 'foreign_key',
      multiplicity: 'many_to_one',
    })
  })
})
