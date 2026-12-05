import type {
  OntologyObjectTypeItem,
  OntologyObjectTypeStatus,
  OntologyRelationTypeItem
} from '../../types'

export interface OntologySchemaNodeMeta {
  displayName: string
  objectTypeName: string
  description: string
  status: OntologyObjectTypeStatus
  degree: number
}

export interface OntologySchemaEdgeMeta {
  relationName: string
  label: string
  description: string
  fromLabel: string
  toLabel: string
  fromDisplayName: string
  toDisplayName: string
}

export interface OntologySchemaGraphNode {
  id: string
  data: OntologySchemaNodeMeta
}

export interface OntologySchemaGraphEdge {
  id: string
  source: string
  target: string
  data: OntologySchemaEdgeMeta
}

export interface OntologySchemaGraphModel {
  nodes: OntologySchemaGraphNode[]
  edges: OntologySchemaGraphEdge[]
  focusNodeId?: string
}

const cleanText = (value?: string) => (value || '').trim()

const shortRelationText = (value?: string) => {
  const text = cleanText(value)
  return text && text.length <= 16 ? text : ''
}

const relationApiName = (relationTypeName: string) =>
  relationTypeName.replace(/^supervision_/, '').replace(/_/g, ' ')

const renderVerbalize = (
  template: string,
  fromObjectTypeName: string,
  fromDisplayName: string,
  toObjectTypeName: string,
  toDisplayName: string
) => {
  const values: Record<string, string> = {
    from: fromDisplayName,
    to: toDisplayName,
    [fromObjectTypeName]: fromDisplayName,
    [toObjectTypeName]: toDisplayName
  }
  return cleanText(template).replace(/\{([^{}]+)\}/g, (raw, token: string) => values[token.trim()] ?? raw)
}

interface RelationSideLabels {
  fromSide: string
  toSide: string
}

export const relationSideLabels = (
  relation: OntologyRelationTypeItem,
  fromDisplayName = '',
  toDisplayName = ''
): RelationSideLabels => {
  const from = cleanText(fromDisplayName)
  const to = cleanText(toDisplayName)
  const fromVerbalize = renderVerbalize(
    relation.from_verbalize,
    relation.from_object_type_name || '',
    from,
    relation.to_object_type_name || '',
    to
  )
  const toVerbalize = renderVerbalize(
    relation.to_verbalize,
    relation.from_object_type_name || '',
    from,
    relation.to_object_type_name || '',
    to
  )
  return {
    // 从起始对象导航到目标对象时，优先显示该方向配置的名称；
    // 旧数据没有两侧名称时，用目的地对象名兜底，避免全部退化成“归属”。
    fromSide:
      shortRelationText(relation.from_display_name) ||
      shortRelationText(fromVerbalize) ||
      to ||
      relationApiName(relation.relation_type_name),
    toSide:
      shortRelationText(relation.to_display_name) ||
      shortRelationText(toVerbalize) ||
      from ||
      relationApiName(relation.relation_type_name)
  }
}

export const relationLabel = (
  relation: OntologyRelationTypeItem,
  fromDisplayName = '',
  toDisplayName = ''
) => relationSideLabels(relation, fromDisplayName, toDisplayName).toSide

const relationDescription = (
  relation: OntologyRelationTypeItem,
  fromDisplayName: string,
  toDisplayName: string,
  fromLabel: string,
  toLabel: string
) => {
  const fromVerbalize = renderVerbalize(
    relation.from_verbalize,
    relation.from_object_type_name || '',
    fromDisplayName,
    relation.to_object_type_name || '',
    toDisplayName
  )
  const toVerbalize = renderVerbalize(
    relation.to_verbalize,
    relation.from_object_type_name || '',
    fromDisplayName,
    relation.to_object_type_name || '',
    toDisplayName
  )
  return [
    cleanText(relation.description),
    `从 ${fromDisplayName}：${fromLabel} → ${toDisplayName}`,
    `从 ${toDisplayName}：${toLabel} → ${fromDisplayName}`,
    fromVerbalize ? `正向表达：${fromVerbalize}` : '',
    toVerbalize ? `反向表达：${toVerbalize}` : '',
    '一条关系类型双向可遍历'
  ]
    .filter(Boolean)
    .join('\n')
}

export const buildOntologySchemaGraphModel = (
  objects: OntologyObjectTypeItem[],
  relations: OntologyRelationTypeItem[]
): OntologySchemaGraphModel => {
  const nodeNames = new Set(objects.map(object => object.object_type_name))
  const displayNameByType = new Map(
    objects.map(object => [
      object.object_type_name,
      cleanText(object.display_name) || object.object_type_name
    ])
  )
  const nodes = objects.map<OntologySchemaGraphNode>(object => ({
    id: object.object_type_name,
    data: {
      displayName: displayNameByType.get(object.object_type_name) || object.object_type_name,
      objectTypeName: object.object_type_name,
      description: cleanText(object.description),
      status: object.status || 'draft',
      degree: 0
    }
  }))
  const edgeIdCounts = new Map<string, number>()
  const edges = relations
    .filter(
      relation =>
        nodeNames.has(relation.from_object_type_name || '') &&
        nodeNames.has(relation.to_object_type_name || '')
    )
    .map<OntologySchemaGraphEdge>(relation => {
      const baseId = relation.relation_type_name
      const count = (edgeIdCounts.get(baseId) || 0) + 1
      edgeIdCounts.set(baseId, count)
      const fromDisplayName =
        displayNameByType.get(relation.from_object_type_name || '') ||
        relation.from_object_type_name ||
        ''
      const toDisplayName =
        displayNameByType.get(relation.to_object_type_name || '') ||
        relation.to_object_type_name ||
        ''
      const sideLabels = relationSideLabels(relation, fromDisplayName, toDisplayName)
      return {
        id: count === 1 ? baseId : `${baseId}__${count}`,
        // Palantir Link Type 本身双向；图上按一对多的阅读方向展示，
        // 从目标侧（一对多中的一侧）指向起始侧（多侧）。
        source: relation.to_object_type_name || '',
        target: relation.from_object_type_name || '',
        data: {
          relationName: relation.relation_type_name,
          label: sideLabels.toSide,
          description: relationDescription(
            relation,
            fromDisplayName,
            toDisplayName,
            sideLabels.fromSide,
            sideLabels.toSide
          ),
          fromLabel: sideLabels.fromSide,
          toLabel: sideLabels.toSide,
          fromDisplayName,
          toDisplayName
        }
      }
    })
  const degree = new Map<string, number>()
  for (const edge of edges) {
    degree.set(edge.source, (degree.get(edge.source) || 0) + 1)
    degree.set(edge.target, (degree.get(edge.target) || 0) + 1)
  }
  for (const node of nodes) node.data.degree = degree.get(node.id) || 0

  const maxDegree = Math.max(0, ...nodes.map(node => node.data.degree))
  const focusCandidates = nodes.filter(node => node.data.degree === maxDegree)
  const focusNodeId =
    maxDegree >= 2 && focusCandidates.length === 1 ? focusCandidates[0]?.id : undefined
  return { nodes, edges, focusNodeId }
}
