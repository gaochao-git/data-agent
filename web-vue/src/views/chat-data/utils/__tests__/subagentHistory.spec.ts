import { describe, expect, it } from 'vitest'
import { buildHistoryMessagesFromEvents } from '../../composables/useConversationHistory'
import type { SubagentTaskRecord, SubagentTrailItem } from '../../types'
import { buildSubagentTrailEvents } from '../subagentHistory'
import parityFixture from './subagentTrailParity.json'

const task = (overrides: Partial<SubagentTaskRecord> = {}): SubagentTaskRecord => ({
  task_id: 'task-1',
  conversation_id: 'conv-1',
  parent_run_id: 'run-1',
  parent_tool_call_id: 'call-1',
  turn_index: 1,
  subagent_type: 'explore',
  label: '标签',
  description: '任务书',
  status: 'completed',
  status_label: '已完成',
  progress: {},
  created_at: '2026-01-01T10:00:00',
  updated_at: '2026-01-01T10:05:00',
  started_at: '2026-01-01T10:00:01',
  finished_at: '2026-01-01T10:05:00',
  notified_at: null,
  timeout_seconds: 60,
  report: '最终报告',
  ...overrides,
})

describe('buildSubagentTrailEvents', () => {
  it('把实时 trail 投影成与主对话一致的事件，并用同一个构建器还原消息', () => {
    const trail: SubagentTrailItem[] = [
      { kind: 'message', id: 'm1', content: '过程文本', thinking: '思考一' },
      {
        kind: 'tool',
        id: 't1',
        tool_name: 'file_read',
        args: { path: 'a' },
        status: 'completed',
        result: 'ok',
        started_at_ms: 1,
        ended_at_ms: 2,
      },
      {
        kind: 'compaction',
        id: 'c1',
        timestamp: '2026-01-01 10:02:00',
        estimated_tokens_before: 100,
        estimated_tokens_after: 40,
        compressed_messages: 3,
      },
      { kind: 'message', id: 'm2', content: '最终报告' },
    ]

    const events = buildSubagentTrailEvents({ task: task(), trail })

    expect(events.map(event => event.event_type)).toEqual([
      'user_message',
      'assistant_message',
      'reasoning',
      'assistant_message',
      'assistant_message',
      'tool_result',
      'context_compression',
      'assistant_message',
    ])
    const toolResult = events.find(event => event.event_type === 'tool_result')!
    expect(toolResult.payload).toMatchObject({
      tool_call_id: 't1',
      status: 'completed',
      content: 'ok',
    })

    const messages = buildHistoryMessagesFromEvents(events)
    expect(messages.map(message => message.role)).toEqual([
      'user',
      'assistant',
      'context_compression',
      'assistant',
    ])
    expect(messages[messages.length - 1]?.content).toBe('最终报告')
  })

  it('运行中的工具保持 running，收口时为未完成工具补终止态', () => {
    const trail: SubagentTrailItem[] = [{
      kind: 'tool',
      id: 't1',
      tool_name: 'file_read',
      args: {},
      status: 'running',
      result: '',
    }]

    const running = buildSubagentTrailEvents({
      task: task({ status: 'running', report: '', finished_at: null }),
      trail,
    })
    expect(running.find(event => event.event_type === 'tool_result')?.payload.status).toBe('running')

    const stopped = buildSubagentTrailEvents({
      task: task({ status: 'cancelled' }),
      trail,
    })
    const result = stopped.find(event => event.event_type === 'tool_result')!
    expect(result.payload.status).toBe('cancelled')
    expect(result.payload.content).toBe('任务已停止，工具未执行完成。')
    expect(stopped[stopped.length - 1]?.payload.content).toBe('最终报告')
  })

  it('运行中工具参数生成态随事件保留，切回消息卡后仍有流式预览', () => {
    const events = buildSubagentTrailEvents({
      task: task({ status: 'running', report: '', finished_at: null }),
      trail: [{
        kind: 'tool',
        id: 't1',
        tool_name: 'run_sql',
        args: {},
        status: 'generating',
        argsText: '{"sql":"select',
        argsStreaming: true,
        argsTruncated: false,
        streamingIntent: '查询近 30 天入金',
      }],
    })

    const toolCall = buildHistoryMessagesFromEvents(events)
      .flatMap(message => message.toolCalls || [])
      .find(call => call.tool_call_id === 't1')
    expect(toolCall).toMatchObject({
      argsText: '{"sql":"select',
      argsStreaming: true,
      streamingIntent: '查询近 30 天入金',
    })
  })

  it('失败任务的错误单独走 turn_error，不在报告正文里重复拼接', () => {
    const events = buildSubagentTrailEvents({
      task: task({ status: 'failed', report: '执行失败', error: 'boom' }),
      trail: [{ kind: 'message', id: 'm1', content: '', thinking: '思考' }],
    })

    expect(events.filter(event => event.event_type === 'turn_error')).toHaveLength(1)
    expect(events.find(event => event.event_type === 'turn_error')?.payload.error).toBe('boom')
    const assistant = buildHistoryMessagesFromEvents(events).find(message => message.role === 'assistant')
    expect(assistant?.error).toBe('boom')
    expect((assistant?.segments || [])
      .filter(segment => segment.type === 'text')
      .map(segment => segment.content)
      .join('')).toBe('执行失败')
  })

  it('缺少 id 的 message/tool/compaction 与后端历史投影一致地跳过', () => {
    const events = buildSubagentTrailEvents({
      task: task({ status: 'running', report: '', finished_at: null }),
      trail: [
        { kind: 'message', content: '无 id', thinking: '无 id' } as unknown as SubagentTrailItem,
        { kind: 'tool', tool_name: 'read', args: {}, status: 'completed', result: 'x' } as unknown as SubagentTrailItem,
        { kind: 'compaction', timestamp: '2026-01-01T10:00:00' } as unknown as SubagentTrailItem,
      ],
    })

    expect(events.map(event => event.event_type)).toEqual(['user_message', 'assistant_message'])
    expect(events.some(event => String(event.payload.id || '').includes('undefined'))).toBe(false)
  })

  it('与后端历史投影共用同一组对拍用例', () => {
    const fixture = parityFixture as unknown as {
      task: SubagentTaskRecord
      trail: SubagentTrailItem[]
      ignored_payload_fields: string[]
      expected_events: unknown[]
    }
    const ignoredFields = new Set(fixture.ignored_payload_fields)
    const normalize = (value: unknown): unknown => {
      if (Array.isArray(value)) return value.map(normalize)
      if (value && typeof value === 'object') {
        const result: Record<string, unknown> = {}
        Object.entries(value as Record<string, unknown>).forEach(([key, entry]) => {
          if (entry === undefined || entry === null || ignoredFields.has(key)) return
          result[key] = normalize(entry)
        })
        return result
      }
      return value
    }

    const events = buildSubagentTrailEvents({ task: fixture.task, trail: fixture.trail })

    // ignored_payload_fields 覆盖实时流专用字段与 display_name 等已知差异，只比较共享的历史事件契约。
    expect(normalize(events)).toEqual(fixture.expected_events)
  })
})
