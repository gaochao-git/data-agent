import { beforeEach, describe, expect, it, vi } from 'vitest'

const requestMock = vi.hoisted(() => vi.fn())

vi.mock('@/utils/request', () => ({ default: requestMock }))
vi.mock('@/utils/requestStream', () => ({ default: vi.fn() }))

import { probeAdminPluginMcpServerTools } from '../agent'

describe('probeAdminPluginMcpServerTools', () => {
  beforeEach(() => {
    requestMock.mockReset()
    requestMock.mockResolvedValue({ status: 'success', data: {} })
  })

  it('探测失败由弹窗展示详情，请求关闭全局错误提示', async () => {
    await probeAdminPluginMcpServerTools('ontology-modeling', 'ontology')

    expect(requestMock).toHaveBeenCalledWith({
      url: '/agents/api/chatdata/admin/plugins/ontology-modeling/mcp-servers/ontology/tools',
      method: 'get',
      suppressErrorMessage: true
    })
  })
})
