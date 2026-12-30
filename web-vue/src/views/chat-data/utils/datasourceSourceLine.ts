/**
 * 数据源组成员行的唯一解析/格式化实现。
 *
 * 持久化格式：机构名称|机构编码|执行方式|源描述[|data_zone]
 * data_zone：external（外部数据区）/ internal（内部数据区），不填表示未标注。
 */

export type DatasourceDataZone = 'external' | 'internal'

export interface GroupDatasourceSource {
  org_name: string
  org_code: string
  data_zone?: DatasourceDataZone
  query_executor_type: 'direct' | 'http'
  host?: string
  port?: number
  database: string
}

interface DatasourceSourceLineFields {
  orgName: string
  orgCode: string
  executorType: string
  sourceText: string
  dataZone: string
}

const splitDatasourceSourceLine = (line: string): DatasourceSourceLineFields => {
  const segments = line.split('|').map(item => item.trim())
  if (segments.length !== 4 && segments.length !== 5) {
    throw new Error(
      '格式错误，请使用固定格式：HTTP 为 机构名称|机构编码|http|db_name[|external 或 internal]，直连为 机构名称|机构编码|direct|ip:port:db_name[|external 或 internal]'
    )
  }
  return {
    orgName: segments[0] || '',
    orgCode: segments[1] || '',
    executorType: segments[2] || '',
    sourceText: segments[3] || '',
    dataZone: (segments[4] || '').toLowerCase()
  }
}

export const parseDatasourceSourceLine = (line: string): GroupDatasourceSource => {
  const { orgName, orgCode, executorType, sourceText, dataZone } = splitDatasourceSourceLine(line)
  if (!orgName) {
    throw new Error('缺少机构名称')
  }
  if (!orgCode) {
    throw new Error('缺少机构编码')
  }
  if (executorType !== 'direct' && executorType !== 'http') {
    throw new Error('查询方式错误，仅支持 direct 或 http')
  }
  if (dataZone && dataZone !== 'external' && dataZone !== 'internal') {
    throw new Error('数据区标识错误，仅支持 external 或 internal')
  }
  const normalizedExecutorType: 'direct' | 'http' = executorType === 'http' ? 'http' : 'direct'
  const normalizedDataZone: DatasourceDataZone | undefined =
    dataZone === 'external' || dataZone === 'internal' ? dataZone : undefined

  let host = ''
  let port: number | undefined
  let database = ''
  if (normalizedExecutorType === 'http') {
    if (sourceText.includes(':')) {
      throw new Error('格式错误，HTTP 模式只填写数据库名，不填写 IP 和端口')
    }
    database = sourceText.trim()
    if (!database) {
      throw new Error('缺少数据库名')
    }
  } else {
    const parts = sourceText.split(':')
    if (parts.length !== 3) {
      throw new Error('格式错误，请检查直连连接串')
    }
    host = parts[0]?.trim() || ''
    port = Number(parts[1]?.trim() || '')
    database = parts[2]?.trim() || ''
    if (!host || !Number.isInteger(port) || port <= 0 || !database) {
      throw new Error('格式错误，请检查直连连接串')
    }
  }

  const source: GroupDatasourceSource = {
    org_name: orgName,
    org_code: orgCode,
    query_executor_type: normalizedExecutorType,
    database
  }
  if (normalizedExecutorType === 'direct') {
    source.host = host
    source.port = port
  }
  if (normalizedDataZone) {
    source.data_zone = normalizedDataZone
  }
  return source
}

export const formatDatasourceSourceLine = (item: Partial<GroupDatasourceSource>): string => {
  const executorType = item.query_executor_type || 'direct'
  const database = String(item.database || '').trim()
  const dataZone = item.data_zone ? `|${String(item.data_zone).toLowerCase()}` : ''
  if (executorType === 'http') {
    return `${item.org_name || ''}|${item.org_code || ''}|http|${database}${dataZone}`
  }
  return `${item.org_name || ''}|${item.org_code || ''}|direct|${item.host || ''}:${item.port || ''}:${database}${dataZone}`
}

export const buildDatasourceTemplateSnapshot = (firstLine: string, sourceType: string): string => {
  if (!firstLine) return ''
  let fields: DatasourceSourceLineFields
  try {
    fields = splitDatasourceSourceLine(firstLine)
  } catch {
    return ''
  }

  if (fields.executorType === 'http') {
    return fields.sourceText ? `${sourceType}|http|${fields.orgCode}|${fields.sourceText}` : ''
  }
  if (fields.executorType !== 'direct') return ''
  const parts = fields.sourceText.split(':')
  if (parts.length !== 3) return ''
  const host = parts[0]?.trim() || ''
  const port = parts[1]?.trim() || ''
  const database = parts[2]?.trim() || ''
  if (!host || !port || !database) return ''
  return `${sourceType}|${host}:${port}:${database}`
}
