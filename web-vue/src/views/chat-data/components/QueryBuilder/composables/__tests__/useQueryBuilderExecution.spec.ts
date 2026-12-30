import { computed, defineComponent, h, ref } from 'vue'
import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../../../api', () => ({
  compileSemanticBuilderSql: vi.fn(),
  cancelQueryTask: vi.fn(),
  getChatDataConfig: vi.fn(),
}))

import { useQueryBuilderExecution } from '../useQueryBuilderExecution'

type QueryBuilderExecution = ReturnType<typeof useQueryBuilderExecution>
type ExecutionTarget = { member_datasource_id?: string; data_zone?: 'external' | 'internal' }

const createDeferred = () => {
  let resolve: (value: { status: string; results: never[] }) => void = () => {}
  const promise = new Promise<{ status: string; results: never[] }>((resolver) => {
    resolve = resolver
  })
  return { promise, resolve }
}

const mountExecution = (options: {
  targets: ExecutionTarget[]
  selectedIds: string[]
  submitSqlTask?: ReturnType<typeof vi.fn>
}) => {
  const targets = ref<ExecutionTarget[]>(options.targets)
  const selectedIds = ref(options.selectedIds)
  const submitSqlTask = options.submitSqlTask ?? vi.fn().mockResolvedValue({ status: 'succeeded', results: [] })
  const stateRef: { current: QueryBuilderExecution | null } = { current: null }
  const Host = defineComponent({
    setup() {
      stateRef.current = useQueryBuilderExecution({
        datasourceId: () => 'ds-1',
        semanticConfigId: () => 'sem-1',
        submitSqlTask: submitSqlTask as never,
        isBuilderConfigured: computed(() => true),
        builderConfigSnapshot: computed(() => ''),
        executionTargets: computed(() => targets.value),
        selectedMemberDatasourceIds: computed(() => selectedIds.value),
        validateBuilderFilters: () => true,
        validateQueryPagination: () => true,
        validateAggregationModeBeforeRun: () => true,
        ensureSemanticConfigSelected: () => true,
        snapshotSemanticBuilderConfig: () => ({}),
        buildBuilderConfigSnapshot: () => '',
        activateResultTab: vi.fn(),
        cancelResultAnalysis: vi.fn(),
      })
      return () => h('div')
    },
  })
  const wrapper = mount(Host)
  if (!stateRef.current) throw new Error('executeQuery composable did not initialize')
  return { wrapper, state: stateRef.current, targets, selectedIds, submitSqlTask }
}

describe('useQueryBuilderExecution 外部数据区执行提示', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('选中的执行对象包含外部数据区时，执行期间标记提示并在结束后清除', async () => {
    const { promise, resolve } = createDeferred()
    const { wrapper, state } = mountExecution({
      targets: [
        { member_datasource_id: 'm-external', data_zone: 'external' },
        { member_datasource_id: 'm-internal', data_zone: 'internal' },
      ],
      selectedIds: ['m-internal', 'm-external'],
      submitSqlTask: vi.fn().mockReturnValue(promise),
    })

    const pending = state.executeQuery()
    expect(state.executing.value).toBe(true)
    expect(state.executingIncludesExternalDataZone.value).toBe(true)

    resolve({ status: 'succeeded', results: [] })
    await pending
    expect(state.executing.value).toBe(false)
    expect(state.executingIncludesExternalDataZone.value).toBe(false)
    wrapper.unmount()
  })

  it('仅选中内部数据区或未标注成员时不标记提示', async () => {
    const { wrapper, state } = mountExecution({
      targets: [
        { member_datasource_id: 'm-external', data_zone: 'external' },
        { member_datasource_id: 'm-internal', data_zone: 'internal' },
        { member_datasource_id: 'm-unmarked' },
      ],
      selectedIds: ['m-internal', 'm-unmarked'],
    })

    await state.executeQuery()
    expect(state.executingIncludesExternalDataZone.value).toBe(false)
    wrapper.unmount()
  })

  it('执行期间切换执行对象不改变本次提示', async () => {
    const { promise, resolve } = createDeferred()
    const { wrapper, state, selectedIds } = mountExecution({
      targets: [
        { member_datasource_id: 'm-external', data_zone: 'external' },
        { member_datasource_id: 'm-internal', data_zone: 'internal' },
      ],
      selectedIds: ['m-external'],
      submitSqlTask: vi.fn().mockReturnValue(promise),
    })

    const pending = state.executeQuery()
    expect(state.executingIncludesExternalDataZone.value).toBe(true)
    selectedIds.value = ['m-internal']
    expect(state.executingIncludesExternalDataZone.value).toBe(true)

    resolve({ status: 'succeeded', results: [] })
    await pending
    wrapper.unmount()
  })
})
