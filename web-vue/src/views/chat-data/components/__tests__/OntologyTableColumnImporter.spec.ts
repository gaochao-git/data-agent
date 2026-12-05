import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const warningMock = vi.hoisted(() => vi.fn())
vi.mock('element-plus', () => ({ ElMessage: { warning: warningMock } }))

import OntologyTableColumnImporter from '../ontology/OntologyTableColumnImporter.vue'
import {
  compatibleOntologyValueTypeFromColumn,
  mergeTableColumnImports,
  ontologyValueTypeFromColumn,
  type TableColumnImportItem,
} from '../ontology/ontologyTableImport'
import type { OntologyPropertyItem, TableInfo } from '../../types'

const table: TableInfo = {
  table_name: 'customers',
  description: '',
  table_type: 'table',
  primary_keys: [['id']],
  columns: [
    { name: 'id', type: 'string', description: '' },
    { name: 'username', type: 'varchar(128)', description: '' },
    { name: 'email', type: 'string', description: '' },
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

const mountImporter = (
  props: {
    properties?: OntologyPropertyItem[]
    mappings?: Record<string, string>
    frozenNames?: string[]
  } = {},
) =>
  mount(OntologyTableColumnImporter, {
    props: {
      table,
      properties: props.properties || [],
      mappings: props.mappings || {},
      frozenNames: props.frozenNames || [],
    },
    global: {
      stubs: {
        'el-button': {
          props: ['disabled'],
          emits: ['click'],
          template:
            '<button type="button" :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
        },
        'el-input': {
          props: ['modelValue', 'disabled', 'size'],
          emits: ['update:modelValue'],
          template:
            '<input :value="modelValue ?? \'\'" :disabled="disabled" @input="$emit(\'update:modelValue\', $event.target.value)" />',
        },
        'el-select': {
          props: ['modelValue', 'size'],
          emits: ['update:modelValue', 'change'],
          template:
            "<select :value=\"modelValue ?? ''\" @change=\"$emit('update:modelValue', $event.target.value); $emit('change', $event.target.value)\"><slot /></select>",
        },
        'el-option': {
          props: ['label', 'value'],
          template: '<option :value="value">{{ label }}</option>',
        },
        'el-tag': {
          template: '<span><slot /></span>',
        },
      },
    },
  })

describe('OntologyTableColumnImporter', () => {
  beforeEach(() => warningMock.mockClear())

  it('renders every physical column and defaults unmapped columns to selected', () => {
    const wrapper = mountImporter({
      properties: [property('id', { is_identifier: true, is_title: true })],
      mappings: { id: 'id' },
    })

    expect(wrapper.findAll('[data-testid="ontology-import-row"]')).toHaveLength(3)
    const checkboxes = wrapper.findAll('[data-testid="ontology-import-select"]')
    expect((checkboxes[0]!.element as HTMLInputElement).checked).toBe(false)
    expect((checkboxes[1]!.element as HTMLInputElement).checked).toBe(true)
    expect((checkboxes[2]!.element as HTMLInputElement).checked).toBe(true)
    expect(wrapper.text()).toContain('已映射 1 列')
  })

  it('applies only selected columns and maps properties directly to physical columns', async () => {
    const wrapper = mountImporter()
    const rows = wrapper.findAll('[data-testid="ontology-import-row"]')
    await rows[1]!.get('[data-testid="ontology-import-select"]').setValue(false)
    await rows[2]!.get('[data-testid="ontology-import-property-name"]').setValue('email_address')

    const applyButton = wrapper.findAll('button').find((button) => button.text().includes('导入选中'))
    await applyButton!.trigger('click')

    const emitted = wrapper.emitted('apply')?.[0]?.[0] as TableColumnImportItem[]
    expect(emitted).toHaveLength(2)
    expect(emitted.map((item) => item.column_name)).toEqual(['id', 'email'])
    expect(emitted[1]!.property.property_name).toBe('email_address')
  })

  it('does not allow a frozen property to be selected for overwrite', () => {
    const wrapper = mountImporter({
      properties: [property('id', { is_identifier: true })],
      mappings: { id: 'id' },
      frozenNames: ['id'],
    })

    const checkbox = wrapper.findAll('[data-testid="ontology-import-select"]')[0]!
    expect((checkbox.element as HTMLInputElement).disabled).toBe(true)
  })
})

describe('physical table column import merge', () => {
  it('maps database types to ontology types', () => {
    expect(ontologyValueTypeFromColumn('varchar(128)')).toBe('String')
    expect(ontologyValueTypeFromColumn('BIGINT')).toBe('Integer')
    expect(ontologyValueTypeFromColumn('decimal(18,2)')).toBe('Decimal')
    expect(ontologyValueTypeFromColumn('timestamp')).toBe('DateTime')
    expect(ontologyValueTypeFromColumn('unknown')).toBe('String')
    expect(compatibleOntologyValueTypeFromColumn('unknown')).toBe('')
  })

  it('adds selected columns as properties and removes the untouched blank row', () => {
    const blank = property('', { is_identifier: true, is_title: true })
    const result = mergeTableColumnImports(
      [blank],
      {},
      [
        {
          column_name: 'customer_id',
          original_property_name: '',
          property: property('customer_id', { is_identifier: true, is_title: true }),
        },
      ],
      [],
    )

    expect(result.addedCount).toBe(1)
    expect(result.properties.map((item) => item.property_name)).toEqual(['customer_id'])
    expect(result.mappings).toEqual({ customer_id: 'customer_id' })
  })

  it('renames an existing property and moves its physical column mapping', () => {
    const existing = property('email')
    const result = mergeTableColumnImports(
      [existing],
      { email: 'email' },
      [
        {
          column_name: 'email',
          original_property_name: 'email',
          property: { ...existing, property_name: 'contact_email', display_name: '联系邮箱' },
        },
      ],
      [],
    )

    expect(result.updatedCount).toBe(1)
    expect(result.properties[0]!.property_name).toBe('contact_email')
    expect(result.mappings).toEqual({ contact_email: 'email' })
  })
})
