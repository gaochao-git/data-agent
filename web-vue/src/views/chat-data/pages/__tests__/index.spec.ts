import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, reactive } from 'vue'

/**
 * 主页面拆分后的回归断言：
 * - 顶部页签切换后各工作区懒挂载 + v-show 保活（对话页要保住流式 Run，其它页签保住查询状态）
 * - 页签可见性仍受权限与功能开关控制
 */

const apiMocks = vi.hoisted(() => ({
  getDatasources: vi.fn(),
  getDatasourceSchema: vi.fn(),
  getSemanticConfigs: vi.fn(),
  getMySemanticConfigs: vi.fn(),
  getChatDataConfig: vi.fn(),
  createSemanticConfig: vi.fn(),
}))

vi.mock('../../api', () => apiMocks)

const userStore = reactive({
  id: 'u-1',
  name: '测试用户',
  permissions: ['agents:chatData:admin'],
  getInfo: vi.fn(),
})

vi.mock('@/store/modules/user', () => ({ default: () => userStore }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))

import ChatDataPage from '../index.vue'

const stub = (name: string) => defineComponent({
  name,
  template: `<div :data-test="'${name}'" />`,
})

const mountPage = (options: Record<string, unknown> = { parentComponentName: '测试模块' }) =>
  mount(ChatDataPage, {
    props: { options },
    global: {
      // Element Plus 未在单测里全局注册：显式给最小桩，避免未解析组件把弹窗插槽整段渲染出来
      components: {
        ElDialog: { template: '<div />' },
        ElSelect: { template: '<div><slot /></div>' },
        ElOption: { template: '<div />' },
      },
      stubs: {
        'el-config-provider': { template: '<div><slot /></div>' },
        ChatDataConversation: stub('conversation'),
        ChatDataAdminManager: stub('admin'),
        QueryBuilder: stub('builder'),
        SqlEditor: stub('editor'),
        DashboardPanel: stub('dashboard-panel'),
        DashboardEditor: stub('dashboard-editor'),
        BuilderSidebar: stub('builder-sidebar'),
        EditorSidebar: stub('editor-sidebar'),
        SemanticConfigPanel: stub('semantic-config-panel'),
      },
    },
  })

const modeTab = (wrapper: ReturnType<typeof mountPage>, label: string) => {
  const button = wrapper.findAll('button').find(item => item.text().trim() === label)
  if (!button) throw new Error(`页签不存在: ${label}`)
  return button
}

describe('ChatData 主页面页签与工作区', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    userStore.permissions = ['agents:chatData:admin']
    apiMocks.getChatDataConfig.mockResolvedValue({
      status: 'success',
      data: { models: [], tool_display_names: {}, user_semantic_model_enabled: true },
    })
    apiMocks.getDatasources.mockResolvedValue({
      status: 'success',
      data: {
        datasources: [{ id: 'ds-1', group_name: '测试数据源', is_default: true, mapped_modules: ['测试模块'] }],
      },
    })
    apiMocks.getDatasourceSchema.mockResolvedValue({ status: 'success', data: { tables: [] } })
    apiMocks.getSemanticConfigs.mockResolvedValue({ status: 'success', data: { configs: [] } })
    apiMocks.getMySemanticConfigs.mockResolvedValue({ status: 'success', data: { configs: [] } })
  })

  it('默认停在数据智能体，对话工作区已挂载', async () => {
    const wrapper = mountPage()
    await flushPromises()

    expect(modeTab(wrapper, '数据智能体').classes()).toContain('is-active')
    expect(wrapper.find('[data-test="conversation"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="builder"]').exists()).toBe(false)
  })

  it('切到可视化查询后懒挂载，切回对话仍保留两个工作区（v-show 保活）', async () => {
    const wrapper = mountPage()
    await flushPromises()

    await modeTab(wrapper, '可视化查询').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="builder"]').exists()).toBe(true)
    // 弹窗/悬浮窗模式靠这个稳定类把页签高度从视口换算成容器高度，不能丢
    expect(wrapper.find('[data-test="builder"]').element.closest('.chatdata-tab-panel')).not.toBeNull()
    // 对话页切走不销毁：流式 Run 依赖组件存续
    expect(wrapper.find('[data-test="conversation"]').exists()).toBe(true)

    await modeTab(wrapper, '数据智能体').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="builder"]').exists()).toBe(true)
  })

  it('SQL 查询与数据看板各自挂载独立工作区', async () => {
    const wrapper = mountPage()
    await flushPromises()

    await modeTab(wrapper, 'SQL查询').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="editor"]').exists()).toBe(true)

    await modeTab(wrapper, '数据看板').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="dashboard-panel"]').exists()).toBe(true)
  })

  it('功能开关开启时展示语义模型配置页签，点击后挂载建模面板', async () => {
    const wrapper = mountPage()
    await flushPromises()

    await modeTab(wrapper, '语义模型配置').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="semantic-config-panel"]').exists()).toBe(true)
  })

  it('无后台管理权限时不展示后台管理页签', async () => {
    userStore.permissions = []
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.findAll('button').some(item => item.text().trim() === '后台管理')).toBe(false)
  })

  it('有后台管理权限时点击页签渲染管理容器', async () => {
    const wrapper = mountPage()
    await flushPromises()

    await modeTab(wrapper, '后台管理').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="admin"]').exists()).toBe(true)
  })
})
