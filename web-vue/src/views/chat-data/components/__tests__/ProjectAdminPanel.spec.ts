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
  getAdminProjectPermissions: vi.fn(),
  listAdminProjects: vi.fn(),
  moveProjectNode: vi.fn(),
  putProjectFileContent: vi.fn(),
  replaceProjectPermissions: vi.fn()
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
  project_directory: 'ontology',
  description: '项目文件布局测试',
  owner_user_id: '10001',
  owner_user_name: '测试用户',
  has_access: true,
  create_time: '2026-12-04 10:00:00',
  update_time: '2026-12-04 10:00:00',
  plugin_names: [],
  project_file_count: 1,
  directory_count: 0,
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
    // 与真实 el-tree 一致：放置判定走 props 回调，node-drop 由组件实例抛出
    allowDrop: {
      type: Function,
      default: undefined
    },
    defaultExpandedKeys: {
      type: Array,
      default: () => []
    },
    defaultExpandAll: {
      type: Boolean,
      default: false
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
  template: '<div><slot /><slot name="footer" /><slot name="dropdown" /></div>'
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
  directory_count: 1,
  project_directories: [{ path: 'docs' }],
  project_files: [{ path: 'docs/rules.md', size: 512, update_time: '2026-12-04 10:00:00' }]
}

const emptyProject = {
  ...project,
  project_file_count: 0,
  directory_count: 0,
  project_directories: [],
  project_files: []
}

type ProjectFixture = typeof nestedProject & {
  bindings?: Record<string, string>
  source_label?: string
}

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

// nestedProject 的树形固定为：ontology → docs → rules.md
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

const clickConfirmUpload = async (wrapper: Awaited<ReturnType<typeof loadProject>>) => {
  const confirmButton = wrapper.findAll('button').find(button => button.text() === '确认导入')
  expect(confirmButton).toBeTruthy()
  await confirmButton!.trigger('click')
}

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
    apiMocks.getAdminProjectPermissions.mockResolvedValue({
      status: 'success',
      data: { permissions: [] }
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

  it('文件树以用户上传的一级目录名作为根节点', async () => {
    const wrapper = await loadProjectWith(nestedProject)

    const nodes = treeData(wrapper)
    expect(nodes).toHaveLength(1)
    const root = required(nodes[0])
    expect(root.path).toBe('')
    expect(root.label).toBe('ontology')
    expect(root.virtual).toBe(true)
    expect(root.children?.map(node => node.path)).toEqual(['docs'])

    const rootText = nodeRow(wrapper, '').textContent || ''
    expect(rootText).toContain('新建子目录')
    expect(rootText).toContain('上传文件到此处')
    expect(rootText).not.toContain('重命名')
    expect(rootText).not.toContain('删除目录')

    const docsText = nodeRow(wrapper, 'docs').textContent || ''
    expect(docsText).toContain('重命名')
    expect(docsText).toContain('删除目录')
  })

  it('来源型项目以来源名作为文件树根节点', async () => {
    const wrapper = await loadProjectWith({
      ...nestedProject,
      bindings: { datasource_group_id: 'ds_1' },
      source_label: '数据源组（语义查询）',
      project_directory: '监管数据组'
    })

    const nodes = treeData(wrapper)
    expect(nodes).toHaveLength(1)
    const root = required(nodes[0])
    expect(root.label).toBe('监管数据组')
    expect(root.virtual).toBe(true)
    expect(root.children?.map(node => node.path)).toEqual(['docs'])
  })

  it('默认只展开项目根节点，一级目录保持折叠', async () => {
    const wrapper = await loadProjectWith({
      ...nestedProject,
      directory_count: 2,
      project_directories: [{ path: 'docs' }, { path: 'docs/sub' }],
      project_files: [{ path: 'docs/sub/rules.md', size: 512, update_time: '2026-12-04 10:00:00' }]
    })

    const tree = wrapper.findComponent({ name: 'ElTree' })
    expect(tree.props('defaultExpandAll')).toBe(false)
    expect(tree.props('defaultExpandedKeys')).toEqual(['project-root'])
  })

  it('空项目在文件树区域展示导入目录入口', async () => {
    const clickSpy = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {})
    try {
      const wrapper = await loadProjectWith(emptyProject)

      const importButton = wrapper.findAll('button').find(button => button.text() === '导入目录')
      expect(importButton).toBeTruthy()
      await importButton!.trigger('click')

      const directoryInput = wrapper.find('[data-project-directory-input="true"]')
      expect(directoryInput.exists()).toBe(true)
      expect(clickSpy).toHaveBeenCalled()
    } finally {
      clickSpy.mockRestore()
    }
  })

  it('导入目录时保留所选目录名', async () => {
    const wrapper = await loadProjectWith(emptyProject)
    const makeFile = (name: string, relativePath: string) => {
      const file = new File(['hello'], name)
      Object.defineProperty(file, 'webkitRelativePath', { value: relativePath })
      return file
    }
    const input = wrapper.find('[data-project-directory-input="true"]')
    Object.defineProperty(input.element, 'files', {
      configurable: true,
      value: [
        makeFile('AGENTS.md', '业务资料/AGENTS.md'),
        makeFile('notes.md', '业务资料/context/notes.md')
      ]
    })
    await input.trigger('change')

    // 选择目录后先展示清单确认，此时还没有真正上传
    expect(apiMocks.putProjectFileContent).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('业务资料/AGENTS.md')
    await clickConfirmUpload(wrapper)

    await vi.waitFor(() => {
      expect(apiMocks.putProjectFileContent).toHaveBeenCalledWith(
        'project-1',
        '业务资料/AGENTS.md',
        'hello'
      )
      expect(apiMocks.putProjectFileContent).toHaveBeenCalledWith(
        'project-1',
        '业务资料/context/notes.md',
        'hello'
      )
    })
  })

  it('批量上传后用弹窗展示成功与失败明细', async () => {
    const wrapper = await loadProjectWith(emptyProject)
    apiMocks.putProjectFileContent
      .mockResolvedValueOnce({
        status: 'success',
        data: { path: 'a.md', size: 5, update_time: '2026-12-05 09:00:00' }
      })
      .mockResolvedValueOnce({ status: 'error', msg: '磁盘写入失败' })
    const input = wrapper.find('[data-project-directory-input="true"]')
    Object.defineProperty(input.element, 'files', {
      configurable: true,
      value: [new File(['hello'], 'a.md'), new File(['world'], 'b.md')]
    })
    await input.trigger('change')
    await clickConfirmUpload(wrapper)

    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('成功 1')
      expect(wrapper.text()).toContain('失败 1')
      expect(wrapper.text()).toContain('磁盘写入失败')
    })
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

  it('目录不能拖进自己的子孙目录', async () => {
    apiMocks.moveProjectNode.mockResolvedValue({ status: 'success', data: {} })
    const wrapper = await loadProjectWith(nestedProject)
    const tree = wrapper.findComponent({ name: 'ElTree' })
    const { docs, file } = nestedTreeNodes(wrapper)
    type DragNode = { data: ProjectFileTreeNode }
    const allowDrop = tree.props('allowDrop') as (dragging: DragNode, drop: DragNode, type: string) => boolean

    expect(allowDrop({ data: file }, { data: docs }, 'inner')).toBe(true)
    // 目录不能移进自己的子孙目录
    const sub = { ...docs, key: 'dir:docs/sub', path: 'docs/sub' }
    expect(allowDrop({ data: docs }, { data: sub }, 'inner')).toBe(false)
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

  it('导出的 zip 取项目物理目录名，并替换目录名里的非法字符', async () => {
    const downloads: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.download)
    })
    // jsdom 没有 URL.createObjectURL/revokeObjectURL
    Object.defineProperty(URL, 'createObjectURL', { value: () => 'blob:qa', configurable: true, writable: true })
    Object.defineProperty(URL, 'revokeObjectURL', { value: () => undefined, configurable: true, writable: true })
    apiMocks.exportAdminProjectZip.mockResolvedValue(new Blob(['zip'], { type: 'application/zip' }))

    try {
      const wrapper = await loadProjectWith({
        ...emptyProject,
        project_name: '展示名',
        project_directory: 'QA/重构:测试',
      })
      await wrapper.find('button[title="导出项目文件 ZIP"]').trigger('click')
      await flushPromises()

      expect(downloads).toEqual(['QA_重构_测试.zip'])
    } finally {
      vi.restoreAllMocks()
    }
  })
})
