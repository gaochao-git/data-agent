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
})
