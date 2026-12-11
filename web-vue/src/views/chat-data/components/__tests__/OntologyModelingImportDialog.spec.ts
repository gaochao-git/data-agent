import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMocks = vi.hoisted(() => ({
  previewAdminOntologyModeling: vi.fn(),
  applyAdminOntologyModeling: vi.fn(),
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
const content = [
  'format: chatdata.ontology-modeling',
  'schema_version: 1',
  `datasource_group_name: ${groupName}`,
  'ontology:',
  '  ontology_name: ecommerce',
  '  display_name: 电商本体',
  'objects:',
  '  - import_mode: create',
  '    object_type_name: sales_order',
  '    physical_source:',
  '      source_type: mysql',
  '      database: fxcjg_ai',
  '      table: orders',
  'relations: []',
]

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

const fillContent = (wrapper: DialogWrapper) =>
  wrapper.get('[data-testid="ontology-modeling-content"]').setValue(content.join('\n'))

describe('OntologyModelingImportDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.previewAdminOntologyModeling.mockResolvedValue({
      status: 'success',
      data: previewData,
    })
    apiMocks.applyAdminOntologyModeling.mockResolvedValue({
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

  it('enables preview from the YAML datasource group without an extra selector', async () => {
    const wrapper = await mountDialog()
    await fillContent(wrapper)
    await flushPromises()

    expect(wrapper.get('[data-testid="ontology-modeling-preview"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).toContain('datasource_group_name')
  })

  it('previews and applies using the datasource group declared in YAML', async () => {
    const wrapper = await mountDialog()
    await fillContent(wrapper)
    await wrapper.get('[data-testid="ontology-modeling-preview"]').trigger('click')
    await flushPromises()

    expect(apiMocks.previewAdminOntologyModeling).toHaveBeenCalledWith(content.join('\n'), [])
    expect(wrapper.text()).toContain('校验通过')
    expect(wrapper.text()).toContain('fxcjg_ai.orders')
    expect(wrapper.text()).toContain('1 个')
    expect(wrapper.text()).toContain('order_belongs_to_customer')

    await wrapper.get('[data-testid="ontology-modeling-apply"]').trigger('click')
    await flushPromises()

    expect(apiMocks.applyAdminOntologyModeling).toHaveBeenCalledWith(
      content.join('\n'),
      previewData.digest,
      [],
    )
    expect(wrapper.emitted('imported')).toHaveLength(1)
    const visibleEvents = wrapper.emitted('update:visible') || []
    expect(visibleEvents[visibleEvents.length - 1]).toEqual([false])
  })

  it('invalidates a successful preview after the YAML changes', async () => {
    const wrapper = await mountDialog()
    await fillContent(wrapper)
    await wrapper.get('[data-testid="ontology-modeling-preview"]').trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="ontology-modeling-content"]').setValue(`${content.join('\n')}\n# changed`)
    await flushPromises()

    expect(wrapper.text()).toContain('文件内容已变化，请重新预览后再导入')
    expect(wrapper.get('[data-testid="ontology-modeling-apply"]').attributes('disabled')).toBeDefined()
  })

  it('collects the main file and referenced object files in one selection', async () => {
    const wrapper = await mountDialog()
    const mainText = [
      'format: chatdata.ontology-modeling',
      'schema_version: 1',
      `datasource_group_name: ${groupName}`,
      'ontology:',
      '  ontology_name: ecommerce',
      '  display_name: 电商本体',
      'objects:',
      '  - ref: objects/sales_order.yaml',
      'relations: []',
    ].join('\n')
    const objectText = [
      'format: chatdata.ontology-object',
      'schema_version: 1',
      'object:',
      '  import_mode: create',
      '  object_type_name: sales_order',
      '  display_name: 订单',
      '  physical_source:',
      '    source_type: mysql',
      '    database: fxcjg_ai',
      '    table: orders',
      '  identifier_properties: [id]',
      '  properties:',
      '    - property_name: id',
      '      value_type: String',
      '      physical_column: id',
    ].join('\n')
    const input = wrapper.get('[data-testid="ontology-modeling-file"]')
    Object.defineProperty(input.element, 'files', {
      value: [
        new File([mainText], 'main.yaml', { type: 'text/yaml' }),
        new File([objectText], 'sales_order.yaml', { type: 'text/yaml' }),
      ],
      configurable: true,
    })
    await input.trigger('change')
    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('1 个对象文件')
    })
    await wrapper.get('[data-testid="ontology-modeling-preview"]').trigger('click')
    await flushPromises()

    expect(apiMocks.previewAdminOntologyModeling).toHaveBeenCalledWith(mainText, [
      { path: 'sales_order.yaml', content: objectText },
    ])
  })
})
