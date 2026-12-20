import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { ElMessageBox } from 'element-plus'
import KnowledgeManagementPanel from '../knowledge/KnowledgeManagementPanel.vue'
import KnowledgeGraphDirectory from '../knowledge/KnowledgeGraphDirectory.vue'
import KnowledgeViewPane from '../knowledge/KnowledgeViewPane.vue'
import KnowledgeRawPreview from '../knowledge/KnowledgeRawPreview.vue'
import { createKnowledgeRawDirectory, createKnowledgeWiki, createKnowledgeWikiDirectory, extractKnowledgeFlowRelations, extractKnowledgeWikiDirectory, moveKnowledgeRaw, moveKnowledgeRawDirectory, moveKnowledgeWiki, moveKnowledgeWikiGroup, generateKnowledgeView, generateKnowledgeWiki, getKnowledgeGenerationProgress, getKnowledgeRawFile, getKnowledgeRawOfficePreview, listKnowledgeBases, renderKnowledgeViewArchifyHtml, updateKnowledgeWiki, uploadKnowledgeRaw } from '../../api/knowledge'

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
  getKnowledgeGenerationProgress: vi.fn(async () => ({ status: 'success', msg: '获取成功', code: 2000, data: { status: 'idle', stage: '' } })),
  getKnowledgeRawFile: vi.fn(async () => ({ size: 4, type: 'text/plain', text: async () => '预览原文' })),
  getKnowledgeRawOfficePreview: vi.fn(),
  listKnowledgeBases: vi.fn(async () => ({ status: 'success', msg: '获取成功', code: 2000, data: { bases: [{ id: 'kb-aaaaaaaaaaaa', name: '测试知识库', created_by: '管理员' }] } })),
  createKnowledgeBase: vi.fn(),
  uploadKnowledgeRaw: vi.fn(),
  createKnowledgeWiki: vi.fn(),
  createKnowledgeRawDirectory: vi.fn(),
  createKnowledgeWikiDirectory: vi.fn(),
  updateKnowledgeWiki: vi.fn(),
  generateKnowledgeWiki: vi.fn(),
  generateKnowledgeView: vi.fn(),
  renderKnowledgeViewArchifyHtml: vi.fn(),
  extractKnowledgeFlowRelations: vi.fn(async () => ({ status: 'success', msg: '已抽取', code: 2000, data: { created: 0, skipped: 0, relation_labels: {} } })),
  extractKnowledgeWikiDirectory: vi.fn(),
  moveKnowledgeRaw: vi.fn(),
  moveKnowledgeRawDirectory: vi.fn(),
  moveKnowledgeWiki: vi.fn(),
  moveKnowledgeWikiGroup: vi.fn(),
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
    expect(wrapper.text()).toContain('暂无引用/双链数据')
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

  it('docx raw 文件走 Office 预览接口并显示渲染后的 iframe', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state,
        raw: [{
          id: 'raw-office-1', title: '年度述职.docx', source_type: 'docx', source_url: '', content: '',
          content_hash: 'officehash', created_at: '2026-01-01T00:00:00+00:00',
          filename: '年度述职.docx', source_path: '年度述职.docx', file_size: 1024,
          mime_type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        }],
      },
    })
    vi.mocked(getKnowledgeRawOfficePreview).mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { available: true, renderer: 'officecli-html', html: '<html><body><p>述职正文预览</p></body></html>', truncated: false },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-raw-node-raw-office-1"]').trigger('click')
    await flushPromises()
    expect(vi.mocked(getKnowledgeRawOfficePreview)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', 'raw-office-1')
    const frame = wrapper.find('iframe[title="Office 文件预览"]')
    expect(frame.exists()).toBe(true)
    expect(frame.attributes('srcdoc')).toContain('述职正文预览')
    expect(frame.attributes('srcdoc')).toContain('data-chatdata-hide-office-title')
    wrapper.unmount()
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
  it('原始资料右键有上传文件/目录，Wiki 知识右键有新建文件夹/新建文件', async () => {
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
    expect(menuText).toContain('新建文件夹')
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
  it('Wiki 目录视图不再显示旧 Graphify 生成按钮，进入词条后只保留状态和修改操作', async () => {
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
    expect(wrapper.find('[data-testid="knowledge-generate-wiki"]').exists()).toBe(false)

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


describe('KnowledgeRawPreview PDF sidebar', () => {
  it('PDF 预览 iframe 默认折叠侧边栏', async () => {
    const raw = {
      id: 'raw-pdf-sidebar-1', title: '法规.pdf', source_type: 'pdf', source_url: '', content: '',
      content_hash: 'p', created_at: '', filename: '法规.pdf', source_path: '法规.pdf', file_size: 100, mime_type: 'application/pdf',
    }
    vi.mocked(getKnowledgeRawFile).mockResolvedValueOnce({ size: 100, type: 'application/pdf', text: async () => '' } as never)
    const createObjectURL = vi.fn(() => 'blob:mock-pdf')
    const originalCreate = URL.createObjectURL
    const originalRevoke = URL.revokeObjectURL
    URL.createObjectURL = createObjectURL
    URL.revokeObjectURL = vi.fn()
    try {
      const wrapper = mount(KnowledgeRawPreview, { props: { raw, knowledgeBaseId: 'kb-aaaaaaaaaaaa' } })
      await flushPromises()
      const frame = wrapper.find('iframe[title="原始资料 PDF 预览"]')
      expect(frame.exists()).toBe(true)
      expect(frame.attributes('src')).toBe('blob:mock-pdf#navpanes=0&pagemode=none')
      wrapper.unmount()
    } finally {
      URL.createObjectURL = originalCreate
      URL.revokeObjectURL = originalRevoke
    }
  })
})

describe('KnowledgeManagementPanel upload hidden filtering', () => {
  it('目录上传跳过隐藏目录/文件、压缩包和缓存构建垃圾，只上传普通文件', async () => {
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
    const ignored = [
      ['晋升/归档.zip', '资料.zip'],
      ['晋升/归档.7Z', '资料.7Z'],
      ['晋升/录音.mp3', '录音.mp3'],
      ['晋升/旧文档.doc', '旧文档.doc'],
      ['晋升/程序.exe', '程序.exe'],
      ['晋升/__pycache__/cache.pyc', 'cache.pyc'],
      ['晋升/dist/bundle.js', 'bundle.js'],
      ['晋升/__MACOSX/._a.txt', '._a.txt'],
      ['晋升/Thumbs.db', 'Thumbs.db'],
      ['晋升/~$述职稿.docx', '~$述职稿.docx'],
    ].map(([relativePath, name]) => {
      const file = new File(['x'], name!, { type: 'application/octet-stream' })
      Object.defineProperty(file, 'webkitRelativePath', { value: relativePath })
      return file
    })
    const previewOnlyFile = new File(['c'], '样式.css', { type: 'text/css' })
    Object.defineProperty(previewOnlyFile, 'webkitRelativePath', { value: '晋升/样式.css' })
    Object.defineProperty(input, 'files', { value: [...ignored, hiddenDirFile, hiddenFile, visibleFile, previewOnlyFile], configurable: true })
    await wrapper.get('[data-testid="knowledge-raw-directory-input"]').trigger('change')
    await flushPromises()
    expect(vi.mocked(uploadKnowledgeRaw)).toHaveBeenCalledTimes(2)
    expect(vi.mocked(uploadKnowledgeRaw).mock.calls[0]?.[1]).toBe(visibleFile)
    expect(vi.mocked(uploadKnowledgeRaw).mock.calls[1]?.[1]).toBe(previewOnlyFile)
    const accept = wrapper.get('[data-testid="knowledge-raw-file-input"]').attributes('accept') || ''
    expect(accept).toContain('.css')
    expect(accept).not.toContain('.zip')
    expect(accept).not.toContain('.mp3')
    expect(accept).not.toContain('.doc,')
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel Wiki 嵌套目录', () => {
  it('父目录展开后显示按路径层级缩进的子目录', async () => {
    const nestedState = { ...state, wiki_directories: ['安全场景', '安全场景/权限'] }
    getKnowledgeState.mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: nestedState })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    const parent = wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]')
    expect(parent.exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-wiki-group-安全场景/权限"]').exists()).toBe(false)
    await parent.trigger('click')
    await nextTick()
    const child = wrapper.find('[data-testid="knowledge-wiki-group-安全场景/权限"]')
    expect(child.exists()).toBe(true)
    expect(child.element.parentElement?.style.paddingLeft).toBe('12px')
    wrapper.unmount()
  })

  it('右键场景目录支持新建文件夹，成功后自动展开父级并显示子目录', async () => {
    const sceneState = { ...state, wiki_directories: ['安全场景'] }
    const afterState = { ...sceneState, wiki_directories: ['安全场景', '安全场景/权限治理'] }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: sceneState })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: afterState })
    vi.mocked(createKnowledgeWikiDirectory).mockResolvedValueOnce({
      status: 'success', msg: 'Wiki 目录已创建', code: 2000, data: { name: '安全场景/权限治理' },
    })
    const prompt = vi.spyOn(ElMessageBox, 'prompt').mockResolvedValueOnce({ value: '权限治理', action: 'confirm' } as never)
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent).toContain('新建文件夹')
    contextMenuItem('新建文件夹').click()
    await flushPromises()
    expect(vi.mocked(createKnowledgeWikiDirectory)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', '安全场景/权限治理')
    expect(wrapper.find('[data-testid="knowledge-wiki-group-安全场景/权限治理"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').attributes('aria-expanded')).toBe('true')
    prompt.mockRestore()
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel Wiki 拖拽移动', () => {
  it('拖 Wiki 到目录、拖文件夹到另一个目录会调用移动 API 并刷新层级', async () => {
    const draggedWiki = {
      id: 'wiki-drag-1', title: '规则草稿', content: '正文', source_ids: [], status: 'draft' as const,
      created_at: '', updated_at: '', group: '安全场景', origin: 'llm_wiki' as const,
    }
    const state1 = { ...state, wiki: [draggedWiki], wiki_directories: ['安全场景', '安全场景/权限', '其他场景'] }
    const state2 = { ...state1, wiki: [{ ...draggedWiki, group: '安全场景/权限' }] }
    const state3 = { ...state2, wiki_directories: ['安全场景', '安全场景/权限', '安全场景/其他场景'] }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state1 })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state2 })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state3 })
    vi.mocked(moveKnowledgeWiki).mockResolvedValueOnce({ status: 'success', msg: 'Wiki 已移动', code: 2000, data: state2.wiki[0]! })
    vi.mocked(moveKnowledgeWikiGroup).mockResolvedValueOnce({
      status: 'success', msg: 'Wiki 文件夹已移动', code: 2000, data: { name: '安全场景/其他场景', updated: 0 },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').trigger('click')
    await nextTick()
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-drag-1"]').trigger('dragstart', { dataTransfer })
    const groupTarget = wrapper.find('[data-testid="knowledge-wiki-group-安全场景/权限"]')
    await groupTarget.trigger('dragover', { dataTransfer })
    await nextTick()
    expect(groupTarget.classes()).toContain('ring-1')
    await groupTarget.trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeWiki)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', 'wiki-drag-1', '安全场景/权限')

    await wrapper.find('[data-testid="knowledge-wiki-group-其他场景"]').trigger('dragstart', { dataTransfer })
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').trigger('dragover', { dataTransfer })
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeWikiGroup)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', '其他场景', '安全场景')
    expect(wrapper.find('[data-testid="knowledge-wiki-group-安全场景/其他场景"]').exists()).toBe(true)
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel 多选拖拽', () => {
  it('Ctrl/⌘ 点击多选 Wiki 文件后拖动会移动全部选中项', async () => {
    vi.mocked(moveKnowledgeWiki).mockReset()
    const makeWiki = (id: string, title: string) => ({
      id, title, content: '正文', source_ids: [], status: 'draft' as const,
      created_at: '', updated_at: '', group: '安全场景', origin: 'llm_wiki' as const,
    })
    const first = makeWiki('wiki-multi-1', '规则一')
    const second = makeWiki('wiki-multi-2', '规则二')
    const state1 = { ...state, wiki: [first, second], wiki_directories: ['安全场景', '安全场景/目标'] }
    const state2 = { ...state1, wiki: [{ ...first, group: '安全场景/目标' }, { ...second, group: '安全场景/目标' }] }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state1 })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state2 })
    vi.mocked(moveKnowledgeWiki)
      .mockResolvedValueOnce({ status: 'success', msg: '已移动', code: 2000, data: state2.wiki[0]! })
      .mockResolvedValueOnce({ status: 'success', msg: '已移动', code: 2000, data: state2.wiki[1]! })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').trigger('click')
    await nextTick()
    const firstNode = wrapper.find('[data-testid="knowledge-wiki-node-wiki-multi-1"]')
    const secondNode = wrapper.find('[data-testid="knowledge-wiki-node-wiki-multi-2"]')
    await firstNode.trigger('click', { metaKey: true })
    await secondNode.trigger('click', { ctrlKey: true })
    await nextTick()
    expect(firstNode.classes()).toContain('ring-1')
    expect(secondNode.classes()).toContain('ring-1')
    expect(wrapper.find('[data-testid="knowledge-node-detail"]').exists()).toBe(false)

    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    await firstNode.trigger('dragstart', { dataTransfer })
    const target = wrapper.find('[data-testid="knowledge-wiki-group-安全场景/目标"]')
    await target.trigger('dragover', { dataTransfer })
    await target.trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeWiki)).toHaveBeenCalledTimes(2)
    expect(vi.mocked(moveKnowledgeWiki)).toHaveBeenNthCalledWith(1, 'kb-aaaaaaaaaaaa', 'wiki-multi-1', '安全场景/目标')
    expect(vi.mocked(moveKnowledgeWiki)).toHaveBeenNthCalledWith(2, 'kb-aaaaaaaaaaaa', 'wiki-multi-2', '安全场景/目标')
    wrapper.unmount()
  })

  it('Ctrl/⌘ 多选两个 Wiki 文件夹后拖动会移动两个子树', async () => {
    vi.mocked(moveKnowledgeWikiGroup).mockReset()
    const state1 = { ...state, wiki: [], wiki_directories: ['安全场景', '安全场景/目标', '文件夹A', '文件夹B'] }
    const state2 = { ...state1, wiki_directories: ['安全场景', '安全场景/目标', '安全场景/目标/文件夹A', '安全场景/目标/文件夹B'] }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state1 })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state2 })
    vi.mocked(moveKnowledgeWikiGroup)
      .mockResolvedValueOnce({ status: 'success', msg: '已移动', code: 2000, data: { name: '安全场景/目标/文件夹A', updated: 0 } })
      .mockResolvedValueOnce({ status: 'success', msg: '已移动', code: 2000, data: { name: '安全场景/目标/文件夹B', updated: 0 } })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').trigger('click')
    await nextTick()
    await wrapper.find('[data-testid="knowledge-wiki-group-文件夹A"]').trigger('click', { metaKey: true })
    await wrapper.find('[data-testid="knowledge-wiki-group-文件夹B"]').trigger('click', { metaKey: true })
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    await wrapper.find('[data-testid="knowledge-wiki-group-文件夹A"]').trigger('dragstart', { dataTransfer })
    const target = wrapper.find('[data-testid="knowledge-wiki-group-安全场景/目标"]')
    await target.trigger('dragover', { dataTransfer })
    await target.trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeWikiGroup)).toHaveBeenCalledTimes(2)
    expect(vi.mocked(moveKnowledgeWikiGroup)).toHaveBeenNthCalledWith(1, 'kb-aaaaaaaaaaaa', '文件夹A', '安全场景/目标')
    expect(vi.mocked(moveKnowledgeWikiGroup)).toHaveBeenNthCalledWith(2, 'kb-aaaaaaaaaaaa', '文件夹B', '安全场景/目标')
    expect(wrapper.find('[data-testid="knowledge-wiki-group-安全场景/目标/文件夹A"]').exists()).toBe(true)
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel 原始资料文件夹与拖拽', () => {
  it('原始资料树显示只有空目录的层级，父目录展开后显示子目录', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { ...state, raw: [], raw_directories: ['法规', '法规/原文'] },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-raw-tree"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-raw-folder-法规"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-raw-folder-法规/原文"]').exists()).toBe(false)
    await wrapper.find('[data-testid="knowledge-raw-folder-法规"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-raw-folder-法规/原文"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('原始资料目录右键支持新建文件夹，成功后展开父级并显示新文件夹', async () => {
    const firstState = { ...state, raw: [], raw_directories: ['法规'] }
    const afterState = { ...firstState, raw_directories: ['法规', '法规/原文'] }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: firstState })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: afterState })
    vi.mocked(createKnowledgeRawDirectory).mockResolvedValueOnce({ status: 'success', msg: '已创建', code: 2000, data: { path: '法规/原文' } })
    const prompt = vi.spyOn(ElMessageBox, 'prompt').mockResolvedValueOnce({ value: '原文', action: 'confirm' } as never)
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-raw-folder-法规"]').trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent).toContain('新建文件夹')
    contextMenuItem('新建文件夹').click()
    await flushPromises()
    expect(vi.mocked(createKnowledgeRawDirectory)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', '法规/原文')
    expect(wrapper.find('[data-testid="knowledge-raw-folder-法规/原文"]').exists()).toBe(true)
    prompt.mockRestore()
    wrapper.unmount()
  })

  it('拖 raw 文件到文件夹、拖文件夹到另一个文件夹会调移动 API 并刷新', async () => {
    const raw = {
      id: 'raw-drag-1', title: '规则.txt', source_type: 'txt', source_url: '', content: '正文',
      content_hash: 'hash', created_at: '', filename: '规则.txt', source_path: '安全场景/规则.txt',
      file_size: 4, mime_type: 'text/plain',
    }
    const state1 = { ...state, raw: [raw], raw_directories: ['安全场景', '安全场景/权限', '其他场景'] }
    const state2 = { ...state1, raw: [{ ...raw, source_path: '安全场景/权限/规则.txt' }] }
    const state3 = { ...state2, raw_directories: ['安全场景', '安全场景/权限', '安全场景/其他场景'] }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state1 })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state2 })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state3 })
    vi.mocked(moveKnowledgeRaw).mockResolvedValueOnce({ status: 'success', msg: '已移动', code: 2000, data: state2.raw[0]! })
    vi.mocked(moveKnowledgeRawDirectory).mockResolvedValueOnce({ status: 'success', msg: '已移动', code: 2000, data: { path: '安全场景/其他场景', moved: 0 } })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-raw-folder-安全场景"]').trigger('click')
    await nextTick()
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    await wrapper.find('[data-testid="knowledge-raw-node-raw-drag-1"]').trigger('dragstart', { dataTransfer })
    const target = wrapper.find('[data-testid="knowledge-raw-folder-安全场景/权限"]')
    await target.trigger('dragover', { dataTransfer })
    await nextTick()
    expect(target.classes()).toContain('ring-1')
    await target.trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeRaw)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', 'raw-drag-1', '安全场景/权限')

    await wrapper.find('[data-testid="knowledge-raw-folder-其他场景"]').trigger('dragstart', { dataTransfer })
    await wrapper.find('[data-testid="knowledge-raw-folder-安全场景"]').trigger('dragover', { dataTransfer })
    await wrapper.find('[data-testid="knowledge-raw-folder-安全场景"]').trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeRawDirectory)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', '其他场景', '安全场景')
    expect(wrapper.find('[data-testid="knowledge-raw-folder-安全场景/其他场景"]').exists()).toBe(true)
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel raw 目录上传文件', () => {
  it('raw 目录右键上传文件时 relative_path 自动带目标目录前缀', async () => {
    const uploaded = {
      id: 'raw-upload-dir-1', title: '新资料.txt', source_type: 'txt', source_url: '', content: '内容',
      content_hash: 'hash', created_at: '', filename: '新资料.txt', source_path: '法规/新资料.txt',
      file_size: 4, mime_type: 'text/plain',
    }
    const initialState = { ...state, raw: [], raw_directories: ['法规'] }
    const afterState = { ...initialState, raw: [uploaded] }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: initialState })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: afterState })
    vi.mocked(uploadKnowledgeRaw).mockReset().mockResolvedValueOnce({ status: 'success', msg: '上传成功', code: 2000, data: uploaded })
    const clickSpy = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {})
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-raw-folder-法规"]').trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent).toContain('上传文件')
    contextMenuItem('上传文件').click()
    await flushPromises()
    expect(clickSpy).toHaveBeenCalled()
    const input = wrapper.find('[data-testid="knowledge-raw-file-input"]')
    const file = new File(['内容'], '新资料.txt', { type: 'text/plain' })
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(vi.mocked(uploadKnowledgeRaw)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', file, '法规/新资料.txt')
    expect(wrapper.find('[data-testid="knowledge-raw-node-raw-upload-dir-1"]').exists()).toBe(true)
    clickSpy.mockRestore()
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel raw 跨分区上传', () => {
  it('在 Wiki 分区右键 raw 目录上传目录会切到 raw 并触发隐藏 input', async () => {
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { ...state, raw: [], raw_directories: ['法规'] },
    })
    const clickSpy = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {})
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-raw-folder-法规"]').exists()).toBe(true)
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-raw-content"]').exists()).toBe(false)

    await wrapper.find('[data-testid="knowledge-raw-folder-法规"]').trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-raw-content"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-raw-directory-input"]').exists()).toBe(true)
    contextMenuItem('上传目录').click()
    await flushPromises()
    expect(clickSpy).toHaveBeenCalled()
    clickSpy.mockRestore()
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel 多选 raw 拖拽', () => {
  it('Ctrl/⌘ 点击多选两个 raw 文件后拖动会移动全部选中项', async () => {
    vi.mocked(moveKnowledgeRaw).mockReset()
    const makeRaw = (id: string, name: string) => ({
      id, title: name, source_type: 'txt', source_url: '', content: '正文', content_hash: id,
      created_at: '', filename: name, source_path: `安全场景/${name}`, file_size: 4, mime_type: 'text/plain',
    })
    const first = makeRaw('raw-multi-1', '规则一.txt')
    const second = makeRaw('raw-multi-2', '规则二.txt')
    const state1 = { ...state, raw: [first, second], raw_directories: ['安全场景', '安全场景/目标'] }
    const state2 = {
      ...state1,
      raw: [{ ...first, source_path: '安全场景/目标/规则一.txt' }, { ...second, source_path: '安全场景/目标/规则二.txt' }],
    }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state1 })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state2 })
    vi.mocked(moveKnowledgeRaw)
      .mockResolvedValueOnce({ status: 'success', msg: '已移动', code: 2000, data: state2.raw[0]! })
      .mockResolvedValueOnce({ status: 'success', msg: '已移动', code: 2000, data: state2.raw[1]! })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-raw-folder-安全场景"]').trigger('click')
    await nextTick()
    const firstNode = wrapper.find('[data-testid="knowledge-raw-node-raw-multi-1"]')
    const secondNode = wrapper.find('[data-testid="knowledge-raw-node-raw-multi-2"]')
    await firstNode.trigger('click', { metaKey: true })
    await secondNode.trigger('click', { ctrlKey: true })
    await nextTick()
    expect(firstNode.classes()).toContain('ring-1')
    expect(secondNode.classes()).toContain('ring-1')
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    await firstNode.trigger('dragstart', { dataTransfer })
    const target = wrapper.find('[data-testid="knowledge-raw-folder-安全场景/目标"]')
    await target.trigger('dragover', { dataTransfer })
    await target.trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeRaw)).toHaveBeenCalledTimes(2)
    expect(vi.mocked(moveKnowledgeRaw)).toHaveBeenNthCalledWith(1, 'kb-aaaaaaaaaaaa', 'raw-multi-1', '安全场景/目标')
    expect(vi.mocked(moveKnowledgeRaw)).toHaveBeenNthCalledWith(2, 'kb-aaaaaaaaaaaa', 'raw-multi-2', '安全场景/目标')
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel Shift 范围选择', () => {
  it('Ctrl/⌘ 设锚点后 Shift 点击选择 Wiki 文件范围并一起拖动', async () => {
    vi.mocked(moveKnowledgeWiki).mockReset()
    const makeWiki = (id: string, title: string) => ({
      id, title, content: '正文', source_ids: [], status: 'draft' as const,
      created_at: '', updated_at: '', group: '安全场景', origin: 'llm_wiki' as const,
    })
    const items = [makeWiki('wiki-range-1', 'A'), makeWiki('wiki-range-2', 'B'), makeWiki('wiki-range-3', 'C')]
    const state1 = { ...state, wiki: items, wiki_directories: ['安全场景', '安全场景/目标'] }
    const state2 = { ...state1, wiki: items.map(item => ({ ...item, group: '安全场景/目标' })) }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state1 })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state2 })
    vi.mocked(moveKnowledgeWiki).mockResolvedValue({ status: 'success', msg: '已移动', code: 2000, data: state2.wiki[0]! })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').trigger('click')
    await nextTick()
    const nodes = [1, 2, 3].map(index => wrapper.find(`[data-testid="knowledge-wiki-node-wiki-range-${index}"]`))
    await nodes[0]!.trigger('click', { metaKey: true })
    await nodes[2]!.trigger('click', { shiftKey: true })
    await nextTick()
    expect(nodes.every(node => node.classes().includes('ring-1'))).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-node-detail"]').exists()).toBe(false)
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    await nodes[0]!.trigger('dragstart', { dataTransfer })
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景/目标"]').trigger('dragover', { dataTransfer })
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景/目标"]').trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeWiki)).toHaveBeenCalledTimes(3)
    expect(vi.mocked(moveKnowledgeWiki)).toHaveBeenNthCalledWith(1, 'kb-aaaaaaaaaaaa', 'wiki-range-1', '安全场景/目标')
    expect(vi.mocked(moveKnowledgeWiki)).toHaveBeenNthCalledWith(2, 'kb-aaaaaaaaaaaa', 'wiki-range-2', '安全场景/目标')
    expect(vi.mocked(moveKnowledgeWiki)).toHaveBeenNthCalledWith(3, 'kb-aaaaaaaaaaaa', 'wiki-range-3', '安全场景/目标')
    wrapper.unmount()
  })

  it('Ctrl/⌘ 设锚点后 Shift 点击选择 raw 文件范围并一起拖动', async () => {
    vi.mocked(moveKnowledgeRaw).mockReset()
    const makeRaw = (id: string, name: string) => ({
      id, title: name, source_type: 'txt', source_url: '', content: '正文', content_hash: id,
      created_at: '', filename: name, source_path: `安全场景/${name}`, file_size: 4, mime_type: 'text/plain',
    })
    const items = [makeRaw('raw-range-1', 'A.txt'), makeRaw('raw-range-2', 'B.txt'), makeRaw('raw-range-3', 'C.txt')]
    const state1 = { ...state, raw: items, raw_directories: ['安全场景', '安全场景/目标'] }
    const state2 = {
      ...state1,
      raw: items.map(item => ({ ...item, source_path: `安全场景/目标/${item.filename}` })),
    }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state1 })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state2 })
    vi.mocked(moveKnowledgeRaw).mockResolvedValue({ status: 'success', msg: '已移动', code: 2000, data: state2.raw[0]! })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-raw-folder-安全场景"]').trigger('click')
    await nextTick()
    const nodes = [1, 2, 3].map(index => wrapper.find(`[data-testid="knowledge-raw-node-raw-range-${index}"]`))
    await nodes[0]!.trigger('click', { ctrlKey: true })
    await nodes[2]!.trigger('click', { shiftKey: true })
    await nextTick()
    expect(nodes.every(node => node.classes().includes('ring-1'))).toBe(true)
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    await nodes[0]!.trigger('dragstart', { dataTransfer })
    await wrapper.find('[data-testid="knowledge-raw-folder-安全场景/目标"]').trigger('dragover', { dataTransfer })
    await wrapper.find('[data-testid="knowledge-raw-folder-安全场景/目标"]').trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeRaw)).toHaveBeenCalledTimes(3)
    expect(vi.mocked(moveKnowledgeRaw)).toHaveBeenNthCalledWith(1, 'kb-aaaaaaaaaaaa', 'raw-range-1', '安全场景/目标')
    expect(vi.mocked(moveKnowledgeRaw)).toHaveBeenNthCalledWith(2, 'kb-aaaaaaaaaaaa', 'raw-range-2', '安全场景/目标')
    expect(vi.mocked(moveKnowledgeRaw)).toHaveBeenNthCalledWith(3, 'kb-aaaaaaaaaaaa', 'raw-range-3', '安全场景/目标')
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel Wiki 场景目录抽取', () => {
  it('右键场景目录可按提示词抽取，生成草稿后展开目录并选中新 Wiki', async () => {
    const oldWiki = {
      id: 'wiki-scene-old', title: '旧场景草稿', content: '旧正文', summary: '', source_ids: [],
      status: 'draft' as const, created_at: '', updated_at: '', group: '安全场景', origin: 'llm_wiki' as const,
    }
    const newWiki = {
      id: 'wiki-scene-new', title: '安全要点', content: '新正文', summary: '新摘要',
      source_ids: ['raw-scene-1'], status: 'draft' as const, created_at: '', updated_at: '',
      group: '安全场景', origin: 'llm_wiki' as const,
    }
    const sceneState = { ...state, wiki: [oldWiki], wiki_directories: ['安全场景'] }
    const afterState = { ...sceneState, wiki: [oldWiki, newWiki] }
    getKnowledgeState.mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: sceneState })
    vi.mocked(extractKnowledgeWikiDirectory).mockResolvedValueOnce({
      status: 'success', msg: '已抽取 1 篇 Wiki 草稿', code: 2000,
      data: { created: 1, pages: [{ id: 'wiki-scene-new', title: '安全要点' }], selected_source_ids: ['raw-scene-1'], warnings: [], state: afterState },
    })
    const prompt = vi.spyOn(ElMessageBox, 'prompt').mockResolvedValueOnce({ value: '抽取安全审批相关要求', action: 'confirm' } as never)
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent).toContain('按提示词抽取')
    const menuText = document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent || ''
    expect(menuText).toContain('新建文件')
    expect(menuText).toContain('新建文件夹')
    expect(menuText).toContain('重命名文件夹')
    expect(menuText).toContain('删除文件夹')

    contextMenuItem('按提示词抽取').click()
    await flushPromises()
    expect(prompt).toHaveBeenCalledWith(
      expect.stringContaining('安全场景'), expect.stringContaining('安全场景'),
      expect.objectContaining({ inputType: 'textarea', confirmButtonText: '开始抽取' }),
    )
    expect(vi.mocked(extractKnowledgeWikiDirectory)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', '安全场景', '抽取安全审批相关要求')
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-scene-new"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').attributes('aria-expanded')).toBe('true')
    prompt.mockRestore()
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel 侧栏交互习惯', () => {
  it('多知识库同时展开时跨库拖拽被拒绝，不误移动也不高亮目标', async () => {
    vi.mocked(moveKnowledgeWiki).mockReset()
    vi.mocked(moveKnowledgeWikiGroup).mockReset()
    vi.mocked(moveKnowledgeRaw).mockReset()
    vi.mocked(moveKnowledgeRawDirectory).mockReset()
    vi.mocked(listKnowledgeBases).mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { bases: [
        { id: 'kb-aaaaaaaaaaaa', name: '知识库 A', raw_count: 1, wiki_count: 1 },
        { id: 'kb-bbbbbbbbbbbb', name: '知识库 B', raw_count: 1, wiki_count: 1 },
      ] },
    })
    const stateA = {
      ...state,
      raw: [{
        id: 'raw-cross-a', title: 'a.md', source_type: 'md', source_url: '', content: 'A',
        content_hash: 'a', created_at: '', filename: 'a.md', source_path: 'rawa/a.md', file_size: 1, mime_type: 'text/markdown',
      }],
      wiki: [{ id: 'wiki-cross-a', title: 'A 词条', content: '# A', source_ids: [], status: 'draft' as const, created_at: '', updated_at: '', group: '同目录' }],
    }
    const stateB = {
      ...state,
      raw: [{
        id: 'raw-cross-b', title: 'b.md', source_type: 'md', source_url: '', content: 'B',
        content_hash: 'b', created_at: '', filename: 'b.md', source_path: 'rawb/b.md', file_size: 1, mime_type: 'text/markdown',
      }],
      wiki: [{ id: 'wiki-cross-b', title: 'B 词条', content: '# B', source_ids: [], status: 'draft' as const, created_at: '', updated_at: '', group: '同目录' }],
    }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: stateA })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: stateB })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-toggle-all"]').trigger('click')
    await flushPromises()
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    const wikiGroups = wrapper.findAll('[data-testid="knowledge-wiki-group-同目录"]')
    expect(wikiGroups).toHaveLength(2)
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-cross-a"]').trigger('dragstart', { dataTransfer })
    await wikiGroups[1]!.trigger('dragover', { dataTransfer })
    await nextTick()
    expect(wikiGroups[0]!.classes()).not.toContain('ring-1')
    expect(wikiGroups[1]!.classes()).not.toContain('ring-1')
    await wikiGroups[1]!.trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeWiki)).not.toHaveBeenCalled()
    expect(vi.mocked(moveKnowledgeWikiGroup)).not.toHaveBeenCalled()

    const rawFolderB = wrapper.find('[data-testid="knowledge-raw-folder-rawb"]')
    await wrapper.find('[data-testid="knowledge-raw-node-raw-cross-a"]').trigger('dragstart', { dataTransfer })
    await rawFolderB.trigger('dragover', { dataTransfer })
    await nextTick()
    expect(rawFolderB.classes()).not.toContain('ring-1')
    await rawFolderB.trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeRaw)).not.toHaveBeenCalled()
    expect(vi.mocked(moveKnowledgeRawDirectory)).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('在非当前知识库的可见树里拖动，也使用来源库的 baseId 并刷新来源库', async () => {
    vi.mocked(moveKnowledgeWiki).mockReset()
    vi.mocked(listKnowledgeBases).mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { bases: [
        { id: 'kb-aaaaaaaaaaaa', name: '知识库 A', raw_count: 0, wiki_count: 1 },
        { id: 'kb-bbbbbbbbbbbb', name: '知识库 B', raw_count: 0, wiki_count: 1 },
      ] },
    })
    const wikiA = {
      id: 'wiki-cross-a', title: 'A 词条', content: '# A', source_ids: [], status: 'draft' as const,
      created_at: '', updated_at: '', group: 'A目录',
    }
    const wikiB = {
      id: 'wiki-cross-b', title: 'B 词条', content: '# B', source_ids: [], status: 'draft' as const,
      created_at: '', updated_at: '', group: 'B目录',
    }
    const stateA = { ...state, wiki: [wikiA] }
    const stateB = { ...state, wiki: [wikiB], wiki_directories: ['B目录', 'B目标'] }
    const afterB = { ...stateB, wiki: [{ ...wikiB, group: 'B目标' }] }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: stateA })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: stateB })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: afterB })
    vi.mocked(moveKnowledgeWiki).mockResolvedValueOnce({ status: 'success', msg: '已移动', code: 2000, data: afterB.wiki[0]! })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-toggle-all"]').trigger('click')
    await flushPromises()
    const nodeB = wrapper.find('[data-testid="knowledge-wiki-node-wiki-cross-b"]')
    await nodeB.trigger('click', { metaKey: true })
    await nextTick()
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    await nodeB.trigger('dragstart', { dataTransfer })
    const target = wrapper.find('[data-testid="knowledge-wiki-group-B目标"]')
    await target.trigger('dragover', { dataTransfer })
    await target.trigger('drop', { dataTransfer })
    await flushPromises()
    expect(vi.mocked(moveKnowledgeWiki)).toHaveBeenCalledWith('kb-bbbbbbbbbbbb', 'wiki-cross-b', 'B目标')
    expect(wrapper.find('[data-testid="knowledge-wiki-node-wiki-cross-b"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('Esc、点击空白或拖离目标会清除多选或高亮，底栏显示多选提示', async () => {
    const wiki = {
      id: 'wiki-ux-1', title: '规则', content: '正文', source_ids: [], status: 'draft' as const,
      created_at: '', updated_at: '', group: '安全场景', origin: 'llm_wiki' as const,
    }
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { ...state, wiki: [wiki], wiki_directories: ['安全场景', '安全场景/目标'] },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-安全场景"]').trigger('click')
    await nextTick()
    const node = wrapper.find('[data-testid="knowledge-wiki-node-wiki-ux-1"]')
    await node.trigger('click', { metaKey: true })
    await nextTick()
    expect(node.classes()).toContain('ring-1')

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await nextTick()
    expect(node.classes()).not.toContain('ring-1')

    await node.trigger('click', { metaKey: true })
    await nextTick()
    const target = wrapper.find('[data-testid="knowledge-wiki-group-安全场景/目标"]')
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    await target.trigger('dragover', { dataTransfer })
    await nextTick()
    expect(target.classes()).toContain('ring-1')
    await target.trigger('dragleave', { relatedTarget: null })
    await nextTick()
    expect(target.classes()).not.toContain('ring-1')

    await wrapper.find('[aria-label="知识库目录"]').trigger('click')
    await nextTick()
    expect(node.classes()).not.toContain('ring-1')
    expect(wrapper.find('[data-testid="knowledge-sidebar-drag-hint"]').text()).toContain('Ctrl/⌘')

    await node.trigger('click', { metaKey: true })
    await nextTick()
    expect(node.classes()).toContain('ring-1')
    await node.trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(node.classes()).not.toContain('ring-1')
    document.body.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel raw 不展示编译为 Wiki', () => {
  it('raw 详情、目录右键和分区菜单都不再出现编译入口', async () => {
    const raw = {
      id: 'raw-no-compile', title: '资料.txt', source_type: 'txt', source_url: '', content: '正文',
      content_hash: 'abc', created_at: '', filename: '资料.txt', source_path: 'ER示例/资料.txt',
      file_size: 4, mime_type: 'text/plain',
    }
    getKnowledgeState.mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: { ...state, raw: [raw] } })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-batch-compile-raw"]').exists()).toBe(false)
    await wrapper.find('[data-testid="knowledge-raw-folder-ER示例"]').trigger('click')
    await nextTick()
    await wrapper.find('[data-testid="knowledge-raw-node-raw-no-compile"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-compile-wiki"]').exists()).toBe(false)
    await wrapper.find('[data-testid="knowledge-raw-folder-ER示例"]').trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent).not.toContain('编译')
    document.body.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await nextTick()
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-raw"]').trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    expect(document.body.querySelector('[data-testid="knowledge-context-menu"]')?.textContent).not.toContain('编译')
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel node detail and focused subgraph', () => {
  it('点图谱节点后使用与侧栏一致的 Wiki 文件布局并联动侧栏', async () => {
    const graphRaw = {
      id: 'raw-focus-1', title: '动态资料.txt', source_type: 'txt', source_url: '', content: '原文',
      content_hash: 'focus', created_at: '2026-01-01T00:00:00+00:00',
      filename: '动态资料.txt', source_path: '动态资料.txt', file_size: 4, mime_type: 'text/plain',
    }
    const graphWiki = {
      id: 'wiki-focus-1', title: '动态主题', content: '这是动态主题正文', summary: '动态摘要',
      source_ids: ['raw-focus-1'], status: 'draft' as const,
      created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
      group: '主题词条', origin: 'llm_wiki' as const,
    }
    const graphState = {
      ...state,
      raw: [graphRaw],
      wiki: [graphWiki],
      graph: {
        nodes: [
          { id: 'wiki:wiki-focus-1', label: '动态主题', type: 'wiki' as const, status: 'draft' as const, degree: 1, wiki_type: 'concept', group: '主题词条', summary: '动态摘要' },
          { id: 'raw:raw-focus-1', label: '动态资料.txt', type: 'raw' as const, degree: 1 },
        ],
        edges: [{ id: 'cite:wiki-focus-1:raw-focus-1', source: 'wiki:wiki-focus-1', target: 'raw:raw-focus-1', label: '引用' }],
      },
    }
    getKnowledgeState.mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: graphState })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'wiki:wiki-focus-1')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-node-detail"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-wiki-browser"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-wiki-view"]').text()).toContain('这是动态主题正文')
    expect(wrapper.find('[data-testid="knowledge-wiki-view-graph"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-graph-chart"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-view-empty"]').text()).toContain('还没有生成视图')
    expect(wrapper.find('[data-testid="knowledge-wiki-group-主题词条"]').attributes('aria-expanded')).toBe('true')
    const selectedSidebarWiki = wrapper.find('[data-testid="knowledge-wiki-node-wiki-focus-1"]')
    expect(selectedSidebarWiki.exists()).toBe(true)
    expect(selectedSidebarWiki.classes()).toContain('bg-slate-200/50')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-wiki-view"]').exists()).toBe(false)
    expect(wrapper.findComponent(KnowledgeGraphDirectory).props('focusLabel')).toBe('')
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel raw graph node', () => {
  it('点目录图 raw 节点直接进入原始资料预览，不进入笔记双栏', async () => {
    const raw = {
      id: 'raw-graph-direct-1', title: '奖杯.jpg', source_type: 'jpg', source_url: '', content: '图片资料原文',
      content_hash: 'h', created_at: '', filename: '奖杯.jpg', source_path: 'gaochao/奖杯.jpg',
      file_size: 10, mime_type: 'image/jpeg',
    }
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state, raw: [raw],
        graph: { nodes: [{ id: 'raw:raw-graph-direct-1', label: '奖杯.jpg', type: 'raw' as const, degree: 1 }], edges: [] },
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'raw:raw-graph-direct-1')
    await nextTick()
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-node-detail"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-raw-detail"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-raw-text"]').text()).toContain('图片资料原文')
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel wiki source preview tab', () => {
  it('Wiki 右栏支持 视图/原文 切换，并按 source_ids 显示和切换原始资料', async () => {
    const sourceOne = {
      id: 'raw-source-pane-1', title: '制度原文.txt', source_type: 'txt', source_url: '', content: '第一份原文',
      content_hash: 's1', created_at: '2026-01-01T00:00:00+00:00', filename: '制度原文.txt',
      source_path: 'docs/制度原文.txt', file_size: 12, mime_type: 'text/plain',
    }
    const sourceTwo = { ...sourceOne, id: 'raw-source-pane-2', title: '补充原文.txt', content: '第二份原文', filename: '补充原文.txt' }
    const wiki = {
      id: 'wiki-source-pane-1', title: '制度解读', content: '## 解读\n\nWiki 正文。', source_ids: [sourceOne.id, sourceTwo.id],
      status: 'draft' as const, created_at: '', updated_at: '', group: '知识文档', origin: 'llm_wiki' as const, wiki_type: 'document',
    }
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state, raw: [sourceOne, sourceTwo], wiki: [wiki],
        graph: {
          nodes: [
            { id: 'wiki:wiki-source-pane-1', label: '制度解读', type: 'wiki' as const, status: 'draft' as const, degree: 2 },
            { id: 'raw:raw-source-pane-1', label: '制度原文.txt', type: 'raw' as const, degree: 1 },
            { id: 'raw:raw-source-pane-2', label: '补充原文.txt', type: 'raw' as const, degree: 1 },
          ],
          edges: [
            { id: 'cite:1', source: 'wiki:wiki-source-pane-1', target: 'raw:raw-source-pane-1', label: '引用', relation: 'cites' as const },
            { id: 'cite:2', source: 'wiki:wiki-source-pane-1', target: 'raw:raw-source-pane-2', label: '引用', relation: 'cites' as const },
          ],
        },
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'wiki:wiki-source-pane-1')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-view-source-tabs"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-view-source-pane"]').exists()).toBe(false)

    await wrapper.find('[data-testid="knowledge-view-tab-source"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-node-detail-views"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-raw-text"]').text()).toContain('第一份原文')
    const sourceSelect = wrapper.find('[data-testid="knowledge-view-source-select"]')
    expect(sourceSelect.exists()).toBe(true)
    await sourceSelect.setValue('raw-source-pane-2')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-raw-text"]').text()).toContain('第二份原文')

    await wrapper.find('[data-testid="knowledge-view-tab-view"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-node-detail-views"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-view-source-pane"]').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel file-level view uses saved views only', () => {
  it('view_type=mindmap 不再自动兜底脑图，无视图时显示空态', async () => {
    const wiki = {
      id: 'wiki-mind-1', title: '脑图主题 A', content: '## 分支 A\n### 子分支\n## 分支 B', source_ids: [],
      status: 'draft' as const, created_at: '', updated_at: '', group: '自定义分组', view_type: 'mindmap' as const,
    }
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: {
        ...state, wiki: [wiki],
        graph: {
          nodes: [{ id: 'wiki:wiki-mind-1', label: '脑图主题 A', type: 'wiki' as const, status: 'draft' as const, degree: 0 }],
          edges: [],
        },
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-graph-tab-mindmap"]').exists()).toBe(false)
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'wiki:wiki-mind-1')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-node-detail"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-wiki-detail"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-wiki-view"]').text()).toContain('分支 A')
    expect(wrapper.find('[data-testid="knowledge-view-empty"]').text()).toContain('还没有生成视图')
    expect(wrapper.findComponent(KnowledgeViewPane).props('option')).toBeUndefined()
    expect(wrapper.find('[data-testid="knowledge-graph-chart"]').exists()).toBe(false)
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel Wiki view_type', () => {
  it('编辑 Wiki 不再显示图谱类型，保存不提交 view_type', async () => {
    const wiki = {
      id: 'wiki-view-type', title: '视图类型测试', content: '## 步骤\n### 开始\n### 结束', source_ids: [],
      status: 'draft' as const, created_at: '', updated_at: '', group: '未分组', view_type: 'knowledge' as const,
    }
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { ...state, wiki: [wiki] },
    })
    vi.mocked(updateKnowledgeWiki).mockResolvedValueOnce({
      status: 'success', msg: '更新成功', code: 2000,
      data: wiki,
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-未分组"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-view-type"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-wiki-edit"]').trigger('click')
    expect(wrapper.find('[data-testid="knowledge-wiki-view-type"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-wiki-form"]').text()).not.toContain('图谱类型')
    await wrapper.find('[data-testid="knowledge-wiki-form"]').trigger('submit')
    await flushPromises()
    const updateCalls = vi.mocked(updateKnowledgeWiki).mock.calls
    const payload = updateCalls[updateCalls.length - 1]?.[2] as Record<string, unknown> | undefined
    expect(payload).toBeTruthy()
    expect(payload).toMatchObject({ title: '视图类型测试' })
    expect(payload).not.toHaveProperty('view_type')
    wrapper.unmount()
  })

  it('新建 Wiki 不显示图谱类型选择，创建时不提交 view_type', async () => {
    vi.mocked(createKnowledgeWiki).mockReset()
    getKnowledgeState.mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: state })
    vi.mocked(createKnowledgeWiki).mockResolvedValueOnce({
      status: 'success', msg: 'Wiki 已创建', code: 2000,
      data: {
        id: 'wiki-new-type', title: '新词条', content: '', source_ids: [], status: 'draft',
        created_at: '', updated_at: '', group: '', view_type: 'knowledge',
      },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    contextMenuItem('新建文件').click()
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-wiki-form"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="knowledge-wiki-view-type"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-wiki-form"]').text()).not.toContain('图谱类型')
    await wrapper.find('input[aria-label="Wiki 标题"]').setValue('新词条')
    await wrapper.find('[data-testid="knowledge-wiki-form"]').trigger('submit')
    await flushPromises()
    const createCalls = vi.mocked(createKnowledgeWiki).mock.calls
    const createCall = createCalls[createCalls.length - 1]
    expect(createCall?.[0]).toBe('kb-aaaaaaaaaaaa')
    expect(createCall?.[1]).toEqual(expect.objectContaining({ title: '新词条' }))
    expect(createCall?.[1]).not.toHaveProperty('view_type')
    wrapper.unmount()
  })

  it('新建 Wiki 的引用 raw 来源在右侧独立栏，与正文左右布局', async () => {
    const rawOne = {
      id: 'raw-layout-1', title: '制度原文.txt', source_type: 'txt', source_url: '', content: '原文一',
      content_hash: 'a', created_at: '', filename: '制度原文.txt', source_path: 'docs/制度原文.txt', file_size: 4, mime_type: 'text/plain',
    }
    const rawTwo = { ...rawOne, id: 'raw-layout-2', title: '补充原文.txt', filename: '补充原文.txt', source_path: 'docs/补充原文.txt' }
    getKnowledgeState.mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: { ...state, raw: [rawOne, rawTwo] } })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('contextmenu', { clientX: 100, clientY: 100 })
    await nextTick()
    contextMenuItem('新建文件').click()
    await nextTick()
    const form = wrapper.find('[data-testid="knowledge-wiki-form"]')
    const editorMain = form.find('[data-testid="knowledge-wiki-editor-main"]')
    const sourcePanel = form.find('[data-testid="knowledge-wiki-source-panel"]')
    expect(editorMain.exists()).toBe(true)
    expect(sourcePanel.exists()).toBe(true)
    expect(editorMain.element.parentElement).toBe(sourcePanel.element.parentElement)
    expect(editorMain.element.parentElement?.classList.contains('lg:flex-row')).toBe(true)
    expect(sourcePanel.classes()).not.toContain('lg:self-start')
    const sourceList = sourcePanel.find('[data-testid="knowledge-wiki-source-list"]')
    expect(sourceList.classes()).toContain('flex-1')
    expect(sourceList.classes()).not.toContain('max-h-[440px]')
    expect(editorMain.find('textarea').exists()).toBe(true)
    expect(editorMain.find('input[type="checkbox"]').exists()).toBe(false)
    expect(sourcePanel.text()).toContain('引用 raw 来源')
    expect(sourcePanel.text()).toContain('制度原文.txt')
    const checkboxes = sourcePanel.findAll('input[type="checkbox"]')
    expect(checkboxes).toHaveLength(2)
    await checkboxes[0]!.setValue(true)
    expect(sourcePanel.text()).toContain('已选 1')
    wrapper.unmount()
  })

  it('旧 view_type=flow 不再影响视图展示，也不显示流程图入口', async () => {
    const legacyFlowWiki = {
      id: 'wiki-flow-page', title: '流程页', content: '## 步骤\n### 开始\n### 结束', source_ids: [],
      status: 'draft' as const, created_at: '', updated_at: '', group: '未分组', view_type: 'flow',
    }
    const flowState = {
      ...state,
      wiki: [legacyFlowWiki],
      graph: {
        nodes: [
          { id: 'wiki:wiki-flow-page', label: '流程页', type: 'wiki' as const, status: 'draft' as const, degree: 0 },
          { id: 'step:wiki-flow-page:1', label: '开始', type: 'step' as const, wiki_id: 'wiki-flow-page', degree: 1 },
          { id: 'step:wiki-flow-page:2', label: '结束', type: 'step' as const, wiki_id: 'wiki-flow-page', degree: 1 },
        ],
        edges: [{ id: 'flow:1', source: 'step:wiki-flow-page:1', target: 'step:wiki-flow-page:2', label: '下一步', relation: 'next' }],
      },
    } as unknown as KnowledgeState
    getKnowledgeState.mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: flowState })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    const directory = wrapper.findComponent(KnowledgeGraphDirectory)
    const directoryNodes = directory.props('nodes') as Array<{ type: string }>
    expect(directoryNodes.some(node => node.type === 'step')).toBe(false)
    directory.vm.$emit('select', 'wiki:wiki-flow-page')
    await nextTick()
    const detail = wrapper.find('[data-testid="knowledge-wiki-detail"]')
    expect(wrapper.find('[data-testid="knowledge-view-empty"]').text()).toContain('还没有生成视图')
    expect(detail.text()).not.toContain('流程图')
    expect(wrapper.find('[data-testid="knowledge-node-detail-extract-flow"]').exists()).toBe(false)
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel multi-view records', () => {
  const viewWiki = {
    id: 'wiki-views-1', title: '多视图主题', content: '申请后审批，审批后执行。', source_ids: [],
    status: 'draft' as const, created_at: '', updated_at: '', group: '主题词条', view_type: 'knowledge' as const,
  }
  const knowledgeView = {
    id: 'view-knowledge-1', owner_type: 'wiki' as const, owner_id: 'wiki-views-1', kind: 'knowledge' as const,
    title: '申请关系', summary: 'AI 知识', status: 'draft' as const, origin: 'llm' as const,
    created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
    data: {
      nodes: [{ id: 'n1', label: '申请' }, { id: 'n2', label: '审批' }],
      edges: [{ id: 'e1', source: 'n1', target: 'n2', relation: 'related_to', label: '关联' }],
    },
  }
  const mindView = {
    id: 'view-mind-1', owner_type: 'wiki' as const, owner_id: 'wiki-views-1', kind: 'mindmap' as const,
    title: '主题脑图', summary: 'AI 脑图', status: 'draft' as const, origin: 'llm' as const,
    created_at: '2026-01-02T00:00:00+00:00', updated_at: '2026-01-02T00:00:00+00:00',
    data: {
      nodes: [{ id: 'a', label: '审批' }, { id: 'b', label: '执行' }],
      edges: [{ id: 'e2', source: 'a', target: 'b', relation: 'parent_of' }],
    },
  }
  const graphState = {
    ...state,
    wiki: [viewWiki],
    views: [knowledgeView, mindView],
    graph: { nodes: [{ id: 'wiki:wiki-views-1', label: '多视图主题', type: 'wiki' as const, status: 'draft' as const, degree: 0 }], edges: [] },
  }

  it('同一 Wiki 多份视图可切换，每份用自己的数据渲染', async () => {
    getKnowledgeState.mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: graphState })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'wiki:wiki-views-1')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-node-detail-view-recommended"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-node-detail-view-view-mind-1"]').attributes('aria-pressed')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-node-detail-view-view-knowledge-1"]').exists()).toBe(true)

    await wrapper.find('[data-testid="knowledge-node-detail-view-view-knowledge-1"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-node-detail-view-view-knowledge-1"]').attributes('aria-pressed')).toBe('true')
    expect(JSON.stringify(wrapper.findComponent(KnowledgeViewPane).props('option'))).toContain('关联')

    await wrapper.find('[data-testid="knowledge-node-detail-view-view-mind-1"]').trigger('click')
    await nextTick()
    expect(JSON.stringify(wrapper.findComponent(KnowledgeViewPane).props('option'))).toContain('执行')
    wrapper.unmount()
  })

  it('html 视图用 sandbox iframe 渲染，不走 ECharts 节点统计', async () => {
    const htmlView = {
      ...knowledgeView, id: 'view-html-1', kind: 'html' as const, title: '准入清单',
      created_at: '2026-01-03T00:00:00+00:00', updated_at: '2026-01-03T00:00:00+00:00',
      data: { nodes: [], edges: [], html: '<section><h2>支付准入</h2><table><tr><td>注册资本</td></tr></table></section>' },
    }
    const views = [...graphState.views, htmlView]
    getKnowledgeState.mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: { ...graphState, views } })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'wiki:wiki-views-1')
    await nextTick()
    await wrapper.find('[data-testid="knowledge-node-detail-view-view-html-1"]').trigger('click')
    await nextTick()
    const html = wrapper.find('[data-testid="knowledge-html-view"]')
    expect(html.exists()).toBe(true)
    expect(html.attributes('sandbox')).toBe('')
    expect(html.attributes('srcdoc')).toContain('支付准入')
    expect(html.attributes('srcdoc')).toContain("default-src 'none'")
    expect(html.attributes('srcdoc')).toContain('Content-Security-Policy')
    const paneText = wrapper.find('[data-testid="knowledge-wiki-view-graph"]').text()
    expect(paneText).not.toContain('HTML 视图 · AI 自定义页面')
    expect(paneText).not.toContain('AI 生成的只读 HTML 视图')
    const viewBar = wrapper.find('[data-testid="knowledge-node-detail-views"]')
    expect(viewBar.text()).not.toContain('视图 视图')
    expect(viewBar.classes()).not.toContain('flex-wrap')
    expect(wrapper.findComponent(KnowledgeViewPane).props('hasGraph')).toBe(false)
    wrapper.unmount()
  })

  it('通过对话输入让 AI 生成视图，刷新后新视图成为当前视图', async () => {
    const generatedView = {
      ...mindView, id: 'view-generated-1', title: 'AI 生成脑图',
    }
    const withGenerated = { ...graphState, views: [...graphState.views, generatedView] }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: graphState })
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: withGenerated })
    let resolveGenerate: (value: Awaited<ReturnType<typeof generateKnowledgeView>>) => void = () => {}
    vi.mocked(generateKnowledgeView).mockReturnValueOnce(new Promise(resolve => { resolveGenerate = resolve }))
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'wiki:wiki-views-1')
    await nextTick()
    await wrapper.find('[data-testid="knowledge-node-detail-generate-view-toggle"]').trigger('click')
    const input = wrapper.find('[data-testid="knowledge-node-detail-view-instruction"]')
    await input.setValue('把申请和审批整理成脑图')
    await input.trigger('keydown.enter')
    await nextTick()
    expect(vi.mocked(generateKnowledgeView)).toHaveBeenCalledWith(
      'kb-aaaaaaaaaaaa', 'wiki-views-1', '把申请和审批整理成脑图',
    )
    expect(wrapper.find('[data-testid="knowledge-view-generating"]').text()).toContain('AI 正在读取当前页面并生成视图')
    expect(wrapper.find('[data-testid="knowledge-node-detail-generate-view-toggle"]').text()).toContain('生成中')
    expect(wrapper.find('[data-testid="knowledge-node-detail-generate-view"]').exists()).toBe(true)
    resolveGenerate({
      status: 'success', msg: '已生成视图', code: 2000, data: generatedView,
    })
    await flushPromises()
    const chip = wrapper.find('[data-testid="knowledge-node-detail-view-view-generated-1"]')
    expect(chip.exists()).toBe(true)
    expect(chip.attributes('aria-pressed')).toBe('true')
    expect(wrapper.find('[data-testid="knowledge-node-detail-generate-view"]').exists()).toBe(false)
    wrapper.unmount()
  })
})


describe('KnowledgeManagementPanel normal Wiki split note', () => {
  it('侧栏打开 Wiki 也直接是左文右图，可生成并切换到本页视图', async () => {
    const wiki = {
      id: 'wiki-side-note', title: '侧栏笔记', content: '# 正文标题\n\n## 子标题\n\n正文内容', source_ids: [],
      status: 'draft' as const, created_at: '', updated_at: '', group: '主题词条', view_type: 'mindmap' as const,
    }
    const sideState = {
      ...state,
      wiki: [wiki],
      graph: {
        nodes: [
          { id: 'wiki:wiki-side-note', label: '侧栏笔记', type: 'wiki' as const, status: 'draft' as const, degree: 0 },
          { id: 'step:wiki-side-note:1', label: '申请', type: 'step' as const, wiki_id: 'wiki-side-note', degree: 1 },
          { id: 'step:wiki-side-note:2', label: '审批', type: 'step' as const, wiki_id: 'wiki-side-note', degree: 1 },
        ],
        edges: [{ id: 'flow:1', source: 'step:wiki-side-note:1', target: 'step:wiki-side-note:2', label: '下一步', relation: 'next' }],
      },
    }
    const generatedView = {
      id: 'view-side-generated', owner_type: 'wiki' as const, owner_id: 'wiki-side-note', kind: 'mindmap' as const,
      title: 'AI 生成脑图', summary: 'side', status: 'draft' as const, origin: 'llm' as const,
      created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
      data: {
        nodes: [{ id: 'a', label: '审批' }, { id: 'b', label: '执行' }],
        edges: [{ id: 'e', source: 'a', target: 'b', relation: 'parent_of' }],
      },
    }
    getKnowledgeState
      .mockResolvedValueOnce({ status: 'success', msg: '获取成功', code: 2000, data: sideState })
      .mockResolvedValueOnce({
        status: 'success', msg: '获取成功', code: 2000, data: { ...sideState, views: [generatedView] },
      })
    vi.mocked(generateKnowledgeView).mockResolvedValueOnce({
      status: 'success', msg: '已生成视图', code: 2000, data: generatedView,
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-base-folder-kb-aaaaaaaaaaaa"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-section-kb-aaaaaaaaaaaa-wiki"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="knowledge-wiki-group-主题词条"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-wiki-node-wiki-side-note"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-node-detail"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="knowledge-wiki-view"]').text()).toContain('正文内容')
    expect(wrapper.find('[data-testid="knowledge-wiki-view-graph"]').exists()).toBe(true)
    await wrapper.find('[data-testid="knowledge-node-detail-generate-view-toggle"]').trigger('click')
    await wrapper.find('[data-testid="knowledge-node-detail-view-instruction"]').setValue('把正文生成脑图')
    await wrapper.find('[data-testid="knowledge-node-detail-generate-view-submit"]').trigger('click')
    await flushPromises()
    expect(vi.mocked(generateKnowledgeView)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', 'wiki-side-note', '把正文生成脑图')
    expect(wrapper.find('[data-testid="knowledge-node-detail-view-view-side-generated"]').attributes('aria-pressed')).toBe('true')
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel ER view', () => {
  it('ER 视图默认只画表总览，表详情区显示列并可切换', async () => {
    const erView = {
      id: 'view-er-1', owner_type: 'wiki' as const, owner_id: 'wiki-er-1', kind: 'er' as const,
      title: '订单库 ER', summary: '', status: 'draft' as const, origin: 'llm' as const,
      created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
      data: {
        nodes: [
          { id: 'orders', label: 'orders', columns: [{ name: 'id', type: 'bigint', primary_key: true }, { name: 'user_id', type: 'bigint' }] },
          { id: 'users', label: 'users', columns: [{ name: 'id', type: 'bigint', primary_key: true }] },
        ],
        edges: [{ id: 'fk1', source: 'orders', target: 'users', relation: 'many_to_one', label: '下单用户', source_columns: ['user_id'], target_columns: ['id'] }],
      },
    }
    const erWiki = { id: 'wiki-er-1', title: '订单库', content: 'orders.user_id references users.id', source_ids: [], status: 'draft' as const, created_at: '', updated_at: '', view_type: 'knowledge' as const }
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { ...state, wiki: [erWiki], views: [erView], graph: { nodes: [{ id: 'wiki:wiki-er-1', label: '订单库', type: 'wiki' as const, status: 'draft' as const, degree: 0 }], edges: [] } },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'wiki:wiki-er-1')
    await flushPromises()
    const detail = wrapper.find('[data-testid="knowledge-wiki-detail"]')
    expect(detail.text()).toContain('订单库 ER')
    expect(detail.text()).toContain('orders')
    expect(detail.text()).toContain('user_id')
    expect(wrapper.find('[data-testid="knowledge-er-table-select"]').exists()).toBe(true)

    await wrapper.find('[data-testid="knowledge-er-table-select"]').setValue('users')
    await nextTick()
    expect(wrapper.find('[data-testid="knowledge-er-table-detail"]').text()).toContain('users')
    wrapper.unmount()
  })

  it('ER 视图加载 Archify HTML 并在 sandbox iframe 中展示', async () => {
    const erView = {
      id: 'view-er-archify', owner_type: 'wiki' as const, owner_id: 'wiki-er-archify', kind: 'er' as const,
      title: '订单库 Archify ER', summary: '', status: 'draft' as const, origin: 'llm' as const,
      created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
      data: {
        nodes: [
          { id: 'orders', label: 'orders', columns: [{ name: 'id', type: 'bigint', primary_key: true }, { name: 'user_id', type: 'bigint' }] },
          { id: 'users', label: 'users', columns: [{ name: 'id', type: 'bigint', primary_key: true }] },
        ],
        edges: [{ id: 'fk1', source: 'orders', target: 'users', relation: 'many_to_one', label: '下单用户', source_columns: ['user_id'], target_columns: ['id'] }],
      },
    }
    const erWiki = { id: 'wiki-er-archify', title: '订单库', content: 'orders.user_id references users.id', source_ids: [], status: 'draft' as const, created_at: '', updated_at: '', view_type: 'knowledge' as const }
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { ...state, wiki: [erWiki], views: [erView], graph: { nodes: [{ id: 'wiki:wiki-er-archify', label: '订单库', type: 'wiki' as const, status: 'draft' as const, degree: 0 }], edges: [] } },
    })
    vi.mocked(renderKnowledgeViewArchifyHtml).mockResolvedValueOnce({
      status: 'success', msg: 'Archify ER 图已生成', code: 2000,
      data: { view_id: 'view-er-archify', html: '<!doctype html><html><body><svg>订单 ER</svg></body></html>' },
    })
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'wiki:wiki-er-archify')
    await flushPromises()
    expect(vi.mocked(renderKnowledgeViewArchifyHtml)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', 'wiki-er-archify', 'view-er-archify')
    const frame = wrapper.find('[data-testid="knowledge-archify-erd-view"]')
    expect(frame.exists()).toBe(true)
    expect(frame.attributes('sandbox')).toBe('allow-scripts')
    expect(frame.attributes('allow')).toBeUndefined()
    expect(frame.attributes('srcdoc')).toContain('knowledge-archify-compact')
    expect(frame.attributes('srcdoc')).toContain('id="knowledge-archify-pan"')
    expect(frame.attributes('srcdoc')).toContain('scroll-behavior: auto !important;')
    expect(frame.attributes('srcdoc')).toContain('container.scrollLeft = drag.left - dx')
    expect(frame.attributes('srcdoc')).toContain('is-knowledge-panning')
    expect(frame.attributes('srcdoc')).toContain('.header { display: block !important;')
    expect(frame.attributes('srcdoc')).toContain('.header .subtitle { display: none !important; }')
    expect(frame.attributes('srcdoc')).toContain('position: absolute !important; top: 0.75rem !important;')
    expect(frame.attributes('srcdoc')).toContain('padding-right: 15.5rem !important;')
    expect(frame.attributes('srcdoc')).not.toContain('.toolbar { display: none !important; }')
    expect(frame.attributes('srcdoc')).toContain('.export-wrap { display: none !important; }')
    expect(frame.attributes('srcdoc')).toContain('min-height: calc(100vh - 1.75rem)')
    expect(frame.attributes('srcdoc')).toContain('justify-content: flex-start')
    expect(frame.attributes('srcdoc')).toContain('Content-Security-Policy')
    expect(frame.attributes('srcdoc')).toContain("connect-src 'none'")
    expect(frame.attributes('srcdoc')).toContain('订单 ER')
    expect(wrapper.find('[data-testid="knowledge-er-table-select"]').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('KnowledgeManagementPanel Archify native views', () => {
  it('architecture / workflow 视图都走 Archify HTML，不走 ECharts', async () => {
    const archView = {
      id: 'view-arch-1', owner_type: 'wiki' as const, owner_id: 'wiki-arch-1', kind: 'architecture' as const,
      title: '支付系统架构', summary: '', status: 'draft' as const, origin: 'llm' as const,
      created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
      data: {
        nodes: [], edges: [],
        components: [{ id: 'api', type: 'backend', label: 'API' }],
        boundaries: [], connections: [],
      },
    }
    const wfView = {
      id: 'view-wf-1', owner_type: 'wiki' as const, owner_id: 'wiki-arch-1', kind: 'workflow' as const,
      title: '支付审批工作流', summary: '', status: 'draft' as const, origin: 'llm' as const,
      created_at: '2026-01-02T00:00:00+00:00', updated_at: '2026-01-02T00:00:00+00:00',
      data: {
        nodes: [], edges: [],
        lanes: [{ id: 'app', label: '申请方' }], phases: [{ id: 'p1', label: '提交', nodeIds: ['apply'] }],
        mainPath: ['apply'], components: undefined, boundaries: undefined, connections: undefined,
      },
    }
    const wiki = {
      id: 'wiki-arch-1', title: '支付系统', content: 'API 读写数据库', source_ids: [], status: 'draft' as const,
      created_at: '', updated_at: '', view_type: 'knowledge' as const,
    }
    getKnowledgeState.mockResolvedValueOnce({
      status: 'success', msg: '获取成功', code: 2000,
      data: { ...state, wiki: [wiki], views: [archView, wfView], graph: { nodes: [{ id: 'wiki:wiki-arch-1', label: '支付系统', type: 'wiki' as const, status: 'draft' as const, degree: 0 }], edges: [] } },
    })
    vi.mocked(renderKnowledgeViewArchifyHtml).mockImplementation(async (_kb, _wikiId, viewId) => ({
      status: 'success', msg: 'Archify 图已生成', code: 2000,
      data: { view_id: viewId, html: `<!doctype html><html><body><svg>${viewId}</svg></body></html>` },
    }))
    const wrapper = mount(KnowledgeManagementPanel)
    await flushPromises()
    wrapper.findComponent(KnowledgeGraphDirectory).vm.$emit('select', 'wiki:wiki-arch-1')
    await flushPromises()
    expect(wrapper.find('[data-testid="knowledge-archify-erd-view"]').attributes('srcdoc')).toContain('view-wf-1')
    await wrapper.find('[data-testid="knowledge-node-detail-view-view-arch-1"]').trigger('click')
    await flushPromises()
    expect(vi.mocked(renderKnowledgeViewArchifyHtml)).toHaveBeenCalledWith('kb-aaaaaaaaaaaa', 'wiki-arch-1', 'view-arch-1')
    expect(wrapper.find('[data-testid="knowledge-archify-erd-view"]').attributes('srcdoc')).toContain('view-arch-1')
    expect(wrapper.find('[data-testid="knowledge-er-table-select"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
