import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import StreamingStatus from '../conversation/messages/StreamingStatus.vue'

const mountStatus = () =>
  mount(StreamingStatus, {
    props: {
      liveGenerationSpeed: 30.6,
      liveSupersteps: 24,
      liveSuperstepLimit: 1000,
      liveElapsedMs: 324_000,
    },
    global: {
      stubs: {
        ElTooltip: { template: '<div><slot /><slot name="content" /></div>' },
        WaitingTip: true,
      },
    },
  })

describe('StreamingStatus', () => {
  it('keeps the live metrics in icon-only DOM form with accessible titles', () => {
    const wrapper = mountStatus()

    expect(wrapper.find('[data-streaming-status]').classes()).toContain('streaming-status')
    expect(wrapper.findAll('.streaming-status-label')).toHaveLength(4)

    expect(wrapper.find('[data-streaming-working]').attributes('title')).toBe('工作中')
    expect(wrapper.find('[data-streaming-working]').attributes('aria-label')).toBe('工作中')

    expect(wrapper.find('[data-streaming-speed]').attributes('title')).toBe('生成速度 ~30.6 tok/s')
    expect(wrapper.find('[data-streaming-speed] .fa-bolt').exists()).toBe(true)

    expect(wrapper.find('[data-streaming-steps]').attributes('title')).toBe('执行步骤 24 / 1000 步')
    expect(wrapper.find('[data-streaming-steps] .fa-diagram-project').exists()).toBe(true)

    expect(wrapper.find('[data-streaming-duration]').attributes('title')).toBe('用时 5 分 24 秒')
    expect(wrapper.find('[data-streaming-duration] .fa-clock').exists()).toBe(true)
  })
})
