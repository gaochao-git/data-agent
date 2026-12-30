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

describe('ExecutionTargetPicker data_zone 标识', () => {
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
})
