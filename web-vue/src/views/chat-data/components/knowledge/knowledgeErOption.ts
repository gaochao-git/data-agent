import type { EChartsOption } from 'echarts'
import type { KnowledgeViewRecord } from '../../types/knowledge'

const escapeHtml = (value: unknown): string => String(value ?? '').replace(
  /[&<>"']/g,
  char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char] ?? char,
)

const shortLabel = (value: unknown): string => {
  const text = String(value ?? '')
  return text.length > 20 ? `${text.slice(0, 20)}…` : text
}

export const buildKnowledgeErOption = (view: KnowledgeViewRecord): EChartsOption => {
  if (!view.data.nodes.length) return {}
  const nodeMap = new Map(view.data.nodes.map(node => [node.id, node]))
  const degree = new Map<string, number>()
  for (const edge of view.data.edges) {
    degree.set(edge.source, (degree.get(edge.source) || 0) + 1)
    degree.set(edge.target, (degree.get(edge.target) || 0) + 1)
  }
  const manyTables = view.data.nodes.length > 40
  const showEdgeLabels = view.data.edges.length <= 24
  const data = view.data.nodes.map(node => ({
    name: node.id,
    displayName: node.label,
    columnCount: node.columns?.length || 0,
    degree: degree.get(node.id) || 0,
    symbol: 'roundRect',
    symbolSize: [Math.min(190, Math.max(88, node.label.length * 10 + 50)), 38],
  }))
  const links = view.data.edges
    .filter(edge => nodeMap.has(edge.source) && nodeMap.has(edge.target))
    .map(edge => ({
      source: edge.source,
      target: edge.target,
      name: edge.label || edge.relation,
      relation: edge.relation,
      sourceColumns: edge.source_columns || [],
      targetColumns: edge.target_columns || [],
      evidence: edge.evidence || '',
    }))
  return {
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: (params: unknown) => {
        const param = (Array.isArray(params) ? params[0] : params) as {
          dataType?: string
          data?: {
            name?: string
            source?: string
            target?: string
            relation?: string
            sourceColumns?: string[]
            targetColumns?: string[]
            evidence?: string
          }
        } | undefined
        if (!param?.data) return ''
        if (param.dataType === 'edge') {
          const source = escapeHtml(nodeMap.get(param.data.source || '')?.label || param.data.source || '')
          const target = escapeHtml(nodeMap.get(param.data.target || '')?.label || param.data.target || '')
          const columns = [
            param.data.sourceColumns?.length ? `源列：${escapeHtml(param.data.sourceColumns.join(', '))}` : '',
            param.data.targetColumns?.length ? `目标列：${escapeHtml(param.data.targetColumns.join(', '))}` : '',
          ].filter(Boolean).join('<br/>')
          return `<b>${source} → ${target}</b><br/>${escapeHtml(param.data.relation || '')}${columns ? `<br/>${columns}` : ''}`
        }
        const table = nodeMap.get(param.data.name || '')
        if (!table) return ''
        const columns = (table.columns || []).slice(0, 12).map(column => {
          const key = column.primary_key ? 'PK ' : ''
          const type = column.type ? ` ${escapeHtml(column.type)}` : ''
          return `${key}${escapeHtml(column.name)}${type}`
        }).join('<br/>')
        const more = (table.columns?.length || 0) > 12 ? `<br/>… 还有 ${(table.columns?.length || 0) - 12} 列` : ''
        return `<b>${escapeHtml(table.label)}</b>${table.summary ? `<br/>${escapeHtml(table.summary)}` : ''}<br/>${columns}${more}`
      },
    },
    series: [
      {
        type: 'graph',
        layout: manyTables ? 'circular' : 'force',
        roam: true,
        draggable: true,
        zoom: manyTables ? 0.72 : 0.92,
        categories: [{ name: '数据表' }],
        data,
        links,
        itemStyle: { color: '#fbf1de', borderColor: '#b28b5b', borderWidth: 1.5 },
        label: {
          show: true,
          position: 'inside',
          color: '#4c3a27',
          fontSize: 11,
          fontWeight: 500,
          formatter: (params: unknown) => {
            const data = (params as { data?: { displayName?: string; columnCount?: number } }).data
            return `${shortLabel(data?.displayName)} · ${data?.columnCount ?? 0}列`
          },
        },
        edgeSymbol: ['none', 'arrow'],
        edgeSymbolSize: 5,
        edgeLabel: {
          show: showEdgeLabels,
          color: '#8a6a45',
          fontSize: 10,
          formatter: (params: unknown) => String((params as { data?: { name?: string } }).data?.name || ''),
        },
        lineStyle: { color: '#b09068', width: 1.2, opacity: 0.72 },
        emphasis: { focus: 'adjacency', lineStyle: { width: 2.2, opacity: 1 } },
        force: {
          initLayout: 'circular',
          repulsion: 360,
          edgeLength: [120, 260],
          gravity: 0.1,
          friction: 0.22,
        },
      },
    ],
  } as EChartsOption
}
