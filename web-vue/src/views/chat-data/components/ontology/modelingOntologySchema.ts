/**
 * chatdata.ontology-modeling bundle（主文件 + 每个对象一个文件）→ 本体图谱数据结构。
 *
 * 只解析图谱展示需要的字段：对象的基本信息/属性/标识键，关系的两端与基数。
 * 主文件 objects 里的 `ref` 需要配合被引用对象文件的正文才能展开。
 * 解析失败返回空结构，由调用方回退到源码视图；这里不抛异常。
 */
import { load } from 'js-yaml'
import type {
  OntologyObjectTypeItem,
  OntologyPropertyItem,
  OntologyRelationTypeItem,
} from '../../types'

export interface ModelingOntologySchema {
  objects: OntologyObjectTypeItem[]
  relations: OntologyRelationTypeItem[]
  /** 主文件里尚未展开的对象文件相对路径 */
  refs: string[]
}

export const MODELING_FORMAT = 'chatdata.ontology-modeling'
export const OBJECT_FORMAT = 'chatdata.ontology-object'
const FORMAT_PATTERN = /^\s*format:\s*['"]?chatdata\.ontology-(?:modeling|object)['"]?(?:\s+#.*)?\s*$/m
const VALUE_TYPES: Array<OntologyPropertyItem['value_type']> = [
  'String',
  'Integer',
  'Decimal',
  'Boolean',
  'Date',
  'DateTime',
  'enum',
]

const asRecord = (value: unknown): Record<string, unknown> | null =>
  value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null

const asText = (value: unknown): string => (typeof value === 'string' ? value.trim() : '')

const asList = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])

const asTextList = (value: unknown): string[] => asList(value).map(asText).filter(Boolean)

/** 建模文件顶层 format 是固定契约，用它判断是否走图谱预览。 */
export const isModelingOntologyDocument = (content: string): boolean =>
  FORMAT_PATTERN.test(content || '')

const safeLoad = (content: string): Record<string, unknown> | null => {
  if (!isModelingOntologyDocument(content)) return null
  try {
    return asRecord(load(content))
  } catch (err) {
    console.warn('本体建模 YAML 解析失败，退回源码视图:', err)
    return null
  }
}

const toValueType = (value: unknown): OntologyPropertyItem['value_type'] => {
  const raw = asText(value).toLowerCase()
  return VALUE_TYPES.find(item => item.toLowerCase() === raw) || 'String'
}

const buildProperties = (object: Record<string, unknown>): OntologyPropertyItem[] => {
  const identifiers = new Set(asTextList(object.identifier_properties))
  const titleProperty = asText(object.title_property)
  return asList(object.properties)
    .map(asRecord)
    .filter((item): item is Record<string, unknown> => !!item)
    .map(item => {
      const propertyName = asText(item.property_name)
      return {
        property_name: propertyName,
        display_name: asText(item.display_name) || propertyName,
        description: asText(item.description),
        value_type: toValueType(item.value_type),
        enum_ref: asText(item.enum_ref),
        render_hints: {},
        is_identifier: identifiers.has(propertyName),
        is_title: propertyName === titleProperty,
      }
    })
    .filter(item => Boolean(item.property_name))
}

const buildObject = (raw: unknown): OntologyObjectTypeItem | null => {
  const object = asRecord(raw)
  if (!object) return null
  const objectTypeName = asText(object.object_type_name)
  if (!objectTypeName) return null
  return {
    object_type_name: objectTypeName,
    display_name: asText(object.display_name) || objectTypeName,
    description: asText(object.description),
    status: 'draft',
    ontology_id: null,
    successor_object_type_name: '',
    properties: buildProperties(object),
  }
}

const buildRelation = (raw: unknown): OntologyRelationTypeItem | null => {
  const relation = asRecord(raw)
  if (!relation) return null
  const relationTypeName = asText(relation.relation_type_name)
  const fromObjectTypeName = asText(relation.from_object_type_name)
  const toObjectTypeName = asText(relation.to_object_type_name)
  if (!relationTypeName || !fromObjectTypeName || !toObjectTypeName) return null
  const rawMultiplicity = asText(relation.multiplicity)
  const multiplicity: OntologyRelationTypeItem['multiplicity'] =
    rawMultiplicity === 'one_to_one' || rawMultiplicity === 'many_to_many'
      ? rawMultiplicity
      : 'many_to_one'
  const relationKind = asText(relation.relation_kind) === 'backing_object' ? 'backing_object' : 'foreign_key'
  return {
    relation_type_name: relationTypeName,
    from_object_type_name: fromObjectTypeName,
    to_object_type_name: toObjectTypeName,
    from_columns: asTextList(relation.from_columns),
    to_columns: asTextList(relation.to_columns),
    multiplicity,
    relation_kind: relationKind,
    ...(relationKind === 'backing_object'
      ? {
          backing_object_type_name: asText(relation.backing_object_type_name),
          left_to_backing_link_type_name: asText(relation.left_to_backing_link_type_name),
          backing_to_right_link_type_name: asText(relation.backing_to_right_link_type_name),
        }
      : {}),
    from_display_name: asText(relation.from_display_name),
    to_display_name: asText(relation.to_display_name),
    from_verbalize: asText(relation.from_verbalize),
    to_verbalize: asText(relation.to_verbalize),
    description: asText(relation.description),
    status: 'draft',
  }
}

/** 解析单个对象文件；不是对象文件时返回 null。 */
export const parseModelingObjectDocument = (content: string): OntologyObjectTypeItem | null => {
  const payload = safeLoad(content)
  if (!payload || payload.format !== OBJECT_FORMAT) return null
  return buildObject(payload.object)
}

/**
 * 解析主文件与已加载的对象文件；objectFileContents 用于展开主文件的 `ref`。
 * 返回的 refs 是主文件声明但未传入正文的对象文件（调用方据此继续加载）。
 */
export const parseModelingOntologySchema = (
  content: string,
  objectFileContents: string[] = []
): ModelingOntologySchema => {
  const empty: ModelingOntologySchema = { objects: [], relations: [], refs: [] }
  const payload = safeLoad(content)
  if (!payload) return empty
  if (payload.format === OBJECT_FORMAT) {
    const object = buildObject(payload.object)
    return { objects: object ? [object] : [], relations: [], refs: [] }
  }
  if (payload.format !== MODELING_FORMAT) return empty

  const refs: string[] = []
  const objects: OntologyObjectTypeItem[] = []
  for (const entry of asList(payload.objects)) {
    const record = asRecord(entry)
    if (!record) continue
    if (typeof record.ref === 'string') {
      const ref = record.ref.trim()
      if (ref) refs.push(ref)
      continue
    }
    const object = buildObject(record)
    if (object) objects.push(object)
  }
  for (const text of objectFileContents) {
    const object = parseModelingObjectDocument(text)
    if (object) objects.push(object)
  }

  const objectNames = new Set(objects.map(object => object.object_type_name))
  const relations = asList(payload.relations)
    .map(buildRelation)
    .filter((item): item is OntologyRelationTypeItem => !!item)
    .filter(
      item =>
        objectNames.has(item.from_object_type_name || '')
        && objectNames.has(item.to_object_type_name || '')
    )
  return { objects, relations, refs }
}
