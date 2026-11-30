import { describe, expect, it } from 'vitest'
import { SUBAGENT_STATUS_META, subagentStatusMeta } from '../subagentStatus'
import type { SubagentTaskStatus } from '../../types'

describe('subagentStatus', () => {
  it('每个状态都有图标和中文文案', () => {
    for (const status of Object.keys(SUBAGENT_STATUS_META) as SubagentTaskStatus[]) {
      const meta = subagentStatusMeta(status)
      expect(meta.icon.trim()).not.toBe('')
      expect(meta.label.trim()).not.toBe('')
    }
  })

  it('运行中/待审批/取消中使用统一图标与文案', () => {
    expect(subagentStatusMeta('running')).toEqual({ icon: 'fa-solid fa-spinner fa-spin', label: '运行中' })
    expect(subagentStatusMeta('waiting_approval')).toEqual({ icon: 'fa-solid fa-user-clock', label: '待审批' })
    expect(subagentStatusMeta('cancelling')).toEqual({ icon: 'fa-solid fa-circle-notch fa-spin', label: '取消中' })
  })

  it('未知状态给出兜底而不是抛错', () => {
    expect(subagentStatusMeta('ghost' as SubagentTaskStatus)).toEqual({ icon: 'fa-solid fa-circle', label: 'ghost' })
  })
})
