import { mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { describe, expect, it } from 'vitest'
import SubagentTaskProcessView from '../conversation/SubagentTaskProcessView.vue'
import type { SubagentTaskRecord } from '../../types'

const TrailStub = defineComponent({
  name: 'SubagentTrail',
  props: {
    toolCall: { type: Object, required: true },
    datasourceId: { type: String, default: '' },
    executionTargets: { type: Array, default: () => [] },
    onSave: { type: Function, default: undefined },
    cancellable: { type: Boolean, default: false },
    cancelling: { type: Boolean, default: false },
    taskId: { type: String, default: '' },
    events: { type: Array, default: undefined },
    activeTurnId: { type: String, default: null },
    hasActiveRun: { type: Boolean, default: false },
    running: { type: Boolean, default: false },
  },
  emits: ['selectTool', 'cancel'],
  template: '<div data-subagent-trail-stub :data-result="toolCall.result" :data-description="toolCall.args.description" :data-background="String(toolCall.args.background)" :data-cancellable="String(cancellable)" :data-cancelling="String(cancelling)" />',
})

const ToolDetailStub = defineComponent({
  name: 'ToolCallDetailPanel',
  props: { toolCall: { type: Object, required: true } },
  template: '<div data-tool-detail-stub :data-result="toolCall.result" :data-description="toolCall.args.description" />',
})

const turn = (overrides: Partial<SubagentTaskRecord> = {}): SubagentTaskRecord => ({
  task_id: 'task-1',
  conversation_id: 'conv-1',
  parent_run_id: 'run-1',
  parent_tool_call_id: 'call-1',
  root_task_id: 'task-1',
  turn_index: 1,
  subagent_type: 'explore',
  label: '语义模型目录盘点',
  description: '盘点语义模型目录',
  status: 'completed',
  status_label: '已完成',
  progress: {},
  created_at: '2026-11-15T10:00:00',
  updated_at: '2026-11-15T10:01:00',
  started_at: '2026-11-15T10:00:00',
  finished_at: '2026-11-15T10:01:00',
  notified_at: null,
  timeout_seconds: 60,
  report: '第一轮报告',
  ...overrides,
})

describe('SubagentTaskProcessView', () => {
  it('同一子会话按轮次连续渲染多轮问答', () => {
    const onSave = () => {}
    const executionTargets = [{ member_datasource_id: 'target-1', label: '默认执行机构' }]
    const first = turn()
    const second = turn({
      task_id: 'task-2',
      parent_task_id: first.task_id,
      turn_index: 2,
      label: '先给自己起一个响亮的名字',
      description: '先给自己起一个响亮的名字',
      report: '第二轮报告',
      created_at: '2026-11-15T10:02:00',
      updated_at: '2026-11-15T10:03:00',
      started_at: '2026-11-15T10:02:00',
      finished_at: '2026-11-15T10:03:00',
    })

    const wrapper = mount(SubagentTaskProcessView, {
      props: {
        task: second,
        turns: [first, second],
        conversationId: 'conv-1',
        datasourceId: 'ds-1',
        executionTargets,
        onSave,
      },
      global: { stubs: { SubagentTrail: TrailStub } },
    })

    const turns = wrapper.findAll('[data-subagent-turn]')
    expect(turns).toHaveLength(2)
    expect(turns.map(item => item.find('[data-subagent-trail-stub]').attributes('data-result'))).toEqual([
      '第一轮报告',
      '第二轮报告',
    ])
    expect(turns[0]!.find('[data-subagent-trail-stub]').attributes('data-description')).toBe('盘点语义模型目录')
    expect(turns[1]!.find('[data-subagent-trail-stub]').attributes('data-description')).toBe('先给自己起一个响亮的名字')
    const trail = wrapper.findComponent(TrailStub)
    expect(trail.props('datasourceId')).toBe('ds-1')
    expect(trail.props('executionTargets')).toEqual(executionTargets)
    expect(trail.props('onSave')).toBe(onSave)
  })

  it('同步任务详情保留同步执行语义，不伪装成后台任务', () => {
    const synchronous = turn({ execution_mode: 'sync' })
    const wrapper = mount(SubagentTaskProcessView, {
      props: { task: synchronous, turns: [synchronous], conversationId: 'conv-1' },
      global: { stubs: { SubagentTrail: TrailStub } },
    })

    expect(wrapper.find('[data-subagent-trail-stub]').attributes('data-background')).toBe('false')
  })

  it('工具模式按轮展示派发参数与结果', () => {
    const first = turn()
    const second = turn({
      task_id: 'task-2',
      parent_task_id: first.task_id,
      turn_index: 2,
      description: '第二轮任务书',
      report: '第二轮报告',
    })
    const wrapper = mount(SubagentTaskProcessView, {
      props: {
        task: second,
        turns: [first, second],
        conversationId: 'conv-1',
        viewMode: 'generic',
      },
      global: { stubs: { SubagentTrail: TrailStub, ToolCallDetailPanel: ToolDetailStub } },
    })

    const details = wrapper.findAll('[data-tool-detail-stub]')
    expect(details).toHaveLength(2)
    expect(details.map(item => item.attributes('data-description'))).toEqual(['盘点语义模型目录', '第二轮任务书'])
    expect(details.map(item => item.attributes('data-result'))).toEqual(['第一轮报告', '第二轮报告'])
    expect(wrapper.text()).toContain('第 1 轮')
    expect(wrapper.text()).toContain('第 2 轮')
  })

  it('工具模式在失败任务中展示错误信息而不是执行中占位', () => {
    const failed = turn({
      status: 'failed',
      status_label: '执行失败',
      report: '',
      error: '模型调用超时',
    })
    const wrapper = mount(SubagentTaskProcessView, {
      props: {
        task: failed,
        turns: [failed],
        conversationId: 'conv-1',
        viewMode: 'generic',
      },
      global: { stubs: { SubagentTrail: TrailStub, ToolCallDetailPanel: ToolDetailStub } },
    })

    expect(wrapper.find('[data-tool-detail-stub]').attributes('data-result')).toBe('错误：模型调用超时')
  })

  it('历史加载中显示加载态，而不是把报告缺失显示成无结果', () => {
    const pending = { ...turn(), report: undefined }
    const wrapper = mount(SubagentTaskProcessView, {
      props: {
        task: pending,
        turns: [pending],
        conversationId: 'conv-1',
        historyLoading: true,
      },
      global: { stubs: { SubagentTrail: TrailStub } },
    })

    expect(wrapper.find('[data-subagent-history-loading]').exists()).toBe(true)
    expect(wrapper.find('[data-subagent-trail-stub]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('无结果内容')
  })

  it('历史加载失败可重试，旧任务按轮次加载更早轮次', async () => {
    const failed = turn()
    const wrapper = mount(SubagentTaskProcessView, {
      props: {
        task: failed,
        turns: [failed],
        conversationId: 'conv-1',
        hasEarlierTurns: true,
        historyFailed: true,
      },
      global: { stubs: { SubagentTrail: TrailStub } },
    })

    expect(wrapper.find('[data-subagent-history-failed]').exists()).toBe(true)
    await wrapper.find('[data-subagent-history-retry]').trigger('click')
    expect(wrapper.emitted('retryHistory')).toHaveLength(1)
    await wrapper.setProps({ historyFailed: false })
    await wrapper.find('[data-subagent-load-earlier]').trigger('click')
    expect(wrapper.emitted('loadEarlier')).toHaveLength(1)
  })

  it('历史页面把该轮事件传给过程视图，过程已随首屏返回', () => {
    const withProcess = turn({
      result_meta: { trail_available: true, trail_tool_count: 2, trail_thinking_count: 1 },
    })
    const event = {
      sequence_no: 1,
      turn_id: withProcess.task_id,
      event_type: 'user_message',
      payload: { id: 'task-1-task', role: 'user', content: '盘点语义模型目录' },
    }
    const wrapper = mount(SubagentTaskProcessView, {
      props: {
        task: withProcess,
        turns: [withProcess],
        conversationId: 'conv-1',
        historyEvents: [event],
      },
      global: { stubs: { SubagentTrail: TrailStub } },
    })

    const trail = wrapper.findComponent(TrailStub)
    expect(trail.props('taskId')).toBe('task-1')
    expect(trail.props('events')).toEqual([event])
  })

  it('详情页上下文用量以快照为准，token 明细只补充明细', () => {
    const taskWithUsage = turn({
      result_meta: {
        subagent_context_usage: {
          used_tokens: 20_000,
          threshold_tokens: 64_000,
          context_window: 128_000,
          percent: 16,
        },
        subagent_token_usage_detail: {
          used: 50_000,
          total: 128_000,
          percentage: 39,
          context_window: 128_000,
          compression_trigger_tokens: 64_000,
        },
      },
    })
    const wrapper = mount(SubagentTaskProcessView, {
      props: { task: taskWithUsage, turns: [taskWithUsage], conversationId: 'conv-1' },
      global: { stubs: { SubagentTrail: TrailStub } },
    })

    const emitted = wrapper.emitted('usageUpdated') || []
    const usage = emitted[emitted.length - 1]?.[1] as { used: number; percentage?: number } | undefined
    expect(usage?.used).toBe(20_000)
    expect(usage?.percentage).toBe(16)
  })

  it('消息流不再重复渲染取消入口，取消统一由详情页顶部承载', () => {
    const running = turn({
      status: 'running',
      status_label: '执行中',
      finished_at: null,
    })
    const wrapper = mount(SubagentTaskProcessView, {
      props: {
        task: running,
        turns: [running],
        conversationId: 'conv-1',
      },
      global: { stubs: { SubagentTrail: TrailStub } },
    })

    const trail = wrapper.findComponent(TrailStub)
    expect(trail.props('cancellable')).toBe(false)
  })
})
