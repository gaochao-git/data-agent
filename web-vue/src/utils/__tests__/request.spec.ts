import type { InternalAxiosRequestConfig } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const notificationError = vi.hoisted(() => vi.fn())
const message = vi.hoisted(() => vi.fn())

vi.mock('element-plus', () => ({
  ElNotification: { error: notificationError },
  ElMessageBox: { confirm: vi.fn() },
  ElMessage: message
}))
vi.mock('@/utils/auth', () => ({ getToken: () => 'test-token' }))

import request from '@/utils/request'

const respondWithBusinessError = (detail: string, suppressErrorMessage?: boolean) =>
  request({
    url: '/probe',
    method: 'get',
    suppressErrorMessage,
    adapter: async (config: InternalAxiosRequestConfig) => ({
      data: { status: 'error', code: 50091, msg: detail },
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
      request: { responseType: '' }
    })
  })

describe('request 业务错误提示', () => {
  beforeEach(() => {
    notificationError.mockReset()
    message.mockReset()
  })

  it('suppressErrorMessage 为 true 时跳过全局通知，并保留 error.detail 给页面展示', async () => {
    const detail = 'MCP server 工具准入未通过: ontology: too_many_tools: 工具数 8 超过上限 4'

    await expect(respondWithBusinessError(detail, true)).rejects.toMatchObject({
      message: 'error',
      detail
    })

    expect(notificationError).not.toHaveBeenCalled()
    expect(message).not.toHaveBeenCalled()
  })

  it('默认仍弹全局通知', async () => {
    await expect(respondWithBusinessError('探测失败')).rejects.toMatchObject({ detail: '探测失败' })

    expect(notificationError).toHaveBeenCalledWith({ title: '探测失败' })
  })
})
