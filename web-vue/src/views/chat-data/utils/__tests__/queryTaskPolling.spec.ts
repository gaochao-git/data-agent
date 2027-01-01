import { describe, expect, it } from 'vitest'

import { describeCancelTaskFeedback } from '../queryTaskPolling'

describe('describeCancelTaskFeedback', () => {
  it('已完成执行与成功取消并存时提示部分 SQL 已停止，不误报失败', () => {
    expect(describeCancelTaskFeedback({
      status: 'partial_success',
      executions: [
        { status: 'succeeded', message: '无需停止' },
        { status: 'cancelled', message: null },
      ],
    })).toEqual({ type: 'info', message: '执行完成，部分 SQL 已停止' })
  })

  it('取消失败时优先展示失败执行的错误，不复用已完成行的无需停止', () => {
    expect(describeCancelTaskFeedback({
      status: 'partial_success',
      executions: [
        { status: 'succeeded', message: '无需停止' },
        { status: 'kill_failed', message: '缺少可停止的远端任务ID或数据库连接ID' },
      ],
    })).toEqual({ type: 'warning', message: '缺少可停止的远端任务ID或数据库连接ID' })
  })

  it('部分 SQL 执行失败时给出失败提示', () => {
    expect(describeCancelTaskFeedback({
      status: 'partial_success',
      executions: [
        { status: 'succeeded', message: '无需停止' },
        { status: 'failed', message: '无需停止' },
      ],
    })).toEqual({ type: 'warning', message: '执行完成，部分 SQL 失败' })
  })

  it('全部取消失败时只取失败行的错误信息', () => {
    expect(describeCancelTaskFeedback({
      status: 'failed',
      executions: [
        { status: 'failed', message: '无需停止' },
        { status: 'kill_failed', message: '停止执行失败' },
      ],
    })).toEqual({ type: 'warning', message: '停止执行失败' })
  })

  it('只有 SQL 执行失败时使用执行失败文案', () => {
    expect(describeCancelTaskFeedback({
      status: 'failed',
      executions: [
        { status: 'failed', message: '无需停止' },
      ],
    })).toEqual({ type: 'warning', message: 'SQL 执行失败' })
  })

  it('正常提交取消与任务已结束的状态提示正确', () => {
    expect(describeCancelTaskFeedback({ status: 'cancelled' })).toEqual({
      type: 'success',
      message: '已提交暂停请求',
    })
    expect(describeCancelTaskFeedback({ status: 'cancelled' }, '任务已结束')).toEqual({
      type: 'info',
      message: '任务已结束',
    })
    expect(describeCancelTaskFeedback({ status: 'succeeded' })).toEqual({
      type: 'info',
      message: '任务已结束',
    })
  })
})
