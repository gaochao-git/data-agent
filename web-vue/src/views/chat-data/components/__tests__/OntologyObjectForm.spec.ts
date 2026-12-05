import { flushPromises, mount } from '@vue/test-utils'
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

const mountForm = async (objectTypeName = '') => {
  const wrapper = mount(OntologyObjectForm, {
    props: {
      visible: false,
      objectTypeName,
      ontologies: [],
      occupiedSourceTables: {},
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
        write_mode: 'read_only',
        ontology_id: null,
        deprecation_reason: '',
        deprecated_until: '',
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
})
