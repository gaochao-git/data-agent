import { flushPromises, shallowMount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const taskMocks = vi.hoisted(() => ({
  submitSqlTask: vi.fn(),
}))

vi.mock('../../composables/useQueryTask', () => ({
  useQueryTask: () => ({ submitSqlTask: taskMocks.submitSqlTask }),
}))

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  getChatDataConfig: vi.fn().mockResolvedValue({ data: { query_cache_enabled: false } }),
}))

import SqlEditor from '../SqlEditor.vue'

const targets = [
  { member_datasource_id: 'm-external', label: '外部机构', org_name: '外部机构', data_zone: 'external' as const },
  { member_datasource_id: 'm-internal', label: '内部机构', org_name: '内部机构', data_zone: 'internal' as const },
  { member_datasource_id: 'm-unmarked', label: '未标注机构', org_name: '未标注机构' },
]

const createDeferred = () => {
  let resolve: (value: Record<string, unknown>) => void = () => {}
  const promise = new Promise<Record<string, unknown>>((resolver) => {
    resolve = resolver
  })
  return { promise, resolve }
}

const mountEditor = (selectedIds: string[]) =>
  shallowMount(SqlEditor, {
    props: {
      datasourceId: 'ds-1',
      executionTargets: targets,
      selectedMemberDatasourceIds: selectedIds,
    },
    global: {
      directives: {
        loading: () => {},
      },
      stubs: {
        'el-button': true,
        'el-checkbox': true,
        'el-checkbox-group': true,
        'el-date-picker': true,
        'el-dialog': true,
        'el-dropdown': true,
        'el-option': true,
        'el-pagination': true,
        'el-select': true,
        'el-table': true,
        'el-table-column': true,
        'el-tag': true,
      },
    },
  })

const startQuery = async (wrapper: ReturnType<typeof mountEditor>) => {
  ;(wrapper.vm as unknown as { setSql: (text: string) => void }).setSql('select 1')
  await nextTick()
  const queryButton = wrapper.findAll('button').find(button => button.text().trim() === '查询')
  if (!queryButton) throw new Error('query button not found')
  await queryButton.trigger('click')
}

describe('SqlEditor 外部数据区执行提示', () => {
  beforeEach(() => {
    taskMocks.submitSqlTask.mockReset()
  })

  it('选中的执行对象包含外部数据区时，执行期间显示等待提示并在结束后清除', async () => {
    const { promise, resolve } = createDeferred()
    taskMocks.submitSqlTask.mockReturnValue(promise)
    const wrapper = mountEditor(['m-external'])

    await startQuery(wrapper)

    expect(wrapper.find('[data-external-query-hint]').text()).toBe('外部数据源查询，请耐心等待')

    resolve({ status: 'succeeded', results: [] })
    await flushPromises()
    expect(wrapper.find('[data-external-query-hint]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('仅选中内部数据区或未标注成员时不显示等待提示', async () => {
    const { promise, resolve } = createDeferred()
    taskMocks.submitSqlTask.mockReturnValue(promise)
    const wrapper = mountEditor(['m-internal', 'm-unmarked'])

    await startQuery(wrapper)

    expect(wrapper.find('[data-external-query-hint]').exists()).toBe(false)
    resolve({ status: 'succeeded', results: [] })
    await flushPromises()
    wrapper.unmount()
  })
})
