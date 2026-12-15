import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useSqlGenerator } from '../useSqlGenerator'

const apiMocks = vi.hoisted(() => ({
  startRun: vi.fn(),
  streamRunEvents: vi.fn(),
}))
vi.mock('../../api', () => apiMocks)

const conversationId = 'conversation-1'

function streamResponse(chunks: string[]): Response {
  const encoder = new TextEncoder()
  return new Response(new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  }), {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  })
}

describe('useSqlGenerator', () => {
  const runStream = async (
    chunks: string[],
    callbacks: {
      onResult?: () => void
      onError?: (message: string) => void
      onRunCompleted?: (info: { status: string; nextRunId?: string | null }) => void
    } = {},
  ) => {
    const { generateSqlStream } = useSqlGenerator()
    await generateSqlStream(
      '1+1',
      true,
      null,
      conversationId,
      {
        mode: 'query',
        onResult: callbacks.onResult,
        onError: callbacks.onError,
        agentId: 'chat_data',
        responseFactory: async () => streamResponse(chunks),
        onRunCompleted: callbacks.onRunCompleted,
      },
    )
  }

  it('only reports success after an explicit done event', async () => {
    const onResult = vi.fn()
    const onError = vi.fn()
    await runStream(['event: message\ndata: {"content":"2"}\n\n'], { onResult, onError })

    expect(onResult).not.toHaveBeenCalled()
    expect(onError).toHaveBeenCalledWith('流式连接意外中断，请重新进入会话继续接收', { isBusinessResponseError: false })
  })

  it('does not treat legacy [DONE] as success', async () => {
    const onResult = vi.fn()
    const onError = vi.fn()
    await runStream(['event: done\ndata: [DONE]\n\n'], { onResult, onError })

    // legacy 结束信号不可推断业务成功，成功回调不应触发。
    expect(onResult).not.toHaveBeenCalled()
    expect(onError).not.toHaveBeenCalled()
  })

  it('reports success only for structured finished done', async () => {
    const onResult = vi.fn()
    const onError = vi.fn()
    const onRunCompleted = vi.fn()
    await runStream([
      'event: message\ndata: {"content":"2"}\n\n',
      'event: done\ndata: {"status":"finished","next_run_id":"run-next"}\n\n',
    ], { onResult, onError, onRunCompleted })

    expect(onResult).toHaveBeenCalledOnce()
    expect(onError).not.toHaveBeenCalled()
    expect(onRunCompleted).toHaveBeenCalledWith({ status: 'finished', nextRunId: 'run-next' })
  })

  it('dispatches conversation title metadata without treating it as chat content', async () => {
    const onMessage = vi.fn()
    const onConversationTitleUpdated = vi.fn()
    const { generateSqlStream } = useSqlGenerator()
    await generateSqlStream('1+1', true, null, conversationId, {
      mode: 'query',
      agentId: 'chat_data',
      onMessage,
      onConversationTitleUpdated,
      responseFactory: async () => streamResponse([
        'event: conversation_title_updated\ndata: {"conversation_id":"conversation-1","title":"支付案件分析"}\n\n',
        'event: message\ndata: {"content":"2"}\n\n',
        'event: done\ndata: {"status":"finished"}\n\n',
      ]),
    })

    expect(onConversationTitleUpdated).toHaveBeenCalledWith({
      conversation_id: 'conversation-1',
      title: '支付案件分析',
    })
    expect(onMessage).toHaveBeenCalledWith({ content: '2' })
  })

  it('dispatches subagent task snapshots without treating them as chat content', async () => {
    const onMessage = vi.fn()
    const onSubagentTaskUpdated = vi.fn()
    const { generateSqlStream } = useSqlGenerator()
    await generateSqlStream('1+1', true, null, conversationId, {
      mode: 'query',
      agentId: 'chat_data',
      onMessage,
      onSubagentTaskUpdated,
      responseFactory: async () => streamResponse([
        'event: subagent_task_updated\ndata: {"task":{"task_id":"t1","conversation_id":"conversation-1","status":"running","progress":{"last_tool":"file_read"}}}\n\n',
        'event: done\ndata: {"status":"finished"}\n\n',
      ]),
    })

    expect(onSubagentTaskUpdated).toHaveBeenCalledWith({
      task_id: 't1',
      conversation_id: 'conversation-1',
      status: 'running',
      progress: { last_tool: 'file_read' },
    })
    expect(onMessage).not.toHaveBeenCalled()
  })

  it('keeps reading until structured done after an error event', async () => {
    const onResult = vi.fn()
    const onError = vi.fn()
    const onRunCompleted = vi.fn()
    await runStream([
      'event: message\ndata: {"content":"partial"}\n\n',
      'event: error\ndata: {"error":"智能问数执行失败"}\n\n',
      'event: done\ndata: {"status":"failed"}\n\n',
    ], { onResult, onError, onRunCompleted })

    // 终态通知先于错误回调：停止流程靠 onRunCompleted 解锁。
    expect(onRunCompleted).toHaveBeenCalledWith({ status: 'failed', nextRunId: null })
    expect(onError).toHaveBeenCalledWith('智能问数执行失败', { isBusinessResponseError: false })
    expect(onResult).not.toHaveBeenCalled()
  })

  it('does not report success for cancelled done', async () => {
    const onResult = vi.fn()
    const onError = vi.fn()
    const onRunCompleted = vi.fn()
    await runStream(['event: done\ndata: {"status":"cancelled"}\n\n'], { onResult, onError, onRunCompleted })

    expect(onRunCompleted).toHaveBeenCalledWith({ status: 'cancelled', nextRunId: null })
    expect(onResult).not.toHaveBeenCalled()
    expect(onError).not.toHaveBeenCalled()
  })

  it('does not report success for waiting_user done', async () => {
    const onResult = vi.fn()
    const onError = vi.fn()
    const onRunCompleted = vi.fn()
    await runStream([
      'event: question_requested\ndata: {"question_id":"q1","questions":[]}\n\n',
      'event: done\ndata: {"status":"waiting_user"}\n\n',
    ], { onResult, onError, onRunCompleted })

    expect(onRunCompleted).toHaveBeenCalledWith({ status: 'waiting_user', nextRunId: null })
    expect(onResult).not.toHaveBeenCalled()
    expect(onError).not.toHaveBeenCalled()
  })

  it('surfaces the recorded business error when the stream ends without done', async () => {
    const onResult = vi.fn()
    const onError = vi.fn()
    await runStream(['event: error\ndata: {"error":"数据源连接超时"}\n\n'], { onResult, onError })

    expect(onError).toHaveBeenCalledWith('数据源连接超时', { isBusinessResponseError: false })
    expect(onResult).not.toHaveBeenCalled()
  })
})

describe('useSqlGenerator tool event dedup', () => {
  it('does not let subagent inner lifecycle events suppress top-level tool events', async () => {
    const onRunningTool = vi.fn()
    const onToolLifecycle = vi.fn()
    const { generateSqlStream } = useSqlGenerator()
    await generateSqlStream('1+1', true, null, conversationId, {
      mode: 'query',
      agentId: 'chat_data',
      responseFactory: async () => streamResponse([
        // 内层工具生命周期事件（带 parent_tool_call_id）：走 trail 渲染
        'event: tool_started\ndata: {"tool_call_id":"inner-1","tool_name":"calculator_tool","parent_tool_call_id":"task-1"}\n\n',
        // 同 id 的顶层 tool 事件必须照常分发——内层 id 不得进去重集合
        'event: tool\ndata: {"tool_call_id":"inner-1","tool_name":"calculator_tool","args":{},"status":"running"}\n\n',
        // 顶层生命周期事件 → 同 id 的顶层 tool 事件被去重跳过
        'event: tool_started\ndata: {"tool_call_id":"top-1","tool_name":"file_read"}\n\n',
        'event: tool\ndata: {"tool_call_id":"top-1","tool_name":"file_read","args":{},"status":"running"}\n\n',
      ]),
      onRunningTool,
      onToolLifecycle,
    })

    expect(onToolLifecycle).toHaveBeenCalledTimes(2)
    expect(onRunningTool).toHaveBeenCalledTimes(1)
    expect(onRunningTool).toHaveBeenCalledWith(expect.objectContaining({ tool_call_id: 'inner-1' }))
  })
})


describe('useSqlGenerator HTTP errors', () => {
  it('marks business HTTP errors so callers can distinguish network aborts', async () => {
    const { generateSqlStream } = useSqlGenerator()
    const onError = vi.fn()
    await generateSqlStream('1+1', true, null, conversationId, {
      mode: 'query',
      agentId: 'chat_data',
      onError,
      responseFactory: async () => new Response(JSON.stringify({ msg: '业务校验失败' }), {
        status: 400,
        headers: { 'Content-Type': 'application/json' },
      }),
    })

    expect(onError).toHaveBeenCalledWith('业务校验失败', { isBusinessResponseError: true })
  })
})

describe('useSqlGenerator run creation', () => {
  beforeEach(() => {
    apiMocks.startRun.mockReset()
    apiMocks.streamRunEvents.mockReset()
  })

  it('creates a run, publishes its id, then streams its events', async () => {
    const onRunStarted = vi.fn()
    const onMessage = vi.fn()
    const onResult = vi.fn()
    apiMocks.startRun.mockResolvedValue(new Response(JSON.stringify({
      status: 'success',
      msg: 'ok',
      code: 2000,
      data: { id: 'run-1' },
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    apiMocks.streamRunEvents.mockResolvedValue(streamResponse([
      'event: message\ndata: {"content":"2"}\n\n',
      'event: done\ndata: {"status":"finished"}\n\n',
    ]))

    const { generateSqlStream } = useSqlGenerator()
    await generateSqlStream('1+1', true, null, conversationId, {
      mode: 'query',
      agentId: 'chat_data',
      onRunStarted,
      onMessage,
      onResult,
    })

    expect(apiMocks.startRun).toHaveBeenCalledWith(conversationId, expect.objectContaining({
      query: '1+1',
      agent_id: 'chat_data',
      options: expect.objectContaining({ mode: 'query' }),
    }), expect.any(AbortSignal))
    expect(apiMocks.streamRunEvents).toHaveBeenCalledWith(
      conversationId,
      'run-1',
      '0-0',
      expect.any(AbortSignal),
    )
    expect(onRunStarted).toHaveBeenCalledWith('run-1')
    expect(onMessage).toHaveBeenCalledWith({ content: '2' })
    expect(onResult).toHaveBeenCalledOnce()
  })

  it('marks a business run-creation failure so callers can roll back the bubble', async () => {
    apiMocks.startRun.mockResolvedValue(new Response(
      JSON.stringify({ msg: '当前会话已有运行中的任务' }),
      { status: 409, headers: { 'Content-Type': 'application/json' } },
    ))

    const onError = vi.fn()
    const { generateSqlStream } = useSqlGenerator()
    await generateSqlStream('1+1', true, null, conversationId, { mode: 'query', onError })

    expect(apiMocks.streamRunEvents).not.toHaveBeenCalled()
    expect(onError).toHaveBeenCalledWith('当前会话已有运行中的任务', { isBusinessResponseError: true })
  })

  it('treats a 200 error envelope from POST /runs as a business error', async () => {
    apiMocks.startRun.mockResolvedValue(new Response(JSON.stringify({
      status: 'error',
      code: 40002,
      msg: '消息不能为空',
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }))

    const onError = vi.fn()
    const { generateSqlStream } = useSqlGenerator()
    await generateSqlStream('', true, null, conversationId, { mode: 'query', onError })

    expect(apiMocks.streamRunEvents).not.toHaveBeenCalled()
    expect(onError).toHaveBeenCalledWith('消息不能为空', { isBusinessResponseError: true })
  })

  it('publishes an existing run id when subscribing via responseFactory', async () => {
    const onRunStarted = vi.fn()
    const { generateSqlStream } = useSqlGenerator()
    await generateSqlStream('1+1', true, null, conversationId, {
      mode: 'query',
      resumeRunId: 'run-9',
      onRunStarted,
      responseFactory: async () => streamResponse([
        'event: done\ndata: {"status":"finished"}\n\n',
      ]),
    })

    expect(onRunStarted).toHaveBeenCalledWith('run-9')
  })

  it('does not publish resumeRunId when the resumed stream is rejected', async () => {
    const onRunStarted = vi.fn()
    const onError = vi.fn()
    const { generateSqlStream } = useSqlGenerator()
    await generateSqlStream('1+1', true, null, conversationId, {
      mode: 'query',
      resumeRunId: 'run-9',
      onRunStarted,
      onError,
      responseFactory: async () => new Response(JSON.stringify({ msg: '运行不存在' }), {
        status: 404,
        headers: { 'Content-Type': 'application/json' },
      }),
    })

    expect(onRunStarted).not.toHaveBeenCalled()
    expect(onError).toHaveBeenCalledWith('运行不存在', { isBusinessResponseError: true })
  })
})
