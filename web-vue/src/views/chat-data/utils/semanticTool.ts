import type { SemanticParams, ToolCallInfo } from '../types'

const SEMANTIC_DSL_KEYS = ['metrics', 'dimensions', 'filters', 'having', 'order_by', 'limit', 'offset'] as const
export const QUERY_EXECUTE_TOOL_NAME = 'mcp_chatdata_query_execute'

type QueryToolPayload = {
  sql?: unknown
  dsl?: unknown
}

export type QueryToolResultEnvelope = {
  type: 'query_result'
  version?: number
  status?: string
  data?: Record<string, unknown> | null
  error?: string | null
  meta?: Record<string, unknown>
}

const isRecord = (value: unknown): value is Record<string, unknown> => (
  value !== null && typeof value === 'object' && !Array.isArray(value)
)

export const parseJsonObject = (value: string): Record<string, unknown> | null => {
  try {
    const parsed = JSON.parse(value)
    return isRecord(parsed) ? parsed : null
  } catch {
    return null
  }
}

/** 通用工具结果前缀；查询结果本体是其后 JSON。 */
const TOOL_RESULT_PREFIX = /^\[[A-Za-z0-9_-]+\]\s*/

const normalizeQueryResultEnvelope = (parsed: Record<string, unknown>): QueryToolResultEnvelope | null => {
  if (parsed.type === 'query_result') return parsed as QueryToolResultEnvelope
  if (
    parsed.type === 'chatdata_internal_tool_result' &&
    parsed.kind === 'query_result' &&
    isRecord(parsed.payload)
  ) {
    const payload = parsed.payload
    return {
      type: 'query_result',
      status: typeof payload.status === 'string' ? payload.status : undefined,
      data: payload,
      error: typeof payload.error === 'string' ? payload.error : null,
      meta: isRecord(parsed.meta) ? parsed.meta : {},
    }
  }
  return null
}

export const extractQueryResultPayload = (result?: string): QueryToolPayload | null => {
  const text = String(result || '').trim()
  if (!text) return null

  const semanticToolText = text.replace(TOOL_RESULT_PREFIX, '').trim()
  const parsed = parseJsonObject(semanticToolText)
  if (!parsed) return null
  const envelope = normalizeQueryResultEnvelope(parsed)
  if (!envelope) return parsed
  return isRecord(envelope.data) ? envelope.data : parsed
}

export const parseQueryResultEnvelope = (result?: string): QueryToolResultEnvelope | null => {
  const text = String(result || '').replace(TOOL_RESULT_PREFIX, '').trim()
  if (!text) return null
  const parsed = parseJsonObject(text)
  return parsed ? normalizeQueryResultEnvelope(parsed) : null
}

export const getQueryResultError = (result?: string): string => {
  const envelope = parseQueryResultEnvelope(result)
  if (!envelope || !['failed', 'cancelled'].includes(String(envelope.status || '').toLowerCase())) return ''
  return String(envelope.error || '查询失败').trim()
}

export const getRenderableQueryResultData = (result?: string): string => {
  const envelope = parseQueryResultEnvelope(result)
  if (!envelope) return ''
  const meta = isRecord(envelope.meta) ? envelope.meta : {}
  if (!isRecord(envelope.data) && !meta.result_id) return ''
  if (isRecord(envelope.data)) return JSON.stringify(envelope.data)
  return JSON.stringify(envelope)
}

export const extractGeneratedSqlFromToolCall = (toolCall?: Pick<ToolCallInfo, 'result'> | null): string => {
  const sql = extractQueryResultPayload(toolCall?.result)?.sql
  return typeof sql === 'string' ? sql.trim() : ''
}

export const extractSemanticDslFromArgs = (args?: Record<string, unknown>): Record<string, unknown> | null => {
  if (!args) return null
  if (isRecord(args.dsl)) return args.dsl

  const hasDslField = SEMANTIC_DSL_KEYS.some(key => Object.prototype.hasOwnProperty.call(args, key))
  if (!hasDslField) return null

  return {
    metrics: args.metrics || [],
    dimensions: args.dimensions || [],
    filters: args.filters || [],
    having: args.having || [],
    order_by: args.order_by || [],
    limit: Object.prototype.hasOwnProperty.call(args, 'limit') ? args.limit : null,
    offset: Object.prototype.hasOwnProperty.call(args, 'offset') ? args.offset : null,
  }
}

export const buildSemanticParamsFromDsl = (dsl: unknown): SemanticParams | undefined => {
  if (!isRecord(dsl)) return undefined
  return {
    metrics: Array.isArray(dsl.metrics) ? dsl.metrics as string[] : undefined,
    dimensions: Array.isArray(dsl.dimensions) ? dsl.dimensions as SemanticParams['dimensions'] : undefined,
    filters: Array.isArray(dsl.filters) ? dsl.filters as SemanticParams['filters'] : undefined,
    having: Array.isArray(dsl.having) ? dsl.having as SemanticParams['having'] : undefined,
    order_by: Array.isArray(dsl.order_by) ? dsl.order_by as SemanticParams['order_by'] : undefined,
    limit: typeof dsl.limit === 'number' ? dsl.limit : undefined,
    offset: typeof dsl.offset === 'number' ? dsl.offset : undefined,
  }
}

export const extractSemanticParamsFromArgs = (args?: Record<string, unknown>): SemanticParams | undefined => (
  buildSemanticParamsFromDsl(extractSemanticDslFromArgs(args))
)

// ---- 查询结果工具显示口径（主对话 / 子智能体过程共用）----

/** 查询结果渲染工具：查询插件入口，或任意已返回 query_result 信封的 MCP 工具。 */
export const isQueryResultRenderTool = (toolInfo?: Partial<ToolCallInfo> | null): boolean => {
  if (!toolInfo) return false
  return toolInfo.tool_name === QUERY_EXECUTE_TOOL_NAME ||
    toolInfo.renderType === 'queryResult' ||
    Boolean(parseQueryResultEnvelope(toolInfo.result))
}

/** 从工具结果里的 query_result 信封派生 renderId / renderType / semanticParams。 */
export const buildSemanticQueryToolRenderInfo = (toolInfo: ToolCallInfo): ToolCallInfo => {
  if (!isQueryResultRenderTool(toolInfo)) return toolInfo
  const queryResultData = getRenderableQueryResultData(String(toolInfo.result || ''))
  const semanticParams = extractSemanticParamsFromArgs(toolInfo.args) || toolInfo.semanticParams
  return {
    ...toolInfo,
    renderId: queryResultData || toolInfo.renderId,
    renderType: queryResultData ? 'queryResult' : toolInfo.renderType,
    semanticParams,
  }
}

/** 工具调用显示口径归一化：查询结果工具补齐可渲染字段，其余原样返回。 */
export const normalizeToolCallForDisplay = (toolInfo: ToolCallInfo): ToolCallInfo => (
  isQueryResultRenderTool(toolInfo) ? buildSemanticQueryToolRenderInfo(toolInfo) : toolInfo
)

/** 是否内联渲染查询结果面板：查询工具 + 已完成 + 有 renderId。 */
export const shouldInlineRenderQueryResult = (toolCall?: ToolCallInfo | null): boolean => (
  Boolean(
    isQueryResultRenderTool(toolCall) &&
    toolCall?.status === 'completed' &&
    toolCall?.renderId &&
    toolCall?.renderType === 'queryResult'
  )
)
