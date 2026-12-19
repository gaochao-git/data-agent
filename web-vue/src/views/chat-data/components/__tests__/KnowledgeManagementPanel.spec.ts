import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import KnowledgeManagementPanel from '../knowledge/KnowledgeManagementPanel.vue'
import { generateKnowledgeWiki, getKnowledgeConceptGraph, getKnowledgeGenerationProgress, listKnowledgeBases, uploadKnowledgeRaw } from '../../api/knowledge'

const contextMenuItem = (label: string): HTMLButtonElement => {
  const button = Array.from(document.body.querySelectorAll<HTMLButtonElement>('[data-testid="knowledge-context-menu"] button'))
    .find(item => item.textContent?.trim() === label)
  if (!button) throw new Error(`未找到右键菜单项：${label}`)
  return button
}

vi.mock('echarts', () => ({
  init: vi.fn(() => ({ setOption: vi.fn(), on: vi.fn(), dispose: vi.fn(), resize: vi.fn(), clear: vi.fn() })),
}))
import type { KnowledgeState } from '../../types/knowledge'

const state: KnowledgeState = {
  raw: [],
  wiki: [],
  graph: { nodes: [], edges: [] },
  stats: {
    raw_count: 0,
    wiki_count: 0,
    reviewed_count: 0,
    draft_count: 0,
    node_count: 0,
    edge_count: 0,
    uncited_count: 0,
    isolated_count: 0,
  },
}

const getKnowledgeState = vi.fn(async (_knowledgeBaseId: string) => ({ status: 'success', msg: '获取成功', code: 2000, data: state }))
const applyGeneratedWikiMock = vi.fn(async (_knowledgeBaseId: string, _wikiId: string) => ({ status: 'success', msg: '已应用', code: 2000, data: { ...state, wiki: state.wiki } }))

vi.mock('../../api/knowledge', () => ({
  getKnowledgeState: (knowledgeBaseId: string) => getKnowledgeState(knowledgeBaseId),
  getKnowledgeConceptGraph: vi.fn(async () => ({ status: 'success', msg: '获取成功', code: 2000, data: { available: false, nodes: [], edges: [], stats: { node_count: 0, edge_count: 0, community_count: 0, truncated: false, total_node_count: 0, total_edge_count: 0 } } })),
  getKnowledgeGenerationProgress: vi.fn(async () => ({ status: 'success', msg: '获取成功', code: 2000, data: { status: 'idle', stage: '' } })),
  getKnowledgeRawFile: vi.fn(async () => ({ size: 4, type: 'text/plain', text: async () => '预览原文' })),
  listKnowledgeBases: vi.fn(async () => ({ status: 'success', msg: '获取成功', code: 2000, data: { bases: [{ id: 'kb-aaaaaaaaaaaa', name: '测试知识库', created_by: '管理员' }] } })),
  createKnowledgeBase: vi.fn(),
  uploadKnowledgeRaw: vi.fn(),
  createKnowledgeWiki: vi.fn(),
  createKnowledgeWikiDirectory: vi.fn(),
  updateKnowledgeWiki: vi.fn(),
  generateKnowledgeWiki: vi.fn(),
  applyGeneratedWiki: (knowledgeBaseId: string, wikiId: string) => applyGeneratedWikiMock(knowledgeBaseId, wikiId),
  renameKnowledgeBase: vi.fn(),
  deleteKnowledgeBase: vi.fn(),
  renameKnowledgeRaw: vi.fn(),
  deleteKnowledgeRaw: vi.fn(),
  renameKnowledgeRawDirectory: vi.fn(),
  deleteKnowledgeRawDirectory: vi.fn(),
  deleteKnowledgeWiki: vi.fn(),
  renameKnowledgeWikiGroup: vi.fn(),
  deleteKnowledgeWikiGroup: vi.fn(),
}))

describe('KnowledgeManagementPanel', () => {
  it('展示 raw / Wiki 两个目录入口，并可切换分区', async () => {
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()

    expect(wrapper.text()).toContain('知识库')
    expect(wrapper.text()).toContain('测试知识库')
    expect(wrapper.find('[aria-label="面包屑导航"]').text()).toContain('测试知识库')
    const createBaseButton = wrapper.find('[data-testid="knowledge-create-base"]')
    expect(createBaseButton.exists()).toBe(true)
    expect(createBaseButton.text()).toBe('')
    expect(createBaseButton.attributes('aria-label')).toBe('新建知识库')
    expect(wrapper.find('[data-testid="knowledge-base-select"]').exists()).toBe(false)
    const baseButton = wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]')
    expect(baseButton.exists()).toBe(true)
    expect(baseButton.text()).not.toContain('管理员')
    expect(baseButton.attributes('aria-expanded')).toBe('false')
    await baseButton.trigger('mouseenter')
    await nextTick()
    const baseDetail = document.body.querySelector('[data-testid="knowledge-detail-card"]')
    expect(baseDetail?.textContent).toContain('管理员')
    expect(baseDetail?.textContent).toContain('创建时间')
    expect(baseDetail?.textContent).toContain('修改时间')
    document.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-detail-card"]')).toBeNull()
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').exists()).toBe(false)

    await baseButton.trigger('click')
    expect(baseButton.attributes('aria-expanded')).toBe('true')
    expect(wrapper.text()).toContain('原始资料')
    expect(wrapper.text()).toContain('Wiki 知识')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').exists()).toBe(true)

    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('暂无知识图谱数据')
    expect(wrapper.find('[data-testid="knowledge-import-raw"]').exists()).toBe(true)
    const inputClick = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {})
    await wrapper.find('[data-testid="knowledge-import-raw"]').trigger('click')
    expect(inputClick).toHaveBeenCalledTimes(1)
    await wrapper.find('[data-testid="knowledge-import-raw-directory"]').trigger('click')
    expect(inputClick).toHaveBeenCalledTimes(2)
    inputClick.mockRestore()
  })
})

describe('KnowledgeManagementPanel Wiki hierarchy and view/edit mode', () => {
  it('按主题聚类层级展示词条，右侧可切换 Markdown 查看与修改', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        wiki: [{
          id: 'wiki-test', title: '测试词条', content: '# 测试词条\n\n测试正文',
          source_ids: [], status: 'draft', created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
          group: 'Community 0', created_by: '张三',
        }],
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('主题 1')
    await wrapper.find('[data-testid="knowledge-wiki-group-Community 0"]').trigger('mouseenter')
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-detail-card"]')?.textContent).toContain('张三')
    await wrapper.find('[data-testid="knowledge-wiki-group-Community 0"]').trigger('mouseleave')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-wiki-tree"]').exists()).toBe(true)
    const groupButton = wrapper.find('[data-testid="knowledge-wiki-group-Community 0"]')
    expect(groupButton.find('i').classes()).toContain('fa-chevron-right')
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-test"]').exists()).toBe(false)
    await groupButton.trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-test"]').exists()).toBe(true)
    expect(groupButton.find('i').classes()).toContain('fa-chevron-down')
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-test"]').trigger('mouseenter')
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-detail-card"]')?.textContent).toContain('张三')
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-test"]').trigger('mouseleave')
    await nextTick()
    await groupButton.trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-test"]').exists()).toBe(false)
    await groupButton.trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-test"]').exists()).toBe(true)

    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-tree"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-directory-graph-placeholder"]').exists()).toBe(true)
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-tree"]').exists()).toBe(true)

    expect(wrapper.text()).toContain('面向人阅读和审核的 Markdown 知识页面')
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-test"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-view"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="面包屑导航"]').text()).toContain('主题 1')
    expect(wrapper.find('[aria-label="面包屑导航"]').text()).toContain('测试词条')
    expect(wrapper.text()).not.toContain('面向人阅读和审核的 Markdown 知识页面')
    expect(wrapper.text()).toContain('测试正文')
    expect(wrapper.find('[data-testid="knowledge-wiki-form"]').exists()).toBe(false)

    await wrapper.find('[data-testid="knowledge-wiki-edit"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-form"]').exists()).toBe(true)
    const form = wrapper.find('[data-testid="knowledge-wiki-form"]')
    expect(form.classes()).toContain('flex-1')
    expect(form.find('textarea').classes()).toContain('flex-1')
    expect(form.find('input[aria-label="Wiki 标题"]').exists()).toBe(false)
    expect(form.text()).not.toContain('所属目录')
    expect((wrapper.find('textarea').element as HTMLTextAreaElement).value).toContain('# 测试词条')

    await wrapper.find('[data-testid="knowledge-cancel-wiki-edit"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-view"]').exists()).toBe(true)

    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-view"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-directory-graph-placeholder"]').exists()).toBe(true)
  })
})

describe('KnowledgeManagementPanel raw directory hierarchy', () => {
  it('原始资料按层级目录展示，点击文件后右侧显示内容', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        raw: [{
          id: 'raw-tree-1', title: '样例文件.md', source_type: 'md', source_url: '', content: '原始资料内容',
          content_hash: 'abcdef123456', created_at: '2026-01-01T00:00:00+00:00',
          filename: '样例文件.md', source_path: 'docs/子目录/样例文件.md', file_size: 128, mime_type: 'text/markdown', created_by: '张三',
        }],
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-raw-tree"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-import-raw"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('docs')
    expect(wrapper.text()).not.toContain('子目录')
    expect(wrapper.find('[data-testid="knowledge-raw-node-raw-tree-1"]').exists()).toBe(false)
    await wrapper.find('[data-testid="knowledge-raw-folder-docs"]').trigger('mouseenter')
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-detail-card"]')?.textContent).toContain('张三')
    await wrapper.find('[data-testid="knowledge-raw-folder-docs"]').trigger('mouseleave')
    await nextTick()

    await wrapper.find('[data-testid="knowledge-raw-folder-docs"]').trigger('click')
    expect(wrapper.text()).toContain('子目录')
    await wrapper.find('[data-testid="knowledge-raw-folder-docs/子目录"]').trigger('click')

    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-raw-tree"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-directory-graph-placeholder"]').exists()).toBe(true)
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-raw-tree"]').exists()).toBe(true)

    expect(wrapper.text()).toContain('保存文章、论文、代码、PDF 等原始材料')
    await wrapper.find('[data-testid="knowledge-raw-node-raw-tree-1"]').trigger('mouseenter')
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-detail-card"]')?.textContent).toContain('张三')
    await wrapper.find('[data-testid="knowledge-raw-node-raw-tree-1"]').trigger('mouseleave')
    await nextTick()
    await wrapper.find('[data-testid="knowledge-raw-node-raw-tree-1"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-raw-detail"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('保存文章、论文、代码、PDF 等原始材料')
    expect(wrapper.text()).toContain('原始资料内容')
    const breadcrumb = wrapper.find('[aria-label="面包屑导航"]')
    expect(breadcrumb.text()).toContain('原始资料')
    expect(breadcrumb.text()).toContain('docs')
    expect(breadcrumb.text()).toContain('子目录')
    expect(breadcrumb.text()).toContain('样例文件.md')
    await breadcrumb.findAll('button').find(button => button.text() === '原始资料')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-raw-detail"]').exists()).toBe(false)
    expect(wrapper.find('[aria-label="面包屑导航"]').text()).not.toContain('样例文件.md')
    expect(wrapper.text()).toContain('保存文章、论文、代码、PDF 等原始材料')
  })
})


describe('KnowledgeManagementPanel sidebar resize', () => {
  it('拖动分隔条可调整侧栏宽度，刷新后恢复 320', async () => {
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    const initialWidth = Number.parseInt((wrapper.find('aside').element as HTMLElement).style.width, 10)
    expect(initialWidth).toBe(320)
    expect(wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').text()).not.toContain('管理员')
    const resizer = wrapper.get('[data-testid="knowledge-sidebar-resizer"]')
    expect(resizer.classes()).toContain('w-2')
    expect(resizer.find('div').classes()).toContain('bg-black/[0.15]')

    await wrapper.find('[data-testid="knowledge-sidebar-resizer"]').trigger('mousedown', { clientX: 300 })
    window.dispatchEvent(new MouseEvent('mousemove', { clientX: 380 }))
    await nextTick()
    expect(Number.parseInt((wrapper.find('aside').element as HTMLElement).style.width, 10)).toBe(400)
    expect(wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').text()).toContain('管理员')
    window.dispatchEvent(new MouseEvent('mouseup'))
    await wrapper.find('[data-testid="knowledge-sidebar-resizer"]').trigger('mousedown', { clientX: 300 })
    window.dispatchEvent(new MouseEvent('mousemove', { clientX: 2000 }))
    await nextTick()
    expect(Number.parseInt((wrapper.find('aside').element as HTMLElement).style.width, 10)).toBe(500)
    window.dispatchEvent(new MouseEvent('mouseup'))
    expect(window.localStorage.getItem('knowledge_sidebar_width_v2')).toBeNull()
    wrapper.unmount()

    const remounted = mount(KnowledgeManagementPanel)
    await flushPromises()
    expect(Number.parseInt((remounted.find('aside').element as HTMLElement).style.width, 10)).toBe(320)
    expect(remounted.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').text()).not.toContain('管理员')
    remounted.unmount()
  })
})


describe('KnowledgeManagementPanel pending generated update', () => {
  it('人工保留的 Wiki 显示有新生成版本并可显式应用', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        wiki: [{
          id: 'wiki-pending', title: '已修改页面', content: '# 已修改页面\n\n人工正文',
          source_ids: [], status: 'reviewed', created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
          group: 'Community 0', has_pending_update: true, manually_edited: true,
        }],
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-Community 0"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-pending"]').trigger('click')
    expect(wrapper.text()).toContain('有新生成版本')
    const applyButton = wrapper.find('[data-testid="knowledge-apply-generated-wiki"]')
    expect(applyButton.exists()).toBe(true)
    await applyButton.trigger('click')
    await flushPromises()
    expect(applyGeneratedWikiMock).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', 'wiki-pending')
  })
})

describe('KnowledgeManagementPanel uploaded raw preview', () => {
  it('选择没有内联 content 的上传文件时从文件接口读取并显示原文', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        raw: [{
          id: 'raw-uploaded-1', title: '说明.txt', source_type: 'txt', source_url: '', content: '',
          content_hash: 'abcdef123456', created_at: '2026-01-01T00:00:00+00:00',
          filename: '说明.txt', source_path: 'docs/说明.txt', file_size: 16, mime_type: 'text/plain',
        }],
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-raw-folder-docs"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-raw-node-raw-uploaded-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-raw-text"]').text()).toContain('预览原文')
  })
})

describe('KnowledgeManagementPanel Wiki links', () => {
  it('查看 Markdown 时 [[标题]] 与 .md 链接可跳到目标词条，并显示反向链接', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        wiki: [
          { id: 'wiki-a', title: 'A', generated_file: 'A.md', content: '关联 [[B]] 和 [C](C.md)', source_ids: [], status: 'draft', created_at: '', updated_at: '', group: 'Community 0' },
          { id: 'wiki-b', title: 'B', generated_file: 'B.md', content: 'B 正文', source_ids: [], status: 'draft', created_at: '', updated_at: '', group: 'Community 0' },
          { id: 'wiki-c', title: 'C', generated_file: 'C.md', content: 'C 正文', source_ids: [], status: 'draft', created_at: '', updated_at: '', group: 'Community 0' },
        ],
        graph: {
          nodes: [{ id: 'wiki:wiki-a', label: 'A', type: 'wiki', degree: 2 }, { id: 'wiki:wiki-b', label: 'B', type: 'wiki', degree: 1 }, { id: 'wiki:wiki-c', label: 'C', type: 'wiki', degree: 1 }],
          edges: [
            { id: 'link:a:b', source: 'wiki:wiki-a', target: 'wiki:wiki-b', label: '关联' },
            { id: 'link:a:c', source: 'wiki:wiki-a', target: 'wiki:wiki-c', label: '关联' },
            { id: 'link:c:a', source: 'wiki:wiki-c', target: 'wiki:wiki-a', label: '关联' },
          ],
        },
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-Community 0"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-a"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-relations"]').text()).toContain('B')
    expect(wrapper.find('[data-testid="knowledge-wiki-relations"]').text()).toContain('反向链接')
    expect(wrapper.find('[data-testid="knowledge-wiki-relations"]').text()).toContain('C')

    await wrapper.find('a[href="#wiki:B"]').trigger('click')
    expect(wrapper.text()).toContain('B 正文')
    expect(wrapper.find('[data-testid="knowledge-wiki-relations"]').text()).toContain('A')

    await wrapper.find('[data-testid="knowledge-wiki-relations"] button').trigger('click')
    expect(wrapper.text()).toContain('关联')
    await wrapper.find('a[href="C.md"]').trigger('click')
    expect(wrapper.text()).toContain('C 正文')
  })
})

describe('KnowledgeManagementPanel sidebar top controls', () => {
  it('支持侧栏收起、目录默认收起、切换排序、全部展开/全部折叠', async () => {
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    expect((wrapper.find('aside').element as HTMLElement).style.display).not.toBe('none')
    expect(wrapper.find('[data-testid="knowledge-toggle-sidebar"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-toggle-sort"]').exists()).toBe(true)
    const toggleAllButton = wrapper.find('[data-testid="knowledge-toggle-all"]')
    expect(toggleAllButton.exists()).toBe(true)
    expect(toggleAllButton.attributes('title')).toBe('全部展开')
    const baseButton = wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]')
    expect(baseButton.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').exists()).toBe(false)

    await baseButton.trigger('click')
    expect(baseButton.attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').exists()).toBe(true)
    expect(toggleAllButton.attributes('title')).toBe('全部展开')

    await wrapper.find('[data-testid="knowledge-toggle-sidebar"]').trigger('click')
    expect((wrapper.find('aside').element as HTMLElement).style.display).toBe('none')
    expect(wrapper.find('[data-testid="knowledge-expand-sidebar"]').exists()).toBe(true)
    await wrapper.find('[data-testid="knowledge-expand-sidebar"]').trigger('click')
    expect((wrapper.find('aside').element as HTMLElement).style.display).not.toBe('none')

    await toggleAllButton.trigger('click')
    expect(baseButton.attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').exists()).toBe(true)
    expect(toggleAllButton.attributes('title')).toBe('全部折叠')
    await toggleAllButton.trigger('click')
    expect(baseButton.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').exists()).toBe(false)
    expect(toggleAllButton.attributes('title')).toBe('全部展开')

    expect(wrapper.find('[data-testid="knowledge-toggle-sort"]').attributes('title')).toBe('按名称排序')
    await wrapper.find('[data-testid="knowledge-toggle-sort"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-toggle-sort"]').attributes('title')).toBe('恢复默认排序')
  })
})


describe('KnowledgeManagementPanel node context menu', () => {
  it('右键知识库节点显示重命名和删除，点击别处关闭菜单', async () => {
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('contextmenu', { clientX: 120, clientY: 90 })
    await nextTick()
    const menu = document.body.querySelector('[data-testid="knowledge-context-menu"]')
    expect(menu?.textContent).toContain('重命名知识库')
    expect(menu?.textContent).toContain('删除知识库')

    document.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-context-menu"]')).toBeNull()
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel section context menus', () => {
  it('原始资料右键有上传文件/目录，Wiki 知识右键有新建目录/新建文件', async () => {
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('contextmenu', { clientX: 120, clientY: 80 })
    await nextTick()
    let menuText = document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent || ''
    expect(menuText).toContain('上传文件')
    expect(menuText).toContain('上传目录')
    document.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await nextTick()

    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('contextmenu', { clientX: 120, clientY: 110 })
    await flushPromises()
    menuText = document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent || ''
    expect(menuText).toContain('新建目录')
    expect(menuText).toContain('新建文件')
    document.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await nextTick()
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel base counts', () => {
  it('未选中的知识库也显示 raw / Wiki 数量', async () => {
    vi.mocked(listKnowledgeBases).mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        bases: [
          { id: 'kb-aaaaaaaaaaaa', name: '选中的知识库', raw_count: 9, wiki_count: 9 },
          { id: 'kb-bbbbbbbbbbbb', name: '未选中的知识库', raw_count: 4, wiki_count: 5 },
        ],
      },
    })
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { ...state, stats: { ...state.stats, raw_count: 2, wiki_count: 3 } },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').text()).toContain('2')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').text()).toContain('3')

    await wrapper.find('[data-testid="knowledge-base-folder-kb-bbbbbbbbbbbb"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').text()).toContain('2')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').text()).toContain('3')
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel wiki detail header actions', () => {
  it('Wiki 目录视图显示生成按钮，进入词条后只保留状态和修改操作', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        stats: { ...state.stats, raw_count: 1, wiki_count: 1 },
        raw: [{
          id: 'raw-header-1', title: '资料.md', source_type: 'md', source_url: '', content: '资料内容',
          content_hash: 'abcdef123456', created_at: '2026-01-01T00:00:00+00:00',
          filename: '资料.md', source_path: '资料.md', file_size: 32, mime_type: 'text/markdown',
        }],
        wiki: [{
          id: 'wiki-header-1', title: '词条标题', content: '# 词条内容', source_ids: [],
          status: 'draft', created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
          group: 'Community 0',
        }],
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-generate-wiki"]').exists()).toBe(true)

    await wrapper.find('[data-testid="knowledge-wiki-group-Community 0"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-header-1"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-generate-wiki"]').exists()).toBe(false)
    const detail = wrapper.find('[data-testid="knowledge-wiki-detail"]')
    expect(detail.find('[data-testid="knowledge-wiki-edit"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-wiki-edit"]').exists()).toBe(true)
    expect(detail.find('h2').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel expand all', () => {
  it('全部展开会展开知识库、raw 嵌套目录和 Wiki 主题，再点全部折叠收起', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        raw: [{
          id: 'raw-expand-1', title: '深层文件.md', source_type: 'md', source_url: '', content: '正文',
          content_hash: 'abcdef123456', created_at: '2026-01-01T00:00:00+00:00',
          filename: '深层文件.md', source_path: 'docs/子目录/深层文件.md', file_size: 32, mime_type: 'text/markdown',
        }],
        wiki: [{
          id: 'wiki-expand-1', title: '展开词条', content: '# 展开词条', source_ids: [],
          status: 'draft', created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
          group: 'Community 0',
        }],
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    const toggleAll = wrapper.get('[data-testid="knowledge-toggle-all"]')
    expect(toggleAll.attributes('title')).toBe('全部展开')
    await toggleAll.trigger('click')
    expect(wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-raw-folder-docs/子目录"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-raw-node-raw-expand-1"]').exists()).toBe(true)

    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    const group = wrapper.find('[data-testid="knowledge-wiki-group-Community 0"]')
    expect(group.find('i').classes()).toContain('fa-chevron-down')
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-expand-1"]').exists()).toBe(true)

    expect(toggleAll.attributes('title')).toBe('全部折叠')
    await toggleAll.trigger('click')
    expect(wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-expand-1"]').exists()).toBe(false)
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel context-menu subtree expansion', () => {
  it('左键只展开当前目录，右键展开/折叠当前目录下所有层级', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        raw: [{
          id: 'raw-context-1', title: '深层文件.md', source_type: 'md', source_url: '', content: '正文',
          content_hash: 'abcdef123456', created_at: '2026-01-01T00:00:00+00:00',
          filename: '深层文件.md', source_path: 'docs/子目录/深层文件.md', file_size: 32, mime_type: 'text/markdown',
        }],
        wiki: [{
          id: 'wiki-context-1', title: '展开词条', content: '# 展开词条', source_ids: [],
          status: 'draft', created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
          group: 'Community 0',
        }],
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    const baseButton = wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]')
    await baseButton.trigger('click')
    expect(baseButton.attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').attributes('aria-expanded')).toBe('false')

    await baseButton.trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent).toContain('展开目录')
    contextMenuItem('展开目录').click()
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-raw-folder-docs/子目录"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-raw-node-raw-context-1"]').exists()).toBe(true)

    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-context-1"]').exists()).toBe(true)

    await baseButton.trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent).toContain('折叠目录')
    contextMenuItem('折叠目录').click()
    await flushPromises()
    expect(baseButton.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').exists()).toBe(false)
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel all-base expand', () => {
  it('全部展开会加载并展开所有知识库的所有目录和主题', async () => {
    vi.mocked(listKnowledgeBases).mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        bases: [
          { id: 'kb-aaaaaaaaaaaa', name: '知识库 A', raw_count: 1, wiki_count: 1 },
          { id: 'kb-bbbbbbbbbbbb', name: '知识库 B', raw_count: 1, wiki_count: 1 },
        ],
      },
    })
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        raw: [{
          id: 'raw-all-a', title: 'a.md', source_type: 'md', source_url: '', content: 'A',
          content_hash: 'a', created_at: '', filename: 'a.md', source_path: 'docs/a.md', file_size: 1, mime_type: 'text/markdown',
        }],
        wiki: [{
          id: 'wiki-all-a', title: 'A 词条', content: '# A', source_ids: [], status: 'draft',
          created_at: '', updated_at: '', group: 'Community 0',
        }],
      },
    })
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        raw: [{
          id: 'raw-all-b', title: 'b.md', source_type: 'md', source_url: '', content: 'B',
          content_hash: 'b', created_at: '', filename: 'b.md', source_path: 'notes/deep/b.md', file_size: 1, mime_type: 'text/markdown',
        }],
        wiki: [{
          id: 'wiki-all-b', title: 'B 词条', content: '# B', source_ids: [], status: 'draft',
          created_at: '', updated_at: '', group: 'Community 0',
        }],
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-toggle-all"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-base-folder-kb-bbbbbbbbbbbb"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-section-kb-bbbbbbbbbbbb-raw"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-section-kb-bbbbbbbbbbbb-wiki"]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-raw-node-raw-all-b"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-all-b"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-raw-node-raw-all-a"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-all-a"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-toggle-all"]').attributes('title')).toBe('全部折叠')

    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-all-b"]').trigger('click')
    expect(wrapper.find('[aria-label="面包屑导航"]').text()).toContain('知识库 B')
    expect(wrapper.find('[aria-label="面包屑导航"]').text()).toContain('B 词条')
    expect(wrapper.find('[data-testid="knowledge-wiki-view"]').text()).toContain('B')
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel upload hidden filtering', () => {
  it('目录上传跳过隐藏目录和隐藏文件，只上传普通文件', async () => {
    vi.mocked(uploadKnowledgeRaw).mockResolvedValue({
      status: 'success', msg: '上传成功', code: 2000,
      data: {} as never,
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    const input = wrapper.get('[data-testid="knowledge-raw-directory-input"]').element as HTMLInputElement
    const hiddenDirFile = new File(['h'], 'config', { type: 'text/plain' })
    Object.defineProperty(hiddenDirFile, 'webkitRelativePath', { value: '晋升/.git/config' })
    const hiddenFile = new File(['h'], '.env', { type: 'text/plain' })
    Object.defineProperty(hiddenFile, 'webkitRelativePath', { value: '晋升/.env' })
    const visibleFile = new File(['v'], '材料.txt', { type: 'text/plain' })
    Object.defineProperty(visibleFile, 'webkitRelativePath', { value: '晋升/材料.txt' })
    Object.defineProperty(input, 'files', { value: [hiddenDirFile, hiddenFile, visibleFile], configurable: true })
    await wrapper.get('[data-testid="knowledge-raw-directory-input"]').trigger('change')
    await flushPromises()
    expect(vi.mocked(uploadKnowledgeRaw)).toHaveBeenCalledTimes(1)
    expect(vi.mocked(uploadKnowledgeRaw).mock.calls[0]?.[1]).toBe(visibleFile)
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel generation stage progress', () => {
  it('生成期间轮询后端阶段并显示在按钮上', async () => {
    const progressState = {
      ...state,
      raw: [{
        id: 'raw-progress-1', title: '资料.md', source_type: 'md', source_url: '', content: '正文',
        content_hash: 'p', created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
        filename: '资料.md', source_path: '资料.md', file_size: 4, mime_type: 'text/markdown',
      }],
    }
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: progressState,
    })
    let resolveGenerate!: (response: unknown) => void
    vi.mocked(generateKnowledgeWiki).mockReturnValueOnce(new Promise(resolve => { resolveGenerate = resolve }) as never)
    vi.mocked(getKnowledgeGenerationProgress).mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { status: 'running', stage: 'Graphify 正在抽取知识', logs: '[graphify extract] scanning…' },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-generate-wiki"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-generate-wiki"]').text()).toContain('Graphify 正在抽取知识')
    expect(wrapper.find('[data-testid="knowledge-generate-wiki"]').text()).toContain('0s')
    expect(wrapper.find('[data-testid="knowledge-generation-logs"]').text()).toContain('scanning')

    resolveGenerate({
      status: 'success', msg: '成功', code: 2000,
      data: { created: 0, updated: 0, unchanged: 0, skipped: 0, generated: 0, state: progressState },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-generate-wiki"]').text()).toContain('从 raw 生成 Wiki')
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel Graphify concept graph view', () => {
  it('目录图可在引用/双链图和 Graphify 概念图之间切换', async () => {
    vi.mocked(getKnowledgeConceptGraph).mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        available: true,
        nodes: [
          { id: 'n1', label: '晋升概念', type: 'document', community: '主题一', source_file: '晋升.md', source_location: 'L1', degree: 1 },
        ],
        edges: [
          { source: 'n1', target: 'n1', relation: 'references', confidence: 'EXTRACTED', confidence_score: 1, source_file: '晋升.md' },
        ],
        stats: { node_count: 1, edge_count: 1, community_count: 1, truncated: false, total_node_count: 1, total_edge_count: 1 },
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-graph-tab-relations"]').attributes('aria-selected')).toBe('true')
    await wrapper.find('[data-testid="knowledge-graph-tab-concept"]').trigger('click')
    await flushPromises()
    expect(vi.mocked(getKnowledgeConceptGraph)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa')
    expect(wrapper.find('[data-testid="knowledge-concept-graph-placeholder"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-graph-chart"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('1 个节点 · 1 条关系')

    await wrapper.find('[data-testid="knowledge-graph-tab-relations"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-directory-graph-placeholder"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
