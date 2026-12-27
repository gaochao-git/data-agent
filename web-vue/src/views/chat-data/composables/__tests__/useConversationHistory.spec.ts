import { describe, expect, it } from 'vitest'
import { buildHistoryMessages, buildHistoryMessagesFromEvents, stripHistoryUserContent } from '../useConversationHistory'

describe('buildHistoryMessages', () => {
  it('preserves thinking, tool calls, and final text in their original order', () => {
    const messages = buildHistoryMessages([
      { id: 'user-1', role: 'user', content: '查看所有订单明细' },
      {
        id: 'assistant-1',
        role: 'assistant',
        content: '',
        tool_calls: [{ id: 'tool-select', name: 'file_grep', args: {} }],
      },
      { id: 'tool-result-1', role: 'tool', tool_call_id: 'tool-select', content: '已选择指标集' },
      {
        id: 'assistant-2',
        role: 'assistant',
        content: '',
        tool_calls: [{ id: 'tool-sql', name: 'mcp_chatdata_query_execute', args: {} }],
      },
      { id: 'tool-result-2', role: 'tool', tool_call_id: 'tool-sql', content: 'SELECT * FROM order_items' },
      {
        id: 'assistant-3',
        role: 'assistant',
        content: '',
        tool_calls: [{ id: 'tool-query', name: 'mcp_chatdata_query_execute', args: {} }],
      },
      { id: 'tool-result-3', role: 'tool', tool_call_id: 'tool-query', content: '{"success": true}' },
      { id: 'assistant-4', role: 'assistant', content: '已查询到 100 条订单明细。' },
    ], [
      { id: 'thinking-1', content: '先确定使用的指标集。', toolCallCount: 0 },
      { id: 'thinking-2', content: '接着生成查询 SQL。', toolCallCount: 1 },
      { id: 'thinking-3', content: '最后执行明细查询。', toolCallCount: 2 },
    ])

    expect(messages).toHaveLength(2)
    const assistant = messages[1]!

    expect(assistant.segments).toEqual([
      { type: 'thinkingSegment', thinkingSegmentId: 'thinking-1' },
      { type: 'toolCall', toolCallId: 'tool-select' },
      { type: 'thinkingSegment', thinkingSegmentId: 'thinking-2' },
      { type: 'toolCall', toolCallId: 'tool-sql' },
      { type: 'thinkingSegment', thinkingSegmentId: 'thinking-3' },
      { type: 'toolCall', toolCallId: 'tool-query' },
      { type: 'text', content: '已查询到 100 条订单明细。' },
    ])
    expect(assistant.toolCalls?.map(tool => tool.result)).toEqual([
      '已选择指标集',
      'SELECT * FROM order_items',
      '{"success": true}',
    ])
  })

  it('associates persisted thinking with its original user turn', () => {
    const messages = buildHistoryMessages([
      { id: 'user-1', role: 'user', content: '先回答第一个问题', reasoning_turn_id: 'turn-1' },
      { id: 'assistant-1', role: 'assistant', content: '第一个回答。' },
      { id: 'user-2', role: 'user', content: '再查询第二个问题', reasoning_turn_id: 'turn-2' },
      {
        id: 'assistant-2',
        role: 'assistant',
        content: '',
        tool_calls: [{ id: 'tool-query', name: 'mcp_chatdata_query_execute', args: {} }],
      },
      { id: 'tool-result-2', role: 'tool', tool_call_id: 'tool-query', content: '{"success": true}' },
      { id: 'assistant-3', role: 'assistant', content: '第二个回答。' },
    ], [
      {
        id: 'thinking-2',
        content: '先执行第二个问题的查询。',
        toolCallCount: 0,
        reasoningTurnId: 'turn-2',
      },
    ])

    expect(messages).toHaveLength(4)
    expect(messages[1]!.segments).toEqual([
      { type: 'text', content: '第一个回答。' },
    ])
    expect(messages[3]!.segments).toEqual([
      { type: 'thinkingSegment', thinkingSegmentId: 'thinking-2' },
      { type: 'toolCall', toolCallId: 'tool-query' },
      { type: 'text', content: '第二个回答。' },
    ])
  })

  it('replays persisted history events by sequence instead of guessing thought positions', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '查询订单' } },
      { sequence_no: 2, turn_id: 'turn-1', event_type: 'reasoning', payload: { id: 'thinking-1', content: '先选择指标集' } },
      {
        sequence_no: 3,
        turn_id: 'turn-1',
        event_type: 'assistant_message',
        payload: { id: 'assistant-1', content: '', tool_calls: [{ id: 'tool-1', name: 'file_grep', args: {} }] },
      },
      { sequence_no: 4, turn_id: 'turn-1', event_type: 'tool_result', payload: { id: 'tool-result-1', tool_call_id: 'tool-1', content: '已选择订单指标集' } },
      { sequence_no: 5, turn_id: 'turn-1', event_type: 'reasoning', payload: { id: 'thinking-2', content: '继续生成 SQL' } },
      {
        sequence_no: 6,
        turn_id: 'turn-1',
        event_type: 'assistant_message',
        payload: { id: 'assistant-2', content: '', tool_calls: [{ id: 'tool-2', name: 'mcp_chatdata_query_execute', args: {} }] },
      },
      { sequence_no: 7, turn_id: 'turn-1', event_type: 'tool_result', payload: { id: 'tool-result-2', tool_call_id: 'tool-2', content: 'SELECT * FROM orders' } },
      { sequence_no: 8, turn_id: 'turn-1', event_type: 'assistant_message', payload: { id: 'assistant-3', content: '查询已完成。' } },
    ])

    expect(messages).toHaveLength(2)
    expect(messages[1]!.turnId).toBe('turn-1')
    expect(messages[1]!.segments).toEqual([
      { type: 'thinkingSegment', thinkingSegmentId: 'thinking-1' },
      { type: 'toolCall', toolCallId: 'tool-1' },
      { type: 'thinkingSegment', thinkingSegmentId: 'thinking-2' },
      { type: 'toolCall', toolCallId: 'tool-2' },
      { type: 'text', content: '查询已完成。' },
    ])
    expect(messages[1]!.toolCalls?.map(tool => tool.result)).toEqual([
      '已选择订单指标集',
      'SELECT * FROM orders',
    ])
  })

  it('历史工具调用读取后端补齐的 +N/-M', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '改一下文件' } },
      {
        sequence_no: 2,
        turn_id: 'turn-1',
        event_type: 'assistant_message',
        payload: {
          id: 'assistant-1',
          content: '',
          tool_calls: [{
            id: 'tool-1',
            name: 'file_edit',
            args: { file_path: '/a.txt', new_content: 'a\nb', old_content: 'a\nb\nc' },
            content_lines: 2,
            removed_lines: 3,
          }],
        },
      },
      { sequence_no: 3, turn_id: 'turn-1', event_type: 'tool_result', payload: { id: 'result-1', tool_call_id: 'tool-1', content: '已修改' } },
    ])

    expect(messages[1]!.toolCalls?.[0]).toMatchObject({
      tool_call_id: 'tool-1',
      contentLines: 2,
      removedLines: 3,
    })
  })

  it('restores a persisted turn error on the assistant message', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '分析订单' } },
      { sequence_no: 2, turn_id: 'turn-1', event_type: 'assistant_message', payload: { id: 'assistant-1', content: '已查询部分订单' } },
      {
        sequence_no: 3,
        turn_id: 'turn-1',
        event_type: 'turn_error',
        payload: {
          error: '本轮执行已达到 7 步上限，任务被中止。',
          error_type: 'GraphRecursionError',
          supersteps: 7,
          recursion_limit: 7,
        },
      },
    ])

    expect(messages).toHaveLength(2)
    expect(messages[1]).toMatchObject({
      role: 'assistant',
      content: '已查询部分订单',
      error: '本轮执行已达到 7 步上限，任务被中止。',
    })
  })

  it('creates an error-only assistant bubble when failure happens before any assistant message', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '分析订单' } },
      {
        sequence_no: 2,
        turn_id: 'turn-1',
        event_type: 'turn_error',
        payload: { error: '当前输入内容过长，请拆分问题后重试。', error_type: 'ContextInputLimitExceededError' },
      },
    ])

    expect(messages).toHaveLength(2)
    expect(messages[1]).toMatchObject({
      role: 'assistant',
      content: '',
      error: '当前输入内容过长，请拆分问题后重试。',
    })
  })

  it('clears a stale turn error when a later assistant message proves the retry succeeded', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '分析订单' } },
      { sequence_no: 2, turn_id: 'turn-1', event_type: 'assistant_message', payload: { id: 'assistant-1', content: '已查询部分订单' } },
      { sequence_no: 3, turn_id: 'turn-1', event_type: 'turn_error', payload: { error: '本轮执行已达到 7 步上限，任务被中止。' } },
      { sequence_no: 4, turn_id: 'turn-1', event_type: 'assistant_message', payload: { id: 'assistant-2', content: '重试完成，已生成结论。' } },
    ])

    expect(messages).toHaveLength(2)
    expect(messages[1]!.error).toBeUndefined()
    expect(messages[1]!.content).toContain('重试完成，已生成结论。')
  })

  it('restores annotation chip from selection marker blocks and hides internal instructions', () => {
    const content = [
      '这段话的来源是哪里',
      '[文档选中内容开始]',
      '文件：/mnt/user-data/outputs/示例文档.docx',
      '定位：/body/p[4]（第 1 页）',
      '选中原文：这是一份示例文档',
      '处理建议：先根据用户的问题或要求判断意图；只需解释、核对或回答时，不要改动文件。',
      '[文档选中内容结束]',
    ].join('\n')
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content } },
    ])

    expect(messages[0]).toMatchObject({
      content: '这段话的来源是哪里',
      documentAnnotations: [{
        filePath: 'outputs/示例文档.docx',
        docPath: '/body/p[4]',
        comment: '',
      }],
    })
  })

  it('keeps assistant text before a tool call stored in the same AI message', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '生成报告' } },
      {
        sequence_no: 2,
        turn_id: 'turn-1',
        event_type: 'assistant_message',
        payload: {
          id: 'assistant-1',
          content: '为了生成报告，我需要您确认以下问题：',
          tool_calls: [{ id: 'ask-1', name: 'ask_user_question', args: {} }],
        },
      },
    ])

    expect(messages[1]!.segments).toEqual([
      { type: 'text', content: '为了生成报告，我需要您确认以下问题：' },
      { type: 'toolCall', toolCallId: 'ask-1' },
    ])
  })

  it('replays context compression as a standalone timeline marker', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '继续分析' } },
      { sequence_no: 2, turn_id: 'turn-1', event_type: 'context_compression', payload: {
        id: 'context-compression-1',
        timestamp: '2026-07-29 10:00:00',
        estimated_tokens_before: 70000,
        estimated_tokens_after: 21000,
        estimated_cleared_tokens: 49000,
        compressed_messages: 12,
      } },
      { sequence_no: 3, turn_id: 'turn-1', event_type: 'assistant_message', payload: { id: 'assistant-1', content: '已完成' } },
    ])

    expect(messages.map(message => message.role)).toEqual(['user', 'context_compression', 'assistant'])
    expect(messages[1]!.turnId).toBe('turn-1')
    expect(messages[2]!.turnId).toBe('turn-1')
    expect(messages[1]!.contextCompression).toMatchObject({
      id: 'context-compression-1',
      estimated_cleared_tokens: 49000,
    })
  })

  it('marks incomplete historical tool calls as cancelled instead of completed', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-old', event_type: 'user_message', payload: { id: 'user-old', content: '旧任务' } },
      {
        sequence_no: 2,
        turn_id: 'turn-old',
        event_type: 'assistant_message',
        payload: { id: 'assistant-old', content: '', tool_calls: [{ id: 'tool-old', name: 'file_read', args: {} }] },
      },
    ])

    expect(messages[1]!.toolCalls?.[0]?.status).toBe('cancelled')
  })

  it('keeps incomplete tool calls running only for the active turn', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-old', event_type: 'user_message', payload: { id: 'user-old', content: '旧任务' } },
      {
        sequence_no: 2,
        turn_id: 'turn-old',
        event_type: 'assistant_message',
        payload: { id: 'assistant-old', content: '', tool_calls: [{ id: 'tool-old', name: 'file_read', args: {} }] },
      },
      { sequence_no: 3, turn_id: 'turn-active', event_type: 'user_message', payload: { id: 'user-active', content: '本轮任务' } },
      {
        sequence_no: 4,
        turn_id: 'turn-active',
        event_type: 'assistant_message',
        payload: { id: 'assistant-active', content: '', tool_calls: [{ id: 'tool-active', name: 'file_read', args: {} }] },
      },
    ], 'turn-active')

    expect(messages.find(message => message.role === 'assistant' && message.turnId === 'turn-old')?.toolCalls?.[0]?.status).toBe('cancelled')
    expect(messages.find(message => message.role === 'assistant' && message.turnId === 'turn-active')?.toolCalls?.[0]?.status).toBe('running')
  })

  it('does not mark incomplete legacy history tool calls as completed', () => {
    const messages = buildHistoryMessages([
      { id: 'user-old', role: 'user', content: '旧任务' },
      {
        id: 'assistant-old',
        role: 'assistant',
        content: '',
        tool_calls: [{ id: 'tool-old', name: 'file_read', args: {} }],
      },
    ], [])

    expect(messages[1]!.toolCalls?.[0]?.status).toBe('cancelled')
  })

  it('keeps the active legacy turn running when reasoning_turn_id identifies the turn', () => {
    const messages = buildHistoryMessages([
      { id: 'user-old', role: 'user', content: '旧任务', reasoning_turn_id: 'turn-old' },
      {
        id: 'assistant-old',
        role: 'assistant',
        content: '',
        tool_calls: [{ id: 'tool-old', name: 'file_read', args: {} }],
      },
      { id: 'user-active', role: 'user', content: '本轮任务', reasoning_turn_id: 'turn-active' },
      {
        id: 'assistant-active',
        role: 'assistant',
        content: '',
        tool_calls: [{ id: 'tool-active', name: 'file_read', args: {} }],
      },
    ], [], 'turn-active')

    expect(messages.find(message => message.role === 'assistant' && message.turnId === 'turn-old')?.toolCalls?.[0]?.status).toBe('cancelled')
    expect(messages.find(message => message.role === 'assistant' && message.turnId === 'turn-active')?.toolCalls?.[0]?.status).toBe('running')
  })

  it('keeps legacy tool calls running when an active turn exists but its identity is unavailable', () => {
    const messages = buildHistoryMessages([
      {
        id: 'assistant-legacy',
        role: 'assistant',
        content: '',
        tool_calls: [{ id: 'tool-legacy', name: 'file_read', args: {} }],
      },
    ], [], 'turn-active')

    expect(messages[0]!.toolCalls?.[0]?.status).toBe('running')
  })
})

describe('subagent trail replay', () => {
  const trail = [
    { kind: 'message', id: 'm1', content: '开始计算', truncated: false, thinking: '需要精确计算', thinkingTruncated: false },
    { kind: 'tool', id: 'inner-1', tool_name: 'calculator_tool', args: { expression: '1 + 1' }, result: '2', status: 'completed' },
  ]

  it('restores subagent trail from history events onto the task tool call', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '算一下 1+1' } },
      {
        sequence_no: 2, turn_id: 'turn-1', event_type: 'assistant_message',
        payload: { id: 'assistant-1', role: 'assistant', content: '', tool_calls: [{ id: 'task-1', name: 'task', args: { description: '算 1+1', subagent_type: 'data-explore' } }] },
      },
      {
        sequence_no: 3, turn_id: 'turn-1', event_type: 'tool_result',
        payload: { id: 'tool-result-1', role: 'tool', tool_call_id: 'task-1', tool_name: 'subagent', content: '1 + 1 = 2', subagent_trail: trail },
      },
      {
        sequence_no: 4, turn_id: 'turn-1', event_type: 'assistant_message',
        payload: { id: 'assistant-2', role: 'assistant', content: '答案是 2。' },
      },
    ])

    const assistant = messages.find(message => message.role === 'assistant')!
    const taskCall = assistant.toolCalls?.find(tool => tool.tool_call_id === 'task-1')
    expect(taskCall?.subagentTrail).toEqual(trail)
    // 普通工具不受影响
    expect(assistant.toolCalls).toHaveLength(1)
  })

  it('restores subagent trail from the legacy messages path', () => {
    const messages = buildHistoryMessages([
      { id: 'user-1', role: 'user', content: '算一下 1+1' },
      {
        id: 'assistant-1', role: 'assistant', content: '',
        tool_calls: [{ id: 'task-1', name: 'task', args: {} }],
      },
      { id: 'tool-result-1', role: 'tool', tool_call_id: 'task-1', content: '1 + 1 = 2', subagent_trail: trail },
      { id: 'assistant-2', role: 'assistant', content: '答案是 2。' },
    ], [])

    const assistant = messages.find(message => message.role === 'assistant')!
    expect(assistant.toolCalls?.[0]?.subagentTrail).toEqual(trail)
  })

  it('restores subagent token usage from history events', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '盘点' } },
      {
        sequence_no: 2, turn_id: 'turn-1', event_type: 'assistant_message',
        payload: { id: 'assistant-1', role: 'assistant', content: '', tool_calls: [{ id: 'task-1', name: 'task', args: {} }] },
      },
      {
        sequence_no: 3, turn_id: 'turn-1', event_type: 'tool_result',
        payload: {
          id: 'tool-result-1', role: 'tool', tool_call_id: 'task-1', tool_name: 'subagent', content: '报告',
          subagent_token_usage: {
            input_tokens: 3_000,
            output_tokens: 300,
            total_tokens: 3_300,
            cache_read_input_tokens: 1_000,
          },
        },
      },
    ])
    const taskCall = messages.find(message => message.role === 'assistant')!.toolCalls?.[0]
    expect(taskCall?.subagentTokenUsage).toEqual({
      input_tokens: 3_000,
      output_tokens: 300,
      total_tokens: 3_300,
      cache_read_input_tokens: 1_000,
      cache_creation_input_tokens: undefined,
      reasoning_tokens: undefined,
    })
  })

  it('restores task tool execution timing (subagent total duration) from history events', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '盘点' } },
      {
        sequence_no: 2, turn_id: 'turn-1', event_type: 'assistant_message',
        payload: { id: 'assistant-1', role: 'assistant', content: '', tool_calls: [{ id: 'task-1', name: 'task', args: {} }] },
      },
      {
        sequence_no: 3, turn_id: 'turn-1', event_type: 'tool_result',
        payload: {
          id: 'tool-result-1', role: 'tool', tool_call_id: 'task-1', tool_name: 'subagent', content: '报告',
          started_at_ms: 10_000, ended_at_ms: 190_000,
        },
      },
    ])
    const taskCall = messages.find(message => message.role === 'assistant')!.toolCalls?.[0]
    expect(taskCall?.started_at_ms).toBe(10_000)
    expect(taskCall?.ended_at_ms).toBe(190_000)
  })

  it('restores inner tool execution timing on the trail', () => {
    const messages = buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '算一下' } },
      {
        sequence_no: 2, turn_id: 'turn-1', event_type: 'assistant_message',
        payload: { id: 'assistant-1', role: 'assistant', content: '', tool_calls: [{ id: 'task-1', name: 'task', args: {} }] },
      },
      {
        sequence_no: 3, turn_id: 'turn-1', event_type: 'tool_result',
        payload: {
          id: 'tool-result-1', role: 'tool', tool_call_id: 'task-1', tool_name: 'subagent', content: '结论',
          subagent_trail: [{
            kind: 'tool', id: 'inner-1', tool_name: 'calculator_tool', args: {},
            result: '2', status: 'completed', started_at_ms: 1_000, ended_at_ms: 1_250,
          }],
        },
      },
    ])
    const assistant = messages.find(message => message.role === 'assistant')!
    expect(assistant.toolCalls?.[0]?.subagentTrail?.[0]).toMatchObject({
      started_at_ms: 1_000,
      ended_at_ms: 1_250,
    })
  })

  it('restores subagent context usage: window percent for new snapshots, legacy percent as budget', () => {
    const buildUsage = (usage: Record<string, unknown>) => buildHistoryMessagesFromEvents([
      { sequence_no: 1, turn_id: 'turn-1', event_type: 'user_message', payload: { id: 'user-1', content: '盘点' } },
      {
        sequence_no: 2, turn_id: 'turn-1', event_type: 'assistant_message',
        payload: { id: 'assistant-1', role: 'assistant', content: '', tool_calls: [{ id: 'task-1', name: 'task', args: {} }] },
      },
      {
        sequence_no: 3, turn_id: 'turn-1', event_type: 'tool_result',
        payload: {
          id: 'tool-result-1', role: 'tool', tool_call_id: 'task-1', tool_name: 'subagent', content: '结论',
          subagent_context_usage: usage,
        },
      },
    ]).find(message => message.role === 'assistant')!.toolCalls?.[0]?.subagentContextUsage

    expect(buildUsage({
      used_tokens: 30_000,
      threshold_tokens: 70_000,
      context_window: 100_000,
      percent: 30,
      budget_percent: 42,
    })).toEqual({
      used_tokens: 30_000,
      threshold_tokens: 70_000,
      context_window: 100_000,
      percent: 30,
      budget_percent: 42,
    })

    // 旧快照没有窗口字段：percent 当时是预算口径 → 归到 budget_percent，不伪造成窗口占比
    const legacy = buildUsage({ used_tokens: 30_000, threshold_tokens: 70_000, percent: 42 })
    expect(legacy?.budget_percent).toBe(42)
    expect(legacy?.percent).toBeUndefined()
  })

  it('drops invalid trail entries instead of failing the whole replay', () => {
    const messages = buildHistoryMessages([
      { id: 'user-1', role: 'user', content: '分析' },
      {
        id: 'assistant-1', role: 'assistant', content: '',
        tool_calls: [{ id: 'task-1', name: 'task', args: {} }],
      },
      {
        id: 'tool-result-1', role: 'tool', tool_call_id: 'task-1', content: '结论',
        subagent_trail: [
          null,
          { kind: 'message', id: '' },
          { kind: 'message', id: 'm1', content: '', thinking: '' },
          { kind: 'unknown', id: 'x' },
          { kind: 'tool', id: 'inner-1', tool_name: 'file_read', args: 'bad-args', status: 'weird' },
          { kind: 'message', id: 'm2', content: '有效文本', truncated: 'yes' },
        ],
      },
      { id: 'assistant-2', role: 'assistant', content: '结论。' },
    ], [])

    const assistant = messages.find(message => message.role === 'assistant')!
    const restored = assistant.toolCalls?.[0]?.subagentTrail
    expect(restored).toHaveLength(2)
    expect(restored?.[0]).toEqual({ kind: 'tool', id: 'inner-1', tool_name: 'file_read', args: {}, result: '', status: 'completed' })
    expect(restored?.[1]).toEqual({ kind: 'message', id: 'm2', content: '有效文本', truncated: false, thinking: '', thinkingTruncated: false })
  })

  it('leaves subagentTrail undefined when the payload carries none', () => {
    const messages = buildHistoryMessages([
      { id: 'user-1', role: 'user', content: '查数据' },
      {
        id: 'assistant-1', role: 'assistant', content: '',
        tool_calls: [{ id: 'tool-query', name: 'mcp_chatdata_query_execute', args: {} }],
      },
      { id: 'tool-result-1', role: 'tool', tool_call_id: 'tool-query', content: '{"success": true}' },
      { id: 'assistant-2', role: 'assistant', content: '完成。' },
    ], [])

    const assistant = messages.find(message => message.role === 'assistant')!
    expect(assistant.toolCalls?.[0]?.subagentTrail).toBeUndefined()
  })
})

describe('stripHistoryUserContent', () => {
  it('strips quote blocks and mention suffix in regular-send order (body + mention + quote)', () => {
    const content = '查一下\n\n[引用文件：/mnt/user-data/uploads/a.pdf]\n\n[引用助手回复片段开始]\n上一轮结论原文\n[引用助手回复片段结束]'

    expect(stripHistoryUserContent(content)).toBe('查一下')
  })

  it('strips inbox-order content: body + mention + quote block + attachment placeholder', () => {
    // 排队消息采纳后的完整形态：mention 短句后面跟着 [attachment] 行，
    // 行尾锚定必须是多行的，否则 [引用文件：…] 会漏进气泡
    const content = [
      '查一下',
      '',
      '[引用文件：/mnt/user-data/uploads/a.pdf]',
      '',
      '[引用助手回复片段开始]',
      '上一轮结论原文',
      '[引用助手回复片段结束]',
      '',
      '[attachment] /mnt/user-data/uploads/a.pdf',
    ].join('\n')

    // mention 正则的 \s* 会吞掉短句后的空行（可接受，占位行由组件侧剥离/合成附件卡片）
    expect(stripHistoryUserContent(content)).toBe('查一下\n[attachment] /mnt/user-data/uploads/a.pdf')
  })

  it('removes stray orphan quote markers and collapses extra blank lines', () => {
    const content = '正文\n\n[引用助手回复片段开始]\n引用原文\n[引用助手回复片段结束]\n\n\n\n结尾'

    expect(stripHistoryUserContent(content)).toBe('正文\n\n结尾')
  })

  it('strips document annotation blocks and their trailing instruction', () => {
    const content = [
      '请修改这处',
      '',
      '[文档修改请求开始]',
      '文件：/mnt/user-data/outputs/示例文档.docx',
      '定位：/body/p[4]（第 1 页）',
      '原文：这是一份示例文档',
      '修改要求：改成季度经营分析',
      '[文档修改请求结束]',
      '',
      '请使用 officecli 技能按「定位」修改文档（先 view 确认，再 set/batch），validate 通过后重新展示修改后的文件。',
    ].join('\n')

    expect(stripHistoryUserContent(content)).toBe('请修改这处')
  })

  it('strips legacy instruction text appended outside the annotation block', () => {
    const content = '这段话的来源是哪里\n请按「定位」修改文档；完成后重新展示修改后的文件。'
    expect(stripHistoryUserContent(content)).toBe('这段话的来源是哪里')
  })

  it('strips legacy semantic-model mention suffix', () => {
    expect(stripHistoryUserContent('查数据\n\n[本轮指定语义模型：订单模型]')).toBe('查数据')
  })
})
