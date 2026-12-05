import type { SemanticParams, ToolCallInfo } from '../types'

const SEMANTIC_DSL_KEYS = ['metrics', 'dimensions', 'filters', 'having', 'order_by', 'limit', 'offset'] as const
// 历史会话仍持久化旧工具名，展示与「保存到看板」判定同时兼容新旧名称。
const QUERY_EXECUTE_TOOL_NAMES = new Set([
  'mcp_semantic_query_dsl',
  'mcp_semantic_query_sql',
  'mcp_ontology_query_dsl',
  'mcp_ontology_query_sql',
  'mcp_chatdata_query_execute',
])

const MCP_TOOL_CALL_NAME = 'mcp_tool_call'

const parseRecord = (value: unknown): Record<string, unknown> | null => {
  if (isRecord(value)) return value
  if (typeof value !== 'string') return null
  try {
    const parsed = JSON.parse(value)
    return isRecord(parsed) ? parsed : null
  } catch {
    return null
  }
}

/** `mcp_tool_call` 包装层的真实目标工具名与参数；普通工具原样返回。 */
export const resolveMcpToolTarget = (
  toolName?: string | null,
  args?: Record<string, unknown>,
): { toolName: string; args: Record<string, unknown> } => {
  const name = String(toolName || '').trim()
  if (name !== MCP_TOOL_CALL_NAME) return { toolName: name, args: args || {} }
  const target = typeof args?.name === 'string' ? args.name.trim() : ''
  const input = parseRecord(args?.input)
  return { toolName: target || name, args: input || args || {} }
}

export const isQueryExecuteToolName = (
  toolName?: string | null,
  args?: Record<string, unknown>,
): boolean => QUERY_EXECUTE_TOOL_NAMES.has(resolveMcpToolTarget(toolName, args).toolName)

type QueryToolPayload = {
  sql?: unknown
  dsl?: unknown
}

export type ToolRenderFormat =
  | 'table'
  | 'result_set'
  | 'key_value'
  | 'markdown'
  | 'json'
  | 'text'
  | 'file'
  | 'image'
  | 'chart'
  | 'diff'
  | 'log'
  | 'none'

export type QueryToolResultEnvelope = {
  status?: string
  err?: string | null
  render_format?: ToolRenderFormat
  render_data?: unknown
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

const RESULT_SET_FORMATS = new Set<ToolRenderFormat>(['table', 'result_set'])

const buildLegacyRenderData = (meta: Record<string, unknown>): Record<string, unknown> => {
  const context: Record<string, unknown> = {}
  if (typeof meta.query_mode === 'string' && meta.query_mode) context.query_mode = meta.query_mode
  if (typeof meta.sql === 'string' && meta.sql) context.sql = meta.sql
  return {
    ...meta,
    ...(Object.keys(context).length > 0 ? { context } : {}),
  }
}

const normalizeQueryResultEnvelope = (parsed: Record<string, unknown>): QueryToolResultEnvelope | null => {
  if (typeof parsed.render_format === 'string') {
    return {
      status: typeof parsed.status === 'string' ? parsed.status : undefined,
      err: typeof parsed.err === 'string' ? parsed.err : null,
      render_format: parsed.render_format as ToolRenderFormat,
      render_data: parsed.render_data,
    }
  }
  if (parsed.type === 'query_result') {
    const data = isRecord(parsed.data) ? parsed.data : null
    const meta = isRecord(parsed.meta) ? parsed.meta : {}
    return {
      status: typeof parsed.status === 'string' ? parsed.status : undefined,
      err: typeof parsed.error === 'string' ? parsed.error : null,
      render_format: data || meta.result_id ? 'result_set' : 'none',
      render_data: data || (meta.result_id ? buildLegacyRenderData(meta) : null),
    }
  }
  if (
    parsed.type === 'chatdata_internal_tool_result' &&
    parsed.kind === 'query_result' &&
    isRecord(parsed.payload)
  ) {
    const payload = parsed.payload
    return {
      status: typeof payload.status === 'string' ? payload.status : undefined,
      err: typeof payload.error === 'string' ? payload.error : null,
      render_format: 'result_set',
      render_data: payload,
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
  if (!isRecord(envelope.render_data)) return parsed
  const renderData = envelope.render_data
  if (isRecord(renderData.context) && typeof renderData.context.sql === 'string') {
    return { ...renderData, sql: renderData.context.sql }
  }
  return renderData
}

export const parseToolResultEnvelope = (result?: string): QueryToolResultEnvelope | null => {
  const text = String(result || '').replace(TOOL_RESULT_PREFIX, '').trim()
  if (!text) return null
  const parsed = parseJsonObject(text)
  return parsed ? normalizeQueryResultEnvelope(parsed) : null
}

/** 迁移期保留旧函数名，实现已统一到通用工具结果信封。 */
export const parseQueryResultEnvelope = parseToolResultEnvelope

export const getToolResultError = (result?: string): string => {
  const envelope = parseToolResultEnvelope(result)
  if (!envelope || !['failed', 'cancelled'].includes(String(envelope.status || '').toLowerCase())) return ''
  return String(envelope.err || '执行失败').trim()
}

export const getQueryResultError = getToolResultError

export const getRenderableQueryResultData = (result?: string): string => {
  const envelope = parseToolResultEnvelope(result)
  if (!envelope || !RESULT_SET_FORMATS.has(envelope.render_format || 'none')) return ''
  if (!isRecord(envelope.render_data)) return ''

  const renderData: Record<string, unknown> = { ...envelope.render_data }
  const status = String(envelope.status || '').trim()
  if (!renderData.status && status) renderData.status = status
  const err = String(envelope.err || '').trim()
  if (!renderData.error && err) renderData.error = err
  return JSON.stringify(renderData)
}

export const extractGeneratedSqlFromToolCall = (toolCall?: Pick<ToolCallInfo, 'result'> | null): string => {
  const sql = extractQueryResultPayload(toolCall?.result)?.sql
  return typeof sql === 'string' ? sql.trim() : ''
}

/** 查询详情展示用 DSL：本体对象查询补充 object_type，避免只看到 limit/offset。 */
export const extractQueryDslForDisplay = (
  toolName?: string | null,
  args?: Record<string, unknown>,
): Record<string, unknown> | null => {
  const target = resolveMcpToolTarget(toolName, args)
  const dsl = extractSemanticDslFromArgs(target.args)
  if (!dsl) return null
  if (target.toolName.includes('ontology')) {
    const objectType = typeof target.args.object_type === 'string' ? target.args.object_type.trim() : ''
    // 查询详情按一份完整 DSL 展示：对象类型并入 DSL，而不是作为外层兄弟字段。
    if (objectType) return { object_type: objectType, ...dsl }
  }
  return dsl
}

export const extractSemanticDslFromArgs = (args?: Record<string, unknown>): Record<string, unknown> | null => {
  if (!args) return null
  const payload = resolveMcpToolTarget(MCP_TOOL_CALL_NAME, args).args
  const dsl = parseRecord(payload.dsl)
  if (dsl) return dsl

  const hasDslField = SEMANTIC_DSL_KEYS.some(key => Object.prototype.hasOwnProperty.call(payload, key))
  if (!hasDslField) return null

  return {
    metrics: payload.metrics || [],
    dimensions: payload.dimensions || [],
    filters: payload.filters || [],
    having: payload.having || [],
    order_by: payload.order_by || [],
    limit: Object.prototype.hasOwnProperty.call(payload, 'limit') ? payload.limit : null,
    offset: Object.prototype.hasOwnProperty.call(payload, 'offset') ? payload.offset : null,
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
  const envelope = parseToolResultEnvelope(toolInfo.result)
  return Boolean(
    envelope && RESULT_SET_FORMATS.has(envelope.render_format || 'none') ||
    (toolInfo.renderType === 'queryResult' && toolInfo.renderId)
  )
}

/** 从工具结果信封派生通用渲染信息和语义参数。 */
export const buildSemanticQueryToolRenderInfo = (toolInfo: ToolCallInfo): ToolCallInfo => {
  if (!isQueryResultRenderTool(toolInfo)) return toolInfo
  const queryResultData = getRenderableQueryResultData(String(toolInfo.result || ''))
  const semanticParams = extractSemanticParamsFromArgs(toolInfo.args) || toolInfo.semanticParams
  const queryDsl = extractQueryDslForDisplay(toolInfo.tool_name, toolInfo.args) || toolInfo.queryDsl
  return {
    ...toolInfo,
    renderId: queryResultData || toolInfo.renderId,
    renderType: queryResultData ? 'queryResult' : toolInfo.renderType,
    semanticParams,
    queryDsl,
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
