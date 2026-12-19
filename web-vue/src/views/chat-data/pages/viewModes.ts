/**
 * 主模式页签可见性计算（纯函数，便于单测）。
 *
 * 隐藏来源：宿主通过 `options.hideTabs` 指定（支持模式 key 或当前展示名，展示名随 modeLabels 联动）。
 *
 * 全部被隐藏时回退为全部页签，避免出现空页签栏。
 */
import type { ViewMode } from '../types'

export interface ViewModeItem {
  key: ViewMode
  label: string
}

const ALL_MODE_KEYS: ViewMode[] = ['conversation', 'builder', 'editor', 'dashboard', 'admin', 'ontology', 'knowledge']

export function resolveVisibleModes(
  items: ViewModeItem[],
  hideTabs: Array<ViewMode | string> | undefined = [],
): ViewModeItem[] {
  const hidden = new Set<ViewMode>()
  const labelToKey = new Map<string, ViewMode>(items.map(item => [item.label, item.key]))

  for (const raw of hideTabs) {
    const value = String(raw ?? '').trim()
    if (!value) continue
    // 先按 key 匹配（与历史行为一致），再按展示名映射
    const byKey = ALL_MODE_KEYS.find(key => key === value)
    if (byKey) {
      hidden.add(byKey)
      continue
    }
    const mapped = labelToKey.get(value)
    if (mapped) hidden.add(mapped)
  }

  const filtered = items.filter(item => !hidden.has(item.key))
  if (filtered.length > 0) return filtered
  // 全部被隐藏时回退，避免出现空页签栏
  return [...items]
}
