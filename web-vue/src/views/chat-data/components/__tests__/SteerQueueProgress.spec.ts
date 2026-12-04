import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import SteerQueueProgress from '../conversation/SteerQueueProgress.vue'
import type { InboxQueueItem } from '../../utils/inboxQueue'

const item: InboxQueueItem = {
  clientId: 'client-m1',
  messageId: 'm1',
  content: '继续补充机构维度',
  queueType: 'next-turn',
  status: 'pending',
  timestamp: new Date('2026-12-04T14:50:00'),
}

const popoverStub = { template: '<div><slot /><slot name="reference" /></div>' }

const mountProgress = (props: Record<string, unknown> = {}) => mount(SteerQueueProgress, {
  props: {
    items: [item],
    visible: true,
    ...props,
  },
  global: { stubs: { ElPopover: popoverStub } },
})

describe('SteerQueueProgress', () => {
  it('uses the shared compact run-status pill and keeps details in the popover', () => {
    const wrapper = mountProgress()

    const trigger = wrapper.findAll('button').find(button => button.text().includes('队列 1'))
    expect(trigger?.exists()).toBe(true)
    expect(trigger?.classes()).toContain('rounded-full')
    expect(wrapper.text()).toContain('1 个队列任务')
    expect(wrapper.text()).toContain('继续补充机构维度')
  })

  it('keeps queue actions borderless inside the teleported popover', async () => {
    const wrapper = mountProgress({ hasActiveRun: true, activeRunStatus: 'running' })

    const toggle = wrapper.findAll('button').find(button => button.text().includes('立即插入'))
    expect(toggle?.classes()).toContain('border-0')
    expect(toggle?.classes()).toContain('appearance-none')
    await toggle?.trigger('click')
    expect(wrapper.emitted('toggleType')?.[0]).toEqual([item])

    const edit = wrapper.find('button[title="编辑"]')
    expect(edit.classes()).toContain('border-0')
    await edit.trigger('click')
    expect(wrapper.emitted('startEdit')?.[0]).toEqual([item])

    const remove = wrapper.find('button[title="移除"]')
    expect(remove.classes()).toContain('border-0')
    await remove.trigger('click')
    expect(wrapper.emitted('remove')?.[0]).toEqual([item])
  })

  it('explains the waiting-user boundary and supports editing', async () => {
    const wrapper = mountProgress({
      activeRunStatus: 'waiting_user',
      hasActiveRun: true,
      editingId: 'm1',
      editingDraft: '修改后的内容',
    })

    expect(wrapper.text()).toContain('请先回答智能体问题，恢复后继续处理队列')
    expect(wrapper.find('input').element.value).toBe('修改后的内容')
    await wrapper.find('button[title="保存修改"]').trigger('click')
    expect(wrapper.emitted('saveEdit')?.[0]).toEqual([item])
  })
})
