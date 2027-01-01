/**
 * 子智能体 trail → 主对话同构 history_events。
 *
 * 后端历史接口用同一套规则投影持久化 trail；这里用于仍在运行的当前任务，
 * 让实时过程与加载后的历史过程走同一个 buildHistoryMessagesFromEvents 和消息列表。
 */
import type { SessionHistoryEvent, SubagentTaskRecord, SubagentTrailItem } from '../types'

const TERMINAL_STATUSES = new Set([
  'completed',
  'failed',
  'cancelled',
  'timeout',
  'interrupted',
  'lost',
])
const STOPPED_TOOL_RESULT = '任务已停止，工具未执行完成。'
const TURN_SEQUENCE_STRIDE = 1_000_000

const isTerminal = (status: string): boolean => TERMINAL_STATUSES.has(status)

const finalMessageIndex = (trail: SubagentTrailItem[]): number | null => {
  let start = 0
  trail.forEach((item, index) => {
    if (item.kind === 'compaction') start = index + 1
  })
  for (let index = trail.length - 1; index >= start; index -= 1) {
    const item = trail[index]
    if (item?.kind === 'message' && String(item.content || '').trim()) return index
  }
  return null
}

const optionalInt = (value: unknown): number | undefined => {
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed >= 0 ? Math.floor(parsed) : undefined
}

const toolStatus = (item: SubagentTrailItem, terminal: boolean): string => {
  if (item.status === 'running' || item.status === 'generating') return terminal ? 'cancelled' : 'running'
  if (item.status === 'error' || item.status === 'cancelled') return item.status
  return 'completed'
}

export interface SubagentTrailEventOptions {
  task: SubagentTaskRecord
  trail: SubagentTrailItem[]
  /** 覆盖 task.status；实时流收口前任务状态可能尚未刷新。 */
  terminal?: boolean
}

/** 返回完整过程事件；实时与历史共用同一结构。 */
export const buildSubagentTrailEvents = ({
  task,
  trail,
  terminal = isTerminal(task.status),
}: SubagentTrailEventOptions): SessionHistoryEvent[] => {
  const prefix = task.parent_tool_call_id || task.task_id
  const turnId = task.task_id
  const finalIndex = finalMessageIndex(trail)
  const report = String(task.report || '').trim()
  const error = String(task.error || '').trim()
  const hasFallbackReport = finalIndex === null && terminal && Boolean(report)
  const needsAssistant = trail.length > 0 || Boolean(error) || finalIndex !== null || hasFallbackReport
  const events: SessionHistoryEvent[] = []
  let sequence = Math.max(Number(task.turn_index) || 1, 1) * TURN_SEQUENCE_STRIDE + 1

  const add = (eventType: string, payload: Record<string, unknown>): void => {
    events.push({ sequence_no: sequence, turn_id: turnId, event_type: eventType, payload })
    sequence += 1
  }

  const description = String(task.description || '').trim()
  if (description) {
    add('user_message', {
      id: `${prefix}-task`,
      role: 'user',
      content: description,
      timestamp: task.started_at || task.created_at,
      reasoning_turn_id: turnId,
    })
  }
  if (needsAssistant) {
    add('assistant_message', {
      id: `${prefix}-process`,
      role: 'assistant',
      content: '',
      timestamp: task.finished_at || task.updated_at,
    })
  }

  trail.forEach((item) => {
    if (item.kind === 'compaction') {
      const itemId = String(item.id || '')
      if (!itemId) return
      add('context_compression', {
        id: itemId,
        turn_id: turnId,
        compressing: item.compressing === true,
        anchor_message_id: (item as { anchor_message_id?: string }).anchor_message_id,
        timestamp: item.timestamp,
        estimated_tokens_before: item.estimated_tokens_before,
        estimated_tokens_after: item.estimated_tokens_after,
        estimated_cleared_tokens: item.estimated_cleared_tokens,
        compressed_messages: item.compressed_messages,
      })
      return
    }
    if (item.kind === 'message') {
      const itemId = String(item.id || '')
      if (!itemId) return
      const thinking = String(item.thinking || '').trim()
      if (thinking) {
        add('reasoning', {
          id: `${itemId}-thinking`,
          content: thinking,
          tool_call_count: 0,
          reasoning_turn_id: turnId,
        })
      }
      if (!String(item.content || '').trim()) return
      add('assistant_message', {
        id: itemId,
        role: 'assistant',
        content: item.content,
      })
      return
    }
    if (item.kind === 'tool') {
      const itemId = String(item.id || '')
      if (!itemId) return
      const status = toolStatus(item, terminal)
      let result = String(item.result || '')
      if (terminal && status === 'cancelled' && !result) result = STOPPED_TOOL_RESULT
      add('assistant_message', {
        id: `${itemId}-call`,
        role: 'assistant',
        content: '',
        tool_calls: [{
          id: itemId,
          name: item.tool_name || 'tool_call',
          args: item.args || {},
          display_name: '',
          content_lines: optionalInt(item.contentLines),
          removed_lines: optionalInt(item.removedLines),
          args_text: item.argsText,
          args_streaming: item.argsStreaming === true,
          args_truncated: item.argsTruncated === true,
          streaming_intent: item.streamingIntent,
        }],
      })
      add('tool_result', {
        id: itemId,
        role: 'tool',
        content: result,
        tool_call_id: itemId,
        tool_name: item.tool_name || 'tool_call',
        status,
        started_at_ms: optionalInt(item.started_at_ms),
        ended_at_ms: optionalInt(item.ended_at_ms),
      })
    }
  })

  if (hasFallbackReport) {
    add('assistant_message', {
      id: `${prefix}-report`,
      role: 'assistant',
      content: report,
      timestamp: task.finished_at || task.updated_at,
    })
  }
  if (error) add('turn_error', { id: `${prefix}-error`, error })

  return events
}
