import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import MessageFooter from '../conversation/messages/MessageFooter.vue'

const mountFooter = () =>
  mount(MessageFooter, {
    props: {
      timestamp: '2026-11-30 10:00',
      copyText: '回答内容',
      stats: {
        tokensPerSecond: 28,
        totalDurationMs: 86_000,
        supersteps: 6,
        recursionLimit: 1000,
      },
    },
    global: {
      stubs: {
        ElTooltip: { template: '<div><slot /><slot name="content" /></div>' },
      },
    },
  })

describe('MessageFooter', () => {
  it('keeps compact labels and accessible tooltips for icon-only widths', () => {
    const wrapper = mountFooter()

    expect(wrapper.find('[data-message-footer]').classes()).toContain('message-footer')

    const copyButton = wrapper.find('[data-message-copy]')
    expect(copyButton.attributes('title')).toBe('复制回答')
    expect(copyButton.attributes('aria-label')).toBe('复制回答')
    expect(copyButton.find('.message-footer-copy-label').text()).toBe('复制')

    expect(wrapper.find('[title="生成速度 28 tok/s"]').exists()).toBe(true)

    const duration = wrapper.find('[data-message-duration]')
    expect(duration.attributes('title')).toContain('用时 1 分 26 秒')
    expect(duration.find('.message-footer-label').text()).toContain('用时 1 分 26 秒')

    const steps = wrapper.find('[data-message-steps]')
    expect(steps.attributes('title')).toBe('执行步骤 6 / 1000 步')
    expect(steps.find('.message-footer-label').text()).toBe('6 / 1000 步')
    expect(steps.find('.fa-list-ol').exists()).toBe(true)

    expect(wrapper.find('.message-footer-timestamp').exists()).toBe(true)
    expect(wrapper.text()).toContain('本回答由 AI 生成，内容仅供参考，请仔细甄别')
  })
})
