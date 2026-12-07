import { describe, expect, it } from 'vitest'
import { buildFieldRows } from '../semantic/panelModelUtils'
import type { BuildFieldRowsDeps } from '../semantic/panelModelUtils'
import type { SemanticConfigItem, TableInfo } from '../../types'

const buildConfig = () => ({
  id: 'cfg-1',
  name: '测试模型',
  enabled: true,
  datasource_id: 'ds-1',
  metrics: [],
  dimensions: [
    {
      name: '金额',
      column: 'amount',
      table: 'orders',
      table_alias: 'orders',
      expression: '`amount`',
      logical_type: 'number',
    },
  ],
  relationships: [],
}) as unknown as SemanticConfigItem

const buildTable = (columns: string[]): TableInfo => ({
  table_name: 'orders',
  description: '',
  columns: columns.map(name => ({ name })) as TableInfo['columns'],
})

const buildDeps = (tables: TableInfo[]): BuildFieldRowsDeps => ({
  configs: [buildConfig()],
  getScopeEntries: () => [{ table: 'orders', alias: 'orders' }],
  getScopeTableInfo: entry => {
    const tableName = typeof entry === 'string' ? entry : entry?.table
    return tables.find(table => table.table_name === tableName)
  },
  getDefaultDimensionAliasSet: () => new Set<string>(),
  getTableColumnComment: () => '',
  getTableColumnType: () => '',
})

describe('buildFieldRows 物理字段缺失标记', () => {
  it('表结构未加载时不把已配置维度标成字段已删除', () => {
    const rows = buildFieldRows('cfg-1', buildDeps([]))
    const amountRow = rows.find(row => row.sourceColumn === 'amount')
    expect(amountRow).toBeTruthy()
    expect(amountRow?.isMissingPhysical).toBeFalsy()
  })

  it('表结构已加载但列不存在时标记字段已删除', () => {
    const rows = buildFieldRows('cfg-1', buildDeps([buildTable(['id'])]))
    const amountRow = rows.find(row => row.sourceColumn === 'amount')
    expect(amountRow?.isMissingPhysical).toBe(true)
  })

  it('表结构已加载且列存在时不标记字段已删除', () => {
    const rows = buildFieldRows('cfg-1', buildDeps([buildTable(['id', 'amount'])]))
    const amountRow = rows.find(row => row.sourceColumn === 'amount')
    expect(amountRow).toBeTruthy()
    expect(amountRow?.isMissingPhysical).toBeFalsy()
  })
})
