import { describe, expect, it } from 'vitest'

import {
  isConversationContextSwitch,
  resolveConversationContextMode,
  shouldAutoSelectFirstProject,
} from '../conversationContext'

describe('conversationContext', () => {
  it('resolves project, legacy datasource, and ordinary conversation modes', () => {
    expect(resolveConversationContextMode({ selectedProjectId: 'project-a' })).toBe('project')
    expect(resolveConversationContextMode({ conversationDatasourceId: 'member-a' })).toBe('datasource')
    expect(resolveConversationContextMode({})).toBe('ordinary')
  })

  it('requires a new task when moving between projects, ordinary, or legacy datasource', () => {
    expect(isConversationContextSwitch({
      hasConversation: true,
      currentProjectId: 'project-a',
      draftProjectId: 'project-b',
    })).toBe(true)
    expect(isConversationContextSwitch({
      hasConversation: true,
      currentProjectId: 'project-a',
      draftProjectId: '',
    })).toBe(true)
    expect(isConversationContextSwitch({
      hasConversation: true,
      currentProjectId: '',
      draftProjectId: 'project-a',
    })).toBe(true)
    expect(isConversationContextSwitch({
      hasConversation: true,
      currentDatasourceId: 'member-a',
      draftProjectId: '',
    })).toBe(true)
    expect(isConversationContextSwitch({
      hasConversation: true,
      currentProjectId: 'project-a',
      draftProjectId: 'project-a',
    })).toBe(false)
  })

  it('does not auto-select a project over an explicit ordinary conversation choice', () => {
    expect(shouldAutoSelectFirstProject({
      selectedProjectId: '',
      preserveProjectlessContext: false,
      availableProjectCount: 2,
    })).toBe(true)
    expect(shouldAutoSelectFirstProject({
      selectedProjectId: '',
      preserveProjectlessContext: true,
      availableProjectCount: 2,
    })).toBe(false)
    expect(shouldAutoSelectFirstProject({
      selectedProjectId: 'project-a',
      preserveProjectlessContext: false,
      availableProjectCount: 2,
    })).toBe(false)
  })
})
