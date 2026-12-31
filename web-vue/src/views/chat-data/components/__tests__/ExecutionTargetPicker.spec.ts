import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import ExecutionTargetPicker from '../ExecutionTargetPicker.vue'
import type { ExecutionTargetOption } from '../../types'

const targets: ExecutionTargetOption[] = [
  {
    member_datasource_id: 'm-1',
    label: '机构A',
    org_name: '机构A',
    org_code: 'ORG_A',
    data_zone: 'external',
  },
  {
    member_datasource_id: 'm-2',
    label: '机构B',
    org_name: '机构B',
    org_code: 'ORG_B',
    data_zone: 'internal',
  },
  {
    member_datasource_id: 'm-3',
    label: '机构C',
    org_name: '机构C',
    org_code: 'ORG_C',
  },
]

describe('ExecutionTargetPicker', () => {
  it('内联列表显示已标注成员的数据区，不显示未标注成员', () => {
    const wrapper = mount(ExecutionTargetPicker, {
      props: {
        modelValue: ['m-1'],
        targets,
        multiple: true,
        inline: true,
      },
      global: {
        stubs: {
          'el-dialog': true,
          'el-table': true,
          'el-table-column': true,
          'el-button': true,
        },
      },
    })

    const badges = wrapper.findAll('[data-zone-badge]')
    expect(badges.map(item => item.text())).toEqual(['外部数据区', '内部数据区'])
    expect(badges[0]?.classes()).toEqual(expect.arrayContaining(['bg-amber-50', 'text-amber-700']))
    expect(badges[1]?.classes()).toEqual(expect.arrayContaining(['bg-emerald-50', 'text-emerald-700']))
  })

  it('内联列表支持按机构名称、编码和数据区搜索', async () => {
    const wrapper = mount(ExecutionTargetPicker, {
      props: {
        modelValue: ['m-1'],
        targets,
        multiple: true,
        inline: true,
      },
      global: {
        stubs: {
          'el-dialog': true,
          'el-table': true,
          'el-table-column': true,
          'el-button': true,
        },
      },
    })

    const rows = () => wrapper.findAll('[data-testid="execution-target-row"]')
    const search = wrapper.get('[data-testid="execution-target-search"]')
    expect(rows()).toHaveLength(3)

    await search.setValue('ORG_B')
    expect(rows()).toHaveLength(1)
    expect(rows()[0]!.text()).toContain('机构B')

    await search.setValue('内部')
    expect(rows()).toHaveLength(1)
    expect(rows()[0]!.text()).toContain('内部数据区')

    await search.setValue('不存在的机构')
    expect(rows()).toHaveLength(0)
    expect(wrapper.text()).toContain('暂无匹配执行对象')

    await wrapper.get('[data-testid="execution-target-search-clear"]').trigger('click')
    expect(rows()).toHaveLength(3)
  })

  it('数据源组切换后清空旧搜索词，避免新列表被旧关键词过滤成空', async () => {
    const wrapper = mount(ExecutionTargetPicker, {
      props: {
        modelValue: [],
        targets,
        multiple: true,
        inline: true,
      },
      global: {
        stubs: {
          'el-dialog': true,
          'el-table': true,
          'el-table-column': true,
          'el-button': true,
        },
      },
    })
    const search = wrapper.get('[data-testid="execution-target-search"]')
    await search.setValue('ORG_B')
    expect(wrapper.findAll('[data-testid="execution-target-row"]')).toHaveLength(1)

    await wrapper.setProps({
      targets: [{
        member_datasource_id: 'n-1',
        label: '新机构',
        org_name: '新机构',
        org_code: 'ORG_NEW',
      }],
    })

    expect((search.element as HTMLInputElement).value).toBe('')
    expect(wrapper.findAll('[data-testid="execution-target-row"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('新机构')
  })

  it('内联表头全选/清空只作用于当前筛选结果，并保留筛选外已选项', async () => {
    const wrapper = mount(ExecutionTargetPicker, {
      props: {
        modelValue: ['m-1'],
        targets,
        multiple: true,
        inline: true,
      },
      global: {
        stubs: {
          'el-dialog': true,
          'el-table': true,
          'el-table-column': true,
          'el-button': true,
        },
      },
    })
    const rows = () => wrapper.findAll('[data-testid="execution-target-row"]')
    const search = wrapper.get('[data-testid="execution-target-search"]')
    const selectAll = () => wrapper.get('[data-testid="execution-target-select-all"]').element as HTMLInputElement
    const lastEmitted = () => {
      const events = wrapper.emitted('update:modelValue') ?? []
      return events[events.length - 1]
    }

    await search.setValue('内部')
    expect(rows()).toHaveLength(1)
    expect(selectAll().checked).toBe(false)
    expect(selectAll().indeterminate).toBe(false)

    // 只选中筛选出的 1 家，不连带选中筛选外的机构
    await wrapper.get('[data-testid="execution-target-select-all"]').setValue(true)
    expect(lastEmitted()).toEqual([['m-1', 'm-2']])
    expect(selectAll().checked).toBe(true)
    expect(selectAll().indeterminate).toBe(false)
    expect(wrapper.text()).toContain('2/3')

    // 清空搜索后恢复全量视角：只选中了 2/3，表头为半选
    await wrapper.get('[data-testid="execution-target-search-clear"]').trigger('click')
    expect(selectAll().checked).toBe(false)
    expect(selectAll().indeterminate).toBe(true)

    await search.setValue('内部')
    expect(selectAll().checked).toBe(true)
    // 取消表头全选只移除筛选出的机构，筛选外的 m-1 保留
    await wrapper.get('[data-testid="execution-target-select-all"]').setValue(false)
    expect(lastEmitted()).toEqual([['m-1']])
    expect(selectAll().checked).toBe(false)

    await search.setValue('不存在的机构')
    expect(selectAll().disabled).toBe(true)
  })

  it('非行内弹窗的全选/清空同样只作用于当前筛选结果', async () => {
    const wrapper = mount(ExecutionTargetPicker, {
      props: {
        modelValue: ['m-1'],
        targets,
        multiple: true,
      },
      global: {
        stubs: {
          'el-dialog': { template: '<div><slot /><slot name="footer" /></div>' },
          'el-table': true,
          'el-table-column': true,
          'el-button': { template: '<button @click="$emit(\'click\')"><slot /></button>' },
        },
      },
    })
    await wrapper.find('input[placeholder="搜索执行对象"]').setValue('内部')
    const buttons = () => wrapper.findAll('button')
    const findButton = (label: string) => buttons().find(item => item.text() === label)!
    const selectAllButton = () => findButton('全选')
    const clearButton = () => findButton('清空')
    const confirmButton = () => findButton('确定')
    const lastEmitted = () => {
      const events = wrapper.emitted('update:modelValue') ?? []
      return events[events.length - 1]
    }

    // 当前筛选结果为空选，清空按钮不可点
    expect(clearButton().attributes('disabled')).toBeDefined()
    await selectAllButton().trigger('click')
    expect(selectAllButton().attributes('disabled')).toBeDefined()
    expect(clearButton().attributes('disabled')).toBeUndefined()
    await confirmButton().trigger('click')
    expect(lastEmitted()).toEqual([['m-1', 'm-2']])

    await clearButton().trigger('click')
    expect(clearButton().attributes('disabled')).toBeDefined()
    await confirmButton().trigger('click')
    expect(lastEmitted()).toEqual([['m-1']])
  })
})
