import { describe, expect, it } from 'vitest'

import type { ConversationItem } from '../../types'
import {
  buildConversationGroups,
  buildConversationGroupViews,
  isArchivedConversation,
  parseStoredConversationSelection,
  serializeConversationSelection,
  shouldLoadMoreConversations,
} from '../conversationHistory'

const conversation = (
  id: string,
  datasourceId: string,
  options: Partial<ConversationItem> = {},
): ConversationItem => ({
  id,
  title: id,
  create_time: '2026-08-14 10:00:00',
  datasource_id: datasourceId,
  ...options,
})

describe('conversationHistory', () => {
  it('groups by project name, keeps unbound conversations in ordinary, and archives unmatched contexts', () => {
    const groups = buildConversationGroups([
      conversation('favorite', '', { project_id: 'project_normal', is_favorited: true }),
      conversation('named-pinned', 'project_pinned'),
      conversation('named-ordinary', 'project_ordinary'),
      conversation('legacy-datasource', 'ds_legacy'),
      conversation('ordinary', ''),
    ], [
      { id: 'project_normal', group_name: '业务项目' },
      { id: 'project_pinned', group_name: '置顶' },
      { id: 'project_ordinary', group_name: '普通对话' },
    ], 'grouped')

    expect(groups.map(group => [group.key, group.label, group.items.map(item => item.id)])).toEqual([
      ['system:pinned', '置顶', ['favorite']],
      ['datasource:project_pinned', '置顶（项目）', ['named-pinned']],
      ['datasource:project_ordinary', '普通对话（项目）', ['named-ordinary']],
      ['system:unclassified', '普通对话', ['ordinary']],
      ['system:archived', '归档对话', ['legacy-datasource']],
    ])
    const ordinary = groups.find(group => group.key === 'system:unclassified')
    expect(ordinary?.items.map(item => item.context_unavailable)).toEqual([false])
    expect(groups.find(group => group.key === 'system:archived')?.items.map(item => item.context_unavailable))
      .toEqual([true])
  })

  it('keeps a legacy datasource context available while grouping it as an archived conversation', () => {
    const groups = buildConversationGroups(
      [conversation('legacy', 'ds_old')],
      [],
      'grouped',
      'updated',
      [{ id: 'ds_old', group_name: '旧数据源组' }],
    )

    expect(groups).toHaveLength(1)
    expect(groups[0]?.key).toBe('system:archived')
    expect(groups[0]?.label).toBe('归档对话')
    expect(groups[0]?.items[0]?.context_unavailable).toBe(false)
  })

  it('groups unavailable project ids and legacy datasource ids into archived conversation', () => {
    const groups = buildConversationGroups([
      conversation('other-module', 'ds_other'),
      conversation('unavailable-a', 'deleted_a'),
      conversation('unavailable-b', 'deleted_b'),
    ], [
      { id: 'ds_other', group_name: '其他模块项目' },
    ], 'grouped')

    expect(groups.map(group => [group.key, group.label, group.items.map(item => item.id)])).toEqual([
      ['datasource:ds_other', '其他模块项目', ['other-module']],
      ['system:archived', '归档对话', ['unavailable-a', 'unavailable-b']],
    ])
    const unavailable = groups.find(group => group.key === 'system:archived')
    expect(unavailable?.items.map(item => item.context_unavailable)).toEqual([true, true])
    expect(groups.find(group => group.key === 'datasource:ds_other')?.items[0]?.context_unavailable).toBe(false)
  })

  it('identifies archived conversations by a non-empty binding that is not a current project', () => {
    const projects = [{ id: 'project_a', group_name: '项目 A' }]

    expect(isArchivedConversation(conversation('project', 'project_a'), projects)).toBe(false)
    expect(isArchivedConversation(conversation('ordinary', ''), projects)).toBe(false)
    expect(isArchivedConversation(conversation('legacy', 'ds_old'), projects)).toBe(true)
    expect(isArchivedConversation(conversation('deleted', '', { project_id: 'deleted_project' }), projects)).toBe(true)
    expect(isArchivedConversation(conversation('pinned', 'ds_old', { is_favorited: true }), projects)).toBe(true)
  })

  it('uses project id as the group identity when the conversation is project-bound', () => {
    const groups = buildConversationGroups([
      conversation('project-conversation', '', { project_id: 'project_pay' }),
    ], [
      { id: 'project_pay', group_name: '支付领域本体' },
    ], 'grouped')

    expect(groups.map(group => [group.key, group.label, group.items.map(item => item.id)])).toEqual([
      ['datasource:project_pay', '支付领域本体', ['project-conversation']],
    ])
  })

  it('keeps flat mode sorted with favorites first', () => {
    const groups = buildConversationGroups([
      conversation('old', 'ds_a', { updated_at: '2026-08-13 10:00:00' }),
      conversation('favorite', 'ds_a', { is_favorited: true, updated_at: '2026-08-12 10:00:00' }),
      conversation('new', 'ds_a', { updated_at: '2026-08-14 10:00:00' }),
    ], [], 'flat')

    expect(groups[0]?.key).toBe('system:flat')
    expect(groups[0]?.items.map(item => item.id)).toEqual(['favorite', 'new', 'old'])
  })

  it('sorts by creation time when requested, still keeping favorites first', () => {
    // 更新序与创建序相反：old 会话最近被更新，但创建最早
    const groups = buildConversationGroups([
      conversation('updated-old', 'ds_a', { create_time: '2026-08-01 10:00:00', updated_at: '2026-08-14 10:00:00' }),
      conversation('favorite', 'ds_a', { is_favorited: true, create_time: '2026-07-01 10:00:00', updated_at: '2026-08-10 10:00:00' }),
      conversation('recent-created', 'ds_a', { create_time: '2026-08-14 09:00:00' }),
    ], [], 'flat', 'created')

    expect(groups[0]?.items.map(item => item.id)).toEqual(['favorite', 'recent-created', 'updated-old'])
  })

  it('sorts by pending-handling priority with favorites first and time order inside each tier', () => {
    const groups = buildConversationGroups([
      conversation('done-newest', 'ds_a', { updated_at: '2026-08-14 10:00:00' }),
      conversation('active', 'ds_a', { run_status: 'active', updated_at: '2026-08-13 10:00:00' }),
      conversation('waiting', 'ds_a', { run_status: 'waiting_user', updated_at: '2026-08-12 10:00:00' }),
      conversation('cancelling', 'ds_a', { run_status: 'cancelling', updated_at: '2026-08-13 11:00:00' }),
      conversation('favorite-done', 'ds_a', {
        is_favorited: true,
        run_status: null,
        updated_at: '2026-08-11 10:00:00',
      }),
    ], [], 'flat', 'priority')

    expect(groups[0]?.items.map(item => item.id)).toEqual([
      'favorite-done',
      'waiting',
      'cancelling',
      'active',
      'done-newest',
    ])
  })

  it('builds every backend group first page without requiring totals', () => {
    const groups = buildConversationGroupViews([
      { key: 'datasource:project_a', datasource_id: 'project_a', conversations: [conversation('a', 'project_a')], page: 1, page_size: 20, has_more: true },
      { key: 'system:unclassified', datasource_id: null, conversations: [conversation('u', '')], page: 1, page_size: 20, has_more: false },
      { key: 'system:pinned', datasource_id: null, conversations: [conversation('p', 'project_a', { is_favorited: true })], page: 1, page_size: 20, has_more: false },
    ], [{ id: 'project_a', group_name: '业务项目' }])

    expect(groups.map(group => [group.key, group.label, group.has_more])).toEqual([
      ['system:pinned', '置顶', false],
      ['datasource:project_a', '业务项目', true],
      ['system:unclassified', '普通对话', false],
    ])
  })

  it('merges unavailable backend groups into the archived conversation group', () => {
    const groups = buildConversationGroupViews([
      { key: 'datasource:known', datasource_id: 'known', conversations: [conversation('known', 'known')], page: 1, page_size: 20, has_more: false },
      { key: 'datasource:deleted_a', datasource_id: 'deleted_a', conversations: [conversation('a', 'deleted_a')], page: 1, page_size: 20, has_more: true },
      { key: 'datasource:deleted_b', datasource_id: 'deleted_b', conversations: [conversation('b', 'deleted_b')], page: 1, page_size: 20, has_more: false },
      { key: 'system:unclassified', datasource_id: null, conversations: [conversation('ordinary', '')], page: 1, page_size: 20, has_more: false },
    ], [{ id: 'known', group_name: '有效项目' }])

    expect(groups.map(group => [group.key, group.label, group.items.map(item => item.id)])).toEqual([
      ['datasource:known', '有效项目', ['known']],
      ['system:unclassified', '普通对话', ['ordinary']],
      ['system:archived', '归档对话', ['a', 'b']],
    ])
    const ordinary = groups.find(group => group.key === 'system:unclassified')
    expect(ordinary?.has_more).toBe(false)
    expect(ordinary?.sourceGroupKeys).toEqual(['system:unclassified'])
    const archived = groups.find(group => group.key === 'system:archived')
    expect(archived?.has_more).toBe(true)
    expect(archived?.sourceGroupKeys).toEqual([
      'datasource:deleted_a',
      'datasource:deleted_b',
    ])
    const flags = Object.fromEntries(groups.flatMap(group => group.items).map(item => [item.id, item.context_unavailable]))
    expect(flags).toMatchObject({ known: false, a: true, b: true, ordinary: false })
  })

  it('marks unavailable context ids in flat mode without marking normal conversations', () => {
    const groups = buildConversationGroups([
      conversation('known', 'ds_a'),
      conversation('gone', 'deleted_ds'),
      conversation('ordinary', ''),
    ], [{ id: 'ds_a', group_name: '业务数据' }], 'flat')
    const flags = Object.fromEntries((groups[0]?.items ?? []).map(item => [item.id, item.context_unavailable]))
    expect(flags).toEqual({ known: false, gone: true, ordinary: false })
  })

  it('only requests another page from an explicit scroll-near-bottom check', () => {
    expect(shouldLoadMoreConversations({
      hasMore: true,
      isLoading: false,
      isLoadingMore: false,
      scrollHeight: 300,
      clientHeight: 500,
    })).toBe(true)
    expect(shouldLoadMoreConversations({
      hasMore: true,
      isLoading: false,
      isLoadingMore: false,
      scrollHeight: 900,
      scrollTop: 100,
      clientHeight: 500,
    })).toBe(false)
    expect(shouldLoadMoreConversations({
      hasMore: true,
      isLoading: false,
      isLoadingMore: true,
      scrollHeight: 300,
      clientHeight: 500,
    })).toBe(false)
  })
})

describe('conversation selection storage', () => {
  it('round-trips the selection for the same user', () => {
    const raw = serializeConversationSelection('u1', 'conv-1')
    expect(parseStoredConversationSelection(raw, 'u1')).toBe('conv-1')
  })

  it('rejects records of another user, empty payloads and malformed json', () => {
    const raw = serializeConversationSelection('u1', 'conv-1')
    expect(parseStoredConversationSelection(raw, 'u2')).toBe('')
    expect(parseStoredConversationSelection(null, 'u1')).toBe('')
    expect(parseStoredConversationSelection('', 'u1')).toBe('')
    expect(parseStoredConversationSelection('{broken', 'u1')).toBe('')
    expect(parseStoredConversationSelection(JSON.stringify({ user_id: 'u1', conversation_id: '  ' }), 'u1')).toBe('')
  })
})
