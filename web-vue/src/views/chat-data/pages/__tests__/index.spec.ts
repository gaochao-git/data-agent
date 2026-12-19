import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, reactive } from 'vue'

/**
 * 主页面拆分后的回归断言：
 * - 顶部页签切换后各工作区懒挂载 + v-show 保活（对话页要保住流式 Run，其它页签保住查询状态）
 * - 页签可见性仍受权限控制
 */

const apiMocks = vi.hoisted(() => ({
  getDatasources: vi.fn(),
  getDatasourceSchema: vi.fn(),
  getSemanticConfigs: vi.fn(),
  getChatDataConfig: vi.fn(),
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
        OntologyAdminPanel: stub('ontology'),
        KnowledgeManagementPanel: stub('knowledge'),
        QueryBuilder: stub('builder'),
        SqlEditor: stub('editor'),
        DashboardPanel: stub('dashboard-panel'),
        DashboardEditor: stub('dashboard-editor'),
        BuilderSidebar: stub('builder-sidebar'),
        EditorSidebar: stub('editor-sidebar'),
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
      data: { models: [], tool_display_names: {} },
    })
    apiMocks.getDatasources.mockResolvedValue({
      status: 'success',
      data: {
        datasources: [{ id: 'ds-1', group_name: '测试数据源', is_default: true, mapped_modules: ['测试模块'] }],
      },
    })
    apiMocks.getDatasourceSchema.mockResolvedValue({ status: 'success', data: { tables: [] } })
    apiMocks.getSemanticConfigs.mockResolvedValue({ status: 'success', data: { configs: [] } })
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

  it('不再展示已移除的普通用户语义模型配置页签', async () => {
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.findAll('button').some(item => item.text().trim() === '语义模型配置')).toBe(false)
  })

  it('无后台管理权限时不展示后台管理、本体建模与知识管理页签', async () => {
    userStore.permissions = []
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.findAll('button').some(item => item.text().trim() === '后台管理')).toBe(false)
    expect(wrapper.findAll('button').some(item => item.text().trim() === '本体建模')).toBe(false)
    expect(wrapper.findAll('button').some(item => item.text().trim() === '知识管理')).toBe(false)
  })

  it('有后台管理权限时点击页签渲染管理容器', async () => {
    const wrapper = mountPage()
    await flushPromises()

    await modeTab(wrapper, '后台管理').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="admin"]').exists()).toBe(true)
  })

  it('有后台管理权限时点击本体建模页签渲染独立本体面板', async () => {
    const wrapper = mountPage()
    await flushPromises()

    await modeTab(wrapper, '本体建模').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="ontology"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="ontology"]').element.closest('.chatdata-tab-panel')).not.toBeNull()
    expect(wrapper.find('[data-test="admin"]').exists()).toBe(false)
  })

  it('有后台管理权限时“知识管理”位于本体建模之后并渲染独立页面', async () => {
    const wrapper = mountPage()
    await flushPromises()

    const labels = wrapper.findAll('button').map(item => item.text().trim()).filter(Boolean)
    expect(labels.indexOf('知识管理')).toBeGreaterThan(labels.indexOf('本体建模'))

    await modeTab(wrapper, '知识管理').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="knowledge"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="knowledge"]').element.closest('.chatdata-tab-panel')).not.toBeNull()
    expect(wrapper.find('[data-test="ontology"]').exists()).toBe(false)
  })
})
