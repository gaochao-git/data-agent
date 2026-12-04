import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'

const apiMocks = vi.hoisted(() => ({
  createProjectDirectory: vi.fn(),
  deleteProject: vi.fn(),
  deleteProjectDirectory: vi.fn(),
  deleteProjectFileContent: vi.fn(),
  getProject: vi.fn(),
  getProjectFileContent: vi.fn(),
  getProjectFiles: vi.fn(),
  getProjectOfficeHtmlPreview: vi.fn(),
  getProjectMembers: vi.fn(),
  getProjects: vi.fn(),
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
  role: 'owner',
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
  emits: ['node-click'],
  props: {
    data: {
      type: Array,
      default: () => []
    }
  },
  template: `
    <div class="el-tree-stub">
      <div
        v-for="node in data"
        :key="node.key"
        class="tree-node-stub"
        @click="$emit('node-click', node, node, null, $event)"
      >
        <slot :data="node" />
      </div>
    </div>
  `
})

const passThroughStub = defineComponent({
  template: '<div><slot /><slot name="dropdown" /></div>'
})

const ElButtonStub = defineComponent({
  name: 'ElButton',
  emits: ['click'],
  template: '<button type="button" @click="$emit(\'click\')"><slot /></button>'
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
        'el-dropdown': passThroughStub,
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

const loadProject = async () => {
  const wrapper = mountPanel()
  const exposed = wrapper.vm as unknown as { ensureLoaded: () => void }
  exposed.ensureLoaded()
  await flushPromises()
  return wrapper
}

describe('ProjectAdminPanel 项目文件布局', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.getProjects.mockResolvedValue({
      status: 'success',
      data: { projects: [project] }
    })
    apiMocks.getProject.mockResolvedValue({
      status: 'success',
      data: project
    })
    apiMocks.getProjectMembers.mockResolvedValue({
      status: 'success',
      data: { members: [] }
    })
    apiMocks.getProjectFileContent.mockResolvedValue({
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
})
