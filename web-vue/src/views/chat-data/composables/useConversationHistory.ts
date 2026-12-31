/**
 * 会话历史加载 composable
 * 用于加载和恢复会话历史消息（参考 React 版本）
 */
import { ref, watch, type Ref } from 'vue'
import { getConversationHistory } from '../api'
import type {
  ChatDataContextCompressionEvent,
  ChatDataTokenUsage,
  SubagentCompaction,
  SubagentContextUsage,
  SubagentTokenUsage,
  SubagentTrailItem,
  ToolCallInfo,
  ToolStatus,
  Message,
  SemanticParams,
  ThinkingSegment,
} from '../types'
import {
  extractQueryDslForDisplay,
  extractSemanticParamsFromArgs,
  getQueryResultError,
  getRenderableQueryResultData,
  isQueryResultRenderTool,
} from '../utils/semanticTool'
import { toGenerationStats } from '../utils/generationSpeed'
import {
  parseDocumentAnnotationBlocks,
  stripUserMessageInternalSuffixes,
} from '../utils/messageView'

const parseHistoryTimestamp = (value: unknown): Date | null => {
  if (typeof value !== 'string' || !value.trim()) return null
  const parsed = new Date(value.trim().replace(' ', 'T'))
  return Number.isNaN(parsed.getTime()) ? null : parsed
}

const normalizeReasoningContent = (value: unknown): string => {
  return typeof value === 'string' ? value.trim() : ''
}

// 用户消息 content 兼容两种形态：纯字符串（历史）与 content blocks 数组（多模态）。
// blocks 时只抽取 text 拼为正文；image 块不内联渲染，图片统一走附件卡片/工作区面板查看。
const normalizeUserMessageContent = (value: unknown): string => {
  if (typeof value === 'string') return value.trim()
  if (!Array.isArray(value)) return ''
  const texts: string[] = []
  for (const block of value) {
    if (!block || typeof block !== 'object') continue
    const data = block as Record<string, unknown>
    if (data.type === 'text' && typeof data.text === 'string' && data.text.trim()) {
      texts.push(data.text.trim())
    }
  }
  return texts.join('\n\n')
}

const normalizeReasoningSegments = (value: unknown): ThinkingSegment[] => {
  if (!Array.isArray(value)) return []
  const result: ThinkingSegment[] = []
  value.forEach((item, index) => {
    if (!item || typeof item !== 'object') return
    const data = item as Record<string, unknown>
    const content = typeof data.content === 'string' ? data.content.trim() : ''
    if (!content) return
    const rawToolCallCount = data.tool_call_count ?? data.toolCallCount ?? 0
    const toolCallCount = Number.isFinite(Number(rawToolCallCount))
      ? Math.max(0, Math.floor(Number(rawToolCallCount)))
      : 0
    result.push({
      id: String(data.id || `thinking-history-global-${index}`),
      content,
      toolCallCount,
      reasoningTurnId: typeof data.reasoning_turn_id === 'string'
        ? data.reasoning_turn_id.trim() || undefined
        : typeof data.reasoningTurnId === 'string'
          ? data.reasoningTurnId.trim() || undefined
          : undefined,
    })
  })
  return result
}

const appendHistoryTextSegment = (message: Message, content: string) => {
  const normalizedContent = String(content || '').trim()
  if (!normalizedContent) return
  const segments = [...(message.segments || [])]
  const lastSegment = segments[segments.length - 1]
  if (lastSegment?.type === 'text') {
    segments[segments.length - 1] = {
      ...lastSegment,
      content: `${lastSegment.content}${normalizedContent}`,
    }
  } else {
    segments.push({ type: 'text', content: normalizedContent })
  }
  message.content = `${message.content}${message.content ? '\n' : ''}${normalizedContent}`
  message.segments = segments
}

const appendHistoryThinkingSegment = (message: Message, segment: ThinkingSegment) => {
  if (message.thinkingSegments?.some(item => item.id === segment.id)) return
  message.thinkingSegments = [...(message.thinkingSegments || []), segment]
  message.segments = [
    ...(message.segments || []),
    { type: 'thinkingSegment', thinkingSegmentId: segment.id },
  ]
}

const appendHistoryToolCall = (message: Message, toolCall: ToolCallInfo) => {
  if (message.toolCalls?.some(item => item.tool_call_id === toolCall.tool_call_id)) return
  message.toolCalls = [...(message.toolCalls || []), toolCall]
  message.segments = [
    ...(message.segments || []),
    { type: 'toolCall', toolCallId: toolCall.tool_call_id },
  ]
}

const splitReasoningSegmentsByTurn = (segments: ThinkingSegment[]): ThinkingSegment[][] => {
  const groups: ThinkingSegment[][] = []
  for (const segment of segments) {
    const latestGroup = groups[groups.length - 1]
    const previousSegment = latestGroup?.[latestGroup.length - 1]
    if (!latestGroup || (previousSegment && segment.toolCallCount <= previousSegment.toolCallCount)) {
      groups.push([segment])
    } else {
      latestGroup.push(segment)
    }
  }
  return groups
}

interface HistoryMessagePayload {
  id?: string
  role?: Message['role']
  content?: unknown
  timestamp?: unknown
  reasoning_content?: unknown
  file_selections?: unknown
  quoted_snippets?: unknown
  annotations?: unknown
  tool_calls?: unknown
  tool_call_id?: unknown
  tool_name?: unknown
  reasoning_turn_id?: unknown
  subagent_trail?: unknown
  subagent_context_usage?: unknown
  subagent_token_usage?: unknown
  subagent_compactions?: unknown
  subagent_token_usage_detail?: unknown
  subagent_supersteps?: unknown
  subagent_recursion_limit?: unknown
  generation_stats?: unknown
  /** 子智能体 trail 映射出的工具终态；主对话历史事件没有该字段。 */
  status?: unknown
  error?: unknown
  error_type?: unknown
}

interface HistoryEventPayload {
  sequence_no?: unknown
  turn_id?: unknown
  event_type?: unknown
  payload?: unknown
}

const normalizeContextCompressionEvent = (value: unknown): ChatDataContextCompressionEvent | null => {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  const id = String(raw.id || '').trim()
  if (!id) return null
  const toNonNegativeNumber = (item: unknown): number => {
    const parsed = Number(item)
    return Number.isFinite(parsed) ? Math.max(0, Math.floor(parsed)) : 0
  }
  return {
    id,
    compressing: raw.compressing === true,
    turn_id: typeof raw.turn_id === 'string' ? raw.turn_id : undefined,
    anchor_message_id: typeof raw.anchor_message_id === 'string' ? raw.anchor_message_id : undefined,
    timestamp: typeof raw.timestamp === 'string' ? raw.timestamp : undefined,
    estimated_tokens_before: toNonNegativeNumber(raw.estimated_tokens_before),
    estimated_tokens_after: toNonNegativeNumber(raw.estimated_tokens_after),
    estimated_cleared_tokens: toNonNegativeNumber(raw.estimated_cleared_tokens),
    compressed_messages: toNonNegativeNumber(raw.compressed_messages),
  }
}

const getHistoryToolCall = (value: unknown): ToolCallInfo | null => {
  if (!value || typeof value !== 'object') return null
  const toolCall = value as {
    id?: unknown
    name?: unknown
    args?: unknown
    display_name?: unknown
    content_lines?: unknown
    removed_lines?: unknown
    args_text?: unknown
    args_streaming?: unknown
    args_truncated?: unknown
    streaming_intent?: unknown
  }
  const toolCallId = String(toolCall.id || '').trim()
  const toolName = String(toolCall.name || '').trim()
  if (!toolCallId || !toolName) return null
  return {
    tool_call_id: toolCallId,
    tool_name: toolName,
    display_name: String(toolCall.display_name || '').trim() || undefined,
    args: toolCall.args && typeof toolCall.args === 'object' ? toolCall.args as Record<string, unknown> : {},
    // 历史里只有 tool_call 记录、没有 tool_result 时，工具并未确认完成；
    // 先保持运行态，构建结束后再按所属轮次决定 running/cancelled。
    status: 'running',
    // 后端历史读取时按 args 现算补齐（老事件没有这两个字段）
    contentLines: typeof toolCall.content_lines === 'number' ? toolCall.content_lines : undefined,
    removedLines: typeof toolCall.removed_lines === 'number' ? toolCall.removed_lines : undefined,
    // 子智能体实时 trail 映射会把参数生成态带过来，工具卡据此展示流式参数预览。
    argsText: typeof toolCall.args_text === 'string' ? toolCall.args_text : undefined,
    argsStreaming: toolCall.args_streaming === true ? true : undefined,
    argsTruncated: toolCall.args_truncated === true ? true : undefined,
    streamingIntent: typeof toolCall.streaming_intent === 'string' ? toolCall.streaming_intent : undefined,
  }
}

const normalizeHistoryToolStatus = (value: unknown): ToolStatus | undefined => {
  if (typeof value !== 'string') return undefined
  return value === 'generating'
    || value === 'running'
    || value === 'completed'
    || value === 'error'
    || value === 'cancelled'
    ? value
    : undefined
}

const finalizeHistoryToolCallStatuses = (
  messages: Message[],
  activeTurnId?: string | null,
  hasActiveRun = false,
): void => {
  const activeTurn = String(activeTurnId || '').trim()
  const runActive = Boolean(hasActiveRun) || Boolean(activeTurn)
  for (const message of messages) {
    if (message.role !== 'assistant' || !message.toolCalls?.length) continue
    const messageTurn = String(message.turnId || '').trim()
    // 有活动 Run 但轮次标识缺失时保守保留 running；只有明确无活动 Run，
    // 或明确属于其他轮次时，才把未完成调用标为已停止。
    if (runActive && (!activeTurn || !messageTurn || messageTurn === activeTurn)) continue
    message.toolCalls = message.toolCalls.map(toolCall => (
      toolCall.status === 'running' || toolCall.status === 'generating'
        ? { ...toolCall, status: 'cancelled' }
        : toolCall
    ))
  }
}

// 首屏历史快照可能早于实时 SSE。翻页重建时按 tool_call_id 取并集：
// 实时终态覆盖旧调用，实时新增调用补入并同步 segments，活动轮次保留实时进度。
const mergeLiveAssistantToolCalls = (
  historyMessages: Message[],
  liveMessages: Message[],
  activeTurnId?: string | null,
  hasActiveRun = false,
): void => {
  const activeTurn = String(activeTurnId || '').trim()
  const runActive = Boolean(hasActiveRun) || Boolean(activeTurn)
  const liveAssistantById = new Map<string, Message>()
  for (const message of liveMessages) {
    if (message.role === 'assistant' && message.toolCalls?.length) liveAssistantById.set(message.id, message)
  }
  for (const historyMessage of historyMessages) {
    if (historyMessage.role !== 'assistant') continue
    const liveAssistant = liveAssistantById.get(historyMessage.id)
    if (!liveAssistant?.toolCalls?.length) continue
    const historyTools = historyMessage.toolCalls || []
    const historyToolIds = new Set(historyTools.map(toolCall => toolCall.tool_call_id))
    const liveToolById = new Map(liveAssistant.toolCalls.map(toolCall => [toolCall.tool_call_id, toolCall]))
    const messageTurn = String(historyMessage.turnId || '').trim()
    const messageIsActive = runActive && (!activeTurn || !messageTurn || messageTurn === activeTurn)
    const mergedTools = historyTools.map(toolCall => {
      const liveTool = liveToolById.get(toolCall.tool_call_id)
      if (!liveTool) return toolCall
      const liveTerminal = liveTool.status !== 'running' && liveTool.status !== 'generating'
      return liveTerminal || messageIsActive ? { ...liveTool } : toolCall
    })
    const appendedToolIds: string[] = []
    for (const liveTool of liveAssistant.toolCalls) {
      if (historyToolIds.has(liveTool.tool_call_id)) continue
      mergedTools.push({ ...liveTool })
      appendedToolIds.push(liveTool.tool_call_id)
    }
    historyMessage.toolCalls = mergedTools
    if (!appendedToolIds.length) continue
    const existingSegments = historyMessage.segments || []
    const existingToolSegments = new Set<string>()
    for (const segment of existingSegments) {
      if (segment.type === 'toolCall') existingToolSegments.add(segment.toolCallId)
    }
    const appendedSegments = appendedToolIds
      .filter(toolCallId => !existingToolSegments.has(toolCallId))
      .map(toolCallId => (
        liveAssistant.segments?.find(segment => segment.type === 'toolCall' && segment.toolCallId === toolCallId)
        || { type: 'toolCall' as const, toolCallId }
      ))
    if (appendedSegments.length) {
      historyMessage.segments = [...existingSegments, ...appendedSegments]
    }
  }
  finalizeHistoryToolCallStatuses(historyMessages, activeTurnId, hasActiveRun)
}

// 工具执行起止时间（epoch 毫秒）：tool_result 事件 payload 顶层字段，非法值丢弃
const readExecutionTiming = (payload: unknown): Pick<ToolCallInfo, 'started_at_ms' | 'ended_at_ms'> | undefined => {
  if (!payload || typeof payload !== 'object') return undefined
  const raw = payload as Record<string, unknown>
  const normalize = (value: unknown): number | null => {
    const parsed = Number(value)
    return Number.isFinite(parsed) && parsed >= 0 ? Math.floor(parsed) : null
  }
  const started = normalize(raw.started_at_ms)
  const ended = normalize(raw.ended_at_ms)
  if (started === null && ended === null) return undefined
  return { started_at_ms: started, ended_at_ms: ended }
}

// 子智能体过程快照：随 subagent 的 tool_result payload 持久化（后端盖在
// additional_kwargs.subagent_trail），历史回放时据此还原「子智能体内部逻辑」。
// 逐条目校验，坏数据丢弃条目而不是整块丢弃。
const normalizeSubagentTrail = (value: unknown): SubagentTrailItem[] | undefined => {
  if (!Array.isArray(value)) return undefined
  const trail: SubagentTrailItem[] = []
  for (const raw of value) {
    if (!raw || typeof raw !== 'object') continue
    const item = raw as Record<string, unknown>
    const id = String(item.id || '').trim()
    if (!id) continue
    if (item.kind === 'message') {
      const content = typeof item.content === 'string' ? item.content : ''
      const thinking = typeof item.thinking === 'string' ? item.thinking : ''
      if (!content && !thinking) continue
      trail.push({
        kind: 'message',
        id,
        content,
        truncated: item.truncated === true,
        thinking,
        thinkingTruncated: item.thinkingTruncated === true,
      })
    } else if (item.kind === 'compaction') {
      trail.push({
        kind: 'compaction',
        id,
        timestamp: typeof item.timestamp === 'string' ? item.timestamp : undefined,
        estimated_tokens_before: typeof item.estimated_tokens_before === 'number' ? item.estimated_tokens_before : undefined,
        estimated_tokens_after: typeof item.estimated_tokens_after === 'number' ? item.estimated_tokens_after : undefined,
        estimated_cleared_tokens: typeof item.estimated_cleared_tokens === 'number' ? item.estimated_cleared_tokens : undefined,
        compressed_messages: typeof item.compressed_messages === 'number' ? item.compressed_messages : undefined,
      })
    } else if (item.kind === 'tool') {
      const status = item.status === 'error' ? 'error' : item.status === 'running' ? 'running' : 'completed'
      trail.push({
        kind: 'tool',
        id,
        tool_name: typeof item.tool_name === 'string' ? item.tool_name : '',
        args: item.args && typeof item.args === 'object' ? item.args as Record<string, unknown> : {},
        result: typeof item.result === 'string' ? item.result : '',
        status,
        // 计时是可选项：缺失时不落键，历史快照与原 trail 保持同构
        ...(typeof item.started_at_ms === 'number' ? { started_at_ms: item.started_at_ms } : {}),
        ...(typeof item.ended_at_ms === 'number' ? { ended_at_ms: item.ended_at_ms } : {}),
      })
    }
  }
  return trail.length > 0 ? trail : undefined
}

// 子智能体上下文用量快照：随 subagent 的 tool_result payload 持久化（后端盖在
// additional_kwargs.subagent_context_usage），历史回放时 subagent 卡片标题行还原用量徽标。
const normalizeSubagentContextUsage = (value: unknown): SubagentContextUsage | undefined => {
  if (!value || typeof value !== 'object') return undefined
  const raw = value as Record<string, unknown>
  const toNonNegativeInt = (item: unknown): number => {
    const parsed = Number(item)
    return Number.isFinite(parsed) && parsed >= 0 ? Math.floor(parsed) : 0
  }
  const usedTokens = toNonNegativeInt(raw.used_tokens)
  if (usedTokens <= 0) return undefined
  const contextWindow = toNonNegativeInt(raw.context_window)
  const percent = toNonNegativeInt(raw.percent)
  const budgetPercent = toNonNegativeInt(raw.budget_percent)
  // 旧快照只有 percent（当时是「占收尾阈值」口径）：归一到 budget_percent，
  // 窗口百分比缺失时不硬编——前端据此退回「预算 N%」展示，避免伪造成窗口占比。
  if (!contextWindow && !budgetPercent) {
    return {
      used_tokens: usedTokens,
      threshold_tokens: toNonNegativeInt(raw.threshold_tokens),
      budget_percent: percent,
    }
  }
  return {
    used_tokens: usedTokens,
    threshold_tokens: toNonNegativeInt(raw.threshold_tokens),
    context_window: contextWindow || undefined,
    percent: contextWindow ? percent : undefined,
    budget_percent: budgetPercent,
  }
}

// 子图上下文压缩记录：随 subagent 的 tool_result payload 持久化，历史回放还原「已压缩 N 次」
const normalizeSubagentCompactions = (value: unknown): SubagentCompaction[] | undefined => {
  if (!Array.isArray(value)) return undefined
  const records: SubagentCompaction[] = []
  for (const item of value) {
    if (!item || typeof item !== 'object') continue
    const raw = item as Record<string, unknown>
    const id = String(raw.id || '').trim()
    if (!id) continue
    const toInt = (v: unknown) => {
      const n = Number(v)
      return Number.isFinite(n) && n >= 0 ? Math.floor(n) : undefined
    }
    records.push({
      id,
      timestamp: typeof raw.timestamp === 'string' ? raw.timestamp : undefined,
      estimated_tokens_before: toInt(raw.estimated_tokens_before),
      estimated_tokens_after: toInt(raw.estimated_tokens_after),
      estimated_cleared_tokens: toInt(raw.estimated_cleared_tokens),
      compressed_messages: toInt(raw.compressed_messages),
    })
  }
  return records.length ? records : undefined
}

// 子图上下文计量明细：结构由后端保证（compact_context_usage_for_history），前端只做对象校验
const normalizeSubagentTokenUsageDetail = (value: unknown): ChatDataTokenUsage | undefined => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined
  const usage = value as ChatDataTokenUsage
  return Number.isFinite(Number(usage.used)) && Number.isFinite(Number(usage.total)) ? usage : undefined
}

// 子智能体 token 用量（billing 口径）：随 subagent 的 tool_result payload 持久化，历史回放还原
const normalizeSubagentTokenUsage = (value: unknown): SubagentTokenUsage | undefined => {
  if (!value || typeof value !== 'object') return undefined
  const raw = value as Record<string, unknown>
  const toNonNegativeInt = (item: unknown): number | undefined => {
    const parsed = Number(item)
    return Number.isFinite(parsed) && parsed >= 0 ? Math.floor(parsed) : undefined
  }
  const usage: SubagentTokenUsage = {
    model: typeof raw.model === 'string' && raw.model.trim() ? raw.model.trim() : undefined,
    input_tokens: toNonNegativeInt(raw.input_tokens),
    output_tokens: toNonNegativeInt(raw.output_tokens),
    total_tokens: toNonNegativeInt(raw.total_tokens),
    cache_read_input_tokens: toNonNegativeInt(raw.cache_read_input_tokens),
    cache_creation_input_tokens: toNonNegativeInt(raw.cache_creation_input_tokens),
    reasoning_tokens: toNonNegativeInt(raw.reasoning_tokens),
    tokens_per_second: Number(raw.tokens_per_second) > 0 ? Number(raw.tokens_per_second) : undefined,
  }
  return Object.values(usage).some(item => item !== undefined) ? usage : undefined
}

/** 子智能体本次派发步数 / 递归上限：历史 payload 只接受正整数。 */
const normalizeSubagentStepCount = (value: unknown): number | undefined => {
  const parsed = Math.floor(Number(value))
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined
}

const withHistoryToolResult = (
  toolCall: ToolCallInfo,
  result: string,
  subagentTrail?: SubagentTrailItem[],
  timing?: Pick<ToolCallInfo, 'started_at_ms' | 'ended_at_ms'>,
  subagentContextUsage?: SubagentContextUsage,
  subagentTokenUsage?: SubagentTokenUsage,
  subagentCompactions?: SubagentCompaction[],
  subagentTokenUsageDetail?: ChatDataTokenUsage,
  subagentSupersteps?: number,
  subagentRecursionLimit?: number,
  explicitStatus?: ToolStatus,
): ToolCallInfo => {
  let renderId: string | undefined
  let renderType: ToolCallInfo['renderType']
  let semanticParams: SemanticParams | undefined
  let queryDsl: Record<string, unknown> | undefined

  const isQueryResultTool = isQueryResultRenderTool({ ...toolCall, result })

  if (isQueryResultTool) {
    const queryResultData = getRenderableQueryResultData(result)
    if (queryResultData) {
      renderId = queryResultData
      renderType = 'queryResult'
    }
    semanticParams = extractSemanticParamsFromArgs(toolCall.args)
    queryDsl = extractQueryDslForDisplay(toolCall.tool_name, toolCall.args) || undefined
  }

  return {
    ...toolCall,
    result,
    status: explicitStatus ?? (getQueryResultError(result) ? 'error' : 'completed'),
    renderId,
    renderType,
    semanticParams,
    queryDsl,
    subagentTrail,
    subagentContextUsage: subagentContextUsage ?? toolCall.subagentContextUsage,
    subagentTokenUsage: subagentTokenUsage ?? toolCall.subagentTokenUsage,
    subagentCompactions: subagentCompactions ?? toolCall.subagentCompactions,
    subagentTokenUsageDetail: subagentTokenUsageDetail ?? toolCall.subagentTokenUsageDetail,
    subagentSupersteps: subagentSupersteps ?? toolCall.subagentSupersteps,
    subagentRecursionLimit: subagentRecursionLimit ?? toolCall.subagentRecursionLimit,
    started_at_ms: timing?.started_at_ms ?? toolCall.started_at_ms ?? null,
    ended_at_ms: timing?.ended_at_ms ?? toolCall.ended_at_ms ?? null,
  }
}

export const buildHistoryMessagesFromEvents = (
  historyEvents: unknown,
  activeTurnId?: string | null,
  hasActiveRun = false,
): Message[] => {
  if (!Array.isArray(historyEvents)) return []

  const events = historyEvents
    .filter((raw): raw is HistoryEventPayload => Boolean(raw && typeof raw === 'object'))
    .map((raw, index) => ({ raw, index }))
    .sort((left, right) => {
      const leftSequence = Number(left.raw.sequence_no)
      const rightSequence = Number(right.raw.sequence_no)
      const normalizedLeft = Number.isFinite(leftSequence) ? leftSequence : left.index
      const normalizedRight = Number.isFinite(rightSequence) ? rightSequence : right.index
      return normalizedLeft - normalizedRight
    })

  const displayMessages: Message[] = []
  const toolCallTargets = new Map<string, Message>()
  const persistedReasoningTurnIds = new Set<string>()
  let activeAssistant: Message | null = null

  const ensureActiveAssistant = (rawMessage: HistoryMessagePayload, turnId?: string): Message => {
    if (activeAssistant) return activeAssistant
    activeAssistant = {
      id: String(rawMessage.id || `assistant-history-${turnId || displayMessages.length}`),
      role: 'assistant',
      content: '',
      turnId: turnId || undefined,
      timestamp: parseHistoryTimestamp(rawMessage.timestamp) || undefined,
      segments: [],
    }
    displayMessages.push(activeAssistant)
    return activeAssistant
  }

  for (const { raw, index } of events) {
    const eventType = String(raw.event_type || '').trim()
    const turnId = String(raw.turn_id || '').trim()
    const payload = raw.payload
    if (!payload || typeof payload !== 'object') continue
    const messagePayload = payload as HistoryMessagePayload

    if (eventType === 'user_message') {
      activeAssistant = null
      const fileSelections = normalizeFileSelections(messagePayload.file_selections)
      const quotedSnippets = normalizeQuotedSnippets(messagePayload.quoted_snippets)
      const rawContent = normalizeUserMessageContent(messagePayload.content)
      const structuredAnnotations = normalizeDocumentAnnotations(messagePayload.annotations)
      const documentAnnotations = structuredAnnotations.length > 0
        ? structuredAnnotations
        : parseDocumentAnnotationBlocks(rawContent)
      const userContent = stripHistoryUserContent(rawContent)
      displayMessages.push({
        id: String(messagePayload.id || `user-history-${index}`),
        role: 'user',
        content: userContent,
        turnId: turnId || undefined,
        timestamp: parseHistoryTimestamp(messagePayload.timestamp) || undefined,
        fileSelections: fileSelections.length > 0 ? fileSelections : undefined,
        quotedSnippets: quotedSnippets.length > 0 ? quotedSnippets : undefined,
        documentAnnotations: documentAnnotations.length > 0 ? documentAnnotations : undefined,
      })
      continue
    }

    if (eventType === 'context_compression') {
      const contextCompression = normalizeContextCompressionEvent(payload)
      if (!contextCompression || displayMessages.some(message => message.id === contextCompression.id)) continue
      activeAssistant = null
      displayMessages.push({
        id: contextCompression.id,
        role: 'context_compression',
        content: '',
        turnId: turnId || undefined,
        timestamp: parseHistoryTimestamp(contextCompression.timestamp) || undefined,
        contextCompression,
      })
      continue
    }

    if (eventType === 'reasoning') {
      const content = normalizeReasoningContent(messagePayload.content)
      if (!content) continue
      const assistant = ensureActiveAssistant(messagePayload, turnId)
      appendHistoryThinkingSegment(assistant, {
        id: String(messagePayload.id || `thinking-history-${turnId || index}`),
        content,
        toolCallCount: 0,
        reasoningTurnId: turnId || undefined,
      })
      if (turnId) persistedReasoningTurnIds.add(turnId)
      continue
    }

    if (eventType === 'turn_error') {
      const errorMessage = String(messagePayload.error || '').trim()
      if (!errorMessage) continue
      const assistant = ensureActiveAssistant(messagePayload, turnId)
      assistant.error = errorMessage
      assistant.isStreaming = false
      continue
    }

    if (eventType === 'assistant_message') {
      const assistant = ensureActiveAssistant(messagePayload, turnId)
      // 同一轮重试成功后，后续助手消息清除旧失败标记；若本次仍失败，
      // 新的 turn_error 会在其后重新写入。
      assistant.error = undefined
      assistant.timestamp = parseHistoryTimestamp(messagePayload.timestamp) || assistant.timestamp
      // 生成统计随 assistant_message 持久化（服务端口径），与本轮直播口径同源
      const generationStats = toGenerationStats(messagePayload.generation_stats)
      if (generationStats) assistant.generationStats = generationStats
      const fallbackReasoning = normalizeReasoningContent(messagePayload.reasoning_content)
      if (fallbackReasoning && (!turnId || !persistedReasoningTurnIds.has(turnId))) {
        appendHistoryThinkingSegment(assistant, {
          id: `thinking-history-${messagePayload.id || assistant.id}-${assistant.thinkingSegments?.length || 0}`,
          content: fallbackReasoning,
          toolCallCount: 0,
          reasoningTurnId: turnId || undefined,
        })
      }
      // LangChain AIMessage content precedes its tool_calls. Live streaming
      // naturally renders that order; replay must preserve it as well.
      appendHistoryTextSegment(assistant, String(messagePayload.content || ''))
      const rawToolCalls = Array.isArray(messagePayload.tool_calls) ? messagePayload.tool_calls : []
      for (const rawToolCall of rawToolCalls) {
        const toolCall = getHistoryToolCall(rawToolCall)
        if (!toolCall) continue
        appendHistoryToolCall(assistant, toolCall)
        toolCallTargets.set(toolCall.tool_call_id, assistant)
      }
      continue
    }

    if (eventType !== 'tool_result') continue
    const toolCallId = String(messagePayload.tool_call_id || '').trim()
    const target = toolCallTargets.get(toolCallId)
    if (!target?.toolCalls?.length) continue
    const result = String(messagePayload.content || '')
    const subagentTrail = normalizeSubagentTrail(messagePayload.subagent_trail)
    const timing = readExecutionTiming(messagePayload)
    const subagentContextUsage = normalizeSubagentContextUsage(messagePayload.subagent_context_usage)
    const subagentTokenUsage = normalizeSubagentTokenUsage(messagePayload.subagent_token_usage)
    const subagentCompactions = normalizeSubagentCompactions(messagePayload.subagent_compactions)
    const subagentTokenUsageDetail = normalizeSubagentTokenUsageDetail(messagePayload.subagent_token_usage_detail)
    const subagentSupersteps = normalizeSubagentStepCount(messagePayload.subagent_supersteps)
    const subagentRecursionLimit = normalizeSubagentStepCount(messagePayload.subagent_recursion_limit)
    const explicitStatus = normalizeHistoryToolStatus(messagePayload.status)
    target.toolCalls = target.toolCalls.map(toolCall => (
      toolCall.tool_call_id === toolCallId
        ? withHistoryToolResult(
          toolCall,
          result,
          subagentTrail,
          timing,
          subagentContextUsage,
          subagentTokenUsage,
          subagentCompactions,
          subagentTokenUsageDetail,
          subagentSupersteps,
          subagentRecursionLimit,
          explicitStatus,
        )
        : toolCall
    ))
  }
  finalizeHistoryToolCallStatuses(displayMessages, activeTurnId, hasActiveRun)
  return displayMessages
}

export const buildHistoryMessages = (
  historyMessages: unknown,
  reasoningSegments: ThinkingSegment[],
  activeTurnId?: string | null,
  hasActiveRun = false,
): Message[] => {
  if (!Array.isArray(historyMessages)) return []

  const displayMessages: Message[] = []
  const legacyReasoningGroups = splitReasoningSegmentsByTurn(
    reasoningSegments.filter(segment => !segment.reasoningTurnId),
  )
  const reasoningSegmentsByTurn = new Map<string, ThinkingSegment[]>()
  for (const segment of reasoningSegments) {
    if (!segment.reasoningTurnId) continue
    const current = reasoningSegmentsByTurn.get(segment.reasoningTurnId) || []
    current.push(segment)
    reasoningSegmentsByTurn.set(segment.reasoningTurnId, current)
  }
  const toolCallTargets = new Map<string, Message>()
  let activeAssistant: Message | null = null
  let legacyReasoningGroupIndex = -1
  let currentReasoningSegments: ThinkingSegment[] = []
  let nextReasoningSegmentIndex = 0
  let visibleToolCallCount = 0
  let currentLegacyTurnId: string | undefined

  const startReasoningTurn = (reasoningTurnId?: string) => {
    if (reasoningTurnId) {
      currentReasoningSegments = reasoningSegmentsByTurn.get(reasoningTurnId) || []
    } else {
      legacyReasoningGroupIndex += 1
      currentReasoningSegments = legacyReasoningGroups[legacyReasoningGroupIndex] || []
    }
    nextReasoningSegmentIndex = 0
    visibleToolCallCount = 0
  }

  const ensureActiveAssistant = (rawMessage: HistoryMessagePayload): Message => {
    if (activeAssistant) return activeAssistant
    activeAssistant = {
      id: String(rawMessage.id || `assistant-history-${displayMessages.length}`),
      role: 'assistant',
      content: '',
      turnId: currentLegacyTurnId,
      timestamp: parseHistoryTimestamp(rawMessage.timestamp) || undefined,
      segments: [],
    }
    displayMessages.push(activeAssistant)
    return activeAssistant
  }

  const appendPendingThinkingSegments = (assistant: Message) => {
    while (
      nextReasoningSegmentIndex < currentReasoningSegments.length
      && currentReasoningSegments[nextReasoningSegmentIndex]!.toolCallCount <= visibleToolCallCount
    ) {
      appendHistoryThinkingSegment(assistant, currentReasoningSegments[nextReasoningSegmentIndex]!)
      nextReasoningSegmentIndex += 1
    }
  }

  for (const raw of historyMessages) {
    if (!raw || typeof raw !== 'object') continue
    const rawMessage = raw as HistoryMessagePayload
    const role = rawMessage.role

    if (role === 'user') {
      const reasoningTurnId = typeof rawMessage.reasoning_turn_id === 'string'
        ? rawMessage.reasoning_turn_id.trim()
        : ''
      startReasoningTurn(reasoningTurnId || undefined)
      currentLegacyTurnId = reasoningTurnId || String(rawMessage.id || '').trim() || undefined
      activeAssistant = null
      const fileSelections = normalizeFileSelections(rawMessage.file_selections)
      const quotedSnippets = normalizeQuotedSnippets(rawMessage.quoted_snippets)
      const rawContent = String(rawMessage.content || '').trim()
      const structuredAnnotations = normalizeDocumentAnnotations(rawMessage.annotations)
      const documentAnnotations = structuredAnnotations.length > 0
        ? structuredAnnotations
        : parseDocumentAnnotationBlocks(rawContent)
      displayMessages.push({
        id: String(rawMessage.id || `user-history-${displayMessages.length}`),
        role: 'user',
        turnId: currentLegacyTurnId,
        content: stripHistoryUserContent(rawContent),
        timestamp: parseHistoryTimestamp(rawMessage.timestamp) || undefined,
        fileSelections: fileSelections.length > 0 ? fileSelections : undefined,
        quotedSnippets: quotedSnippets.length > 0 ? quotedSnippets : undefined,
        documentAnnotations: documentAnnotations.length > 0 ? documentAnnotations : undefined,
      })
      continue
    }

    if (role === 'assistant') {
      if (legacyReasoningGroupIndex < 0 && currentReasoningSegments.length === 0) startReasoningTurn()
      const assistant = ensureActiveAssistant(rawMessage)
      assistant.timestamp = parseHistoryTimestamp(rawMessage.timestamp) || assistant.timestamp
      const generationStats = toGenerationStats(rawMessage.generation_stats)
      if (generationStats) assistant.generationStats = generationStats
      appendPendingThinkingSegments(assistant)

      const fallbackReasoning = normalizeReasoningContent(rawMessage.reasoning_content)
      if (!currentReasoningSegments.length && fallbackReasoning) {
        appendHistoryThinkingSegment(assistant, {
          id: `thinking-history-${rawMessage.id || assistant.id}-${assistant.thinkingSegments?.length || 0}`,
          content: fallbackReasoning,
          toolCallCount: visibleToolCallCount,
        })
      }

      appendHistoryTextSegment(assistant, String(rawMessage.content || ''))
      const rawToolCalls = Array.isArray(rawMessage.tool_calls) ? rawMessage.tool_calls : []
      for (const rawToolCall of rawToolCalls) {
        const toolCall = getHistoryToolCall(rawToolCall)
        if (!toolCall) continue
        appendHistoryToolCall(assistant, toolCall)
        toolCallTargets.set(toolCall.tool_call_id, assistant)
        visibleToolCallCount += 1
      }
      continue
    }

    if (role !== 'tool') continue
    const toolCallId = String(rawMessage.tool_call_id || '').trim()
    const target = toolCallTargets.get(toolCallId)
    if (!target?.toolCalls?.length) continue
    const result = String(rawMessage.content || '')
    const subagentTrail = normalizeSubagentTrail(rawMessage.subagent_trail)
    const timing = readExecutionTiming(rawMessage)
    const subagentContextUsage = normalizeSubagentContextUsage(rawMessage.subagent_context_usage)
    const subagentTokenUsage = normalizeSubagentTokenUsage(rawMessage.subagent_token_usage)
    const subagentCompactions = normalizeSubagentCompactions(rawMessage.subagent_compactions)
    const subagentTokenUsageDetail = normalizeSubagentTokenUsageDetail(rawMessage.subagent_token_usage_detail)
    const subagentSupersteps = normalizeSubagentStepCount(rawMessage.subagent_supersteps)
    const subagentRecursionLimit = normalizeSubagentStepCount(rawMessage.subagent_recursion_limit)
    target.toolCalls = target.toolCalls.map(toolCall => (
      toolCall.tool_call_id === toolCallId
        ? withHistoryToolResult(toolCall, result, subagentTrail, timing, subagentContextUsage, subagentTokenUsage, subagentCompactions, subagentTokenUsageDetail, subagentSupersteps, subagentRecursionLimit)
        : toolCall
    ))
  }

  if (activeAssistant) {
    appendPendingThinkingSegments(activeAssistant)
  }
  finalizeHistoryToolCallStatuses(displayMessages, activeTurnId, hasActiveRun)
  return displayMessages
}

// @ 引用工作区文件留痕：相对路径字符串列表，无效条目丢弃、按序去重
const normalizeFileSelections = (value: unknown): string[] => {
  const rawItems = Array.isArray(value) ? value : [value]
  const selections: string[] = []
  for (const item of rawItems) {
    const normalized = String(item || '').trim().replace(/^\/+|\/+$/g, '')
    if (!normalized || selections.includes(normalized)) continue
    selections.push(normalized)
  }
  return selections
}

// 划选引用留痕：[{text}]，无效条目丢弃、按序去重、带上限；id 由前端按序补齐供 key
const normalizeQuotedSnippets = (value: unknown): Array<{ id: string; text: string }> => {
  if (!Array.isArray(value)) return []
  const snippets: Array<{ id: string; text: string }> = []
  for (const item of value) {
    const text = String((item as { text?: unknown })?.text ?? item ?? '').trim()
    if (!text || snippets.some(entry => entry.text === text)) continue
    snippets.push({ id: `quote-${snippets.length}`, text })
  }
  return snippets.slice(0, 5)
}

const normalizeDocumentAnnotations = (value: unknown): NonNullable<Message['documentAnnotations']> => {
  if (!Array.isArray(value)) return []
  const annotations: NonNullable<Message['documentAnnotations']> = []
  for (const item of value) {
    const raw = (item || {}) as Record<string, unknown>
    const filePath = String(raw.file_path || '').trim()
    const docPath = String(raw.doc_path || '').trim()
    const comment = String(raw.comment || '').trim()
    if (!filePath || !docPath) continue
    annotations.push({
      id: `doc-annotation-${annotations.length}`,
      filePath,
      docPath,
      quote: String(raw.quote || '').trim(),
      comment,
    })
  }
  return annotations.slice(0, 5)
}

// 历史加载与气泡渲染共用同一套注入内容剥离口径；保留导出供测试与旧调用方使用。
export const stripHistoryUserContent = (content: string): string =>
  stripUserMessageInternalSuffixes(content)

interface UseConversationHistoryOptions {
  conversationId: Ref<string | null | undefined>
  messages: Ref<Message[]>
  tokenUsage?: Ref<ChatDataTokenUsage | null>
  // 当前活动 Run 所属轮次：由宿主传入时与宿主共享同一个 ref，运行收口后的清空
  // 会立即作用到后续翻页重建，不会沿用已结束轮次。
  activeRunTurnId?: Ref<string | null>
  // 是否存在活动 Run；用于 activeRunTurnId 缺失时保守保留未完成工具调用。
  hasActiveRun?: Ref<boolean>
  onActiveRunLoaded?: (activeRun: {
    run_id: string
    status: string
    turn_id?: string | null
    is_continuation?: boolean
    model_id?: string | null
    stream_started_wall_ms?: number | null
    history_checkpoint?: { run_id?: string; stream_id?: string } | null
  } | null) => void
}

export function useConversationHistory({
  conversationId,
  messages,
  tokenUsage,
  activeRunTurnId: hostActiveRunTurnId,
  hasActiveRun: hostHasActiveRun,
  onActiveRunLoaded,
}: UseConversationHistoryOptions) {
  const isLoadingHistory = ref(false)
  const loadedConversationId = ref<string | null>(null)
  const isFirstMessage = ref(true)
  // 保留原始事件而非只保留渲染结果，向上翻页时才能把更早事件拼回同一序列重建消息
  const historyEvents = ref<unknown[]>([])
  const hasMoreHistory = ref(false)
  const isLoadingEarlierHistory = ref(false)
  // 当前活动 Run 所属轮次：只有它的未完成工具调用保留 running，其余历史残缺调用标 cancelled。
  const localActiveRunTurnId = ref<string | null>(null)
  const activeRunTurnId = hostActiveRunTurnId ?? localActiveRunTurnId
  const localHasActiveRun = ref(false)
  const hasActiveRun = hostHasActiveRun ?? localHasActiveRun
  // 当前窗口之前已有多少轮：轮次导航显示真实序号，不按已加载窗口从 1 重新编号
  const turnOffset = ref(0)
  // 服务端返回的不透明历史游标；前端只原样回传，不解析内部编号。
  const nextHistoryCursor = ref<string | null>(null)

  const applyHistoryEvents = (events: unknown[]) => {
    historyEvents.value = events
    messages.value = buildHistoryMessagesFromEvents(events, activeRunTurnId.value, hasActiveRun.value)
    isFirstMessage.value = messages.value.length === 0
  }

  // 加载历史消息
  const loadHistory = async (convId: string, force = false) => {
    // 已加载过，跳过
    if (!force && loadedConversationId.value === convId) {
      return
    }

    // 如果已有消息，说明是刚创建的新会话或正在对话中，不需要加载历史
    if (!force && messages.value.length > 0) {
      loadedConversationId.value = convId
      return
    }

    const showLoading = !force || messages.value.length === 0
    if (showLoading) isLoadingHistory.value = true
    try {
      const response = await getConversationHistory(convId)

      if (response.ok) {
        const data = await response.json()
        const historyMessages = data.data?.messages || []
        const historyEventsRaw = data.data?.history_events
        const historyReasoningSegments = normalizeReasoningSegments(data.data?.reasoning_segments)
        const historyTokenUsage = data.data?.token_usage
        tokenUsage && (tokenUsage.value = historyTokenUsage && typeof historyTokenUsage === 'object' ? historyTokenUsage as ChatDataTokenUsage : null)
        const activeRun = normalizeActiveRun(data.data?.active_run)
        activeRunTurnId.value = activeRun?.turn_id || null
        hasActiveRun.value = Boolean(activeRun)
        onActiveRunLoaded?.(activeRun)

        if (Array.isArray(historyEventsRaw) && historyEventsRaw.length > 0) {
          applyHistoryEvents(historyEventsRaw)
        } else {
          historyEvents.value = []
          messages.value = buildHistoryMessages(
            historyMessages,
            historyReasoningSegments,
            activeRunTurnId.value,
            hasActiveRun.value,
          )
          isFirstMessage.value = messages.value.length === 0
        }
        hasMoreHistory.value = Boolean(data.data?.has_more_turns ?? data.data?.has_more)
        turnOffset.value = Math.max(Number(data.data?.turn_offset) || 0, 0)
        const nextCursor = data.data?.next_cursor
        nextHistoryCursor.value = typeof nextCursor === 'string' && nextCursor ? nextCursor : null
      }
      loadedConversationId.value = convId
    } catch (error) {
      console.error('加载历史消息失败:', error)
    } finally {
      if (showLoading) isLoadingHistory.value = false
    }
  }

  /**
   * 向上翻页：拉取比当前窗口更早的一页，拼回序列后重建消息列表。
   * 返回三态：'loaded'=拉到新页/正常到底；'failed'=网络失败或响应异常；
   * 'skipped'=并发跳过或会话切换中断（非失败，不应向用户报错）。
   * 回放预拉按三态处置（failed 报错取消、skipped 静默取消、loaded 续拉）；
   * hasMoreHistory 不因失败翻转，若不中止会空转到翻页护栏；
   * 滚顶/按钮等正常对话入口忽略返回值，行为不变。
   *
   * 并发合流：滚顶自动加载与回放预拉同时触发时，后到方复用在途请求等待结果，
   * 而非立即跳过误报失败（同一时刻至多一个在途翻页请求）。
   */
  let earlierLoadTask: Promise<'loaded' | 'failed' | 'skipped'> | null = null
  const loadEarlierHistory = (): Promise<'loaded' | 'failed' | 'skipped'> => {
    if (earlierLoadTask) return earlierLoadTask
    earlierLoadTask = (async () => {
      try {
        const convId = conversationId.value
        if (!convId || !hasMoreHistory.value) return 'skipped'
        const cursor = nextHistoryCursor.value
        if (!cursor) {
          // 拿不到游标说明历史结构异常，停止翻页避免死循环
          hasMoreHistory.value = false
          return 'loaded'
        }
        isLoadingEarlierHistory.value = true
        try {
          const response = await getConversationHistory(convId, { cursor })
          if (!response.ok) return 'failed'
          // 会话可能已在请求期间切换：只应用属于当前会话的响应，避免旧会话事件污染新会话
          if (conversationId.value !== convId) return 'skipped'
          const data = await response.json()
          const olderEvents = Array.isArray(data.data?.history_events) ? data.data.history_events : []
          hasMoreHistory.value = Boolean(data.data?.has_more_turns ?? data.data?.has_more)
          // 后端按页返回窗口前的轮次数；旧后端没有该字段时按本页轮次数回退扣减
          const responseOffset = Number(data.data?.turn_offset)
          if (Number.isFinite(responseOffset)) {
            turnOffset.value = Math.max(responseOffset, 0)
          } else {
            const olderTurnIds = new Set(
              (olderEvents as Array<{ turn_id?: unknown } | null | undefined>)
                .map(item => String(item?.turn_id || '').trim())
                .filter(Boolean),
            )
            turnOffset.value = Math.max(turnOffset.value - olderTurnIds.size, 0)
          }
          const nextCursor = data.data?.next_cursor
          nextHistoryCursor.value = typeof nextCursor === 'string' && nextCursor ? nextCursor : null
          if (olderEvents.length === 0) return 'loaded'
          const allEvents = [...olderEvents, ...historyEvents.value]
          historyEvents.value = allEvents
          // 即使后端已按轮次分页，合并窗口后仍统一重建，避免实时消息/历史窗口拼接
          // 产生重复 assistant 块；新分页保证同一轮不会跨页。
          const persistedIds = new Set<string>()
          for (const raw of allEvents) {
            if (!raw || typeof raw !== 'object') continue
            const payload = (raw as { payload?: unknown }).payload
            if (payload && typeof payload === 'object') {
              const id = String((payload as { id?: unknown }).id || '').trim()
              if (id) persistedIds.add(id)
            }
          }
          // 本会话实时消息（已发送未落库、流式进行中）不在历史事件里，重建后追加保留。
          const liveMessages = messages.value.filter(item => item.isStreaming || !persistedIds.has(item.id))
          const rebuiltHistory = buildHistoryMessagesFromEvents(allEvents, activeRunTurnId.value, hasActiveRun.value)
          mergeLiveAssistantToolCalls(rebuiltHistory, messages.value, activeRunTurnId.value, hasActiveRun.value)
          messages.value = [...rebuiltHistory, ...liveMessages]
          isFirstMessage.value = messages.value.length === 0
          return 'loaded'
        } catch (error) {
          console.error('加载更早的历史消息失败:', error)
          return 'failed'
        } finally {
          isLoadingEarlierHistory.value = false
        }
      } finally {
        earlierLoadTask = null
      }
    })()
    return earlierLoadTask
  }

  // 监听 conversationId 变化
  // - immediate（组件挂载/重挂载）：从侧边栏选中历史会话后经 conversationKey 重挂载，正常加载历史。
  // - 非 immediate 的变化（conversationId 在不重挂载情况下变化）：只发生在"上传/发首条消息
  //   时本地新建会话"。新会话无历史，直接标记已加载，避免触发 isLoadingHistory 闪烁导致
  //   输入区"刷新"。选历史会话走父组件 conversationKey 重挂载，不会进入此分支。
  watch(
    conversationId,
    (newId, oldId) => {
      if (!newId || newId === oldId) return
      if (oldId === undefined) {
        loadHistory(newId)
        return
      }
      loadedConversationId.value = newId
    },
    { immediate: true }
  )

  // 重置状态（用于新建会话）
  const resetHistory = () => {
    loadedConversationId.value = null
    isFirstMessage.value = true
    historyEvents.value = []
    hasMoreHistory.value = false
    nextHistoryCursor.value = null
    turnOffset.value = 0
    activeRunTurnId.value = null
    hasActiveRun.value = false
  }

  return {
    isLoadingHistory,
    loadedConversationId,
    isFirstMessage,
    loadHistory,
    resetHistory,
    hasMoreHistory,
    isLoadingEarlierHistory,
    loadEarlierHistory,
    turnOffset,
  }
}

const normalizeActiveRun = (value: unknown): {
  run_id: string
  status: string
  turn_id?: string | null
  is_continuation?: boolean
  model_id?: string | null
  stream_started_wall_ms?: number | null
  history_checkpoint?: { run_id?: string; stream_id?: string } | null
} | null => {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  const runId = String(raw.run_id || '').trim()
  const status = String(raw.status || '').trim()
  if (!runId || !status) return null
  const rawCheckpoint = raw.history_checkpoint
  const checkpoint = rawCheckpoint && typeof rawCheckpoint === 'object'
    ? rawCheckpoint as Record<string, unknown>
    : null
  const streamId = String(checkpoint?.stream_id || '').trim()
  return {
    run_id: runId,
    status,
    turn_id: String(raw.turn_id || '').trim() || null,
    is_continuation: raw.is_continuation === true,
    model_id: String(raw.model_id || '').trim() || null,
    stream_started_wall_ms: Number.isFinite(Number(raw.stream_started_wall_ms)) && Number(raw.stream_started_wall_ms) > 0
      ? Number(raw.stream_started_wall_ms)
      : null,
    history_checkpoint: streamId
      ? { run_id: String(checkpoint?.run_id || runId), stream_id: streamId }
      : null,
  }
}

export default useConversationHistory
