export type QueryStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled' | string

export interface QueryResultLike {
  status?: QueryStatus | null
  error?: string | null
}

export interface QueryMemberResultLike extends QueryResultLike {
  member_datasource_id?: string | null
  member_name?: string | null
  columns?: string[] | null
  data?: Record<string, unknown>[] | null
  total_count?: number | null
  execution_time_ms?: number | null
}

export interface QueryPayloadLike extends QueryResultLike {
  total_count?: number | null
  execution_time_ms?: number | null
  results?: QueryMemberResultLike[] | null
}

export interface DisplayQueryResult {
  columns: string[]
  data: Record<string, unknown>[]
  total_count: number
}

/** SQL 查询页失败结果转 QueryResultPanel JSON 时，必须保留错误来源。 */
export interface SqlEditorResultDataInput {
  status?: string
  columns?: string[]
  data?: Record<string, unknown>[]
  total_count?: number
  execution_time_ms?: number
  error?: string
  error_source?: string | null
  cache_hit?: boolean
  cache_age_seconds?: number | null
  cache_expires_in_seconds?: number | null
  memberDatasourceId?: string
  memberName?: string
}

export const buildSqlEditorResultData = (result: SqlEditorResultDataInput): string => JSON.stringify({
  status: result.status || (result.error ? 'failed' : 'succeeded'),
  columns: result.columns || [],
  data: result.data || [],
  total_count: result.total_count || 0,
  execution_time_ms: result.execution_time_ms,
  error: result.error,
  error_source: result.error_source,
  cache_hit: result.cache_hit,
  cache_age_seconds: result.cache_age_seconds,
  cache_expires_in_seconds: result.cache_expires_in_seconds,
  member_datasource_id: result.memberDatasourceId,
  member_name: result.memberName,
})

export const QUERY_MEMBER_NAME_COLUMN = '执行对象'
export const QUERY_MEMBER_ID_COLUMN = '__member_datasource_id'

export const normalizeQueryStatus = (result?: QueryResultLike | null): QueryStatus => {
  const status = String(result?.status || '').trim().toLowerCase()
  if (status) return status
  return 'failed'
}

export const isQuerySucceeded = (result?: QueryResultLike | null): boolean => (
  normalizeQueryStatus(result) === 'succeeded'
)

export const isQueryFailed = (result?: QueryResultLike | null): boolean => (
  ['failed', 'cancelled'].includes(normalizeQueryStatus(result))
)

const normalizeColumns = (columns?: string[] | null): string[] => {
  const result: string[] = []
  ;(columns || []).forEach(column => {
    const text = String(column || '').trim()
    if (text && !result.includes(text)) {
      result.push(text)
    }
  })
  return result
}

const buildRowColumns = (rows: Record<string, unknown>[]): string[] => {
  const columns: string[] = []
  rows.forEach(row => {
    Object.keys(row || {}).forEach(column => {
      if (!columns.includes(column)) {
        columns.push(column)
      }
    })
  })
  return columns
}

export const flattenQueryResultForDisplay = (
  result?: QueryPayloadLike | null,
  options: { includeMemberColumn?: boolean } = {}
): DisplayQueryResult => {
  if (!result) {
    return { columns: [], data: [], total_count: 0 }
  }

  const memberResults = Array.isArray(result.results) ? result.results : []
  if (!memberResults.length) {
    return {
      columns: [],
      data: [],
      total_count: Number(result.total_count ?? 0) || 0,
    }
  }

  const successfulMembers = memberResults.filter(item => isQuerySucceeded(item))
  const visibleMembers = successfulMembers.length ? successfulMembers : memberResults
  const memberColumnEnabled = options.includeMemberColumn === true && visibleMembers.length > 1
  const businessColumns = normalizeColumns(
    visibleMembers.flatMap(item => item.columns || [])
  )
  const data: Record<string, unknown>[] = []

  visibleMembers.forEach((member, memberIndex) => {
    const rows = Array.isArray(member.data) ? member.data : []
    const memberId = String(member.member_datasource_id || '').trim()
    const memberName = String(member.member_name || memberId || `执行对象${memberIndex + 1}`).trim()
    rows.forEach(row => {
      const nextRow = { ...(row || {}) }
      if (memberColumnEnabled) {
        nextRow[QUERY_MEMBER_NAME_COLUMN] = memberName
        nextRow[QUERY_MEMBER_ID_COLUMN] = memberId
      }
      data.push(nextRow)
    })
  })

  const rowColumns = buildRowColumns(data)
  const columns = memberColumnEnabled
    ? [QUERY_MEMBER_NAME_COLUMN, ...businessColumns.filter(column => column !== QUERY_MEMBER_NAME_COLUMN && column !== QUERY_MEMBER_ID_COLUMN)]
    : (businessColumns.length ? businessColumns : rowColumns)
  return {
    columns,
    data,
    total_count: visibleMembers.reduce((sum, item) => sum + (Number(item.total_count ?? 0) || 0), 0),
  }
}
