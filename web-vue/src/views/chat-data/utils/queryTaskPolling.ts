import { getQueryTask, type QueryTaskStatusResult } from '../api/query'
import { abortableSleep, createAbortError } from './abort'

/** 查询任务轮询的唯一实现：dashboard / useQueryTask / 表预览共用。 */
export interface WaitQueryTaskOptions {
  pollIntervalMs?: number
  onProgress?: (task: QueryTaskStatusResult) => void
  /** 取消信号：中止后抛 AbortError 并停止轮询，调用方应静默退出 */
  signal?: AbortSignal
  /** failed/cancelled 时是否返回终态任务而不是抛错 */
  returnTerminalTask?: boolean
  /** 前端兜底超时（毫秒）；不传则由后端执行层控制超时 */
  timeoutMs?: number
}

const DEFAULT_POLL_INTERVAL_MS = 1500

export const waitForQueryTask = async (
  taskId: string,
  options: WaitQueryTaskOptions = {},
): Promise<QueryTaskStatusResult> => {
  const pollIntervalMs = options.pollIntervalMs ?? DEFAULT_POLL_INTERVAL_MS
  const signal = options.signal
  const deadline = typeof options.timeoutMs === 'number' ? Date.now() + options.timeoutMs : null
  while (true) {
    if (signal?.aborted) throw createAbortError()
    if (deadline !== null && Date.now() > deadline) {
      throw new Error('任务执行超时，请稍后重试')
    }
    const response = await getQueryTask(taskId)
    const task = response.data
    if (!task) throw new Error(response.msg || '任务不存在')
    options.onProgress?.(task)
    if (task.status === 'succeeded' || task.status === 'partial_success') return task
    if (task.status === 'failed' || task.status === 'cancelled') {
      if (options.returnTerminalTask) return task
      throw new Error(task.error_message || (task.status === 'cancelled' ? '已人工取消' : '任务执行失败'))
    }
    // sleep 可被取消信号打断，卸载后不再空等一个完整轮询间隔
    await abortableSleep(Math.max(500, pollIntervalMs), signal)
  }
}

export interface CancelTaskFeedbackInput {
  status?: string
  executions?: Array<{ status?: string; message?: string | null }>
}

export interface CancelTaskFeedback {
  type: 'success' | 'warning' | 'info'
  message: string
}

/** 统一解释取消任务接口返回（SQL 编辑器与可视化查询共用）。 */
export const describeCancelTaskFeedback = (
  data?: CancelTaskFeedbackInput | null,
  responseMessage?: string,
): CancelTaskFeedback => {
  if (responseMessage === '任务已结束') return { type: 'info', message: '任务已结束' }
  const status = String(data?.status || '').toLowerCase()
  const executions = data?.executions || []
  const executionStatus = (item: { status?: string }) => String(item.status || '').toLowerCase()
  const stopFailure = executions.find(item => executionStatus(item) === 'kill_failed' && item.message)
  if (status === 'partial_success') {
    if (stopFailure?.message) return { type: 'warning', message: stopFailure.message }
    if (executions.some(item => executionStatus(item) === 'kill_failed')) {
      return { type: 'warning', message: '部分 SQL 暂停失败' }
    }
    if (executions.some(item => executionStatus(item) === 'failed')) {
      return { type: 'warning', message: '执行完成，部分 SQL 失败' }
    }
    return { type: 'info', message: '执行完成，部分 SQL 已停止' }
  }
  if (status === 'failed') {
    if (executions.some(item => executionStatus(item) === 'kill_failed')) {
      return { type: 'warning', message: stopFailure?.message || '部分 SQL 暂停失败' }
    }
    return { type: 'warning', message: 'SQL 执行失败' }
  }
  if (status === 'succeeded') return { type: 'info', message: '任务已结束' }
  return { type: 'success', message: '已提交暂停请求' }
}
