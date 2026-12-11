/**
 * Turtle（.ttl）本体文件 → 后台本体图谱数据结构。
 *
 * 只解析图谱展示需要的子集：owl:Class、owl:DatatypeProperty、owl:ObjectProperty、
 * rdfs:label/comment/domain/range、owl:hasKey、owl:inverseOf。解析失败时返回空结构，
 * 由调用方回退到文本预览；这里不抛异常，也不做 OWL 全量语义推理。
 */
import type { OntologyObjectTypeItem, OntologyPropertyItem, OntologyRelationTypeItem } from '../../types'

export interface TtlOntologySchema {
  objects: OntologyObjectTypeItem[]
  relations: OntologyRelationTypeItem[]
}

type PrefixMap = Record<string, string>

interface StatementPart {
  /** 谓词 IRI（已展开） */
  predicate: string
  /** 宾语原文，用于取字面量或 IRI */
  object: string
}

interface Statement {
  /** 主语 IRI（已展开） */
  subject: string
  parts: StatementPart[]
}

/** 解析后的三元组索引：按主语聚合，供对象与关系构造使用 */
interface TripleIndex {
  types: Map<string, Set<string>>
  labels: Map<string, string>
  comments: Map<string, string>
  domains: Map<string, string>
  ranges: Map<string, string>
  keys: Set<string>
  inverses: Set<string>
}

const RDF_TYPE = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type'
const RDFS_LABEL = 'http://www.w3.org/2000/01/rdf-schema#label'
const RDFS_COMMENT = 'http://www.w3.org/2000/01/rdf-schema#comment'
const RDFS_DOMAIN = 'http://www.w3.org/2000/01/rdf-schema#domain'
const RDFS_RANGE = 'http://www.w3.org/2000/01/rdf-schema#range'
const OWL_CLASS = 'http://www.w3.org/2002/07/owl#Class'
const OWL_DATATYPE_PROPERTY = 'http://www.w3.org/2002/07/owl#DatatypeProperty'
const OWL_OBJECT_PROPERTY = 'http://www.w3.org/2002/07/owl#ObjectProperty'
const OWL_HAS_KEY = 'http://www.w3.org/2002/07/owl#hasKey'
const OWL_INVERSE_OF = 'http://www.w3.org/2002/07/owl#inverseOf'
const OWL_PREFIX = 'http://www.w3.org/2002/07/owl#'
const XSD_PREFIX = 'http://www.w3.org/2001/XMLSchema#'

const isDigit = (char: string | undefined) => !!char && char >= '0' && char <= '9'

/** 去掉 Turtle 注释；IRI 与字符串内部的 # 不是注释。 */
const stripComments = (text: string): string =>
  text
    .split('\n')
    .map(line => {
      let inIri = false
      let inString = false
      for (let i = 0; i < line.length; i += 1) {
        const char = line[i]
        if (inIri) {
          if (char === '>') inIri = false
          continue
        }
        if (inString) {
          if (char === '"') inString = false
          continue
        }
        if (char === '<') inIri = true
        else if (char === '"') inString = true
        else if (char === '#') return line.slice(0, i)
      }
      return line
    })
    .join('\n')

/** 按语句结尾的 . 切分（跳过 IRI、字符串、括号与小数点）。 */
const splitStatements = (text: string): string[] => {
  const statements: string[] = []
  let buffer = ''
  let inIri = false
  let inString = false
  let depth = 0
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i]
    if (inIri) {
      buffer += char
      if (char === '>') inIri = false
      continue
    }
    if (inString) {
      buffer += char
      if (char === '"') inString = false
      continue
    }
    if (char === '<') inIri = true
    else if (char === '"') inString = true
    else if (char === '(' || char === '[') depth += 1
    else if (char === ')' || char === ']') depth = Math.max(0, depth - 1)
    if (char === '.' && depth === 0 && !(isDigit(buffer.trim().slice(-1)) && isDigit(text[i + 1]))) {
      if (buffer.trim()) statements.push(buffer.trim())
      buffer = ''
      continue
    }
    buffer += char
  }
  if (buffer.trim()) statements.push(buffer.trim())
  return statements
}

/** 解析 @prefix 声明。 */
const parsePrefixes = (text: string): PrefixMap => {
  const prefixes: PrefixMap = {
    rdf: 'http://www.w3.org/1999/02/22-rdf-syntax-ns#',
    rdfs: 'http://www.w3.org/2000/01/rdf-schema#',
    owl: OWL_PREFIX,
    xsd: XSD_PREFIX
  }
  const pattern = /@prefix\s+([A-Za-z][\w-]*)?:\s*<([^>]+)>/g
  let match = pattern.exec(text)
  while (match) {
    prefixes[match[1] || ''] = match[2] || ''
    match = pattern.exec(text)
  }
  return prefixes
}

/** 展开简写 IRI；`<...>` 直接取值。 */
const expandToken = (token: string, prefixes: PrefixMap): string => {
  const raw = token.trim()
  if (raw.startsWith('<') && raw.endsWith('>')) return raw.slice(1, -1)
  const colon = raw.indexOf(':')
  if (colon < 0) return raw
  return `${prefixes[raw.slice(0, colon)] ?? ''}${raw.slice(colon + 1)}`
}

const localName = (iri: string): string => {
  const segment = iri.split(/[#/]/).filter(Boolean).pop() || iri
  return segment.replace(/[^\w.-]/g, '_')
}

/** 提取字符串字面量内容（忽略 @zh 与 ^^xsd:string 等后缀）。 */
const literalValue = (value: string): string => {
  const match = value.match(/"((?:[^"\\]|\\.)*)"/)
  return match?.[1] ? match[1].replace(/\\"/g, '"') : ''
}

const iriTokens = (value: string, prefixes: PrefixMap): string[] => {
  const tokens = value.match(/<[^>]*>|(?:[A-Za-z][\w-]*)?:[A-Za-z0-9_-]+/g) || []
  return tokens.map(token => expandToken(token, prefixes))
}

/** 按分隔符切分，跳过 IRI、字符串与括号内部。 */
const splitTopLevel = (text: string, separator: string): string[] => {
  const parts: string[] = []
  let buffer = ''
  let inIri = false
  let inString = false
  let depth = 0
  for (const char of text) {
    if (inIri) {
      buffer += char
      if (char === '>') inIri = false
      continue
    }
    if (inString) {
      buffer += char
      if (char === '"') inString = false
      continue
    }
    if (char === '<') inIri = true
    else if (char === '"') inString = true
    else if (char === '(' || char === '[') depth += 1
    else if (char === ')' || char === ']') depth = Math.max(0, depth - 1)
    if (char === separator && depth === 0) {
      parts.push(buffer)
      buffer = ''
      continue
    }
    buffer += char
  }
  parts.push(buffer)
  return parts
}

const parseStatement = (raw: string, prefixes: PrefixMap): Statement | null => {
  const body = raw.trim()
  if (!body || body.startsWith('@')) return null
  const segments = splitTopLevel(body, ';')
    .map(segment => segment.trim())
    .filter(Boolean)
  const head = segments.shift()
  if (!head) return null
  const headMatch = head.match(/^(<[^>]*>|(?:[A-Za-z][\w-]*)?:[A-Za-z0-9_-]+)\s+([\s\S]+)$/)
  if (!headMatch?.[1] || !headMatch[2]) return null
  const parts: StatementPart[] = []
  const pushPart = (chunk: string) => {
    const match = chunk.trim().match(/^(a|[A-Za-z][\w-]*:[A-Za-z0-9_-]+)\s+([\s\S]+)$/)
    if (!match?.[1] || !match[2]) return
    parts.push({
      predicate: match[1] === 'a' ? RDF_TYPE : expandToken(match[1], prefixes),
      object: match[2].trim()
    })
  }
  pushPart(headMatch[2])
  for (const segment of segments) pushPart(segment)
  return { subject: expandToken(headMatch[1], prefixes), parts }
}

const indexStatements = (statements: Statement[], prefixes: PrefixMap): TripleIndex => {
  const index: TripleIndex = {
    types: new Map(),
    labels: new Map(),
    comments: new Map(),
    domains: new Map(),
    ranges: new Map(),
    keys: new Set(),
    inverses: new Set()
  }
  for (const statement of statements) {
    for (const part of statement.parts) {
      if (part.predicate === RDF_TYPE) {
        const types = index.types.get(statement.subject) ?? new Set<string>()
        types.add(expandToken(part.object.split(/\s+/)[0] || '', prefixes))
        index.types.set(statement.subject, types)
      } else if (part.predicate === RDFS_LABEL) {
        index.labels.set(statement.subject, literalValue(part.object))
      } else if (part.predicate === RDFS_COMMENT) {
        index.comments.set(statement.subject, literalValue(part.object))
      } else if (part.predicate === RDFS_DOMAIN) {
        index.domains.set(statement.subject, iriTokens(part.object, prefixes)[0] || '')
      } else if (part.predicate === RDFS_RANGE) {
        index.ranges.set(statement.subject, iriTokens(part.object, prefixes)[0] || '')
      } else if (part.predicate === OWL_HAS_KEY) {
        for (const iri of iriTokens(part.object, prefixes)) index.keys.add(iri)
      } else if (part.predicate === OWL_INVERSE_OF) {
        // A owl:inverseOf B：保留主动方向 A，过滤被指向的反向属性 B，避免同一关系在图谱上画两条
        for (const iri of iriTokens(part.object, prefixes)) index.inverses.add(iri)
      }
    }
  }
  return index
}

const subjectsOfType = (index: TripleIndex, type: string): string[] =>
  [...index.types.entries()].filter(([, types]) => types.has(type)).map(([subject]) => subject)

const valueTypeOf = (range: string): OntologyPropertyItem['value_type'] => {
  const local = localName(range).toLowerCase()
  if (local === 'integer' || local === 'int' || local === 'long') return 'Integer'
  if (local === 'decimal' || local === 'double' || local === 'float') return 'Decimal'
  if (local === 'boolean') return 'Boolean'
  if (local === 'date') return 'Date'
  if (local === 'datetime') return 'DateTime'
  return 'String'
}

const buildProperty = (iri: string, range: string, index: TripleIndex): OntologyPropertyItem => {
  const propertyName = localName(iri)
  return {
    property_name: propertyName,
    display_name: index.labels.get(iri) || propertyName,
    description: index.comments.get(iri) || '',
    value_type: valueTypeOf(range),
    enum_ref: '',
    render_hints: {},
    is_identifier: index.keys.has(iri),
    is_title: false
  }
}

const buildObjects = (index: TripleIndex, classIris: string[]): OntologyObjectTypeItem[] => {
  const datatypeIris = subjectsOfType(index, OWL_DATATYPE_PROPERTY)
  return classIris.map<OntologyObjectTypeItem>(iri => {
    const objectTypeName = localName(iri)
    const properties = datatypeIris
      .filter(propertyIri => index.domains.get(propertyIri) === iri)
      .map(propertyIri => buildProperty(propertyIri, index.ranges.get(propertyIri) || '', index))
    return {
      object_type_name: objectTypeName,
      display_name: index.labels.get(iri) || objectTypeName,
      description: index.comments.get(iri) || '',
      status: 'draft',
      ontology_id: null,
      deprecation_reason: '',
      deprecated_until: '',
      successor_object_type_name: '',
      properties
    }
  })
}

const buildRelations = (index: TripleIndex, classNames: Set<string>): OntologyRelationTypeItem[] =>
  subjectsOfType(index, OWL_OBJECT_PROPERTY)
    .filter(iri => !index.inverses.has(iri))
    .map<OntologyRelationTypeItem>(iri => ({
      relation_type_name: localName(iri),
      from_object_type_name: localName(index.domains.get(iri) || ''),
      to_object_type_name: localName(index.ranges.get(iri) || ''),
      from_columns: [],
      to_columns: [],
      multiplicity: 'many_to_one',
      from_display_name: index.labels.get(iri) || '',
      to_display_name: '',
      from_verbalize: '',
      to_verbalize: '',
      description: index.comments.get(iri) || '',
      status: 'draft'
    }))
    .filter(
      relation =>
        classNames.has(relation.from_object_type_name || '') && classNames.has(relation.to_object_type_name || '')
    )

/** 解析 TTL 文本为后台本体图谱所需对象类型与关系类型。 */
export const parseTtlOntologySchema = (content: string): TtlOntologySchema => {
  const text = stripComments(content || '')
  const prefixes = parsePrefixes(text)
  const statements = splitStatements(text)
    .map(item => parseStatement(item, prefixes))
    .filter((item): item is Statement => !!item)
  if (statements.length === 0) return { objects: [], relations: [] }

  const index = indexStatements(statements, prefixes)
  const objects = buildObjects(index, subjectsOfType(index, OWL_CLASS))
  const relations = buildRelations(index, new Set(objects.map(object => object.object_type_name)))
  return { objects, relations }
}
