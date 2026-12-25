import type { ConversationGroupPage, ConversationGroupView, ConversationItem, DataSource } from '../types'

export type ConversationViewMode = 'grouped' | 'flat'
/** 会话分组/上下文显示名的来源（项目或数据源组）。 */
export type ConversationGroupSource = Pick<DataSource, 'id' | 'group_name'>

// 排序依据：updated 按最近更新（默认），created 按创建时间
export type ConversationSortBy = 'updated' | 'created'

export const PINNED_GROUP_KEY = 'system:pinned'
export const FLAT_GROUP_KEY = 'system:flat'
export const UNCLASSIFIED_GROUP_KEY = 'system:unclassified'
const RESERVED_GROUP_LABELS = new Set(['置顶', '普通对话', '未知数据源'])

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

const sortConversations = (
  conversations: ConversationItem[],
  sortBy: ConversationSortBy = 'updated',
): ConversationItem[] => (
  [...conversations].sort((a, b) => {
    const favoriteDiff = Number(Boolean(b.is_favorited)) - Number(Boolean(a.is_favorited))
    if (favoriteDiff !== 0) return favoriteDiff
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
    const resolvedProjectId = projectName ? projectId : ''
    const key = resolvedProjectId ? `datasource:${resolvedProjectId}` : UNCLASSIFIED_GROUP_KEY
    const label = projectName && resolvedProjectId ? getProjectGroupLabel(projectName) : '普通对话'
    const group = regularGroups.get(key) || { key, label, items: [] }
    group.items.push(conversationItem)
    regularGroups.set(key, group)
  }

  const groups: ConversationGroupView[] = []
  if (pinnedItems.length > 0) {
    groups.push({ key: PINNED_GROUP_KEY, label: '置顶', items: pinnedItems })
  }

  for (const group of regularGroups.values()) {
    if (group.key === UNCLASSIFIED_GROUP_KEY) continue
    groups.push(group)
  }
  const ordinary = regularGroups.get(UNCLASSIFIED_GROUP_KEY)
  return ordinary ? [...groups, ordinary] : groups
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
  const ordinarySourceGroups = groups.filter((group) => {
    if (group.key === PINNED_GROUP_KEY) return false
    if (group.key === UNCLASSIFIED_GROUP_KEY) return true
    const projectId = String(group.datasource_id || '').trim()
    return !projectId || !projectNameMap.has(projectId)
  })
  const ordinarySourceKeys = new Set(ordinarySourceGroups.map(group => group.key))
  const regular = views.filter(group => (
    group.key !== PINNED_GROUP_KEY && !ordinarySourceKeys.has(group.key)
  ))
  const ordinaryItems = sortConversations(
    ordinarySourceGroups.flatMap(group => group.conversations),
    sortBy,
  ).map(conversation => markContextAvailability(conversation, contextNameMap))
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
  return [...pinned, ...regular, ...ordinary]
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
