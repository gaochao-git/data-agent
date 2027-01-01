import type { ConversationGroupPage, ConversationGroupView, ConversationItem, DataSource } from '../types'

export type ConversationViewMode = 'grouped' | 'flat'
/** 会话分组/上下文显示名的来源（项目或数据源组）。 */
export type ConversationGroupSource = Pick<DataSource, 'id' | 'group_name'>

// 排序依据：updated 按最近更新（默认），created 按创建时间，priority 按待处理优先
export type ConversationSortBy = 'updated' | 'created' | 'priority'

export const PINNED_GROUP_KEY = 'system:pinned'
export const FLAT_GROUP_KEY = 'system:flat'
export const UNCLASSIFIED_GROUP_KEY = 'system:unclassified'
export const ARCHIVED_GROUP_KEY = 'system:archived'
const RESERVED_GROUP_LABELS = new Set(['置顶', '普通对话', '未知数据源'])

/** 解析「当前窗口焦点会话」持久化内容：只接受同一用户且格式合法的记录，其余返回空串。 */
export const parseStoredConversationSelection = (raw: string | null, userId: string): string => {
  if (!raw) return ''
  try {
    const parsed = JSON.parse(raw) as { user_id?: unknown; conversation_id?: unknown }
    if (String(parsed?.user_id ?? '') !== String(userId ?? '')) return ''
    return String(parsed?.conversation_id ?? '').trim()
  } catch {
    return ''
  }
}

/** 序列化「当前窗口焦点会话」，记录归属用户，避免切换账号后误恢复他人会话。 */
export const serializeConversationSelection = (userId: string, conversationId: string): string => (
  JSON.stringify({
    user_id: String(userId ?? ''),
    conversation_id: String(conversationId ?? '').trim(),
  })
)

const getProjectGroupLabel = (projectName: string): string => (
  RESERVED_GROUP_LABELS.has(projectName) ? `${projectName}（项目）` : projectName
)

const markContextAvailability = (
  conversation: ConversationItem,
  contextNameMap: Map<string, string>,
): ConversationItem => {
  const contextIds = [conversation.project_id, conversation.datasource_id]
    .map(value => String(value || '').trim())
    .filter(Boolean)
  return {
    ...conversation,
    context_unavailable: contextIds.length > 0 && !contextIds.some(id => contextNameMap.has(id)),
  }
}

/** 有绑定但匹配不到当前可用项目的会话属于前端「归档对话」，只读不可继续提问。 */
export const isArchivedConversation = (
  conversation: ConversationItem,
  projects: ConversationGroupSource[],
): boolean => {
  const projectId = String(conversation.project_id || conversation.datasource_id || '').trim()
  return Boolean(projectId) && !projects.some(project => project.id === projectId)
}

// 「待处理优先」分档：待确认 → 进行中 → 其余（已完成/失败/取消/无运行记录）
const getRunStatusPriority = (status: ConversationItem['run_status']): number => {
  if (status === 'waiting_user') return 2
  if (status === 'pending' || status === 'active' || status === 'cancelling' || status === 'interrupting') return 1
  return 0
}

export const sortConversations = (
  conversations: ConversationItem[],
  sortBy: ConversationSortBy = 'updated',
): ConversationItem[] => (
  [...conversations].sort((a, b) => {
    const favoriteDiff = Number(Boolean(b.is_favorited)) - Number(Boolean(a.is_favorited))
    if (favoriteDiff !== 0) return favoriteDiff
    if (sortBy === 'priority') {
      const priorityDiff = getRunStatusPriority(b.run_status) - getRunStatusPriority(a.run_status)
      if (priorityDiff !== 0) return priorityDiff
    }
    // 缺失字段回退到另一侧时间，避免脏数据被排到两端
    const keyOf = sortBy === 'created'
      ? (item: ConversationItem) => String(item.create_time || item.updated_at || '')
      : (item: ConversationItem) => String(item.updated_at || item.create_time || '')
    return keyOf(b).localeCompare(keyOf(a))
  })
)

export const buildConversationGroups = (
  conversations: ConversationItem[],
  projects: ConversationGroupSource[],
  viewMode: ConversationViewMode,
  sortBy: ConversationSortBy = 'updated',
  contextSources: ConversationGroupSource[] = projects,
): ConversationGroupView[] => {
  const sorted = sortConversations(conversations, sortBy)
  if (sorted.length === 0) return []
  const projectNameMap = new Map(projects.map(project => [project.id, project.group_name]))
  const contextNameMap = new Map(contextSources.map(source => [source.id, source.group_name]))
  if (viewMode === 'flat') {
    return [{
      key: FLAT_GROUP_KEY,
      label: '',
      items: sorted.map(conversation => markContextAvailability(conversation, contextNameMap)),
    }]
  }

  const regularGroups = new Map<string, ConversationGroupView>()
  const pinnedItems: ConversationItem[] = []

  for (const conversation of sorted) {
    const conversationItem = markContextAvailability(conversation, contextNameMap)
    if (conversation.is_favorited) {
      pinnedItems.push(conversationItem)
      continue
    }

    const projectId = String(conversation.project_id || conversation.datasource_id || '').trim()
    const projectName = projectId ? projectNameMap.get(projectId) : undefined
    const key = projectName
      ? `datasource:${projectId}`
      : projectId ? ARCHIVED_GROUP_KEY : UNCLASSIFIED_GROUP_KEY
    const label = projectName
      ? getProjectGroupLabel(projectName)
      : projectId ? '归档对话' : '普通对话'
    const group = regularGroups.get(key) || { key, label, items: [] }
    group.items.push(conversationItem)
    regularGroups.set(key, group)
  }

  const groups: ConversationGroupView[] = []
  if (pinnedItems.length > 0) {
    groups.push({ key: PINNED_GROUP_KEY, label: '置顶', items: pinnedItems })
  }

  for (const group of regularGroups.values()) {
    if (group.key === UNCLASSIFIED_GROUP_KEY || group.key === ARCHIVED_GROUP_KEY) continue
    groups.push(group)
  }
  const ordinary = regularGroups.get(UNCLASSIFIED_GROUP_KEY)
  const archived = regularGroups.get(ARCHIVED_GROUP_KEY)
  if (ordinary) groups.push(ordinary)
  if (archived) groups.push(archived)
  return groups
}

export const buildConversationGroupViews = (
  groups: ConversationGroupPage[],
  projects: ConversationGroupSource[],
  loadingGroupKeys: ReadonlySet<string> = new Set(),
  sortBy: ConversationSortBy = 'updated',
  contextSources: ConversationGroupSource[] = projects,
): ConversationGroupView[] => {
  const projectNameMap = new Map(projects.map(project => [project.id, project.group_name]))
  const contextNameMap = new Map(contextSources.map(source => [source.id, source.group_name]))
  const views = groups.map((group): ConversationGroupView => {
    const projectId = String(group.datasource_id || '').trim()
    const projectName = projectId ? projectNameMap.get(projectId) : undefined
    let label = '普通对话'
    if (group.key === PINNED_GROUP_KEY) {
      label = '置顶'
    } else if (projectId) {
      label = projectName ? getProjectGroupLabel(projectName) : `未知项目（${projectId}）`
    }
    return {
      key: group.key,
      label,
      items: sortConversations(group.conversations, sortBy).map(conversation => (
        markContextAvailability(conversation, contextNameMap)
      )),
      page: group.page,
      has_more: group.has_more,
      next_cursor: group.next_cursor,
      is_loading_more: loadingGroupKeys.has(group.key),
    }
  })
  const pinned = views.filter(group => group.key === PINNED_GROUP_KEY)
  const archivedSourceGroups = groups.filter((group) => {
    if (group.key === PINNED_GROUP_KEY) return false
    if (group.key === UNCLASSIFIED_GROUP_KEY) return false
    const projectId = String(group.datasource_id || '').trim()
    return !projectId || !projectNameMap.has(projectId)
  })
  const ordinarySourceGroups = groups.filter(group => group.key === UNCLASSIFIED_GROUP_KEY)
  const aggregateSourceKeys = new Set([
    ...ordinarySourceGroups.map(group => group.key),
    ...archivedSourceGroups.map(group => group.key),
  ])
  const regular = views.filter(group => (
    group.key !== PINNED_GROUP_KEY && !aggregateSourceKeys.has(group.key)
  ))
  const aggregateItems = (sourceGroups: ConversationGroupPage[]) => sortConversations(
    sourceGroups.flatMap(group => group.conversations),
    sortBy,
  ).map(conversation => markContextAvailability(conversation, contextNameMap))
  const ordinaryItems = aggregateItems(ordinarySourceGroups)
  const ordinarySource = ordinarySourceGroups.length === 1 ? ordinarySourceGroups[0] : undefined
  const ordinary = ordinarySourceGroups.length > 0
    ? [{
        key: UNCLASSIFIED_GROUP_KEY,
        label: '普通对话',
        items: ordinaryItems,
        page: ordinarySource?.page,
        has_more: ordinarySourceGroups.some(group => group.has_more),
        next_cursor: ordinarySource?.next_cursor,
        is_loading_more: loadingGroupKeys.has(UNCLASSIFIED_GROUP_KEY),
        sourceGroupKeys: ordinarySourceGroups.map(group => group.key),
      }]
    : []
  const archivedSource = archivedSourceGroups.length === 1 ? archivedSourceGroups[0] : undefined
  const archived = archivedSourceGroups.length > 0
    ? [{
        key: ARCHIVED_GROUP_KEY,
        label: '归档对话',
        items: aggregateItems(archivedSourceGroups),
        page: archivedSource?.page,
        has_more: archivedSourceGroups.some(group => group.has_more),
        next_cursor: archivedSource?.next_cursor,
        is_loading_more: loadingGroupKeys.has(ARCHIVED_GROUP_KEY),
        sourceGroupKeys: archivedSourceGroups.map(group => group.key),
      }]
    : []
  return [...pinned, ...regular, ...ordinary, ...archived]
}

export const shouldLoadMoreConversations = (options: {
  hasMore: boolean
  isLoading: boolean
  isLoadingMore: boolean
  scrollHeight: number
  scrollTop?: number
  clientHeight: number
  threshold?: number
}): boolean => {
  if (!options.hasMore || options.isLoading || options.isLoadingMore) return false
  const threshold = options.threshold ?? 80
  return options.scrollHeight - (options.scrollTop || 0) - options.clientHeight <= threshold
}
