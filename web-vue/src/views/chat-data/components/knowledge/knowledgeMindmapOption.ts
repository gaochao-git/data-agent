import type { EChartsOption } from 'echarts'
import type { KnowledgeRawItem, KnowledgeWikiItem } from '../../types/knowledge'

export interface KnowledgeMindmapTree {
  /** ECharts node name; real graph node ids are used for clickable leaf nodes. */
  name: string
  displayName: string
  nodeId?: string
  kind: 'root' | 'group' | 'folder' | 'wiki' | 'raw'
  children: KnowledgeMindmapTree[]
}

const node = (
  name: string,
  displayName: string,
  kind: KnowledgeMindmapTree['kind'],
  children: KnowledgeMindmapTree[] = [],
  nodeId?: string,
): KnowledgeMindmapTree => ({ name, displayName, kind, children, nodeId })

export const buildWikiMindmapTree = (wiki: KnowledgeWikiItem[], rootLabel = 'Wiki 知识'): KnowledgeMindmapTree => {
  const groups = new Map<string, KnowledgeWikiItem[]>()
  for (const item of wiki) {
    const group = (item.group || '').trim() || '未分组'
    groups.set(group, [...(groups.get(group) ?? []), item])
  }
  const children = [...groups.entries()]
    .sort(([left], [right]) => left.localeCompare(right, 'zh-CN'))
    .map(([group, items]) => node(
      `mindmap:wiki-group:${group}`,
      group,
      'group',
      [...items]
        .sort((left, right) => left.title.localeCompare(right.title, 'zh-CN'))
        .map(item => node(`wiki:${item.id}`, item.title, 'wiki', [], `wiki:${item.id}`)),
    ))
  return node('mindmap:wiki-root', rootLabel, 'root', children)
}

export const buildWikiContentMindmapTree = (wiki: KnowledgeWikiItem): KnowledgeMindmapTree => {
  const root = node(`mindmap:wiki-content:${wiki.id}`, wiki.title, 'root')
  const stack: Array<{ level: number; tree: KnowledgeMindmapTree }> = [{ level: 0, tree: root }]
  let inCodeFence = false
  let headingIndex = 0
  for (const rawLine of (wiki.content || '').split(/\r?\n/)) {
    const line = rawLine.trim()
    if (line.startsWith('```')) {
      inCodeFence = !inCodeFence
      continue
    }
    if (inCodeFence) continue
    const match = /^(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line)
    if (!match) continue
    const level = match[1]!.length
    const title = match[2]!.trim()
    if (!title || (level === 1 && title === wiki.title)) continue
    while (stack.length > 1 && stack[stack.length - 1]!.level >= level) stack.pop()
    const child = node(`mindmap:wiki-content:${wiki.id}:${headingIndex++}`, title, 'group')
    stack[stack.length - 1]!.tree.children.push(child)
    stack.push({ level, tree: child })
  }
  return root
}

interface RawFolder {
  name: string
  path: string
  folders: Map<string, RawFolder>
  files: KnowledgeRawItem[]
}

export const buildRawMindmapTree = (raw: KnowledgeRawItem[], rootLabel = '原始资料'): KnowledgeMindmapTree => {
  const root: RawFolder = { name: '', path: '', folders: new Map(), files: [] }
  for (const item of raw) {
    const source = (item.source_path || item.filename || item.title || '').replace(/^\/+|\/+$/g, '')
    const parts = source.split('/').filter(Boolean)
    let folder = root
    const folderPath: string[] = []
    for (const part of parts.slice(0, -1)) {
      folderPath.push(part)
      if (!folder.folders.has(part)) {
        folder.folders.set(part, { name: part, path: folderPath.join('/'), folders: new Map(), files: [] })
      }
      folder = folder.folders.get(part)!
    }
    folder.files.push(item)
  }
  const walk = (folder: RawFolder): KnowledgeMindmapTree[] => {
    const folders = [...folder.folders.values()]
      .sort((left, right) => left.name.localeCompare(right.name, 'zh-CN'))
      .map(child => node(`mindmap:raw-folder:${child.path}`, child.name, 'folder', walk(child)))
    const files = [...folder.files]
      .sort((left, right) => left.title.localeCompare(right.title, 'zh-CN'))
      .map(item => node(`raw:${item.id}`, item.title, 'raw', [], `raw:${item.id}`))
    return [...folders, ...files]
  }
  return node('mindmap:raw-root', rootLabel, 'root', walk(root))
}

export const countKnowledgeMindmapNodes = (tree: KnowledgeMindmapTree | null): number => {
  if (!tree) return 0
  return 1 + tree.children.reduce((total, child) => total + countKnowledgeMindmapNodes(child), 0)
}

interface MindmapTooltipData {
  kind?: KnowledgeMindmapTree['kind']
  displayName?: string
}

export const buildKnowledgeMindmapOption = (tree: KnowledgeMindmapTree | null): EChartsOption => {
  if (!tree || !tree.children.length) return {}
  const toData = (item: KnowledgeMindmapTree, depth = 0): Record<string, unknown> => ({
    name: item.name,
    displayName: item.displayName,
    kind: item.kind,
    nodeId: item.nodeId,
    value: item.kind,
    ...(depth === 0 ? { label: { position: 'top', align: 'center', verticalAlign: 'bottom' } } : {}),
    ...(item.children.length ? { children: item.children.map(child => toData(child, depth + 1)) } : {}),
  })
  return {
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: (params: unknown) => {
        const data = (params as { data?: MindmapTooltipData }).data
        return data?.displayName || ''
      },
    },
    series: [
      {
        type: 'tree',
        data: [toData(tree)],
        layout: 'orthogonal',
        orient: 'LR',
        left: '16%',
        right: '18%',
        top: '12%',
        bottom: '10%',
        roam: true,
        initialTreeDepth: -1,
        expandAndCollapse: false,
        symbol: 'circle',
        symbolSize: 8,
        edgeShape: 'polyline',
        edgeForkPosition: '50%',
        lineStyle: { color: '#cbd5e1', width: 1 },
        itemStyle: { color: '#0ea5e9', borderColor: '#fff', borderWidth: 1 },
        label: {
          show: true,
          position: 'left',
          verticalAlign: 'middle',
          align: 'right',
          color: '#475569',
          fontSize: 11,
          width: 140,
          overflow: 'truncate',
          ellipsis: '…',
          formatter: (params: unknown) => (params as { data?: MindmapTooltipData }).data?.displayName || '',
        },
        labelLayout: { hideOverlap: false },
        leaves: {
          label: {
            position: 'right',
            verticalAlign: 'middle',
            align: 'left',
          },
        },
        emphasis: { focus: 'descendant' },
      },
    ],
  } as EChartsOption
}
