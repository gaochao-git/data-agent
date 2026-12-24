import { describe, expect, it } from 'vitest'

import type { ConversationItem } from '../../types'
import { buildConversationGroups, buildConversationGroupViews, shouldLoadMoreConversations } from '../conversationHistory'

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
  it('uses datasource ids as group identity even when labels collide with system groups', () => {
    const groups = buildConversationGroups([
      conversation('favorite', 'ds_normal', { is_favorited: true }),
      conversation('named-pinned', 'ds_pinned'),
      conversation('named-ordinary', 'ds_ordinary'),
      conversation('ordinary', ''),
    ], [
      { id: 'ds_normal', group_name: '业务数据' },
      { id: 'ds_pinned', group_name: '置顶' },
      { id: 'ds_ordinary', group_name: '普通对话' },
    ], 'grouped')

    expect(groups.map(group => [group.key, group.label, group.items.map(item => item.id)])).toEqual([
      ['system:pinned', '置顶', ['favorite']],
      ['datasource:ds_pinned', '置顶（数据源）', ['named-pinned']],
      ['datasource:ds_ordinary', '普通对话（数据源）', ['named-ordinary']],
      ['system:unclassified', '普通对话', ['ordinary']],
    ])
  })

  it('groups unavailable project or datasource ids into ordinary conversation', () => {
    const groups = buildConversationGroups([
      conversation('other-module', 'ds_other'),
      conversation('unavailable-a', 'deleted_a'),
      conversation('unavailable-b', 'deleted_b'),
    ], [
      { id: 'ds_other', group_name: '其他模块数据源' },
    ], 'grouped')

    expect(groups.map(group => [group.key, group.label, group.items.map(item => item.id)])).toEqual([
      ['datasource:ds_other', '其他模块数据源', ['other-module']],
      ['system:unclassified', '普通对话', ['unavailable-a', 'unavailable-b']],
    ])
    const unavailable = groups.find(group => group.key === 'system:unclassified')
    expect(unavailable?.items.map(item => item.context_unavailable)).toEqual([true, true])
    expect(groups.find(group => group.key === 'datasource:ds_other')?.items[0]?.context_unavailable).toBe(false)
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

  it('builds every backend group first page without requiring totals', () => {
    const groups = buildConversationGroupViews([
      { key: 'datasource:ds_a', datasource_id: 'ds_a', conversations: [conversation('a', 'ds_a')], page: 1, page_size: 20, has_more: true },
      { key: 'system:unclassified', datasource_id: null, conversations: [conversation('u', '')], page: 1, page_size: 20, has_more: false },
      { key: 'system:pinned', datasource_id: null, conversations: [conversation('p', 'ds_a', { is_favorited: true })], page: 1, page_size: 20, has_more: false },
    ], [{ id: 'ds_a', group_name: '业务数据' }])

    expect(groups.map(group => [group.key, group.label, group.has_more])).toEqual([
      ['system:pinned', '置顶', false],
      ['datasource:ds_a', '业务数据', true],
      ['system:unclassified', '普通对话', false],
    ])
  })

  it('merges unavailable backend groups into the ordinary conversation group', () => {
    const groups = buildConversationGroupViews([
      { key: 'datasource:known', datasource_id: 'known', conversations: [conversation('known', 'known')], page: 1, page_size: 20, has_more: false },
      { key: 'datasource:deleted_a', datasource_id: 'deleted_a', conversations: [conversation('a', 'deleted_a')], page: 1, page_size: 20, has_more: true },
      { key: 'datasource:deleted_b', datasource_id: 'deleted_b', conversations: [conversation('b', 'deleted_b')], page: 1, page_size: 20, has_more: false },
      { key: 'system:unclassified', datasource_id: null, conversations: [conversation('ordinary', '')], page: 1, page_size: 20, has_more: false },
    ], [{ id: 'known', group_name: '有效项目' }])

    expect(groups.map(group => [group.key, group.label, group.items.map(item => item.id)])).toEqual([
      ['datasource:known', '有效项目', ['known']],
      ['system:unclassified', '普通对话', ['a', 'b', 'ordinary']],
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
