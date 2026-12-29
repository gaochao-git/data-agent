import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMocks = vi.hoisted(() => ({
  getAdminOntologyObjectType: vi.fn(),
  getAdminOntologyObjectTypes: vi.fn(),
  getAdminOntologyRelationTypes: vi.fn()
}))

vi.mock('../../api', async importOriginal => ({
  ...(await importOriginal<typeof import('../../api')>()),
  ...apiMocks
}))

import OntologySchemaGraph from '../ontology/OntologySchemaGraph.vue'

describe('OntologySchemaGraph', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('加载对象类型与关系类型时都限定当前本体', async () => {
    apiMocks.getAdminOntologyObjectTypes.mockResolvedValue({
      status: 'success',
      data: { object_types: [] }
    })
    apiMocks.getAdminOntologyRelationTypes.mockResolvedValue({
      status: 'success',
      data: { relation_types: [] }
    })
    const wrapper = shallowMount(OntologySchemaGraph, {
      props: { ontologyId: 42, graphEngine: 'echarts' }
    })

    await flushPromises()

    expect(apiMocks.getAdminOntologyObjectTypes).toHaveBeenCalledWith({ ontology_id: 42 })
    expect(apiMocks.getAdminOntologyRelationTypes).toHaveBeenCalledWith({ ontology_id: 42 })
    wrapper.unmount()
  })
})
