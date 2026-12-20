import type { KnowledgeGraphEdge, KnowledgeGraphNode } from '../../types/knowledge'

export const DIRECTORY_CLUSTER_PREFIX = 'directory:'
const UNGROUPED_WIKI_DIRECTORY = '未分组'
const RAW_ROOT_DIRECTORY = '根目录'

const cleanDirectory = (value: string | undefined): string => (
  (value || '').trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')
)

const aggregateEdgeLabel = (labels: string[], count: number): string => {
  const unique = [...new Set(labels.filter(Boolean))]
  if (count === 1) return unique[0] || '关联'
  return unique.length === 1 ? `${unique[0]} ×${count}` : `${count} 条关系`
}

interface DirectoryPathInfo {
  pathsByNode: Map<string, string[]>
  counts: Map<string, number>
  internalEdgeCounts: Map<string, number>
}

const nodeDirectoryScopePath = (node: KnowledgeGraphNode): string[] => {
  if (node.type === 'wiki') {
    return [`${DIRECTORY_CLUSTER_PREFIX}wiki:${(node.group || '').trim() || UNGROUPED_WIKI_DIRECTORY}`]
  }
  if (node.type !== 'raw') return []
  const directory = cleanDirectory(node.directory)
  if (!directory) return [`${DIRECTORY_CLUSTER_PREFIX}raw:`]
  const parts = directory.split('/')
  return parts.map((_, index) => `${DIRECTORY_CLUSTER_PREFIX}raw:${parts.slice(0, index + 1).join('/')}`)
}

const directoryScopeLabel = (scopeId: string): string => {
  const wikiPrefix = `${DIRECTORY_CLUSTER_PREFIX}wiki:`
  if (scopeId.startsWith(wikiPrefix)) return scopeId.slice(wikiPrefix.length)
  const path = scopeId.slice(`${DIRECTORY_CLUSTER_PREFIX}raw:`.length)
  return path ? path.split('/').pop() || path : RAW_ROOT_DIRECTORY
}

const directoryScopeParent = (scopeId: string): string | null => {
  const rawPrefix = `${DIRECTORY_CLUSTER_PREFIX}raw:`
  if (!scopeId.startsWith(rawPrefix)) return null
  const path = scopeId.slice(rawPrefix.length)
  const index = path.lastIndexOf('/')
  return index < 0 ? null : `${rawPrefix}${path.slice(0, index)}`
}

const buildDirectoryPathInfo = (nodes: KnowledgeGraphNode[], edges: KnowledgeGraphEdge[]): DirectoryPathInfo => {
  const pathsByNode = new Map<string, string[]>()
  const counts = new Map<string, number>()
  const internalEdgeCounts = new Map<string, number>()
  for (const node of nodes) {
    const paths = nodeDirectoryScopePath(node)
    if (!paths.length) continue
    pathsByNode.set(node.id, paths)
    for (const scopeId of paths) counts.set(scopeId, (counts.get(scopeId) || 0) + 1)
  }
  for (const edge of edges) {
    const sourcePaths = pathsByNode.get(edge.source)
    const targetPaths = pathsByNode.get(edge.target)
    if (!sourcePaths || !targetPaths) continue
    const targetSet = new Set(targetPaths)
    for (const scopeId of sourcePaths) {
      if (targetSet.has(scopeId)) internalEdgeCounts.set(scopeId, (internalEdgeCounts.get(scopeId) || 0) + 1)
    }
  }
  return { pathsByNode, counts, internalEdgeCounts }
}

/**
 * 总图目录树：
 * 全部目录层级初始就可见；点击目录节点时展开它下面（含后代目录）的文件，
 * 目录簇和已展开文件都保留「包含」父边，引用/双链边按当前可见端点重新聚合。
 */
export const buildKnowledgeDirectoryExpansionGraph = (
  nodes: KnowledgeGraphNode[],
  edges: KnowledgeGraphEdge[],
  expandedIds: readonly string[],
): { nodes: KnowledgeGraphNode[]; edges: KnowledgeGraphEdge[] } => {
  const pathInfo = buildDirectoryPathInfo(nodes, edges)
  const clusterIds = new Set(pathInfo.counts.keys())
  const expanded = new Set(expandedIds)
  const endpointByNode = new Map<string, string>()
  for (const [nodeId, paths] of pathInfo.pathsByNode) {
    const deepest = paths[paths.length - 1]
    if (!deepest) continue
    endpointByNode.set(nodeId, paths.some(scopeId => expanded.has(scopeId)) ? nodeId : deepest)
  }
  const clusterNodes: KnowledgeGraphNode[] = [...clusterIds].map(scopeId => ({
    id: scopeId,
    label: directoryScopeLabel(scopeId),
    type: 'directory',
    degree: 0,
    directoryKind: scopeId.startsWith(`${DIRECTORY_CLUSTER_PREFIX}wiki:`) ? 'wiki' : 'raw',
    itemCount: pathInfo.counts.get(scopeId) || 0,
    internalEdgeCount: pathInfo.internalEdgeCounts.get(scopeId) || 0,
  }))
  const clusterById = new Map(clusterNodes.map(node => [node.id, node]))
  const leafNodes = nodes.filter(node => endpointByNode.get(node.id) === node.id)

  const pairMap = new Map<string, { source: string; target: string; count: number; labels: string[]; relation?: string }>()
  for (const edge of edges) {
    const source = endpointByNode.get(edge.source) ?? edge.source
    const target = endpointByNode.get(edge.target) ?? edge.target
    if (source === target) continue
    const key = `${source}\u0000${target}`
    let pair = pairMap.get(key)
    if (!pair) {
      pair = { source, target, count: 0, labels: [], relation: edge.relation }
      pairMap.set(key, pair)
    }
    pair.count += 1
    pair.labels.push(edge.label)
    if (pair.relation !== edge.relation) pair.relation = undefined
  }
  const visibleEdges: KnowledgeGraphEdge[] = []
  for (const pair of pairMap.values()) {
    if (clusterById.has(pair.source)) {
      const source = clusterById.get(pair.source)!
      source.degree += pair.count
    }
    if (clusterById.has(pair.target)) {
      const target = clusterById.get(pair.target)!
      target.degree += pair.count
    }
    visibleEdges.push({
      id: `${DIRECTORY_CLUSTER_PREFIX}edge:${pair.source}->${pair.target}`,
      source: pair.source,
      target: pair.target,
      label: aggregateEdgeLabel(pair.labels, pair.count),
      ...(pair.relation ? { relation: pair.relation } : {}),
    })
  }

  const hierarchyEdges: KnowledgeGraphEdge[] = []
  for (const scopeId of clusterIds) {
    const parent = directoryScopeParent(scopeId)
    if (parent && clusterIds.has(parent)) {
      hierarchyEdges.push({
        id: `${DIRECTORY_CLUSTER_PREFIX}contains:${parent}->${scopeId}`,
        source: parent,
        target: scopeId,
        label: '包含',
        relation: 'contains',
      })
    }
  }
  for (const leaf of leafNodes) {
    const paths = pathInfo.pathsByNode.get(leaf.id)
    const parent = paths?.[paths.length - 1]
    if (parent && clusterIds.has(parent)) {
      hierarchyEdges.push({
        id: `${DIRECTORY_CLUSTER_PREFIX}contains:${parent}->${leaf.id}`,
        source: parent,
        target: leaf.id,
        label: '包含',
        relation: 'contains',
      })
    }
  }
  return { nodes: [...clusterNodes, ...leafNodes], edges: [...visibleEdges, ...hierarchyEdges] }
}

export interface KnowledgeDirectoryCrumb {
  id: string
  label: string
}

export const buildKnowledgeDirectoryCrumbs = (scopeId: string): KnowledgeDirectoryCrumb[] => {
  const crumbs: KnowledgeDirectoryCrumb[] = []
  let current: string | null = scopeId
  while (current) {
    crumbs.unshift({ id: current, label: directoryScopeLabel(current) })
    current = directoryScopeParent(current)
  }
  return crumbs
}

/** 点击目录进入时，只保留该目录自身、它的子目录和后代文件节点。 */
export const filterKnowledgeDirectoryGraphByScope = (
  graph: { nodes: KnowledgeGraphNode[]; edges: KnowledgeGraphEdge[] },
  scopeId: string,
): { nodes: KnowledgeGraphNode[]; edges: KnowledgeGraphEdge[] } => {
  const included = new Set<string>()
  for (const node of graph.nodes) {
    if (node.type === 'directory') {
      if (node.id === scopeId || node.id.startsWith(`${scopeId}/`)) included.add(node.id)
    } else if (nodeDirectoryScopePath(node).includes(scopeId)) {
      included.add(node.id)
    }
  }
  return {
    nodes: graph.nodes.filter(node => included.has(node.id)),
    edges: graph.edges.filter(edge => included.has(edge.source) && included.has(edge.target)),
  }
}
