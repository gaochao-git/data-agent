import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import SubagentTrail from '../conversation/SubagentTrail.vue'
import type { SessionHistoryEvent, SubagentTrailItem, ToolCallInfo } from '../../types'

const apiMocks = vi.hoisted(() => ({
  getConversationHistory: vi.fn(),
}))

vi.mock('../../api', () => apiMocks)

const MessageItemStub = {
  name: 'MessageItem',
  props: [
    'message',
    'isCurrentRun',
    'showFooter',
    'conversationId',
    'activeToolCallId',
    'shouldInlineRenderResult',
    'datasourceId',
    'executionTargets',
    'onSave',
    'liveGenerationSpeed',
    'liveSupersteps',
    'liveSuperstepLimit',
    'liveElapsedMs',
    'streamingCancellable',
    'streamingCancelling',
    'resolveToolCall',
  ],
  emits: ['selectTool', 'openAttachment', 'cancelStreaming'],
  template: '<div class="message-item-stub" :data-role="message.role" :data-id="message.id"></div>',
}

const stubs = {
  MessageItem: MessageItemStub,
  ElTooltip: { template: '<div><slot /><slot name="content" /></div>' },
}

const taskCall = (trail: SubagentTrailItem[], status: ToolCallInfo['status'] = 'running'): ToolCallInfo => ({
  tool_call_id: 'call-task',
  tool_name: 'subagent',
  args: { dispatch: { description: '盘点语义模型中的指标与维度', subagent_type: 'explore' } },
  status,
  subagentTrail: trail,
})

const mountTrail = (toolCall: ToolCallInfo, extraProps: Record<string, unknown> = {}) => mount(SubagentTrail, {
  props: { toolCall, conversationId: 'conv-1', ...extraProps },
  global: { stubs },
})

describe('SubagentTrail（右侧聊天式完整过程）', () => {
  beforeEach(() => {
    apiMocks.getConversationHistory.mockReset()
  })

  it('运行中透出实时步数，完成后 footer 展示本次派发步数', () => {
    const trail: SubagentTrailItem[] = [
      { kind: 'message', id: 'msg-1', content: '先看目录', thinking: '思考一' },
      { kind: 'message', id: 'msg-2', content: '结论：已盘点' },
    ]

    const running = mountTrail(taskCall(trail), {
      timingRunning: true,
      liveSupersteps: 5,
      recursionLimit: 1000,
    })
    expect(running.findComponent(MessageItemStub).props('liveSupersteps')).toBe(5)
    expect(running.findComponent(MessageItemStub).props('liveSuperstepLimit')).toBe(1000)

    const completed = mountTrail(taskCall(trail, 'completed'), {
      supersteps: 23,
      recursionLimit: 1000,
    })
    expect(completed.find('[data-message-steps]').text()).toContain('23 / 1000 步')
  })

  it('过程投影成主对话消息，直接复用 MessageItem：任务书 user + 子智能体 assistant', () => {
    const wrapper = mountTrail(taskCall([
      { kind: 'message', id: 'msg-1', content: '先看目录', thinking: '思考一' },
      { kind: 'tool', id: 'inner-1', tool_name: 'file_read', args: { path: '/mnt/a.sql' }, status: 'completed', result: 'select 1' },
      { kind: 'message', id: 'msg-2', content: '结论：已盘点' },
    ]))

    const items = wrapper.findAllComponents(MessageItemStub)
    expect(items.map(item => item.props('message').role)).toEqual(['user', 'assistant'])
    expect(items.map(item => item.props('message').id)).toEqual(['call-task-task', 'call-task-process'])

    // 任务书 → user 消息；整段过程合并成一条 assistant 消息（思考/正文/工具按发生顺序）
    expect(items[0]!.props('message').content).toBe('盘点语义模型中的指标与维度')
    expect(items[1]!.props('message').segments.map((segment: { type: string }) => segment.type))
      .toEqual(['thinkingSegment', 'text', 'toolCall', 'text'])
    expect(items[1]!.props('message').toolCalls).toHaveLength(1)
    expect(items[1]!.props('message').isStreaming).toBe(true)

    // 复用主对话消息组件的同一套 props 口径
    for (const item of items) {
      expect(item.props('showFooter')).toBe(false)
      expect(typeof item.props('shouldInlineRenderResult')).toBe('function')
    }
  })

  it('查询结果保存能力与主对话一致：数据源、执行目标和保存回调透传到消息组件', () => {
    const onSave = () => {}
    const executionTargets = [{ member_datasource_id: 'target-1', label: '默认执行机构' }]
    const wrapper = mountTrail(taskCall([
      { kind: 'message', id: 'msg-1', content: '结论：已盘点' },
    ], 'completed'), {
      datasourceId: 'ds-1',
      executionTargets,
      onSave,
    })

    const assistant = wrapper.findAllComponents(MessageItemStub)[1]!
    expect(assistant.props('datasourceId')).toBe('ds-1')
    expect(assistant.props('executionTargets')).toEqual(executionTargets)
    expect(assistant.props('onSave')).toBe(onSave)
  })

  it('用户与助手气泡带任务起止时间，与主对话一致', () => {
    const completed = mountTrail({
      ...taskCall([{ kind: 'message', id: 'msg-1', content: '结论：已完成' }], 'completed'),
      started_at_ms: Date.parse('2026-11-15T10:00:00'),
      ended_at_ms: Date.parse('2026-11-15T10:02:30'),
    })
    const items = completed.findAllComponents(MessageItemStub)
    expect(items[0]!.props('message').timestamp).toEqual(new Date('2026-11-15T10:00:00'))
    expect(items[1]!.props('message').timestamp).toEqual(new Date('2026-11-15T10:02:30'))
    // footer 复用主对话 MessageFooter（复制 + 用时 + tokens + 时间），仅隐藏 AI 声明
    expect(items.map(item => item.props('showFooter'))).toEqual([false, false])
    expect(completed.find('[data-message-footer]').exists()).toBe(true)
    expect(completed.find('[data-message-timestamp]').text()).toContain('2026-11-15')

    // 运行中只给用户气泡派发时间，助手气泡等收口后再出 footer
    const running = mountTrail({
      ...taskCall([{ kind: 'message', id: 'msg-1', content: '过程' }], 'running'),
      started_at_ms: Date.parse('2026-11-15T10:00:00'),
    })
    const runningItems = running.findAllComponents(MessageItemStub)
    expect(runningItems[0]!.props('message').timestamp).toEqual(new Date('2026-11-15T10:00:00'))
    expect(runningItems[1]!.props('message').timestamp).toBeUndefined()
    expect(runningItems[1]!.props('showFooter')).toBe(false)
  })

  it('内层工具再次选中：由 MessageItem 上抛 selectTool', () => {
    const wrapper = mountTrail(taskCall([
      { kind: 'message', id: 'msg-1', content: '先看目录' },
      { kind: 'tool', id: 'inner-1', tool_name: 'file_read', args: { path: '/mnt/a.sql' }, status: 'completed', result: 'select 1' },
    ]))

    const assistant = wrapper.findAllComponents(MessageItemStub)[1]!
    assistant.vm.$emit('selectTool', assistant.props('message').toolCalls[0])
    expect(wrapper.emitted('selectTool')?.[0]?.[0]).toMatchObject({ tool_call_id: 'inner-1' })
  })

  it('真实消息组件渲染冒烟：任务书 user 气泡 + 一条助手气泡（工作过程）', () => {
    const wrapper = mount(SubagentTrail, {
      props: {
        toolCall: taskCall([
          { kind: 'message', id: 'msg-1', content: '先看目录', thinking: '思考一' },
          { kind: 'tool', id: 'inner-1', tool_name: 'file_read', args: {}, status: 'completed', result: 'select 1' },
          { kind: 'message', id: 'msg-2', content: '结论：已盘点' },
        ]),
        conversationId: 'conv-1',
      },
      global: {
        stubs: {
          MarkdownBlock: { props: ['content'], template: '<div class="conversation-markdown">{{ content }}</div>' },
          ThinkingBlock: { props: ['content'], template: '<div class="thinking-block">{{ content }}</div>' },
          ToolCallList: true,
          QueryResultPanel: true,
          WaitingTip: true,
        },
      },
    })

    // 任务书走主对话用户气泡（蓝底）
    expect(wrapper.text()).toContain('盘点语义模型中的指标与维度')
    // 整段过程只渲染一条助手气泡，工作过程标题只出现一次
    expect(wrapper.findAll('[data-assistant-bubble]')).toHaveLength(1)
    expect(wrapper.text().match(/工作过程/g)).toHaveLength(1)
    expect(wrapper.text()).toContain('结论：已盘点')
  })

  it('已用时与主对话一致：运行中进助手状态行，完成后在气泡下方显示用时', () => {
    const running = mountTrail(taskCall([
      { kind: 'message', id: 'msg-1', content: '过程', thinking: '思考' },
    ], 'running'), {
      elapsedMs: 5_000,
      timingRunning: true,
      liveSpeed: 25,
      tokenUsage: {
        input_tokens: 1_200,
        output_tokens: 120,
      },
    })
    expect(running.findAllComponents(MessageItemStub)[1]!.props('liveElapsedMs')).toBe(5_000)
    expect(running.findAllComponents(MessageItemStub)[1]!.props('liveGenerationSpeed')).toBe(25)
    expect(running.find('[data-message-duration]').exists()).toBe(false)

    const finished = mountTrail(taskCall([
      { kind: 'message', id: 'msg-1', content: '结论：已完成' },
    ], 'completed'), { elapsedMs: 90_000, timingRunning: false })
    expect(finished.findAllComponents(MessageItemStub)[1]!.props('liveElapsedMs')).toBeNull()
    expect(finished.find('[data-message-footer]').exists()).toBe(true)
    expect(finished.find('[data-message-copy]').exists()).toBe(true)
    expect(finished.find('[data-message-duration]').text()).toContain('用时 1 分 30 秒')
  })

  it('完成态在用量行展示子智能体 token 用量', () => {
    const wrapper = mountTrail(taskCall([
      { kind: 'message', id: 'msg-1', content: '结论' },
    ], 'completed'), {
      elapsedMs: 90_000,
      timingRunning: false,
      tokenUsage: { input_tokens: 12_345, output_tokens: 678, cache_read_input_tokens: 4_000 },
    })
    const tokens = wrapper.find('[data-message-tokens]')
    expect(tokens.text()).toContain('-- tok/s')
    expect(tokens.find('.fa-bolt').exists()).toBe(true)
    expect(tokens.find('.fa-coins').exists()).toBe(false)
    expect(tokens.find('.fa-circle-info').exists()).toBe(false)
    expect(tokens.attributes('aria-label')).toBe('tokens 输入 12.3k · 输出 678 · 缓存命中 32.4%')
    const footer = wrapper.find('[data-message-footer]').element
    const tokensElement = tokens.element
    const durationElement = wrapper.find('[data-message-duration]').element
    expect(tokensElement.compareDocumentPosition(durationElement) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(footer).toBeTruthy()
  })

  it('有模型调用速率时与主对话一样显示 tok/s', () => {
    const wrapper = mountTrail(taskCall([
      { kind: 'message', id: 'msg-1', content: '结论' },
    ], 'completed'), {
      elapsedMs: 90_000,
      timingRunning: false,
      tokenUsage: {
        model: 'SenseNova-Loop-9B-MLX-6bit',
        input_tokens: 19_600,
        output_tokens: 450,
        cache_read_input_tokens: 18_600,
        tokens_per_second: 7,
      },
    })

    expect(wrapper.find('[data-message-speed]').text()).toContain('7 tok/s')
    expect(wrapper.find('[data-message-tokens]').exists()).toBe(false)
  })

  it('完成态默认收起工作过程，只留最终报告（与主对话口径一致）', () => {
    const wrapper = mount(SubagentTrail, {
      props: {
        toolCall: taskCall([
          { kind: 'message', id: 'msg-1', content: '先看目录', thinking: '思考一' },
          { kind: 'tool', id: 'inner-1', tool_name: 'file_read', args: {}, status: 'completed', result: 'ok' },
          { kind: 'message', id: 'msg-2', content: '结论：已盘点' },
        ], 'completed'),
        conversationId: 'conv-1',
      },
      global: {
        stubs: {
          MarkdownBlock: { props: ['content'], template: '<div class="conversation-markdown">{{ content }}</div>' },
          ThinkingBlock: { props: ['content'], template: '<div class="thinking-block">{{ content }}</div>' },
          ToolCallList: true,
          QueryResultPanel: true,
          WaitingTip: true,
        },
      },
    })

    const processButton = wrapper.findAll('button').find(button => button.text().includes('工作过程'))!
    expect(processButton.attributes('aria-expanded')).toBe('false')
    expect(wrapper.text()).toContain('结论：已盘点')
    expect(wrapper.find('.thinking-block').exists()).toBe(false)
  })

  it('历史事件已带完整过程，点击工作过程立即展开且不再请求接口', async () => {
    const events: SessionHistoryEvent[] = [
      {
        sequence_no: 1,
        turn_id: 'task-1',
        event_type: 'user_message',
        payload: { id: 'task-1-task', role: 'user', content: '盘点语义模型中的指标与维度' },
      },
      {
        sequence_no: 2,
        turn_id: 'task-1',
        event_type: 'reasoning',
        payload: { id: 'msg-1-thinking', content: '思考一' },
      },
      {
        sequence_no: 3,
        turn_id: 'task-1',
        event_type: 'assistant_message',
        payload: { id: 'msg-1', role: 'assistant', content: '先看目录' },
      },
      {
        sequence_no: 4,
        turn_id: 'task-1',
        event_type: 'assistant_message',
        payload: {
          id: 'inner-1-call',
          role: 'assistant',
          content: '',
          tool_calls: [{ id: 'inner-1', name: 'file_read', args: {} }],
        },
      },
      {
        sequence_no: 5,
        turn_id: 'task-1',
        event_type: 'tool_result',
        payload: {
          id: 'inner-1',
          role: 'tool',
          content: 'ok',
          tool_call_id: 'inner-1',
          tool_name: 'file_read',
          status: 'completed',
        },
      },
      {
        sequence_no: 6,
        turn_id: 'task-1',
        event_type: 'assistant_message',
        payload: { id: 'msg-2', role: 'assistant', content: '结论：已盘点' },
      },
    ]
    const wrapper = mount(SubagentTrail, {
      props: {
        toolCall: taskCall([], 'completed'),
        conversationId: 'conv-1',
        showWithoutTrail: true,
        events,
        taskId: 'task-1',
      },
      global: {
        stubs: {
          MarkdownBlock: { props: ['content'], template: '<div class="conversation-markdown">{{ content }}</div>' },
          ThinkingBlock: { props: ['content'], template: '<div class="thinking-block">{{ content }}</div>' },
          ToolCallList: true,
          QueryResultPanel: true,
          WaitingTip: true,
        },
      },
    })

    const loadableButton = wrapper.findAll('button').find(button => button.text().includes('工作过程'))!
    expect(loadableButton.text()).toContain('思考 1 · 工具 1')
    await loadableButton.trigger('click')

    expect(wrapper.find('.thinking-block').exists()).toBe(true)
    expect(wrapper.text()).toContain('结论：已盘点')
    const processButton = wrapper.findAll('button').find(button => button.text().includes('工作过程'))!
    expect(processButton.attributes('aria-expanded')).toBe('true')
  })

  it('showWithoutTrail：无过程 trail 的后台任务也走主对话气泡（任务书 + 报告）', () => {
    const toolCall = { ...taskCall([], 'completed'), result: '完整报告正文' }
    const wrapper = mount(SubagentTrail, {
      props: { toolCall, conversationId: 'conv-1', showWithoutTrail: true },
      global: {
        stubs: {
          MarkdownBlock: { props: ['content'], template: '<div class="conversation-markdown">{{ content }}</div>' },
          ThinkingBlock: true,
          ToolCallList: true,
          QueryResultPanel: true,
          WaitingTip: true,
        },
      },
    })

    expect(wrapper.findAll('[data-assistant-bubble]')).toHaveLength(1)
    expect(wrapper.text()).toContain('盘点语义模型中的指标与维度')
    expect(wrapper.text()).toContain('完整报告正文')
    expect(wrapper.text()).not.toContain('工作过程')
  })

  it('非 task 调用 / 无 trail 时不渲染过程区', () => {
    expect(mountTrail(taskCall([])).find('[data-subagent-process]').exists()).toBe(false)
    expect(mountTrail({
      tool_call_id: 'call-other',
      tool_name: 'file_read',
      args: {},
      status: 'completed',
      result: '',
      subagentTrail: [{ kind: 'message', id: 'msg-1', content: '过程' }],
    }).find('[data-subagent-process]').exists()).toBe(false)
  })
})
