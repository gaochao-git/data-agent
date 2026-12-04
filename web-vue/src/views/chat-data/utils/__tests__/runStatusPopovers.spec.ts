import { describe, expect, it } from 'vitest'
import { nextRunStatusPopover } from '../runStatusPopovers'

describe('nextRunStatusPopover', () => {
  it('打开目标胶囊时接管弹层', () => {
    expect(nextRunStatusPopover(null, 'tasks', true)).toBe('tasks')
    expect(nextRunStatusPopover('tasks', 'subagents', true)).toBe('subagents')
    expect(nextRunStatusPopover('subagents', 'queue', true)).toBe('queue')
  })

  it('关闭事件只影响自己，不会误关刚打开的另一个弹层', () => {
    // 点 B 时 A 的“点击外部”关闭事件晚到：当前已是 B，A 的 close 不能把 B 关掉。
    expect(nextRunStatusPopover('subagents', 'tasks', false)).toBe('subagents')
    expect(nextRunStatusPopover('tasks', 'subagents', false)).toBe('tasks')
  })

  it('关闭当前弹层后回到空态', () => {
    expect(nextRunStatusPopover('tasks', 'tasks', false)).toBeNull()
    expect(nextRunStatusPopover(null, 'tasks', false)).toBeNull()
  })
})
