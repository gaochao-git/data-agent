import { mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { describe, expect, it } from 'vitest'

import ConversationSidebar from '../sidebars/ConversationSidebar.vue'
import { formatLocalDateTime } from '../../utils'
import type { ConversationItem } from '../../types'

const ElDropdownStub = defineComponent({
  name: 'ElDropdown',
  emits: ['command', 'visible-change'],
  template: '<div><slot /><slot name="dropdown" /></div>',
})

const ElDropdownMenuStub = defineComponent({
  name: 'ElDropdownMenu',
  template: '<div data-testid="conversation-action-menu"><slot /></div>',
})

const ElDropdownItemStub = defineComponent({
  name: 'ElDropdownItem',
  props: {
    command: { type: [String, Number, Object], default: '' },
    disabled: { type: Boolean, default: false },
    divided: { type: Boolean, default: false },
  },
  template: '<div data-testid="conversation-action-item" :data-command="command"><slot /></div>',
})

const conversationActionMenuStubs = {
  'el-dropdown': ElDropdownStub,
  'el-dropdown-menu': ElDropdownMenuStub,
  'el-dropdown-item': ElDropdownItemStub,
}

describe('ConversationSidebar history groups', () => {

  it('does not load every page merely because grouped content does not fill the container', async () => {
    const wrapper = mount(ConversationSidebar, {
      props: {
        activeTab: 'conversation',
        semanticConfigs: [],
        hasMore: true,
        groupedConversations: [{
          key: 'datasource:ds_a',
          label: '业务数据',
          items: [{ id: 'conv-a', title: '查询销售额', create_time: '2026-08-14 10:00:00' }],
        }],
      },
      global: { stubs: conversationActionMenuStubs },
    })

    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('loadMoreConversations')).toBeUndefined()
    expect(wrapper.text()).not.toContain('加载更多')
    expect(wrapper.find('.conversation-group-items').classes()).toEqual(expect.arrayContaining([
      'ml-[18px]',
      'border-l',
      'pl-3',
    ]))
  })

  it('starts with every group expanded and keeps collapse state local to the current view', async () => {
    const wrapper = mount(ConversationSidebar, {
      props: {
        activeTab: 'conversation',
        semanticConfigs: [],
        hasMore: true,
        groupedConversations: [
          {
            key: 'system:pinned',
            label: '置顶',
            items: [{ id: 'favorite', title: '收藏会话', create_time: '2026-08-14 10:00:00' }],
          },
          {
            key: 'datasource:ds_pinned',
            label: '置顶（数据源）',
            items: [{ id: 'datasource', title: '同名数据源会话', create_time: '2026-08-14 09:00:00' }],
          },
        ],
      },
      global: { stubs: conversationActionMenuStubs },
    })

    expect(wrapper.text()).toContain('收藏会话')
    expect(wrapper.text()).toContain('同名数据源会话')

    const groupButtons = wrapper.findAll('button').filter(button => button.text().trim() === '置顶')
    await groupButtons[0]!.trigger('click')

    expect(wrapper.text()).not.toContain('收藏会话')
    expect(wrapper.text()).toContain('同名数据源会话')
    expect(wrapper.emitted('loadMoreConversations')).toBeUndefined()
    expect(sessionStorage.getItem('chatdata-conversation-collapsed-groups')).toBeNull()
  })

  it('loads more inside the requested group without showing a global grouped loader', async () => {
    const wrapper = mount(ConversationSidebar, {
      props: {
        activeTab: 'conversation',
        semanticConfigs: [],
        conversationViewMode: 'grouped',
        hasMore: true,
        groupedConversations: [{
          key: 'datasource:ds_a',
          label: '业务数据',
          items: [{ id: 'conv-a', title: '查询销售额', create_time: '2026-08-14 10:00:00' }],
          has_more: true,
        }],
      },
      global: { stubs: conversationActionMenuStubs },
    })

    const loadMoreButtons = wrapper.findAll('button').filter(button => button.text().trim() === '加载更多')
    expect(loadMoreButtons).toHaveLength(1)
    await loadMoreButtons[0]!.trigger('click')

    expect(wrapper.emitted('loadMoreConversationGroup')).toEqual([['datasource:ds_a']])
    expect(wrapper.emitted('loadMoreConversations')).toBeUndefined()
  })

  it('loads the next flat page only after the user scrolls near the bottom', async () => {
    const wrapper = mount(ConversationSidebar, {
      props: {
        activeTab: 'conversation',
        semanticConfigs: [],
        conversationViewMode: 'flat',
        hasMore: true,
        groupedConversations: [{
          key: 'system:flat',
          label: '',
          items: Array.from({ length: 20 }, (_, index) => ({
            id: `conv-${index}`,
            title: `查询销售额 ${index}`,
            create_time: '2026-08-14 10:00:00',
          })),
        }],
      },
      global: { stubs: conversationActionMenuStubs },
    })
    const scrollContainer = wrapper.find('[data-testid="conversation-scroll"]')
    Object.defineProperties(scrollContainer.element, {
      scrollHeight: { configurable: true, value: 1000 },
      clientHeight: { configurable: true, value: 400 },
      scrollTop: { configurable: true, value: 550 },
    })

    expect(wrapper.text()).not.toContain('加载更多')
    expect(scrollContainer.classes()).toContain('overflow-x-hidden')
    expect(scrollContainer.classes()).toContain('overflow-y-auto')
    expect(scrollContainer.classes()).toContain('flex-1')
    expect(wrapper.find('.conversation-group-items').attributes('style')).toBeUndefined()
    expect(wrapper.emitted('loadMoreConversations')).toBeUndefined()
    await scrollContainer.trigger('scroll')

    expect(wrapper.emitted('loadMoreConversations')).toHaveLength(1)
  })
})

describe('ConversationSidebar conversation row role zone', () => {
  // 组件内部用 new Date() 取当前时间，测试侧用本地时间字符串构造"5 分钟前"，渲染只会更晚、必然落在 5 分钟档
  const fiveMinutesAgo = () => formatLocalDateTime(new Date(Date.now() - 5 * 60 * 1000))

  const mountSidebar = (items: ConversationItem[]) => mount(ConversationSidebar, {
    props: {
      activeTab: 'conversation',
      semanticConfigs: [],
      groupedConversations: [{ key: 'system:pinned', label: '置顶', items }],
    },
    global: { stubs: conversationActionMenuStubs },
  })

  it('shows relative time by default and keeps actions hidden until hover', () => {
    const updatedAt = fiveMinutesAgo()
    const wrapper = mountSidebar([
      { id: 'conv-time', title: '五分钟前的会话', create_time: updatedAt, updated_at: updatedAt },
      { id: 'conv-old', title: '超龄会话', create_time: '2026-01-05 10:00:00', updated_at: '2026-01-05 10:00:00' },
    ])

    const times = wrapper.findAll('[data-testid="conversation-time"]')
    expect(times).toHaveLength(2)
    // 简短/完整两档时间分别渲染在各自 span，由容器查询按侧栏宽度切换显示
    expect(times[0]!.find('[data-testid="conversation-time-short"]').text()).toBe('5分钟前')
    expect(times[0]!.find('[data-testid="conversation-time-full"]').text()).toBe(updatedAt)
    expect(times[0]!.attributes('title')).toBe(updatedAt)
    // 超过 7 天回落 MM-DD（不显示年份）
    expect(times[1]!.find('[data-testid="conversation-time-short"]').text()).toBe('01-05')

    const actions = wrapper.findAll('[data-testid="conversation-actions"]')
    expect(actions).toHaveLength(2)
    for (const layer of actions) {
      expect(layer.classes()).toContain('pointer-events-none')
      expect(layer.classes()).toContain('opacity-0')
      expect(layer.classes()).toContain('group-hover:pointer-events-auto')
      expect(layer.classes()).toContain('group-hover:opacity-100')
    }
  })

  it('gives the waiting_user status a right-side badge while transient states stay icons', () => {
    const wrapper = mountSidebar([
      { id: 'conv-waiting', title: '待确认会话', create_time: '2026-08-14 10:00:00', run_status: 'waiting_user' },
      { id: 'conv-active', title: '运行中会话', create_time: '2026-08-14 10:00:00', run_status: 'active' },
    ])

    // waiting_user 不会自己消失，圆点看不懂 → 文字徽标；且占右侧角色区，不占标题宽度
    const badge = wrapper.find('[data-testid="conversation-run-status"]')
    expect(badge.text()).toBe('待确认')
    expect(badge.attributes('title')).toBe('待确认')
    expect(badge.classes()).not.toContain('absolute')
    expect(badge.classes()).toContain('group-hover:opacity-0')
    // 徽标顶掉时间位：这一行不再渲染时间，其余行照常
    expect(wrapper.findAll('[data-testid="conversation-time"]')).toHaveLength(1)

    const running = wrapper.find('[title="运行中"]')
    expect(running.text()).toBe('')
    expect(running.find('i.fa-spinner').exists()).toBe(true)
  })

  it('shows a green dot only for completed conversations the user has not opened', () => {
    const wrapper = mountSidebar([
      { id: 'conv-unread', title: '完成未读', create_time: '2026-08-14 10:00:00', has_unread_completion: true },
      { id: 'conv-read', title: '已经读过', create_time: '2026-08-14 10:00:00', has_unread_completion: false },
    ])

    const dots = wrapper.findAll('[data-testid="conversation-unread-completion"]')
    expect(dots).toHaveLength(1)
    expect(dots[0]!.attributes('title')).toBe('任务已完成，尚未查看')
    expect(dots[0]!.find('i.fa-circle').classes()).toContain('text-emerald-500')
  })

  it('shows a red exclamation mark for conversations whose project or datasource is unavailable', () => {
    const wrapper = mountSidebar([
      { id: 'conv-unavailable', title: '项目已失权', create_time: '2026-08-14 10:00:00', context_unavailable: true },
      { id: 'conv-available', title: '正常会话', create_time: '2026-08-14 10:00:00', context_unavailable: false },
    ])

    const marks = wrapper.findAll('[data-testid="conversation-context-unavailable"]')
    expect(marks).toHaveLength(1)
    expect(marks[0]!.attributes('title')).toContain('项目或数据源已不可用')
    expect(marks[0]!.find('i.fa-circle-exclamation').classes()).toContain('text-red-500')
  })

  it('uses a single ellipsis menu and keeps hidden actions click-through', async () => {
    const wrapper = mountSidebar([{ id: 'conv-role', title: '角色区会话', create_time: '2026-08-14 10:00:00' }])

    // 静止态由时间/状态内容自然撑开，不预留操作按钮宽度；角色区只需保证单个“…”按钮的最小宽度
    const zone = wrapper.find('[data-testid="conversation-role-zone"]')
    expect(zone.classes()).not.toContain('w-[108px]')
    expect(zone.classes()).not.toContain('@min-[380px]:w-[160px]')
    expect(zone.classes()).not.toContain('group-hover:w-[108px]')
    expect(zone.classes()).toContain('min-w-6')
    expect(zone.classes()).toContain('relative')
    expect(zone.classes()).toContain('overflow-hidden')

    const time = wrapper.find('[data-testid="conversation-time"]')
    // 时间必须在文档流中，才能在不悬停时把角色区撑到实际内容宽度
    expect(time.classes()).not.toContain('absolute')
    expect(time.classes()).toContain('group-hover:opacity-0')

    const actions = wrapper.find('[data-testid="conversation-actions"]')
    expect(actions.classes()).toContain('absolute')
    expect(actions.classes()).toContain('flex')
    expect(actions.classes()).toContain('pointer-events-none')
    expect(actions.classes()).toContain('opacity-0')
    expect(actions.classes()).toContain('group-hover:pointer-events-auto')
    expect(actions.classes()).toContain('group-hover:opacity-100')
    expect(actions.classes()).not.toContain('hidden')
    expect(actions.classes().some(name => name.startsWith('@min-'))).toBe(false)

    // 只有一个“…”入口，四枚操作收进点击后才出现的菜单
    const more = wrapper.find('[data-testid="conversation-more-actions"]')
    expect(more.exists()).toBe(true)
    expect(more.attributes('title')).toBe('更多操作')
    expect(more.find('i.fa-ellipsis').exists()).toBe(true)
    expect(actions.findAll('button')).toHaveLength(1)

    const menuItems = wrapper.findAll('[data-testid="conversation-action-item"]')
    expect(menuItems.map(item => item.attributes('data-command'))).toEqual(['pin', 'rename', 'replay', 'copy-id'])
    expect(menuItems.map(item => item.text().trim())).toEqual(['置顶', '重命名', '回放演示', '复制会话 ID'])

    // 点击“…”只打开菜单，不能误触到会话行
    await more.trigger('click')
    expect(wrapper.emitted('selectConversation')).toBeUndefined()
  })

  it('opens the action menu without selecting the row and emits the chosen action', async () => {
    const wrapper = mountSidebar([{ id: 'conv-menu', title: '菜单会话', create_time: '2026-08-14 10:00:00' }])
    const dropdown = wrapper.findComponent({ name: 'ElDropdown' })
    expect(dropdown.exists()).toBe(true)

    dropdown.vm.$emit('visible-change', true)
    await wrapper.vm.$nextTick()
    const actions = wrapper.find('[data-testid="conversation-actions"]')
    expect(actions.classes()).toContain('pointer-events-auto')
    expect(actions.classes()).toContain('opacity-100')
    expect(wrapper.find('[data-testid="conversation-time"]').classes()).toContain('opacity-0')

    dropdown.vm.$emit('command', 'replay')
    expect(wrapper.emitted('replayConversation')).toEqual([['conv-menu']])
    await wrapper.vm.$nextTick()
    expect(actions.classes()).toContain('pointer-events-none')
    expect(actions.classes()).toContain('opacity-0')

    dropdown.vm.$emit('visible-change', false)
    await wrapper.vm.$nextTick()
    expect(actions.classes()).toContain('pointer-events-none')
    expect(actions.classes()).toContain('opacity-0')
    expect(wrapper.emitted('selectConversation')).toBeUndefined()
  })

  it('shows the time at every width and only switches relative/full format by tier', () => {
    const wrapper = mountSidebar([{ id: 'conv-tier', title: '宽度档位会话', create_time: '2026-08-14 10:00:00' }])

    // 容器上下文由组件 style 块的 .conversation-tab-root { container-type: inline-size } 声明，
    // 侧栏拖拽范围 200-500px（index.vue）
    expect(wrapper.find('.conversation-tab-root').exists()).toBe(true)

    // 时间在静止态始终显示：窄/中档是相对时间，只有 ≥380px 换成完整时间；
    // 不再有「窄档隐藏时间」的 display:none 档位
    const shortTime = wrapper.find('[data-testid="conversation-time-short"]')
    expect(shortTime.classes()).toContain('block')
    expect(shortTime.classes()).toContain('@min-[380px]:hidden')
    expect(shortTime.classes()).not.toContain('hidden')

    const fullTime = wrapper.find('[data-testid="conversation-time-full"]')
    expect(fullTime.classes()).toContain('hidden')
    expect(fullTime.classes()).toContain('@min-[380px]:block')
    expect(fullTime.text()).toBe('2026-08-14 10:00:00')

    // 角色区静止态不固定宽度，只由时间内容撑开
    const zone = wrapper.find('[data-testid="conversation-role-zone"]')
    expect(zone.classes()).not.toContain('w-[108px]')
    expect(zone.classes()).not.toContain('@min-[380px]:w-[160px]')
    expect(zone.classes()).not.toContain('group-hover:w-[108px]')
    expect(zone.classes()).toContain('min-w-6')
  })

  it('keeps pinned rows quiet by default and shows the pinned state in the action menu', () => {
    const updatedAt = fiveMinutesAgo()
    const wrapper = mountSidebar([
      { id: 'conv-pinned', title: '已置顶会话', create_time: updatedAt, updated_at: updatedAt, is_favorited: true },
    ])

    // 默认态仍是时间：置顶状态不常驻展示（分组视图靠「置顶」分组、平铺视图靠排序置前感知）
    const time = wrapper.find('[data-testid="conversation-time"]')
    expect(time.find('[data-testid="conversation-time-short"]').text()).toBe('5分钟前')

    const actions = wrapper.find('[data-testid="conversation-actions"]')
    expect(actions.classes()).toContain('opacity-0')

    // 菜单里的钉按状态着色（amber = 已置顶），菜单静止态不显示
    const pin = wrapper.find('[data-testid="conversation-action-item"][data-command="pin"]')
    expect(pin.exists()).toBe(true)
    expect(pin.text()).toContain('取消置顶')
    expect(pin.find('.fa-thumbtack').classes()).toContain('text-amber-500')
    expect(actions.classes()).not.toContain('opacity-100')
  })
})

describe('ConversationSidebar toolbar: refresh + view settings popover', () => {
  const mountToolbar = (props: Record<string, unknown> = {}) => mount(ConversationSidebar, {
    props: {
      activeTab: 'conversation',
      semanticConfigs: [],
      groupedConversations: [{
        key: 'datasource:ds_a',
        label: '业务数据',
        items: [{ id: 'conv-a', title: '查询销售额', create_time: '2026-08-14 10:00:00' }],
      }],
      ...props,
    },
    global: { stubs: conversationActionMenuStubs },
  })

  it('emits refreshConversations from the manual refresh button', async () => {
    const wrapper = mountToolbar()

    const refresh = wrapper.find('[data-testid="conversation-refresh"]')
    expect(refresh.exists()).toBe(true)
    expect(wrapper.emitted('refreshConversations')).toBeUndefined()
    await refresh.trigger('click')

    expect(wrapper.emitted('refreshConversations')).toHaveLength(1)
  })

  it('disables the refresh button and spins the rotate icon while loading', () => {
    const wrapper = mountToolbar({ isLoading: true })

    const refresh = wrapper.find('[data-testid="conversation-refresh"]')
    expect(refresh.attributes('disabled')).toBeDefined()
    // 图标保持 rotate-right 原样，仅加载时自转（fa-spin），不切换成别的图标。
    const icon = refresh.find('i')
    expect(icon.classes()).toContain('fa-rotate-right')
    expect(icon.classes()).toContain('fa-spin')
    expect(icon.classes()).not.toContain('fa-spinner')
  })

  it('spins while a manual refresh request is in flight (isRefreshing)', () => {
    // 手动刷新时旧数据仍在，isLoading（首屏语义）为 false，靠 isRefreshing 驱动转圈。
    const wrapper = mountToolbar({ isRefreshing: true })

    const refresh = wrapper.find('[data-testid="conversation-refresh"]')
    expect(refresh.attributes('disabled')).toBeDefined()
    expect(refresh.find('i').classes()).toContain('fa-spin')
  })

  it('opens the settings popover, checks current grouping/sorting and emits changes', async () => {
    const wrapper = mountToolbar({ conversationViewMode: 'grouped', conversationSortBy: 'updated' })

    // 初始不渲染弹层
    expect(wrapper.find('[data-testid="conversation-view-settings-panel"]').exists()).toBe(false)

    await wrapper.find('[data-testid="conversation-view-settings"]').trigger('click')
    const panel = wrapper.find('[data-testid="conversation-view-settings-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('分组方式')
    expect(panel.text()).toContain('排序方式')

    // 当前选中项带勾
    const checkRows = panel.findAll('button').filter(button => button.find('.fa-check').exists())
    expect(checkRows.map(row => row.text().trim())).toEqual(['按项目分组', '最近更新'])

    // 切到单列表 → 上抛 updateConversationViewMode 并关闭弹层
    const flatRow = panel.findAll('button').find(button => button.text().trim() === '单列表')
    await flatRow!.trigger('click')
    expect(wrapper.emitted('updateConversationViewMode')).toEqual([['flat']])
    expect(wrapper.find('[data-testid="conversation-view-settings-panel"]').exists()).toBe(false)

    // 再开弹层切排序 → 上抛 updateConversationSortBy
    await wrapper.find('[data-testid="conversation-view-settings"]').trigger('click')
    const createdRow = wrapper
      .find('[data-testid="conversation-view-settings-panel"]')
      .findAll('button')
      .find(button => button.text().trim() === '创建时间')
    await createdRow!.trigger('click')
    expect(wrapper.emitted('updateConversationSortBy')).toEqual([['created']])

    // 再把排序切到待处理优先
    await wrapper.find('[data-testid="conversation-view-settings"]').trigger('click')
    const priorityRow = wrapper
      .find('[data-testid="conversation-view-settings-panel"]')
      .findAll('button')
      .find(button => button.text().trim() === '待处理优先')
    await priorityRow!.trigger('click')
    expect(wrapper.emitted('updateConversationSortBy')).toEqual([['created'], ['priority']])
  })

  it('closes the popover when clicking outside', async () => {
    const wrapper = mountToolbar({ conversationViewMode: 'flat' })

    await wrapper.find('[data-testid="conversation-view-settings"]').trigger('click')
    expect(wrapper.find('[data-testid="conversation-view-settings-panel"]').exists()).toBe(true)

    // 半透明遮罩点击即关闭
    const overlay = wrapper.find('.fixed.inset-0')
    expect(overlay.exists()).toBe(true)
    await overlay.trigger('click')
    expect(wrapper.find('[data-testid="conversation-view-settings-panel"]').exists()).toBe(false)
  })
})
