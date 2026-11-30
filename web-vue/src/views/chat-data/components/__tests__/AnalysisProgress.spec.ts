import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import AnalysisProgress from '../conversation/AnalysisProgress.vue'
import type { AnalysisTodosState } from '../../utils/analysisTodos'

type TodoStatus = AnalysisTodosState['items'][number]['status']

const buildState = (statuses: TodoStatus[]): AnalysisTodosState => ({
  items: statuses.map((status, index) => ({ content: `步骤${index + 1}`, status })),
  finished: statuses.length > 0 && statuses.every(status => status === 'completed'),
})

// 浮层内容在真实环境由 Element Plus teleport 到 body；单测里用内联 stub 同时渲染触发器和内容。
const popoverStub = { template: '<div><slot /><slot name="reference" /></div>' }
const mountProgress = (statuses: TodoStatus[]) => mount(AnalysisProgress, {
  props: { todos: buildState(statuses) },
  global: { stubs: { ElPopover: popoverStub } },
})

describe('AnalysisProgress', () => {
  it('shows remaining/total in one compact pill', () => {
    const wrapper = mountProgress(['completed', 'in_progress', 'pending'])

    expect(wrapper.text()).toContain('待处理 2/3')
    expect(wrapper.find('button').classes()).toContain('rounded-full')
    expect(wrapper.find('.fa-list-check').exists()).toBe(true)
  })

  it('renders the task list in the popover with status styles', () => {
    const wrapper = mountProgress(['completed', 'in_progress', 'pending'])

    expect(wrapper.text()).toContain('步骤1')
    expect(wrapper.text()).toContain('步骤3')
    expect(wrapper.find('.fa-circle-check.text-emerald-500').exists()).toBe(true)
    expect(wrapper.find('.fa-spinner.fa-spin').exists()).toBe(true)
    expect(wrapper.find('.border-dashed').exists()).toBe(true)
  })

  it('shows a completed summary when every step is done', () => {
    const wrapper = mountProgress(['completed', 'completed'])

    expect(wrapper.text()).toContain('2/2 已完成')
  })

  it('renders no status text when there are no tasks', () => {
    const wrapper = mountProgress([])

    expect(wrapper.find('button').text()).toBe('')
  })
})
