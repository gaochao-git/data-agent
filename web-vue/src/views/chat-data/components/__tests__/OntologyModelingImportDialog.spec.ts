import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMocks = vi.hoisted(() => ({
  previewAdminOntologyModelingZip: vi.fn(),
  applyAdminOntologyModelingZip: vi.fn(),
}))

const elMocks = vi.hoisted(() => ({
  error: vi.fn(),
  success: vi.fn(),
  warning: vi.fn(),
  boxConfirm: vi.fn(),
}))

vi.mock('../../api', () => apiMocks)

vi.mock('element-plus', () => ({
  ElMessage: {
    error: elMocks.error,
    success: elMocks.success,
    warning: elMocks.warning,
  },
  ElMessageBox: {
    confirm: elMocks.boxConfirm,
  },
}))

import OntologyModelingImportDialog from '../ontology/OntologyModelingImportDialog.vue'

const groupName = 'mysql-fxcjg_ai'

const previewData = {
  digest: 'a'.repeat(64),
  format: 'chatdata.ontology-modeling',
  schema_version: 1,
  ontology: {
    ontology_name: 'ecommerce',
    display_name: '电商本体',
    action: 'create',
    exists: false,
  },
  scope: {
    datasource_group_name: groupName,
    datasource_group_id: 'group-1',
    source_type: 'mysql',
    database: 'fxcjg_ai',
    bound: true,
  },
  summary: {
    object_count: 1,
    relation_count: 1,
    physical_source_count: 1,
    object_actions: { create: 1, update: 0, reuse: 0 },
    relation_actions: { create: 1, update: 0, reuse: 0 },
    blocking_issue_count: 0,
    warning_count: 0,
  },
  objects: [
    {
      action: 'create',
      object_type_name: 'sales_order',
      display_name: '订单',
      physical_source: {
        source_type: 'mysql',
        database: 'fxcjg_ai',
        table: 'orders',
      },
      binding_status: 'bound',
      physical_table: 'orders',
      source_kind: 'table',
      exists: false,
      status: '',
      property_count: 4,
    },
  ],
  relations: [
    {
      action: 'create',
      relation_type_name: 'order_belongs_to_customer',
      from_object_type_name: 'sales_order',
      to_object_type_name: 'customer',
      multiplicity: 'many_to_one',
      exists: false,
    },
  ],
  blocking_issues: [],
  warnings: [],
  can_apply: true,
}

const unboundPreviewData = {
  ...previewData,
  scope: { ...previewData.scope, datasource_group_name: '', datasource_group_id: '', bound: false },
  summary: { ...previewData.summary, physical_source_count: 0, warning_count: 1 },
  objects: [
    {
      ...previewData.objects[0],
      physical_source: null,
      binding_status: 'unbound',
      physical_table: '',
      source_kind: '',
    },
  ],
  warnings: [
    {
      code: 'DATASOURCE_GROUP_UNBOUND',
      subject: '',
      message: '建模文件未声明 datasource_group_name，导入后需在对象编辑中绑定数据源组',
    },
  ],
}

const mountDialog = async (visible = true) => {
  const wrapper = mount(OntologyModelingImportDialog, {
    props: { visible: false },
    global: {
      stubs: {
        'el-dialog': {
          props: ['modelValue'],
          template: '<div><slot /><slot name="footer" /></div>',
        },
        'el-button': {
          props: ['disabled', 'loading', 'type', 'size'],
          emits: ['click'],
          template: '<button :disabled="disabled || loading" @click="$emit(\'click\')"><slot /></button>',
        },
        'el-tag': {
          props: ['type', 'size', 'effect'],
          template: '<span><slot /></span>',
        },
        'el-alert': {
          props: ['title', 'type', 'closable', 'showIcon'],
          template: '<div>{{ title }}</div>',
        },
      },
    },
  })
  if (visible) await wrapper.setProps({ visible: true })
  await flushPromises()
  return wrapper
}

type DialogWrapper = Awaited<ReturnType<typeof mountDialog>>

const makeZip = (name = 'bundle.zip') =>
  new File(['zip-bytes'], name, { type: 'application/zip' })

const selectZip = async (wrapper: DialogWrapper, file: File) => {
  const input = wrapper.get('[data-testid="ontology-modeling-file"]')
  Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
  await input.trigger('change')
  await flushPromises()
}

describe('OntologyModelingImportDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.previewAdminOntologyModelingZip.mockResolvedValue({
      status: 'success',
      data: previewData,
    })
    apiMocks.applyAdminOntologyModelingZip.mockResolvedValue({
      status: 'success',
      data: {
        digest: previewData.digest,
        ontology: { ontology_name: 'ecommerce', action: 'create' },
        objects: [{ object_type_name: 'sales_order', status: 'applied' }],
        relations: [
          { relation_type_name: 'order_belongs_to_customer', status: 'applied' },
        ],
        readback: { objects: [], relations: [] },
      },
    })
    elMocks.boxConfirm.mockResolvedValue(undefined)
  })

  it('enables preview only after picking a modeling zip', async () => {
    const wrapper = await mountDialog()

    expect(wrapper.get('[data-testid="ontology-modeling-preview"]').attributes('disabled')).toBeDefined()

    await selectZip(wrapper, makeZip())

    expect(wrapper.get('[data-testid="ontology-modeling-preview"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).toContain('bundle.zip')
    expect(wrapper.text()).toContain('format: chatdata.ontology-modeling')
  })

  it('previews and applies the uploaded zip', async () => {
    const wrapper = await mountDialog()
    const file = makeZip()
    await selectZip(wrapper, file)
    await wrapper.get('[data-testid="ontology-modeling-preview"]').trigger('click')
    await flushPromises()

    expect(apiMocks.previewAdminOntologyModelingZip).toHaveBeenCalledWith(file)
    expect(wrapper.text()).toContain('校验通过')
    expect(wrapper.text()).toContain('fxcjg_ai.orders')
    expect(wrapper.text()).toContain('order_belongs_to_customer')

    await wrapper.get('[data-testid="ontology-modeling-apply"]').trigger('click')
    await flushPromises()

    expect(apiMocks.applyAdminOntologyModelingZip).toHaveBeenCalledWith(file, previewData.digest)
    expect(wrapper.emitted('imported')).toHaveLength(1)
    const visibleEvents = wrapper.emitted('update:visible') || []
    expect(visibleEvents[visibleEvents.length - 1]).toEqual([false])
  })

  it('clears the previous preview after replacing the zip', async () => {
    const wrapper = await mountDialog()
    await selectZip(wrapper, makeZip('first.zip'))
    await wrapper.get('[data-testid="ontology-modeling-preview"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ontology-modeling-apply"]').exists()).toBe(true)

    await selectZip(wrapper, makeZip('second.zip'))

    expect(wrapper.text()).not.toContain('校验通过')
    expect(wrapper.get('[data-testid="ontology-modeling-apply"]').attributes('disabled')).toBeDefined()
  })

  it('rejects non-zip selection before calling the api', async () => {
    const wrapper = await mountDialog()

    await selectZip(wrapper, new File(['x'], 'bundle.yaml', { type: 'text/yaml' }))

    expect(elMocks.warning).toHaveBeenCalledWith('只支持 .zip 压缩包')
    expect(apiMocks.previewAdminOntologyModelingZip).not.toHaveBeenCalled()
  })

  it('rejects oversized archives before calling the api', async () => {
    const wrapper = await mountDialog()
    const oversized = makeZip('huge.zip')
    Object.defineProperty(oversized, 'size', { value: 21 * 1024 * 1024 })

    await selectZip(wrapper, oversized)

    expect(elMocks.warning).toHaveBeenCalledWith('压缩包不能超过 20MB')
    expect(apiMocks.previewAdminOntologyModelingZip).not.toHaveBeenCalled()
  })

  it('shows bind-later hints when the bundle declares no datasource group', async () => {
    apiMocks.previewAdminOntologyModelingZip.mockResolvedValue({
      status: 'success',
      data: unboundPreviewData,
    })
    const wrapper = await mountDialog()
    await selectZip(wrapper, makeZip())
    await wrapper.get('[data-testid="ontology-modeling-preview"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('可导入，有警告')
    expect(wrapper.text()).toContain('未绑定（导入后可在对象编辑中绑定）')
    expect(wrapper.text()).toContain('未声明 physical_source')

    await wrapper.get('[data-testid="ontology-modeling-apply"]').trigger('click')
    await flushPromises()

    expect(elMocks.boxConfirm.mock.calls[0]?.[0]).toContain('导入后需在对象编辑中绑定数据源')
  })
})
