import { describe, expect, it } from 'vitest'

import { resolveVisibleModes } from '../viewModes'
import type { ViewModeItem } from '../viewModes'

const ALL_MODES: ViewModeItem[] = [
  { key: 'conversation', label: '数据智能体' },
  { key: 'builder', label: '可视化查询' },
  { key: 'editor', label: 'SQL查询' },
  { key: 'dashboard', label: '数据看板' },
  { key: 'admin', label: '后台管理' },
  { key: 'ontology', label: '本体建模' },
  { key: 'knowledge', label: '知识管理' },
]

const keysOf = (items: ViewModeItem[]) => items.map(item => item.key)

describe('resolveVisibleModes', () => {
  it('未隐藏时保留全部页签', () => {
    expect(keysOf(resolveVisibleModes(ALL_MODES))).toEqual([
      'conversation',
      'builder',
      'editor',
      'dashboard',
      'admin',
      'ontology',
      'knowledge',
    ])
  })

  it('hideTabs 支持模式 key 与展示名两种写法', () => {
    expect(keysOf(resolveVisibleModes(ALL_MODES, ['dashboard']))).not.toContain('dashboard')
    expect(keysOf(resolveVisibleModes(ALL_MODES, ['数据看板']))).not.toContain('dashboard')
    expect(keysOf(resolveVisibleModes(ALL_MODES, ['admin']))).not.toContain('admin')
    expect(keysOf(resolveVisibleModes(ALL_MODES, ['后台管理']))).not.toContain('admin')
    expect(keysOf(resolveVisibleModes(ALL_MODES, ['ontology']))).not.toContain('ontology')
    expect(keysOf(resolveVisibleModes(ALL_MODES, ['本体建模']))).not.toContain('ontology')
    expect(keysOf(resolveVisibleModes(ALL_MODES, ['knowledge']))).not.toContain('knowledge')
    expect(keysOf(resolveVisibleModes(ALL_MODES, ['知识管理']))).not.toContain('knowledge')
  })

  it('展示名随 modeLabels 联动，未知值忽略', () => {
    const renamed: ViewModeItem[] = ALL_MODES.map(item =>
      item.key === 'dashboard' ? { key: 'dashboard', label: '数据看板2' } : item,
    )
    expect(keysOf(resolveVisibleModes(renamed, ['数据看板2']))).not.toContain('dashboard')
    expect(keysOf(resolveVisibleModes(renamed, ['不存在']))).toContain('dashboard')
  })

  it('全部被隐藏时回退为全部页签，避免空页签栏', () => {
    const allKeys = ALL_MODES.map(item => item.key)
    expect(keysOf(resolveVisibleModes(ALL_MODES, allKeys))).toEqual([
      'conversation',
      'builder',
      'editor',
      'dashboard',
      'admin',
      'ontology',
      'knowledge',
    ])
    expect(resolveVisibleModes(ALL_MODES)).toHaveLength(ALL_MODES.length)
  })
})
