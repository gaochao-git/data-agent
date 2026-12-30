import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMocks = vi.hoisted(() => ({
  changeAdminOntologyObjectTypeStatus: vi.fn(),
}))

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...apiMocks,
}))

vi.mock('element-plus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('element-plus')>()),
  ElMessage: {
    success: vi.fn(),
    error: vi.fn(),
  },
}))

import OntologyStatusDialog from '../ontology/OntologyStatusDialog.vue'

describe('OntologyStatusDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('状态迁移携带当前对象的本体 id，跨本体同名时也能唯一定位', async () => {
    apiMocks.changeAdminOntologyObjectTypeStatus.mockResolvedValue({ status: 'success', data: {} })
    const wrapper = shallowMount(OntologyStatusDialog, {
      global: {
        stubs: {
          'el-dialog': true,
          'el-tag': true,
          'el-select': true,
          'el-option': true,
          'el-button': true,
        },
      },
      props: {
        visible: true,
        object: {
          object_type_name: 'customer_info',
          display_name: '客户信息',
          description: '',
          status: 'draft',
          ontology_id: 42,
          successor_object_type_name: '',
        },
        object_types: [],
      },
    })

    await (wrapper.vm as unknown as { confirmStatus: () => Promise<void> }).confirmStatus()
    await flushPromises()

    expect(apiMocks.changeAdminOntologyObjectTypeStatus).toHaveBeenCalledWith(
      'customer_info',
      expect.objectContaining({ status: 'experimental', ontology_id: 42 }),
    )
    wrapper.unmount()
  })
})
