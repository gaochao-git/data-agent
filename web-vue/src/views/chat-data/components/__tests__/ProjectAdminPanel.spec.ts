import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { ElMessageBox, type MessageBoxData } from 'element-plus'
import type { ProjectFileTreeNode } from '../../utils/projectFileTree'

const apiMocks = vi.hoisted(() => ({
  createProjectDirectory: vi.fn(),
  deleteProject: vi.fn(),
  deleteProjectDirectory: vi.fn(),
  deleteProjectFileContent: vi.fn(),
  exportAdminProjectZip: vi.fn(),
  getAdminProject: vi.fn(),
  getAdminProjectFileContent: vi.fn(),
  getAdminProjectFiles: vi.fn(),
  getAdminProjectOfficeHtmlPreview: vi.fn(),
  getAdminProjectMembers: vi.fn(),
  listAdminProjects: vi.fn(),
  moveProjectNode: vi.fn(),
  putProjectFileContent: vi.fn(),
  replaceProjectMembers: vi.fn()
}))

const messageMocks = vi.hoisted(() => ({
  error: vi.fn(),
  success: vi.fn(),
  warning: vi.fn()
}))

vi.mock('../../api', () => apiMocks)
vi.mock('element-plus', () => ({
  ElMessage: messageMocks,
  ElMessageBox: {
    confirm: vi.fn(),
    prompt: vi.fn()
  }
}))

import ProjectAdminPanel from '../ProjectAdminPanel.vue'

const project = {
  project_id: 'project-1',
  project_name: '测试项目',
  description: '项目文件布局测试',
  owner_user_id: '10001',
  owner_user_name: '测试用户',
  is_member: true,
  create_time: '2026-12-04 10:00:00',
  update_time: '2026-12-04 10:00:00',
  plugin_names: [],
  project_file_count: 1,
  project_directory_count: 0,
  project_directories: [],
  project_files: [
    {
      path: 'AGENTS.md',
      size: 1024,
      update_time: '2026-12-04 10:00:00'
    }
  ]
}

const ElTreeStub = defineComponent({
  name: 'ElTree',
  emits: ['node-click', 'node-drag-start', 'node-drag-end', 'node-drop'],
  props: {
    data: {
      type: Array,
      default: () => []
    },
    // 与真实 el-tree 一致：拖动/放置判定走 props 回调，node-drop 由组件实例抛出
    allowDrop: {
      type: Function,
      default: undefined
    },
    allowDrag: {
      type: Function,
      default: undefined
    }
  },
  computed: {
    flatNodes(): Array<Record<string, unknown>> {
      const walk = (nodes: Array<Record<string, unknown>>): Array<Record<string, unknown>> =>
        nodes.flatMap(node => [
          node,
          ...(Array.isArray(node.children) ? walk(node.children as Array<Record<string, unknown>>) : [])
        ])
      return walk(this.data as Array<Record<string, unknown>>)
    }
  },
  template: `
    <div class="el-tree-stub">
      <div
        v-for="node in flatNodes"
        :key="node.key"
        class="el-tree-node__content tree-node-stub"
        @click="$emit('node-click', node, node, null, $event)"
        @dragstart="$emit('node-drag-start', { data: node }, $event)"
        @dragend="$emit('node-drag-end', { data: node }, null, 'none', $event)"
      >
        <slot :data="node" />
      </div>
    </div>
  `
})

const ElDropdownStub = defineComponent({
  name: 'ElDropdown',
  emits: ['command'],
  template: '<div><slot /><slot name="dropdown" /></div>'
})

const passThroughStub = defineComponent({
  template: '<div><slot /><slot name="dropdown" /></div>'
})

const ElButtonStub = defineComponent({
  name: 'ElButton',
  emits: ['click'],
  // 与真实 el-button 一致把点击事件传出去，模板里的 @click.stop 才能拿到事件对象
  template: '<button type="button" @click="$emit(\'click\', $event)"><slot /></button>'
})

const mountPanel = () =>
  mount(ProjectAdminPanel, {
    global: {
      directives: {
        loading: {}
      },
      stubs: {
        'el-tree': ElTreeStub,
        'el-tooltip': passThroughStub,
        'el-button': ElButtonStub,
        'el-dropdown': ElDropdownStub,
        'el-dropdown-menu': passThroughStub,
        'el-dropdown-item': passThroughStub,
        'el-input': passThroughStub,
        'el-dialog': passThroughStub,
        'el-tag': passThroughStub,
        'el-table': passThroughStub,
        'el-table-column': passThroughStub,
        'el-option': passThroughStub,
        'el-select': passThroughStub,
        ProjectEditorDialog: true,
        CodeFilePreview: true,
        MarkdownFilePreview: true,
        OfficePreviewFrame: true
      }
    }
  })

const dragEvent = (type: string, clientX: number) => {
  const event = new MouseEvent(type, { bubbles: true })
  Object.defineProperty(event, 'clientX', { value: clientX })
  return event
}

// jsdom 没有 DragEvent：拖放链路只读取 dataTransfer 的 types/files/dropEffect
const nativeDragEvent = (type: string) => {
  const event = new Event(type, { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'dataTransfer', {
    value: { types: [] as string[], files: [] as File[], dropEffect: '' }
  })
  return event
}

const nestedProject = {
  ...project,
  project_file_count: 1,
  project_directory_count: 1,
  project_directories: [{ path: 'docs' }],
  project_files: [{ path: 'docs/rules.md', size: 512, update_time: '2026-12-04 10:00:00' }]
}

const emptyProject = {
  ...project,
  project_file_count: 0,
  project_directory_count: 0,
  project_directories: [],
  project_files: []
}

type ProjectFixture = typeof nestedProject

const loadProject = async () => {
  const wrapper = mountPanel()
  const exposed = wrapper.vm as unknown as { ensureLoaded: () => void }
  exposed.ensureLoaded()
  await flushPromises()
  return wrapper
}

const loadProjectWith = async (data: ProjectFixture) => {
  apiMocks.listAdminProjects.mockResolvedValue({ status: 'success', data: { projects: [data] } })
  apiMocks.getAdminProject.mockResolvedValue({ status: 'success', data })
  apiMocks.getAdminProjectFiles.mockResolvedValue({
    status: 'success',
    data: { files: data.project_files, directories: data.project_directories }
  })
  return loadProject()
}

const treeData = (wrapper: Awaited<ReturnType<typeof loadProject>>) =>
  wrapper.findComponent({ name: 'ElTree' }).props('data') as ProjectFileTreeNode[]

const nodeRow = (wrapper: Awaited<ReturnType<typeof loadProject>>, path: string) =>
  wrapper.find(`[data-project-node-path="${path}"]`).element.closest('.el-tree-node__content') as HTMLElement

// noUncheckedIndexedAccess 下按索引取值可能为 undefined，测试数据缺失时直接抛错
const required = <T>(value: T | undefined | null): T => {
  if (value === undefined || value === null) throw new Error('测试数据缺少预期节点')
  return value
}

// nestedProject 的树形固定为：根节点 → docs → rules.md
const nestedTreeNodes = (wrapper: Awaited<ReturnType<typeof loadProject>>) => {
  const root = required(treeData(wrapper)[0])
  const docs = required(root.children?.[0])
  return { root, docs, file: required(docs.children?.[0]) }
}

// Element Plus 的 MessageBoxData 是「对象 & 字符串字面量」的交叉类型，只能断言
const resolvePromptWith = (value: string) =>
  vi.mocked(ElMessageBox.prompt).mockResolvedValue({
    value,
    action: 'confirm'
  } as unknown as MessageBoxData)

describe('ProjectAdminPanel 项目文件布局', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.listAdminProjects.mockResolvedValue({
      status: 'success',
      data: { projects: [project] }
    })
    apiMocks.getAdminProject.mockResolvedValue({
      status: 'success',
      data: project
    })
    apiMocks.getAdminProjectMembers.mockResolvedValue({
      status: 'success',
      data: { members: [] }
    })
    apiMocks.getAdminProjectFileContent.mockResolvedValue({
      status: 'success',
      data: {
        path: 'AGENTS.md',
        content: '# 原内容',
        size: 1024
      }
    })
    apiMocks.putProjectFileContent.mockResolvedValue({
      status: 'success',
      data: {
        path: 'AGENTS.md',
        size: 2048,
        update_time: '2026-12-04 11:00:00'
      }
    })
  })

  it('文件树展示每个文件的大小', async () => {
    const wrapper = await loadProject()

    expect(wrapper.text()).toContain('AGENTS.md')
    expect(wrapper.text()).toContain('1 KB')
  })

  it('拖动分隔条调整文件树宽度，双击恢复默认', async () => {
    const wrapper = await loadProject()
    const splitter = wrapper.find('[data-qa="admin-project-splitter"]')
    const splitContainer = splitter.element.parentElement as HTMLElement

    expect(splitContainer.style.gridTemplateColumns).toBe('300px 6px minmax(0, 1fr)')

    splitter.element.dispatchEvent(dragEvent('pointerdown', 400))
    window.dispatchEvent(dragEvent('pointermove', 500))
    window.dispatchEvent(dragEvent('pointerup', 500))
    await flushPromises()

    expect(splitContainer.style.gridTemplateColumns).toBe('400px 6px minmax(0, 1fr)')

    await splitter.trigger('dblclick')
    expect(splitContainer.style.gridTemplateColumns).toBe('300px 6px minmax(0, 1fr)')
  })

  it('分隔条向左拖动时保持最小宽度', async () => {
    const wrapper = await loadProject()
    const splitter = wrapper.find('[data-qa="admin-project-splitter"]')
    const splitContainer = splitter.element.parentElement as HTMLElement

    splitter.element.dispatchEvent(dragEvent('pointerdown', 400))
    window.dispatchEvent(dragEvent('pointermove', 40))
    window.dispatchEvent(dragEvent('pointerup', 40))
    await flushPromises()

    expect(splitContainer.style.gridTemplateColumns).toBe('220px 6px minmax(0, 1fr)')
  })

  it('owner 可编辑并保存文本文件', async () => {
    const wrapper = await loadProject()

    await wrapper.find('[data-project-node-path="AGENTS.md"]').trigger('click')
    await flushPromises()

    const editButton = wrapper.findAll('button').find(button => button.text() === '编辑')
    expect(editButton).toBeTruthy()
    await editButton!.trigger('click')

    const editor = wrapper.find('[data-qa="admin-project-file-editor"]')
    expect(editor.exists()).toBe(true)
    await editor.setValue('# 修改后')

    const saveButton = wrapper.findAll('button').find(button => button.text() === '保存')
    expect(saveButton).toBeTruthy()
    await saveButton!.trigger('click')
    await flushPromises()

    expect(apiMocks.putProjectFileContent).toHaveBeenCalledWith(
      'project-1',
      'AGENTS.md',
      '# 修改后'
    )
    expect(messageMocks.success).toHaveBeenCalledWith('项目文件已保存')
  })

  it('文件树展示以项目名命名的根节点，根节点不能重命名或删除', async () => {
    const wrapper = await loadProjectWith(nestedProject)

    const { root } = nestedTreeNodes(wrapper)
    expect(root.label).toBe('测试项目')
    expect(root.path).toBe('')
    expect(root.children?.map(node => node.path)).toEqual(['docs'])
    const rootRow = wrapper.findAll('.el-tree-node__content').find(row => row.text().includes('测试项目'))
    expect(rootRow).toBeTruthy()
    expect(rootRow!.text()).toContain('新建目录')
    expect(rootRow!.text()).toContain('上传文件到此处')
    expect(rootRow!.text()).not.toContain('重命名')
    expect(rootRow!.text()).not.toContain('删除目录')

    const docsText = nodeRow(wrapper, 'docs').textContent || ''
    expect(docsText).toContain('新建子目录')
    expect(docsText).toContain('删除目录')
  })

  it('空项目通过根节点菜单新建顶层目录', async () => {
    resolvePromptWith('docs')
    apiMocks.createProjectDirectory.mockResolvedValue({
      status: 'success',
      data: { path: 'docs' }
    })
    const wrapper = await loadProjectWith(emptyProject)

    expect(wrapper.text()).toContain('暂无文件')
    const root = required(treeData(wrapper)[0])
    const rootDropdown = wrapper
      .findAll('.el-tree-node__content')
      .find(row => row.text().includes('测试项目'))!
      .findComponent({ name: 'ElDropdown' })
    rootDropdown.vm.$emit('command', 'new-directory', root)
    await flushPromises()

    expect(apiMocks.createProjectDirectory).toHaveBeenCalledWith('project-1', 'docs')
    expect(messageMocks.success).toHaveBeenCalledWith('目录已创建')
  })

  it('把子目录里的文件拖到树空白处会移回项目根目录', async () => {
    apiMocks.moveProjectNode.mockResolvedValue({ status: 'success', data: {} })
    const wrapper = await loadProjectWith(nestedProject)
    const fileRow = nodeRow(wrapper, 'docs/rules.md')
    const blank = wrapper.find('[data-qa="admin-project-tree"] .overflow-y-auto').element

    fileRow.dispatchEvent(nativeDragEvent('dragstart'))
    // 节点行上由 el-tree 自己判定能否放置，外层不拦截；空白处才是根目录，必须放行 drop
    const rowDragOver = nativeDragEvent('dragover')
    fileRow.dispatchEvent(rowDragOver)
    expect(rowDragOver.defaultPrevented).toBe(false)
    const blankDragOver = nativeDragEvent('dragover')
    blank.dispatchEvent(blankDragOver)
    expect(blankDragOver.defaultPrevented).toBe(true)

    blank.dispatchEvent(nativeDragEvent('drop'))
    await flushPromises()
    expect(apiMocks.moveProjectNode).toHaveBeenCalledWith('project-1', 'docs/rules.md', 'rules.md')
    expect(messageMocks.success).toHaveBeenCalledWith('已移动')

    // el-tree 在 dragend 时会按最后悬停的节点补发一次 node-drop，不能再触发第二次移动
    const { docs, file } = nestedTreeNodes(wrapper)
    fileRow.dispatchEvent(nativeDragEvent('dragend'))
    wrapper.findComponent({ name: 'ElTree' }).vm.$emit('node-drop', { data: file }, { data: docs }, 'inner')
    await flushPromises()
    expect(apiMocks.moveProjectNode).toHaveBeenCalledTimes(1)
  })

  it('把子目录里的文件拖到根节点上即移回项目根目录，根节点与顶层目录不可这样放置', async () => {
    apiMocks.moveProjectNode.mockResolvedValue({ status: 'success', data: {} })
    const wrapper = await loadProjectWith(nestedProject)
    const tree = wrapper.findComponent({ name: 'ElTree' })
    const { root, docs, file } = nestedTreeNodes(wrapper)
    type DragNode = { data: ProjectFileTreeNode }
    const allowDrop = tree.props('allowDrop') as (dragging: DragNode, drop: DragNode, type: string) => boolean
    const allowDrag = tree.props('allowDrag') as (node: DragNode) => boolean

    expect(allowDrag({ data: root })).toBe(false)
    expect(allowDrop({ data: file }, { data: root }, 'inner')).toBe(true)
    // 顶层目录已经在根目录下，拖到根节点没有可移动的意义
    expect(allowDrop({ data: docs }, { data: root }, 'inner')).toBe(false)
    // 目录不能移进自己的子孙目录
    const sub = { ...docs, key: 'dir:docs/sub', path: 'docs/sub' }
    expect(allowDrop({ data: docs }, { data: sub }, 'inner')).toBe(false)

    tree.vm.$emit('node-drop', { data: file }, { data: root }, 'inner')
    await flushPromises()
    expect(apiMocks.moveProjectNode).toHaveBeenCalledWith('project-1', 'docs/rules.md', 'rules.md')
  })

  it('重命名成功后提示“已重命名”而不是“已移动”', async () => {
    resolvePromptWith('guide.md')
    apiMocks.moveProjectNode.mockResolvedValue({ status: 'success', data: {} })
    const wrapper = await loadProjectWith(nestedProject)
    const { file } = nestedTreeNodes(wrapper)

    wrapper
      .find('[data-project-node-path="docs/rules.md"]')
      .findComponent({ name: 'ElDropdown' })
      .vm.$emit('command', 'rename', file)
    await flushPromises()

    expect(apiMocks.moveProjectNode).toHaveBeenCalledWith('project-1', 'docs/rules.md', 'docs/guide.md')
    expect(messageMocks.success).toHaveBeenCalledWith('已重命名')
  })

  it('导出的 zip 以本地日期命名，并替换项目名里的非法字符', async () => {
    // 本地时间 12-05 00:30 对应 UTC 还是 12-04，用来钉住“不能用 toISOString 取日期”
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2026, 11, 5, 0, 30))
    const downloads: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.download)
    })
    // jsdom 没有 URL.createObjectURL/revokeObjectURL
    Object.defineProperty(URL, 'createObjectURL', { value: () => 'blob:qa', configurable: true, writable: true })
    Object.defineProperty(URL, 'revokeObjectURL', { value: () => undefined, configurable: true, writable: true })
    apiMocks.exportAdminProjectZip.mockResolvedValue(new Blob(['zip'], { type: 'application/zip' }))

    try {
      const wrapper = await loadProjectWith({ ...emptyProject, project_name: 'QA/重构:测试' })
      await wrapper.find('button[title="导出项目 ZIP"]').trigger('click')
      await flushPromises()

      expect(downloads).toEqual(['QA_重构_测试-2026-12-05.zip'])
    } finally {
      vi.useRealTimers()
      vi.restoreAllMocks()
    }
  })
})
