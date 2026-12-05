import { describe, expect, it } from 'vitest'

import { hasPropertyDictionary, resolvePropertyDictionaryTarget } from '../ontology/ontologyDictionary'

describe('ontologyDictionary', () => {
  it('detects enum, unit and storage format dictionaries for any ontology value type', () => {
    expect(hasPropertyDictionary({ enum_values: [{ value: 'paid', label: '已支付' }] })).toBe(true)
    expect(hasPropertyDictionary({ unit: '元' })).toBe(true)
    expect(hasPropertyDictionary({ storage_format: 'yyyy-MM-dd' })).toBe(true)
    expect(hasPropertyDictionary({})).toBe(false)
    expect(hasPropertyDictionary(null)).toBe(false)
  })

  it('resolves a complete physical dictionary source for the shared editor', () => {
    expect(
      resolvePropertyDictionaryTarget({
        datasource_id: ' ds_orders ',
        table: ' orders ',
        column: ' status '
      })
    ).toEqual({
      datasourceId: 'ds_orders',
      tableName: 'orders',
      columnName: 'status'
    })
  })

  it('rejects an incomplete physical dictionary source', () => {
    expect(resolvePropertyDictionaryTarget({ datasource_id: 'ds_orders', table: 'orders', column: '' })).toBeNull()
    expect(resolvePropertyDictionaryTarget(null)).toBeNull()
  })
})
