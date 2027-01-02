import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMocks = vi.hoisted(() => ({
  changeAdminOntologyRelationTypeStatus: vi.fn(),
  deleteAdminOntologyRelationType: vi.fn(),
  getAdminOntologyObjectType: vi.fn(),
  upsertAdminOntologyRelationType: vi.fn(),
}))

vi.mock('../../api', () => apiMocks)
vi.mock('element-plus', () => ({
  ElMessage: {
    error: vi.fn(),
    success: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
  },
  ElMessageBox: { confirm: vi.fn() },
}))

import OntologyRelationForm from '../ontology/OntologyRelationForm.vue'
import type {
  OntologyObjectTypeItem,
  OntologyPropertyItem,
  OntologyRelationTypeItem,
} from '../../types'

const objectType = (
  objectTypeName: string,
  displayName: string,
  ontologyId = 1,
): OntologyObjectTypeItem => ({
  object_type_name: objectTypeName,
  display_name: displayName,
  description: '',
  status: 'certified',
  ontology_id: ontologyId,
  successor_object_type_name: '',
})

const relationType = (
  relationTypeName: string,
  from: string,
  to: string,
  ontologyId = 1,
): OntologyRelationTypeItem => ({
  relation_type_name: relationTypeName,
  ontology_id: ontologyId,
  from_object_type_name: from,
  to_object_type_name: to,
  from_columns: ['id'],
  to_columns: ['id'],
  multiplicity: 'many_to_one',
  from_display_name: '',
  to_display_name: '',
  from_verbalize: '',
  to_verbalize: '',
  description: '',
  status: 'certified',
})

const property = (
  name: string,
  displayName: string,
  identifier = false,
  description = '',
): OntologyPropertyItem => ({
  property_name: name,
  display_name: displayName,
  description,
  value_type: 'String',
  enum_ref: '',
  render_hints: {},
  is_identifier: identifier,
  is_title: false,
})

const objectTypes = [
  objectType('sales_order', '订单'),
  objectType('order_item', '订单明细'),
  objectType('product', '产品'),
]
const relationTypes = [
  relationType('order_item_belongs_to_order', 'order_item', 'sales_order'),
  relationType('order_item_references_product', 'order_item', 'product'),
  relationType('other_ontology_link', 'order_item', 'product', 99),
]

const mountForm = (
  overrides: {
    object_types?: OntologyObjectTypeItem[]
    relation_types?: OntologyRelationTypeItem[]
  } = {}
) =>
  mount(OntologyRelationForm, {
    props: {
      object_types: overrides.object_types ?? objectTypes,
      relation_types: overrides.relation_types ?? relationTypes,
      inline: true,
    },
    global: {
      stubs: {
        'el-dialog': {
          props: ['modelValue'],
          emits: ['update:modelValue'],
          template: '<div v-if="modelValue"><slot /></div>',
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
        'el-radio-group': {
          props: ['modelValue'],
          emits: ['update:modelValue'],
          template: '<div><slot /></div>',
        },
        'el-radio-button': {
          props: ['value'],
          template: '<button type="button"><slot /></button>',
        },
        'el-tag': true,
      },
    },
  })

describe('OntologyRelationForm Backing object UI', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.getAdminOntologyObjectType.mockImplementation(async (name: string) => ({
      status: 'success',
      data: {
        object_type_name: name,
        display_name: name,
        description: '',
        status: 'certified',
        ontology_id: 1,
        successor_object_type_name: '',
        properties:
          name === 'order_item'
            ? [
                property('item_id', '明细ID', true),
                property('quantity', '购买数量', false, '购买的商品数量'),
                property('unit_price', '单价', false, '成交单价'),
              ]
            : [],
      },
    }))
    apiMocks.upsertAdminOntologyRelationType.mockResolvedValue({ status: 'success' })
  })

  it('先在方式选择页选择 Foreign key，再进入原有 Foreign key 表单', async () => {
    const wrapper = mountForm()
    await (wrapper.vm as unknown as { openCreate: (prefill: string, ontologyId: number) => void }).openCreate('', 1)
    await nextTick()

    expect(wrapper.find('[data-testid="relation-kind-chooser"]').exists()).toBe(true)

    await wrapper.get('[data-testid="choose-foreign-key"]').trigger('click')
    expect(wrapper.find('[data-testid="relation-kind-chooser"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="backing-object-flow"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('关系类型 API 名（创建后不可改）')
    expect(wrapper.find('[data-testid="fk-back-to-kind"]').exists()).toBe(true)

    await wrapper.get('[data-testid="fk-back-to-kind"]').trigger('click')
    expect(wrapper.find('[data-testid="relation-kind-chooser"]').exists()).toBe(true)
  })

  it('Backing object 显示真实对象支撑属性，并使用已建关系类型作为前置关联', async () => {
    const wrapper = mountForm()
    await (wrapper.vm as unknown as { openCreate: (prefill: string, ontologyId: number) => void }).openCreate('', 1)
    await nextTick()

    await wrapper.get('[data-testid="choose-backing-object"]').trigger('click')
    expect(wrapper.find('[data-testid="backing-object-flow"]').exists()).toBe(true)

    const nextButton = () => wrapper.get('[data-testid="backing-next"]')
    expect(nextButton().attributes('disabled')).toBeDefined()

    await wrapper.get('[data-testid="backing-left-select"]').setValue('sales_order')
    await wrapper.get('[data-testid="backing-middle-select"]').setValue('order_item')
    await flushPromises()
    await wrapper.get('[data-testid="backing-right-select"]').setValue('product')
    await flushPromises()

    expect(apiMocks.getAdminOntologyObjectType).toHaveBeenCalledWith('order_item', 1)
    expect(wrapper.get('[data-testid="backing-properties"]').text()).toContain('购买数量')
    expect(wrapper.get('[data-testid="backing-properties"]').text()).toContain('unit_price')
    expect(wrapper.get('[data-testid="backing-properties"]').text()).toContain('购买的商品数量')

    const leftOptionValues = wrapper
      .get('[data-testid="backing-left-link-select"]')
      .findAll('option')
      .map(option => option.attributes('value'))
    const rightOptionValues = wrapper
      .get('[data-testid="backing-right-link-select"]')
      .findAll('option')
      .map(option => option.attributes('value'))
    expect(leftOptionValues).toEqual(['order_item_belongs_to_order'])
    expect(rightOptionValues).toEqual(['order_item_references_product'])
    expect((wrapper.get('[data-testid="backing-left-link-select"]').element as HTMLSelectElement).value)
      .toBe('order_item_belongs_to_order')
    expect((wrapper.get('[data-testid="backing-right-link-select"]').element as HTMLSelectElement).value)
      .toBe('order_item_references_product')
    expect(nextButton().attributes('disabled')).toBeUndefined()

    await nextButton().trigger('click')
    expect(wrapper.find('[data-testid="backing-name-error"]').text()).toContain('请填写关系类型 API 名')
    expect(nextButton().attributes('disabled')).toBeDefined()

    await wrapper.get('[data-testid="backing-api-name"]').setValue('order_products')
    expect(nextButton().attributes('disabled')).toBeUndefined()
    await nextButton().trigger('click')

    expect(wrapper.text()).not.toContain('暂不支持保存')
    expect(wrapper.text()).toContain('Backing object')
    expect(wrapper.text()).toContain('成交单价')

    await wrapper.get('[data-testid="backing-save"]').trigger('click')
    await flushPromises()
    expect(apiMocks.upsertAdminOntologyRelationType).toHaveBeenCalledWith(
      'order_products',
      expect.objectContaining({
        ontology_id: 1,
        relation_kind: 'backing_object',
        from_object_type_name: 'sales_order',
        to_object_type_name: 'product',
        backing_object_type_name: 'order_item',
        left_to_backing_link_type_name: 'order_item_belongs_to_order',
        backing_to_right_link_type_name: 'order_item_references_product',
        multiplicity: 'many_to_many',
        from_columns: [],
        to_columns: [],
        allow_overwrite: false,
      }),
    )
  })

  it('Backing object 可回显并编辑已有配置', async () => {
    const backingRelation: OntologyRelationTypeItem = {
      ...relationType('order_products', 'sales_order', 'product'),
      relation_kind: 'backing_object',
      multiplicity: 'many_to_many',
      from_columns: [],
      to_columns: [],
      backing_object_type_name: 'order_item',
      left_to_backing_link_type_name: 'order_item_belongs_to_order',
      backing_to_right_link_type_name: 'order_item_references_product',
      description: '旧描述',
    }
    const wrapper = mountForm({ relation_types: [...relationTypes, backingRelation] })
    await (wrapper.vm as unknown as { openEdit: (row: OntologyRelationTypeItem) => void }).openEdit(
      backingRelation
    )
    await nextTick()
    await flushPromises()

    expect(wrapper.find('[data-testid="backing-object-flow"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('编辑 Backing object 关系')
    expect((wrapper.get('[data-testid="backing-left-link-select"]').element as HTMLSelectElement).value).toBe(
      'order_item_belongs_to_order'
    )

    const vm = wrapper.vm as unknown as {
      backingForm: { description: string }
      saveBackingRelation: () => Promise<void>
    }
    vm.backingForm.description = '新描述'
    await wrapper.get('[data-testid="backing-next"]').trigger('click')
    expect((wrapper.get('[data-testid="backing-api-name"]').element as HTMLInputElement).disabled).toBe(true)
    expect(wrapper.find('[data-testid="backing-name-error"]').exists()).toBe(false)
    await wrapper.get('[data-testid="backing-next"]').trigger('click')
    await wrapper.get('[data-testid="backing-save"]').trigger('click')
    await flushPromises()

    expect(apiMocks.upsertAdminOntologyRelationType).toHaveBeenCalledWith(
      'order_products',
      expect.objectContaining({
        relation_kind: 'backing_object',
        from_object_type_name: 'sales_order',
        to_object_type_name: 'product',
        backing_object_type_name: 'order_item',
        description: '新描述',
        allow_overwrite: true,
        confirm_destructive: false,
      }),
    )
  })

  it('Backing object 返回选择方式后，Foreign key 仍可调用原有保存接口', async () => {
    const wrapper = mountForm()
    await (wrapper.vm as unknown as { openCreate: (prefill: string, ontologyId: number) => void }).openCreate('', 1)
    await nextTick()
    await wrapper.get('[data-testid="choose-foreign-key"]').trigger('click')

    const vm = wrapper.vm as unknown as {
      formName: string
      formFromObject: string
      formToObject: string
      formFromColumns: string[]
      formToColumns: string[]
      formFromDisplayName: string
      formToDisplayName: string
      saveRelation: () => Promise<void>
    }
    vm.formName = 'order_customer_link'
    vm.formFromObject = 'sales_order'
    vm.formToObject = 'product'
    vm.formFromColumns = ['user_id']
    vm.formToColumns = ['product_id']
    vm.formFromDisplayName = '下单客户'
    vm.formToDisplayName = '名下订单'
    await nextTick()
    await vm.saveRelation()
    await flushPromises()

    expect(apiMocks.upsertAdminOntologyRelationType).toHaveBeenCalledTimes(1)
    expect(apiMocks.upsertAdminOntologyRelationType).toHaveBeenCalledWith(
      'order_customer_link',
      expect.objectContaining({
        ontology_id: 1,
        from_object_type_name: 'sales_order',
        to_object_type_name: 'product',
        multiplicity: 'many_to_one',
        from_columns: ['user_id'],
        to_columns: ['product_id'],
        from_display_name: '下单客户',
        to_display_name: '名下订单',
      }),
    )
  })
})

describe('OntologyRelationForm 编辑态锁定关系实现方式', () => {
  it('编辑 backing 关系时调用方式切换与返回选择页均被忽略', async () => {
    const backingRelation: OntologyRelationTypeItem = {
      ...relationType('order_products', 'sales_order', 'product'),
      relation_kind: 'backing_object',
      multiplicity: 'many_to_many',
      from_columns: [],
      to_columns: [],
      backing_object_type_name: 'order_item',
      left_to_backing_link_type_name: 'order_item_belongs_to_order',
      backing_to_right_link_type_name: 'order_item_references_product',
    }
    const wrapper = mountForm({ relation_types: [...relationTypes, backingRelation] })
    await (wrapper.vm as unknown as { openEdit: (row: OntologyRelationTypeItem) => void }).openEdit(backingRelation)
    await nextTick()

    const vm = wrapper.vm as unknown as {
      selectRelationKind: (kind: 'foreign_key' | 'backing_object') => void
      backToRelationKindChoice: () => void
      relationCreationKind: string | null
    }
    vm.selectRelationKind('foreign_key')
    vm.backToRelationKindChoice()
    await nextTick()

    expect(vm.relationCreationKind).toBe('backing_object')
    expect(wrapper.find('[data-testid="backing-object-flow"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="relation-kind-chooser"]').exists()).toBe(false)
  })
})
