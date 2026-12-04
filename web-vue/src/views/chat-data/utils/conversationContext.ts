export type ConversationContextMode = 'project' | 'ordinary' | 'datasource'

const normalizeId = (value?: string | null): string => String(value || '').trim()

export const resolveConversationContextMode = (options: {
  selectedProjectId?: string | null
  conversationDatasourceId?: string | null
}): ConversationContextMode => {
  if (normalizeId(options.selectedProjectId)) return 'project'
  if (normalizeId(options.conversationDatasourceId)) return 'datasource'
  return 'ordinary'
}

export const isConversationContextSwitch = (options: {
  hasConversation: boolean
  draftProjectId?: string | null
  currentProjectId?: string | null
  currentDatasourceId?: string | null
}): boolean => {
  if (!options.hasConversation) return false
  if (normalizeId(options.currentDatasourceId)) return true
  return normalizeId(options.draftProjectId) !== normalizeId(options.currentProjectId)
}

export const shouldAutoSelectFirstProject = (options: {
  selectedProjectId?: string | null
  preserveProjectlessContext: boolean
  availableProjectCount: number
}): boolean => (
  !normalizeId(options.selectedProjectId)
  && !options.preserveProjectlessContext
  && options.availableProjectCount > 0
)
