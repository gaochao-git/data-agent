import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMocks = vi.hoisted(() => ({
  getAdminDatasources: vi.fn(),
  getAdminDatasourceTables: vi.fn(),
  getAdminOntologyObjectType: vi.fn(),
  setAdminOntologySourceBinding: vi.fn(),
  upsertAdminOntologyObjectType: vi.fn(),
}))

vi.mock('../../api', () => apiMocks)
vi.mock('element-plus', () => ({
  ElMessage: {
    error: vi.fn(),
    success: vi.fn(),
    warning: vi.fn(),
  },
  ElMessageBox: { confirm: vi.fn() },
}))

import OntologyObjectForm from '../ontology/OntologyObjectForm.vue'
import type { OntologyItem } from '../../types'
import { ElMessage } from 'element-plus'

const group = (id: string, table: string, members: string[]) => ({
  id,
  group_name: `group_${id}`,
  ds_description: '',
  ds_tables: [
    {
      table_name: table,
      description: '',
      table_type: 'table' as const,
      columns: [{ name: 'id', type: 'string', description: '' }],
    },
  ],
  member_datasource_ids: members,
})

const mountForm = async (
  objectTypeName = '',
  options: {
    objectTypeOntologyId?: number | null
    defaultOntologyId?: number | null
    ontologies?: OntologyItem[]
    occupiedSourceTables?: Record<string, string>
    ontologyDatasourceGroups?: Record<string, string[]>
    inline?: boolean
  } = {},
) => {
  const wrapper = mount(OntologyObjectForm, {
    props: {
      visible: false,
      objectTypeName,
      objectTypeOntologyId: options.objectTypeOntologyId ?? null,
      defaultOntologyId: options.defaultOntologyId ?? null,
      ontologies: options.ontologies ?? [],
      occupiedSourceTables: options.occupiedSourceTables ?? {},
      ontologyDatasourceGroups: options.ontologyDatasourceGroups ?? {},
      inline: options.inline ?? false,
    },
    global: {
      directives: { loading: {} },
      stubs: {
        OntologyPropertyEditor: true,
        OntologyTableColumnImporter: true,
        'el-tag': true,
        'el-dialog': {
          props: ['modelValue'],
          emits: ['update:modelValue'],
          template:
            '<div v-if="modelValue"><slot name="header" /><slot /><slot name="footer" /></div>',
        },
        'el-button': {
          props: ['disabled', 'loading'],
          emits: ['click'],
          template:
            '<button type="button" :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
        },
        'el-input': {
          props: ['modelValue', 'size'],
          emits: ['update:modelValue'],
          template:
            '<input :value="modelValue ?? \'\'" @input="$emit(\'update:modelValue\', $event.target.value)" />',
        },
        'el-select': {
          props: ['modelValue', 'disabled', 'loading', 'size'],
          emits: ['update:modelValue', 'change'],
          template:
            '<select :value="modelValue ?? \'\'" :disabled="disabled" @change="$emit(\'update:modelValue\', $event.target.value); $emit(\'change\', $event.target.value)"><slot /></select>',
        },
        'el-option': {
          props: ['label', 'value', 'disabled'],
          template: '<option :value="value" :disabled="disabled">{{ label }}</option>',
        },
      },
    },
  })
  await wrapper.setProps({ visible: true })
  await flushPromises()
  return wrapper
}

describe('OntologyObjectForm 数据源组与物理表联动', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.getAdminDatasources.mockResolvedValue({
      status: 'success',
      data: {
        datasources: [
          group('group_1', 'orders_group_1', ['member_1', 'member_2']),
          group('group_2', 'orders_group_2', ['member_3']),
        ],
      },
    })
    apiMocks.getAdminDatasourceTables.mockImplementation(async (id: string) => ({
      status: 'success',
      data: {
        datasource_id: id,
        tables: [group(id, `orders_${id}`, []).ds_tables[0]],
      },
    }))
  })

  it('loads lightweight groups and fetches table candidates per selected group', async () => {
    const wrapper = await mountForm()

    expect(apiMocks.getAdminDatasources).toHaveBeenCalledWith({ include_tables: false })
    expect(wrapper.get('[data-testid="ontology-datasource-group"]').text()).toContain(
      'group_group_1 · 2 机构',
    )
    expect(wrapper.get('[data-testid="ontology-source-table"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-testid="ontology-datasource-group"]').setValue('group_1')
    await flushPromises()
    expect(apiMocks.getAdminDatasourceTables).toHaveBeenCalledWith('group_1')
    expect(wrapper.get('[data-testid="ontology-source-table"]').text()).toContain('orders_group_1')
    expect(wrapper.get('[data-testid="ontology-source-table"]').text()).not.toContain('orders_group_2')

    await wrapper.get('[data-testid="ontology-datasource-group"]').setValue('group_2')
    await flushPromises()
    expect(apiMocks.getAdminDatasourceTables).toHaveBeenCalledWith('group_2')
    expect(wrapper.get('[data-testid="ontology-source-table"]').text()).toContain('orders_group_2')
  })

  it('edits an existing physical table binding without a separate source lookup', async () => {
    apiMocks.getAdminOntologyObjectType.mockResolvedValue({
      status: 'success',
      data: {
        object_type_name: 'Order',
        display_name: '订单',
        description: '',
        status: 'draft',
        ontology_id: null,
        successor_object_type_name: '',
        properties: [
          {
            property_name: 'id',
            display_name: 'ID',
            description: '',
            value_type: 'String',
            enum_ref: '',
            render_hints: {},
            is_identifier: true,
            is_title: true,
          },
        ],
        source_binding: {
          datasource_group_id: 'group_2',
          physical_table: 'orders_group_2',
          source_kind: 'table',
          column_types: { id: 'string' },
          column_mappings: { id: 'id' },
        },
      },
    })

    const wrapper = await mountForm('Order')

    expect(
      (wrapper.get('[data-testid="ontology-datasource-group"]').element as HTMLSelectElement).value,
    ).toBe('group_2')
    expect(
      (wrapper.get('[data-testid="ontology-source-table"]').element as HTMLSelectElement).value,
    ).toBe('orders_group_2')
    expect(wrapper.get('[data-testid="ontology-source-table"]').text()).toContain('orders_group_2')
    expect(apiMocks.getAdminDatasourceTables).toHaveBeenCalledWith('group_2')
  })

  it('编辑态按（对象名, 本体）取详情，标题带本体名区分跨本体同名对象', async () => {
    apiMocks.getAdminOntologyObjectType.mockResolvedValue({
      status: 'success',
      data: {
        object_type_name: 'customer',
        display_name: '客户',
        description: '',
        status: 'draft',
        ontology_id: 19,
        successor_object_type_name: '',
        properties: [
          {
            property_name: 'customer_id',
            display_name: '客户ID',
            description: '',
            value_type: 'String',
            enum_ref: '',
            render_hints: {},
            is_identifier: true,
            is_title: true,
          },
        ],
        source_binding: null,
      },
    })

    const wrapper = await mountForm('customer', {
      objectTypeOntologyId: 19,
      ontologies: [
        { id: 19, ontology_name: 'reserve_fund', display_name: '备付金本体', description: '' },
      ],
    })

    expect(apiMocks.getAdminOntologyObjectType).toHaveBeenCalledWith('customer', 19)
    expect(wrapper.text()).toContain('编辑对象类型：customer · 备付金本体')
    // 新导入对象没有绑定，不应凭空回填其他同名对象的数据源组
    expect(
      (wrapper.get('[data-testid="ontology-datasource-group"]').element as HTMLSelectElement).value,
    ).toBe('')
  })

  it('选择物理表后不自动填列映射，逐个显式选择后无需再点应用映射也能保存', async () => {
    apiMocks.getAdminOntologyObjectType.mockResolvedValue({
      status: 'success',
      data: {
        object_type_name: 'Order',
        display_name: '订单',
        description: '',
        status: 'draft',
        ontology_id: 19,
        successor_object_type_name: '',
        properties: [
          {
            property_name: 'id',
            display_name: 'ID',
            description: '',
            value_type: 'String',
            enum_ref: '',
            render_hints: {},
            is_identifier: true,
            is_title: true,
          },
        ],
        source_binding: null,
      },
    })

    const wrapper = await mountForm('Order', { objectTypeOntologyId: 19 })
    await wrapper.get('[data-testid="ontology-datasource-group"]').setValue('group_1')
    await flushPromises()
    await wrapper.get('[data-testid="ontology-source-table"]').setValue('orders_group_1')
    await flushPromises()

    const saveButton = wrapper.findAll('button').find((button) => button.text().includes('保存'))
    await saveButton!.trigger('click')
    await flushPromises()

    expect(ElMessage.warning).toHaveBeenCalledWith(expect.stringContaining('映射列'))
    expect(apiMocks.upsertAdminOntologyObjectType).not.toHaveBeenCalled()
    expect(apiMocks.setAdminOntologySourceBinding).not.toHaveBeenCalled()

    vi.mocked(ElMessage.warning).mockClear()
    apiMocks.upsertAdminOntologyObjectType.mockResolvedValue({ status: 'success', data: {} })
    apiMocks.setAdminOntologySourceBinding.mockResolvedValue({ status: 'success', data: {} })
    await wrapper.get('[data-testid="ontology-mapping-select"]').setValue('id')
    await saveButton!.trigger('click')
    await flushPromises()

    expect(ElMessage.warning).not.toHaveBeenCalled()
    expect(apiMocks.setAdminOntologySourceBinding).toHaveBeenCalledWith(
      'Order',
      expect.objectContaining({ column_mappings: { id: 'id' }, ontology_id: 19 }),
    )
  })

  it('同一本体已有数据源组时锁定到该组', async () => {
    const wrapper = await mountForm('', {
      defaultOntologyId: 19,
      ontologyDatasourceGroups: { '19': ['group_1'] },
    })
    await flushPromises()

    const groupSelect = wrapper.get('[data-testid="ontology-datasource-group"]')
    expect((groupSelect.element as HTMLSelectElement).value).toBe('group_1')
    expect(groupSelect.findAll('option').map((option) => option.attributes('value'))).toEqual(['group_1'])
    expect(wrapper.text()).toContain('当前本体限定数据源组')
  })

  it('物理表占用按本体隔离：其他本体绑过的表在本体内仍可选', async () => {
    const wrapper = await mountForm('', {
      defaultOntologyId: 19,
      occupiedSourceTables: {
        '20::group_1::orders_group_1': 'Order',
      },
    })
    await wrapper.get('[data-testid="ontology-datasource-group"]').setValue('group_1')
    await flushPromises()

    const otherOntologyTable = wrapper
      .findAll('[data-testid="ontology-source-table"] option')
      .find((option) => option.text().includes('orders_group_1'))
    expect(otherOntologyTable?.attributes('disabled')).toBeUndefined()

    const sameOntologyWrapper = await mountForm('', {
      defaultOntologyId: 19,
      occupiedSourceTables: {
        '19::group_1::orders_group_1': 'Order',
      },
    })
    await sameOntologyWrapper.get('[data-testid="ontology-datasource-group"]').setValue('group_1')
    await flushPromises()
    const sameOntologyTable = sameOntologyWrapper
      .findAll('[data-testid="ontology-source-table"] option')
      .find((option) => option.text().includes('orders_group_1'))
    expect(sameOntologyTable?.attributes('disabled')).toBeDefined()
  })

  it('inline 模式下在右侧表单容器内渲染，不通过弹窗承载', async () => {
    const wrapper = await mountForm('', { inline: true })

    expect(wrapper.find('[data-testid="ontology-inline-form"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ontology-datasource-group"]').exists()).toBe(true)
  })

  it('应用映射时把源表列备注回填到空的属性描述，不覆盖已有描述', async () => {
    const props = [
      {
        property_name: 'amount',
        display_name: '消费金额',
        description: '',
        value_type: 'String',
        enum_ref: '',
        render_hints: {},
        is_identifier: false,
        is_title: false,
      },
      {
        property_name: 'people_id',
        display_name: '人员ID',
        description: '手工描述',
        value_type: 'Integer',
        enum_ref: '',
        render_hints: {},
        is_identifier: true,
        is_title: true,
      },
      {
        property_name: 'happen_date',
        display_name: '就诊日期',
        description: '',
        value_type: 'Date',
        enum_ref: '',
        render_hints: {},
        is_identifier: false,
        is_title: false,
      },
    ]
    apiMocks.getAdminOntologyObjectType.mockResolvedValue({
      status: 'success',
      data: {
        object_type_name: 'Order',
        display_name: '订单',
        description: '',
        status: 'draft',
        ontology_id: 19,
        successor_object_type_name: '',
        properties: props,
        source_binding: null,
      },
    })
    apiMocks.getAdminDatasourceTables.mockResolvedValue({
      status: 'success',
      data: {
        datasource_id: 'group_1',
        tables: [
          {
            table_name: 'orders_group_1',
            description: '',
            table_type: 'table',
            columns: [
              { name: 'amount', type: 'varchar(100)', description: '消费金额' },
              { name: 'people_id', type: 'bigint', description: '源表人员备注' },
              { name: 'happen_date', type: 'date', description: 'happen_date' },
            ],
          },
        ],
      },
    })

    const wrapper = await mountForm('Order', { objectTypeOntologyId: 19 })
    await wrapper.get('[data-testid="ontology-datasource-group"]').setValue('group_1')
    await flushPromises()
    await wrapper.get('[data-testid="ontology-source-table"]').setValue('orders_group_1')
    await flushPromises()

    const mappingRows = wrapper.findAll('[data-testid="ontology-mapping-row"]')
    expect(mappingRows).toHaveLength(3)
    await mappingRows[0]!.get('[data-testid="ontology-mapping-select"]').setValue('amount')
    await mappingRows[1]!.get('[data-testid="ontology-mapping-select"]').setValue('people_id')
    await mappingRows[2]!.get('[data-testid="ontology-mapping-select"]').setValue('happen_date')
    await wrapper.get('[data-testid="ontology-mapping-apply"]').trigger('click')
    await nextTick()

    const propertyRows = (
      wrapper.vm as unknown as { propertyRows: Array<{ property_name: string; description: string }> }
    ).propertyRows
    expect(propertyRows.find((row) => row.property_name === 'amount')?.description).toBe('消费金额')
    expect(propertyRows.find((row) => row.property_name === 'people_id')?.description).toBe('手工描述')
    // 数据源无 comment 时接口用列名兜底，不应把列名灌入描述。
    expect(propertyRows.find((row) => row.property_name === 'happen_date')?.description).toBe('')
    expect(ElMessage.success).toHaveBeenCalledWith(expect.stringContaining('回填 1 个属性描述'))
  })
})
