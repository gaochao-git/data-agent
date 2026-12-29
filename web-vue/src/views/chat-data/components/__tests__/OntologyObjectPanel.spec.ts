import { flushPromises, shallowMount } from '@vue/test-utils'
import { defineComponent, h, nextTick } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMocks = vi.hoisted(() => ({
  getAdminOntologies: vi.fn(),
  getAdminOntologyObjectTypes: vi.fn(),
  getAdminOntologyRelationTypes: vi.fn(),
}))

const relationFormMocks = vi.hoisted(() => ({
  openCreate: vi.fn(),
  openEdit: vi.fn(),
}))

const clipboardMocks = vi.hoisted(() => ({
  copyTextToClipboard: vi.fn().mockResolvedValue(true),
}))

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...apiMocks,
}))

vi.mock('../../utils/clipboard', () => clipboardMocks)

vi.mock('element-plus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('element-plus')>()),
  ElMessage: {
    error: vi.fn(),
    success: vi.fn(),
    warning: vi.fn(),
  },
  ElMessageBox: { confirm: vi.fn() },
}))

import OntologyObjectPanel from '../ontology/OntologyObjectPanel.vue'

const treeStub = {
  name: 'ElTree',
  props: {
    data: { type: Array, default: () => [] },
    autoExpandParent: { type: Boolean, default: true },
    defaultExpandedKeys: { type: Array, default: () => [] },
  },
  emits: ['node-click', 'node-expand', 'node-collapse', 'node-drop', 'node-contextmenu'],
  template: `
    <div data-testid="ontology-tree">
      <template v-for="ontology in data[0]?.children || []" :key="ontology.row_key">
        <slot :data="ontology" />
      </template>
      {{ defaultExpandedKeys.join(",") }}
    </div>
  `,
}

const schemaGraphStub = {
  name: 'OntologySchemaGraph',
  props: {
    ontologyId: { type: Number, default: undefined },
    ontologyLabel: { type: String, default: '' },
  },
  emits: ['select', 'close'],
  template: `
    <div data-testid="inline-ontology-schema-graph">
      <button data-testid="close-ontology-graph" @click="$emit('close')">返回详情</button>
    </div>
  `,
}

const relationFormStub = defineComponent({
  name: 'OntologyRelationForm',
  props: {
    object_types: { type: Array, default: () => [] },
    inline: { type: Boolean, default: false },
    visible: { type: Boolean, default: false },
  },
  emits: ['update:visible', 'saved'],
  setup(_, { emit, expose }) {
    expose({
      openCreate: (fromObject: string, ontologyId: number | null) => {
        relationFormMocks.openCreate(fromObject, ontologyId)
        emit('update:visible', true)
      },
      openEdit: (row: unknown) => {
        relationFormMocks.openEdit(row)
        emit('update:visible', true)
      },
      openStatus: () => undefined,
      remove: async () => undefined,
    })
    return () => h('div', { 'data-testid': 'relation-form-stub' })
  },
})

const mountPanel = () =>
  shallowMount(OntologyObjectPanel, {
    global: {
      stubs: {
        'el-alert': true,
        'el-button': true,
        'el-collapse': true,
        'el-collapse-item': true,
        'el-dialog': true,
        'el-empty': true,
        'el-input': true,
        'el-option': true,
        'el-radio-button': true,
        'el-radio-group': true,
        'el-select': true,
        'el-table': true,
        'el-table-column': true,
        'el-tag': true,
        'el-tooltip': true,
        'el-tree': treeStub,
        OntologySchemaGraph: schemaGraphStub,
        OntologyRelationForm: relationFormStub,
      },
    },
  })

describe('OntologyObjectPanel 左树宽度', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.getAdminOntologies.mockResolvedValue({
      status: 'success',
      data: { ontologies: [] },
    })
    apiMocks.getAdminOntologyObjectTypes.mockResolvedValue({
      status: 'success',
      data: { object_types: [] },
    })
    apiMocks.getAdminOntologyRelationTypes.mockResolvedValue({
      status: 'success',
      data: { relation_types: [] },
    })
  })

  it('拖动分隔条调整左栏宽度，并支持边界约束与双击复位', async () => {
    const wrapper = mountPanel()
    await flushPromises()

    const treePanel = wrapper.get('[data-testid="ontology-tree-panel"]')
    const splitter = wrapper.get('[data-testid="ontology-tree-splitter"]')
    expect(treePanel.attributes('style')).toContain('width: 340px')
    expect(splitter.attributes('role')).toBe('separator')

    splitter.element.dispatchEvent(new MouseEvent('pointerdown', { button: 0, clientX: 340, bubbles: true }))
    await nextTick()
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 480 }))
    await nextTick()
    expect(treePanel.attributes('style')).toContain('width: 480px')
    expect(document.body.classList.contains('is-resizing')).toBe(true)

    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 2000 }))
    await nextTick()
    expect(treePanel.attributes('style')).toContain('width: 640px')

    window.dispatchEvent(new MouseEvent('pointerup'))
    expect(document.body.classList.contains('is-resizing')).toBe(false)

    await splitter.trigger('dblclick')
    expect(treePanel.attributes('style')).toContain('width: 340px')
    wrapper.unmount()
  })

  it('并发触发首次加载时只请求一次对象列表', async () => {
    const wrapper = mountPanel()
    const vm = wrapper.vm as unknown as { ensureLoaded: () => Promise<void> }

    await Promise.all([vm.ensureLoaded(), vm.ensureLoaded()])
    await flushPromises()

    expect(apiMocks.getAdminOntologyObjectTypes).toHaveBeenCalledTimes(1)
    expect(apiMocks.getAdminOntologyRelationTypes).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('对象列表刷新后保留用户展开的分组，手动收起后不再被刷新重新展开', async () => {
    apiMocks.getAdminOntologies.mockResolvedValue({
      status: 'success',
      data: {
        ontologies: [
          {
            id: 1,
            ontology_name: 'payment',
            display_name: '支付领域本体',
            description: '',
          },
        ],
      },
    })
    const objectType = {
      object_type_name: 'payment_institution',
      display_name: '支付机构',
      description: '首次加载',
      status: 'experimental',
      ontology_id: 1,
      update_time: '',
      update_by_name: '',
    }
    apiMocks.getAdminOntologyObjectTypes.mockResolvedValue({
      status: 'success',
      data: { object_types: [objectType] },
    })

    const wrapper = mountPanel()
    await flushPromises()
    const tree = wrapper.getComponent({ name: 'ElTree' })
    const group = {
      row_key: 'ontology-group:1:object_types',
      kind: 'ontology-group',
      group: 'object_types',
      label: '对象类型',
      ontology_id: 1,
      children: [],
      is_leaf: false,
    }

    await tree.vm.$emit('node-expand', group)
    await nextTick()
    apiMocks.getAdminOntologyObjectTypes.mockResolvedValue({
      status: 'success',
      data: { object_types: [{ ...objectType, description: '刷新后' }] },
    })
    await (wrapper.vm as unknown as { reload: () => Promise<void> }).reload()
    await flushPromises()
    await nextTick()
    expect(tree.props('defaultExpandedKeys')).toContain(group.row_key)

    await tree.vm.$emit('node-collapse', group)
    await nextTick()
    apiMocks.getAdminOntologyObjectTypes.mockResolvedValue({
      status: 'success',
      data: { object_types: [{ ...objectType, description: '再次刷新' }] },
    })
    await (wrapper.vm as unknown as { reload: () => Promise<void> }).reload()
    await flushPromises()
    await nextTick()
    expect(tree.props('defaultExpandedKeys')).not.toContain(group.row_key)
    wrapper.unmount()
  })

  it('跨本体同名对象不误判跨域：关系按端点本体 id 归组', async () => {
    apiMocks.getAdminOntologies.mockResolvedValue({
      status: 'success',
      data: {
        ontologies: [
          { id: 2, ontology_name: 'e_commerce1', display_name: '电商本体', description: '' },
          { id: 19, ontology_name: 'reserve_fund', display_name: '备付金本体', description: '' },
        ],
      },
    })
    const objectType = (name: string, displayName: string, ontologyId: number) => ({
      object_type_name: name,
      display_name: displayName,
      description: '',
      status: 'draft',
      ontology_id: ontologyId,
      update_time: '',
      update_by_name: '',
    })
    // 两个本体都有 customer：旧本体（2）与新导入本体（19）
    apiMocks.getAdminOntologyObjectTypes.mockResolvedValue({
      status: 'success',
      data: {
        object_types: [
          objectType('customer', '客户', 2),
          objectType('customer', '客户', 19),
          objectType('order', '订单', 19),
        ],
      },
    })
    apiMocks.getAdminOntologyRelationTypes.mockResolvedValue({
      status: 'success',
      data: {
        relation_types: [
          {
            relation_type_name: 'order_customer',
            from_object_type_name: 'order',
            to_object_type_name: 'customer',
            from_object_type_ontology_id: 19,
            to_object_type_ontology_id: 19,
            from_columns: ['customer_id'],
            to_columns: ['id'],
            multiplicity: 'many_to_one',
            from_display_name: '',
            to_display_name: '',
            from_verbalize: '',
            to_verbalize: '',
            description: '',
            status: 'draft',
          },
        ],
      },
    })

    const wrapper = mountPanel()
    await flushPromises()

    const nodes = (
      wrapper.vm as unknown as {
        relationTypeNodesByOntology: Map<number | null, { is_cross_ontology: boolean }[]>
      }
    ).relationTypeNodesByOntology
    expect(nodes.get(19)).toHaveLength(1)
    expect(nodes.get(19)?.[0]?.is_cross_ontology).toBe(false)
    expect(nodes.get(2)).toBeUndefined()
    wrapper.unmount()
  })

  it('点击图谱后嵌入右侧详情区，返回时恢复原工作区', async () => {
    apiMocks.getAdminOntologies.mockResolvedValue({
      status: 'success',
      data: {
        ontologies: [
          {
            id: 1,
            ontology_name: 'payment',
            display_name: '支付领域本体',
            description: '',
          },
        ],
      },
    })

    const wrapper = mountPanel()
    await flushPromises()
    const graphButton = wrapper.get('[data-testid="open-ontology-graph"]')
    expect(graphButton).toBeTruthy()

    await graphButton!.trigger('click')
    const detailPane = wrapper.get('[data-testid="ontology-detail-pane"]')
    expect(detailPane.find('[data-testid="inline-ontology-schema-graph"]').exists()).toBe(true)
    expect(wrapper.getComponent(schemaGraphStub).props('ontologyId')).toBe(1)

    await wrapper.get('[data-testid="close-ontology-graph"]').trigger('click')
    expect(wrapper.find('[data-testid="inline-ontology-schema-graph"]').exists()).toBe(false)
    expect(detailPane.text()).toContain('在左侧选择本体')
    wrapper.unmount()
  })

  it('点击本体行展示名后，右侧以表格展示本体业务信息', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    const tree = wrapper.getComponent({ name: 'ElTree' })
    const ontology = {
      row_key: 'ontology:payment',
      kind: 'ontology',
      ontology_id: 1,
      ontology_name: 'payment',
      ontology_label: '支付领域本体',
      description: '支付业务领域',
      mcp_server_url: 'http://127.0.0.1:5001/ontology/payment/mcp',
      is_ungrouped: false,
      object_type_count: 2,
      children: [],
    }

    await tree.vm.$emit('node-click', ontology)
    await nextTick()
    const detailPane = wrapper.get('[data-testid="ontology-detail-pane"]')
    expect(detailPane.text()).toContain('支付领域本体')
    expect(detailPane.text()).not.toContain('在左侧选择本体')
    expect(detailPane.findComponent({ name: 'ElTable' }).exists()).toBe(true)
    const rows = (wrapper.vm as unknown as { ontologyDetailRows: Array<{ label: string; value: string }> })
      .ontologyDetailRows
    expect(rows).toEqual([
      {
        label: 'MCP Server',
        value: 'http://127.0.0.1:5001/ontology/payment/mcp',
        mono: true,
        muted: false
      },
      { label: '本体 API 名', value: 'payment', mono: true, muted: false },
      { label: '对象类型数', value: '2 个', mono: false, muted: false },
      { label: '描述', value: '支付业务领域', mono: false, muted: false },
      expect.objectContaining({ label: '归属说明', value: expect.any(String), mono: false, muted: true })
    ])
    wrapper.unmount()
  })

  it('MCP Server 地址支持一键复制', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    const tree = wrapper.getComponent({ name: 'ElTree' })
    await tree.vm.$emit('node-click', {
      row_key: 'ontology:payment',
      kind: 'ontology',
      ontology_id: 1,
      ontology_name: 'payment',
      ontology_label: '支付领域本体',
      mcp_server_url: 'http://127.0.0.1:5001/ontology/payment/mcp',
      is_ungrouped: false,
      object_type_count: 2,
      children: [],
    })
    await nextTick()
    await (
      wrapper.vm as unknown as { copyOntologyMcpServerUrl: (value: string) => Promise<void> }
    ).copyOntologyMcpServerUrl('http://127.0.0.1:5001/ontology/payment/mcp')
    expect(clipboardMocks.copyTextToClipboard).toHaveBeenCalledWith(
      'http://127.0.0.1:5001/ontology/payment/mcp',
      '已复制 MCP Server 地址'
    )
    wrapper.unmount()
  })

  it('折叠祖先本体时关闭 auto-expand-parent，避免仍展开的子分组把父级反向展开', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    const tree = wrapper.getComponent({ name: 'ElTree' })
    expect(tree.props('autoExpandParent')).toBe(false)
    wrapper.unmount()
  })

  it('新建对象类型与关系类型在右侧区域显示内联表单，不再打开弹窗', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      startObjectCreate: (ontologyId: number | null) => Promise<void>
      startRelationCreate: (ontologyId: number | null) => Promise<void>
      closeInlineForm: () => void
      inlineFormMode: 'object' | 'relation' | null
      objectInlineVisible: boolean
      relationInlineVisible: boolean
    }
    const detailPane = wrapper.get('[data-testid="ontology-detail-pane"]')
    const visibleDialogs = (name: string) =>
      wrapper.findAllComponents({ name }).filter(form => form.props('inline') !== true && form.props('visible') === true)
    const inlineForms = (name: string) =>
      wrapper.findAllComponents({ name }).filter(form => form.props('inline') === true)

    await vm.startObjectCreate(1)
    await nextTick()
    expect(vm.inlineFormMode).toBe('object')
    expect(inlineForms('OntologyObjectForm')).toHaveLength(1)
    expect(inlineForms('OntologyObjectForm')[0]?.props('visible')).toBe(true)
    expect(visibleDialogs('OntologyObjectForm')).toHaveLength(0)
    expect(detailPane.findAllComponents({ name: 'OntologyObjectForm' })).toHaveLength(1)

    vm.objectInlineVisible = false
    await nextTick()
    expect(vm.inlineFormMode).toBeNull()

    // 连续再次发起同一新建入口时，旧 visible watcher 不能清掉新表单状态。
    await vm.startObjectCreate(1)
    await vm.startObjectCreate(1)
    await nextTick()
    expect(vm.inlineFormMode).toBe('object')
    expect(inlineForms('OntologyObjectForm')[0]?.props('visible')).toBe(true)
    vm.closeInlineForm()
    await nextTick()

    await vm.startRelationCreate(1)
    await nextTick()
    expect(vm.inlineFormMode).toBe('relation')
    expect(vm.relationInlineVisible).toBe(true)
    expect(inlineForms('OntologyRelationForm')).toHaveLength(1)
    expect(relationFormMocks.openCreate).toHaveBeenCalledWith('', 1)
    expect(visibleDialogs('OntologyRelationForm')).toHaveLength(0)

    vm.closeInlineForm()
    await nextTick()
    expect(vm.inlineFormMode).toBeNull()
    wrapper.unmount()
  })

  it('编辑对象类型与关系类型同样在右侧区域显示内联表单，不再打开弹窗', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    const vm = wrapper.vm as unknown as {
      startObjectEdit: (objectTypeName: string, ontologyId: number | null) => Promise<void>
      startRelationEdit: (row: unknown) => Promise<void>
      closeInlineForm: () => void
      inlineFormMode: 'object' | 'relation' | null
      objectInlineVisible: boolean
      relationInlineVisible: boolean
    }
    const visibleDialogs = (name: string) =>
      wrapper.findAllComponents({ name }).filter(form => form.props('inline') !== true && form.props('visible') === true)
    const inlineForms = (name: string) =>
      wrapper.findAllComponents({ name }).filter(form => form.props('inline') === true)

    await vm.startObjectEdit('Order', 1)
    await nextTick()
    expect(vm.inlineFormMode).toBe('object')
    expect(vm.objectInlineVisible).toBe(true)
    const objectForm = inlineForms('OntologyObjectForm')[0]
    expect(objectForm?.props('objectTypeName')).toBe('Order')
    expect(objectForm?.props('objectTypeOntologyId')).toBe(1)
    expect(objectForm?.props('visible')).toBe(true)
    expect(visibleDialogs('OntologyObjectForm')).toHaveLength(0)

    vm.objectInlineVisible = false
    await nextTick()
    expect(vm.inlineFormMode).toBeNull()

    const row = { relation_type_name: 'placed_by', ontology_id: 1 }
    await vm.startRelationEdit(row)
    await nextTick()
    expect(vm.inlineFormMode).toBe('relation')
    expect(vm.relationInlineVisible).toBe(true)
    expect(relationFormMocks.openEdit).toHaveBeenCalledWith(row)
    expect(inlineForms('OntologyRelationForm')).toHaveLength(1)
    expect(visibleDialogs('OntologyRelationForm')).toHaveLength(0)

    vm.closeInlineForm()
    await nextTick()
    expect(vm.inlineFormMode).toBeNull()
    wrapper.unmount()
  })
})
