import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const warningMock = vi.hoisted(() => vi.fn())
vi.mock('element-plus', () => ({ ElMessage: { warning: warningMock } }))

import OntologyPropertyColumnMapper from '../ontology/OntologyPropertyColumnMapper.vue'
import type { OntologyPropertyItem, TableInfo } from '../../types'

const table: TableInfo = {
  table_name: 'customers',
  description: '',
  table_type: 'table',
  primary_keys: [['id']],
  columns: [
    { name: 'id', type: 'string', description: '' },
    { name: 'username', type: 'varchar(128)', description: '' },
    { name: 'created_at', type: 'timestamp', description: '' },
  ],
}

const property = (
  name: string,
  overrides: Partial<OntologyPropertyItem> = {},
): OntologyPropertyItem => ({
  property_name: name,
  display_name: name,
  description: '',
  value_type: 'String',
  enum_ref: '',
  render_hints: {},
  is_identifier: false,
  is_title: false,
  ...overrides,
})

const mountMapper = (
  props: {
    properties?: OntologyPropertyItem[]
    mappings?: Record<string, string>
  } = {},
) =>
  mount(OntologyPropertyColumnMapper, {
    props: {
      table,
      properties: props.properties || [],
      mappings: props.mappings || {},
    },
    global: {
      stubs: {
        'el-button': {
          props: ['disabled'],
          emits: ['click'],
          template:
            '<button type="button" :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
        },
        'el-select': {
          props: ['modelValue', 'clearable', 'filterable', 'placeholder'],
          emits: ['update:modelValue'],
          template:
            '<select :value="modelValue ?? \'\'" @change="$emit(\'update:modelValue\', $event.target.value)"><slot /></select>',
        },
        'el-option': {
          props: ['label', 'value'],
          template: '<option :value="value">{{ label }}</option>',
        },
      },
    },
  })

describe('OntologyPropertyColumnMapper', () => {
  beforeEach(() => warningMock.mockClear())

  it('以属性为行，不按物理列生成行', () => {
    const wrapper = mountMapper({ properties: [property('id'), property('username')] })

    const rows = wrapper.findAll('[data-testid="ontology-mapping-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('id')
    expect(rows[1]!.text()).toContain('username')
    expect(wrapper.text()).toContain('共 2 个属性')
  })

  it('派生属性与空属性名不参与映射', () => {
    const wrapper = mountMapper({
      properties: [
        property('id'),
        property('full_name', { derivation: { kind: 'expression', expression: 'id' } }),
        property(''),
      ],
    })

    expect(wrapper.findAll('[data-testid="ontology-mapping-row"]')).toHaveLength(1)
  })

  it('应用时只回传已选择的属性映射', async () => {
    const wrapper = mountMapper({
      properties: [property('id'), property('username')],
      mappings: { id: 'id' },
    })

    const selects = wrapper.findAll('[data-testid="ontology-mapping-select"]')
    await selects[1]!.setValue('username')

    const applyButton = wrapper.findAll('button').find((button) => button.text().includes('应用映射'))
    await applyButton!.trigger('click')

    expect(wrapper.emitted('apply')?.[0]?.[0]).toEqual({ id: 'id', username: 'username' })
  })

  it('同一物理列不能重复映射到两个属性', async () => {
    const wrapper = mountMapper({ properties: [property('id'), property('username')] })

    const selects = wrapper.findAll('[data-testid="ontology-mapping-select"]')
    await selects[0]!.setValue('id')
    await selects[1]!.setValue('id')

    const applyButton = wrapper.findAll('button').find((button) => button.text().includes('应用映射'))
    await applyButton!.trigger('click')

    expect(warningMock).toHaveBeenCalledWith(expect.stringContaining('不能重复映射'))
    expect(wrapper.emitted('apply')).toBeUndefined()
  })

  it('属性类型与物理列类型不兼容时拒绝应用', async () => {
    const wrapper = mountMapper({ properties: [property('created_at', { value_type: 'Integer' })] })

    await wrapper.get('[data-testid="ontology-mapping-select"]').setValue('created_at')

    const applyButton = wrapper.findAll('button').find((button) => button.text().includes('应用映射'))
    await applyButton!.trigger('click')

    expect(warningMock).toHaveBeenCalledWith(expect.stringContaining('不兼容'))
    expect(wrapper.emitted('apply')).toBeUndefined()
  })
})
