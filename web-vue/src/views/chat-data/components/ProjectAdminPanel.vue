<script setup lang="ts">
/**
 * 后台管理 · 通用智能体项目。
 * 左侧展示全部项目与快捷操作，右侧维护项目文件、插件和成员。
 */
import { computed, h, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Delete, Download, EditPen, MoreFilled, Plus, Refresh, Upload } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import ProjectEditorDialog from './ProjectEditorDialog.vue'
import CodeFilePreview from './conversation/CodeFilePreview.vue'
import MarkdownFilePreview from './conversation/MarkdownFilePreview.vue'
import OfficePreviewFrame from './conversation/OfficePreviewFrame.vue'
import {
  createProjectDirectory,
  deleteProject,
  deleteProjectDirectory,
  deleteProjectFileContent,
  exportAdminProjectZip,
  getAdminProject,
  getAdminProjectFileContent,
  getAdminProjectFiles,
  getAdminProjectOfficeHtmlPreview,
  getAdminProjectPermissions,
  listAdminProjects,
  moveProjectNode,
  previewProjectAssetRefresh,
  putProjectFileContent,
  refreshProjectAssets,
  replaceProjectPermissions
} from '../api'
import type {
  ChatDataProject,
  ChatDataProjectAssetDiff,
  ChatDataProjectDirectoryEntry,
  ChatDataProjectFileEntry,
  ChatDataProjectPermission,
  ChatDataProjectPermissionPayload
} from '../types/project'
import {
  buildProjectExportFileName,
  isProjectPathInside,
  joinProjectPath,
  isProjectBinaryContent,
  projectDirectoryImportPath,
  projectDisplayDirectory,
  projectPathBaseName,
  projectPathParent,
  projectFileExtension,
  projectFileContentBytes,
  projectFilePreviewDataUrl,
  readProjectFileContent,
  rewriteProjectPathAfterMove,
  validateProjectNodeName
} from '../utils/projectFiles'
import { PROJECT_FILE_MAX_SIZE, PROJECT_FILE_TYPES, PROJECT_FILES_MAX_SIZE } from '../utils/uploadLimits'
import {
  buildProjectFileTree
} from '../utils/projectFileTree'
import type { ProjectFileTreeNode } from '../utils/projectFileTree'
import { formatFileSize } from '../utils/consoleFileTree'
import { getPreviewFileKind } from '../utils'

type DetailTab = 'overview' | 'members'
type UploadResultStatus = 'success' | 'failed' | 'skipped'
type UploadDialogPhase = 'confirm' | 'done'

interface UploadResultRow {
  path: string
  status: UploadResultStatus
  error: string
}

interface PendingUploadFile {
  file: File
  relativePath: string
}

interface MemberRow extends ChatDataProjectPermissionPayload {
  create_by_name?: string
  update_by_name?: string
  create_time?: string
  update_time?: string
}

const PROJECT_FILE_TREE_DEFAULT_WIDTH = 300
const PROJECT_FILE_TREE_MIN_WIDTH = 220
const PROJECT_FILE_TREE_MAX_WIDTH = 640
const PROJECT_FILE_PREVIEW_MIN_WIDTH = 320
const PROJECT_FILE_SPLITTER_WIDTH = 6

const loading = ref(false)
const detailLoading = ref(false)
const hasLoaded = ref(false)
const keyword = ref('')
const projects = ref<ChatDataProject[]>([])
const selectedProjectId = ref('')
const project = ref<ChatDataProject | null>(null)
const members = ref<ChatDataProjectPermission[]>([])
const activeTab = ref<DetailTab>('overview')
const editorRef = ref<InstanceType<typeof ProjectEditorDialog> | null>(null)

const memberRows = ref<MemberRow[]>([])
// 成员表客户端分页：成员量级有限，接口一次性返回全量。
const memberPage = ref(1)
const memberPageSize = ref(10)
const pagedMemberRows = computed(() => {
  const start = (memberPage.value - 1) * memberPageSize.value
  return memberRows.value.slice(start, start + memberPageSize.value)
})
watch(
  () => memberRows.value.length,
  length => {
    const maxPage = Math.max(1, Math.ceil(length / memberPageSize.value))
    if (memberPage.value > maxPage) memberPage.value = maxPage
  }
)
const savingMembers = ref(false)
const deletingProject = ref(false)
const exportingProject = ref(false)
const assetDiff = ref<ChatDataProjectAssetDiff | null>(null)
const assetDialogVisible = ref(false)
const assetDiffLoading = ref(false)
const assetRefreshing = ref(false)
const assetConfirmDelete = ref(false)
const assetOverwriteConflicts = ref(false)
const memberDialogVisible = ref(false)
const editingMemberIndex = ref<number | null>(null)
const memberForm = reactive<ChatDataProjectPermissionPayload>({
  user_name: '',
  remark_text: ''
})

const selectedProjectFilePath = ref('')
const selectedProjectNodeKey = ref('')
const activeDirectoryPath = ref('')
const projectFileViewMode = ref<'preview' | 'source'>('preview')
const projectOfficePreviewHtml = ref('')
const projectOfficePreviewReason = ref('')
const loadingProjectOfficePreviewKey = ref('')
const projectFileInputRef = ref<HTMLInputElement | null>(null)
const projectDirectoryInputRef = ref<HTMLInputElement | null>(null)
const projectFileSplitRef = ref<HTMLElement | null>(null)
const projectFileTreeWidth = ref(PROJECT_FILE_TREE_DEFAULT_WIDTH)
const resizingProjectFileTree = ref(false)
const uploadingProjectFiles = ref(false)
const uploadDialogVisible = ref(false)
const uploadDialogPhase = ref<UploadDialogPhase>('confirm')
const uploadResults = ref<UploadResultRow[]>([])
const pendingUpload = ref<{ files: PendingUploadFile[]; targetDirectory: string } | null>(null)
const movingProjectNodePath = ref('')
const draggingProjectNodePath = ref('')
const externalDropTargetKey = ref('')
let projectRootDropHandled = false
let officePreviewRequestId = 0
let projectFileTreeResizeStartX = 0
let projectFileTreeResizeStartWidth = 0

const projectFileTreeMaxWidth = () => {
  const containerWidth = projectFileSplitRef.value?.clientWidth || 0
  if (containerWidth <= 0) return PROJECT_FILE_TREE_MAX_WIDTH
  return Math.max(
    PROJECT_FILE_TREE_MIN_WIDTH,
    Math.min(
      PROJECT_FILE_TREE_MAX_WIDTH,
      containerWidth - PROJECT_FILE_PREVIEW_MIN_WIDTH - PROJECT_FILE_SPLITTER_WIDTH
    )
  )
}

const clampProjectFileTreeWidth = (width: number) =>
  Math.min(projectFileTreeMaxWidth(), Math.max(PROJECT_FILE_TREE_MIN_WIDTH, width))

const stopProjectFileTreeResize = () => {
  if (!resizingProjectFileTree.value) return
  resizingProjectFileTree.value = false
  window.removeEventListener('pointermove', handleProjectFileTreeResize)
  window.removeEventListener('pointerup', stopProjectFileTreeResize)
  window.removeEventListener('pointercancel', stopProjectFileTreeResize)
  document.body.style.cursor = ''
  document.body.style.userSelect = ''
}

const handleProjectFileTreeResize = (event: PointerEvent) => {
  if (!resizingProjectFileTree.value) return
  projectFileTreeWidth.value = clampProjectFileTreeWidth(
    projectFileTreeResizeStartWidth + event.clientX - projectFileTreeResizeStartX
  )
}

const startProjectFileTreeResize = (event: PointerEvent) => {
  event.preventDefault()
  projectFileTreeResizeStartX = event.clientX
  projectFileTreeResizeStartWidth = clampProjectFileTreeWidth(projectFileTreeWidth.value)
  projectFileTreeWidth.value = projectFileTreeResizeStartWidth
  resizingProjectFileTree.value = true
  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
  window.addEventListener('pointermove', handleProjectFileTreeResize)
  window.addEventListener('pointerup', stopProjectFileTreeResize)
  window.addEventListener('pointercancel', stopProjectFileTreeResize)
}

const resetProjectFileTreeWidth = () => {
  projectFileTreeWidth.value = clampProjectFileTreeWidth(PROJECT_FILE_TREE_DEFAULT_WIDTH)
}

onBeforeUnmount(stopProjectFileTreeResize)

const filteredProjects = computed(() => {
  const query = keyword.value.trim().toLowerCase()
  if (!query) return projects.value
  return projects.value.filter(item =>
    [
      item.project_name,
      item.description,
      item.project_id,
      item.owner_user_name,
      item.owner_user_id
    ].some(value => String(value || '').toLowerCase().includes(query))
  )
})

const currentFiles = computed<ChatDataProjectFileEntry[]>(() =>
  [...(project.value?.project_files || [])].sort((left, right) =>
    left.path.localeCompare(right.path)
  )
)
const currentDirectories = computed<ChatDataProjectDirectoryEntry[]>(() =>
  [...(project.value?.project_directories || [])].sort((left, right) =>
    left.path.localeCompare(right.path)
  )
)
const currentFileMap = computed(
  () => new Map(currentFiles.value.map(item => [item.path, item] as const))
)
// 文件树以项目物理目录名作为根节点：数据源组型即数据源组名，目录型即上传的一级
// 目录名；根节点只展示目录名，不支持重命名/删除，内部相对路径仍由后端按项目根解析。
const projectFileTree = computed(() => {
  const children = buildProjectFileTree(
    currentFiles.value.map(item => ({ key: item.path, path: item.path, size: item.size })),
    currentDirectories.value
  )
  const directoryName = projectDisplayDirectory(project.value || {})
  if (!directoryName) return children
  return [
    {
      key: 'project-root',
      label: directoryName,
      type: 'dir' as const,
      path: '',
      virtual: true,
      fileCount: currentFiles.value.length,
      children
    }
  ]
})
// 默认只展开一级目录，其余层级折叠；切换项目或一级目录变化时按新树重置
const defaultExpandedProjectKeys = computed(() =>
  projectFileTree.value.filter(node => node.type === 'dir').map(node => node.key)
)
const projectFileTreeRenderKey = computed(
  () => `${selectedProjectId.value}:${defaultExpandedProjectKeys.value.join(',')}`
)
// 详情接口只返回清单，正文按选中文件单独拉取，避免一次传输整个项目
const projectFileContent = ref('')
const projectFileContentLoading = ref(false)
const projectFileContentLoaded = ref(false)
const editingProjectFile = ref(false)
const projectFileDraft = ref('')
const savingProjectFile = ref(false)
let projectFileContentRequestId = 0
const selectedProjectFileContent = computed(() => projectFileContent.value)
const selectedProjectFileEntry = computed(
  () => currentFileMap.value.get(selectedProjectFilePath.value) || null
)
const selectedProjectFileSizeLabel = computed(() => {
  const bytes = selectedProjectFileEntry.value?.size ?? projectFileContentBytes(projectFileContent.value)
  if (bytes < 0) return '内容异常'
  if (bytes < 1024) return `${bytes} B`
  return `${(bytes / 1024).toFixed(1)} KB`
})
const selectedProjectFileIsMarkdown = computed(() => {
  if (isProjectBinaryContent(selectedProjectFileContent.value)) return false
  const extension = selectedProjectFilePath.value.split('.').pop()?.toLowerCase() || ''
  return extension === 'md' || extension === 'markdown'
})
const selectedProjectFileKind = computed(() =>
  getPreviewFileKind(selectedProjectFilePath.value)
)
const selectedProjectFileIsOffice = computed(() =>
  selectedProjectFileKind.value === 'office'
)
const selectedProjectFileIsImage = computed(() =>
  selectedProjectFileKind.value === 'image'
)
const selectedProjectFileIsPdf = computed(() =>
  selectedProjectFileKind.value === 'pdf'
)
const selectedProjectFileCanEdit = computed(
  () =>
    canManageProjectFiles.value &&
    projectFileContentLoaded.value &&
    !projectFileContentLoading.value &&
    selectedProjectFileKind.value === 'text' &&
    !isProjectBinaryContent(selectedProjectFileContent.value)
)
const projectFileDirty = computed(
  () => editingProjectFile.value && projectFileDraft.value !== projectFileContent.value
)
const selectedProjectFileDataUrl = computed(() =>
  projectFilePreviewDataUrl(
    selectedProjectFilePath.value,
    selectedProjectFileContent.value
  )
)
const selectedProjectFileLanguage = computed(() => {
  const extension = selectedProjectFilePath.value.split('.').pop()?.toLowerCase() || ''
  if (extension === 'sql') return 'sql'
  return 'yaml'
})
const selectedProjectOfficePreviewKey = computed(() =>
  selectedProjectId.value && selectedProjectFilePath.value
    ? `${selectedProjectId.value}:${selectedProjectFilePath.value}`
    : ''
)
const canManageProject = computed(() => Boolean(project.value))
const canManageProjectFiles = computed(() => Boolean(project.value))

watch(
  () => [selectedProjectId.value, selectedProjectFilePath.value] as const,
  async ([projectId, filePath]) => {
    officePreviewRequestId += 1
    const requestId = officePreviewRequestId
    projectOfficePreviewHtml.value = ''
    projectOfficePreviewReason.value = ''
    loadingProjectOfficePreviewKey.value = ''
    if (!projectId || !filePath || getPreviewFileKind(filePath) !== 'office') {
      return
    }

    const requestKey = `${projectId}:${filePath}`
    loadingProjectOfficePreviewKey.value = requestKey
    try {
      const res = await getAdminProjectOfficeHtmlPreview(projectId, filePath)
      if (requestId !== officePreviewRequestId) return
      const preview = res.data
      if (res.status === 'success' && preview?.available && preview.html) {
        projectOfficePreviewHtml.value = preview.html
      } else {
        projectOfficePreviewReason.value = preview?.reason || 'preview_failed'
        if (res.status !== 'success') {
          ElMessage.error(res.msg || 'Office 文件预览失败')
        }
      }
    } catch (err) {
      if (requestId !== officePreviewRequestId) return
      projectOfficePreviewReason.value = 'preview_failed'
      console.error('Office 文件预览失败:', err)
    } finally {
      if (requestId === officePreviewRequestId) {
        loadingProjectOfficePreviewKey.value = ''
      }
    }
  }
)

watch(
  () => [selectedProjectId.value, selectedProjectFilePath.value] as const,
  async ([projectId, filePath]) => {
    projectFileContentRequestId += 1
    const requestId = projectFileContentRequestId
    projectFileContent.value = ''
    projectFileContentLoaded.value = false
    resetProjectFileEditing()
    if (!projectId || !filePath || getPreviewFileKind(filePath) === 'office') {
      // Office 走服务端 HTML 预览，不需要把二进制正文拉到前端
      projectFileContentLoading.value = false
      return
    }
    projectFileContentLoading.value = true
    try {
      const res = await getAdminProjectFileContent(projectId, filePath)
      if (requestId !== projectFileContentRequestId) return
      if (res.status !== 'success') {
        ElMessage.error(res.msg || '读取项目文件失败')
        return
      }
      projectFileContent.value = res.data.content
      projectFileContentLoaded.value = true
    } catch (err) {
      if (requestId !== projectFileContentRequestId) return
      console.error('读取项目文件失败:', err)
    } finally {
      if (requestId === projectFileContentRequestId) {
        projectFileContentLoading.value = false
      }
    }
  }
)

const clearProject = () => {
  project.value = null
  selectedProjectFilePath.value = ''
  selectedProjectNodeKey.value = ''
  activeDirectoryPath.value = ''
  members.value = []
  memberRows.value = []
  memberPage.value = 1
}

const loadProjectData = async (projectId: string) => {
  detailLoading.value = true
  try {
    const [detailRes, membersRes] = await Promise.all([
      getAdminProject(projectId),
      getAdminProjectPermissions(projectId)
    ])
    if (detailRes.status !== 'success') {
      ElMessage.error(detailRes.msg || '获取项目详情失败')
      return
    }
    project.value = detailRes.data
    selectedProjectFilePath.value = ''
    selectedProjectNodeKey.value = ''
    activeDirectoryPath.value = ''
    projectFileViewMode.value = 'preview'
    members.value =
      membersRes.status === 'success' ? membersRes.data.permissions || [] : []
    memberRows.value = members.value.map(item => ({ ...item }))
    memberPage.value = 1
    selectedProjectId.value = projectId
  } catch (err) {
    console.error('获取项目详情失败:', err)
    clearProject()
    selectedProjectId.value = ''
  } finally {
    detailLoading.value = false
  }
}

const loadProjects = async (preferredProjectId = '') => {
  loading.value = true
  try {
    const res = await listAdminProjects()
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '获取项目列表失败')
      return
    }
    projects.value = res.data.projects || []
    hasLoaded.value = true
    const targetId =
      preferredProjectId ||
      (projects.value.some(item => item.project_id === selectedProjectId.value)
        ? selectedProjectId.value
        : projects.value[0]?.project_id || '')
    if (targetId) {
      await loadProjectData(targetId)
    } else {
      selectedProjectId.value = ''
      clearProject()
    }
  } catch (err) {
    console.error('获取项目列表失败:', err)
  } finally {
    loading.value = false
  }
}

const ensureLoaded = () => {
  void loadProjects()
}

const selectProject = async (item: ChatDataProject) => {
  if (item.project_id === selectedProjectId.value) return
  if (!(await confirmDiscardProjectFileEdit())) return
  activeTab.value = 'overview'
  await loadProjectData(item.project_id)
}

const refreshCurrent = async () => {
  if (!(await confirmDiscardProjectFileEdit())) return
  if (selectedProjectId.value) {
    await loadProjectData(selectedProjectId.value)
  } else {
    await loadProjects()
  }
}

const openCreateProject = () => {
  editorRef.value?.openCreate()
}

const openEditProject = () => {
  if (!project.value) return
  editorRef.value?.openEdit(project.value)
}

const assetDiffNeedsConfirm = computed(() => {
  const counts = assetDiff.value?.counts
  return Boolean(counts && (counts.deleted > 0 || counts.changed > 0))
})

const assetRefreshDisabled = computed(() => {
  const counts = assetDiff.value?.counts
  if (!counts) return true
  if (counts.deleted > 0 && !assetConfirmDelete.value) return true
  if (counts.changed > 0 && !assetOverwriteConflicts.value) return true
  return false
})

const assetDiffGroups = computed(() => {
  const diff = assetDiff.value
  if (!diff) return []
  return [
    { key: 'added', label: '新增', paths: diff.added },
    { key: 'changed', label: '已存在但内容不同（默认不覆盖）', paths: diff.changed },
    { key: 'deleted', label: '待删除（默认不删除）', paths: diff.deleted }
  ].filter(group => group.paths.length > 0)
})

const openAssetRefresh = async () => {
  if (!project.value || !Object.keys(project.value.bindings || {}).length || assetDiffLoading.value) return
  assetDiffLoading.value = true
  try {
    const res = await previewProjectAssetRefresh(project.value.project_id)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '预览来源资产刷新失败')
      return
    }
    const diff = res.data
    const total = diff.counts.added + diff.counts.changed + diff.counts.deleted
    if (total === 0) {
      ElMessage.success('来源资产已是最新')
      return
    }
    assetDiff.value = diff
    assetConfirmDelete.value = false
    assetOverwriteConflicts.value = false
    assetDialogVisible.value = true
  } catch (err) {
    console.error('预览来源资产刷新失败:', err)
  } finally {
    assetDiffLoading.value = false
  }
}

const applyAssetRefresh = async () => {
  if (!project.value || assetRefreshing.value) return
  assetRefreshing.value = true
  try {
    const res = await refreshProjectAssets(project.value.project_id, {
      confirm_delete: assetConfirmDelete.value,
      overwrite_conflicts: assetOverwriteConflicts.value
    })
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '刷新来源资产失败')
      return
    }
    assetDialogVisible.value = false
    ElMessage.success('来源资产已刷新')
    await loadProjectData(project.value.project_id)
  } catch (err) {
    console.error('刷新来源资产失败:', err)
  } finally {
    assetRefreshing.value = false
  }
}

const deleteCurrentProject = async () => {
  if (!project.value) return
  try {
    await ElMessageBox.confirm(
      h('div', { class: 'leading-6' }, [
        h('p', { class: 'm-0 font-medium' }, `确定删除项目“${project.value.project_name}”？`),
        h('ul', { class: 'mt-2 mb-0 list-disc pl-5 text-sm' }, [
          h('li', '项目信息、成员授权和项目文件会一起删除，项目插件绑定随之失效。'),
          h('li', '已安装的插件、数据源和业务数据不受影响。'),
          h('li', '历史会话会保留；引用该项目的定时任务触发时会跳过，不执行。'),
        ]),
      ]),
      '删除项目',
      {
        type: 'warning',
        customClass: 'chatdata-message-box chatdata-message-box-wide',
        modalClass: 'chatdata-message-box-overlay',
        confirmButtonText: '删除',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--danger'
      }
    )
  } catch {
    return
  }
  deletingProject.value = true
  try {
    const res = await deleteProject(project.value.project_id)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '删除项目失败')
      return
    }
    selectedProjectId.value = ''
    clearProject()
    await loadProjects()
    ElMessage.success('项目已删除')
  } catch (err) {
    console.error('删除项目失败:', err)
  } finally {
    deletingProject.value = false
  }
}

const exportCurrentProject = async (
  projectId: string = project.value?.project_id || '',
  projectDirectory: string = projectDisplayDirectory(project.value || {})
) => {
  if (!projectId) return
  exportingProject.value = true
  try {
    const blob = await exportAdminProjectZip(projectId)
    // 业务失败时后端返回 JSON（HTTP 200），blob 请求不会走统一错误提示，这里补一次判断
    if (blob.type.includes('application/json')) {
      const text = await blob.text()
      let message = '导出项目失败，请稍后重试'
      try {
        message = JSON.parse(text).msg || message
      } catch {
        // 非 JSON 正文保持默认提示
      }
      ElMessage.error(message)
      return
    }
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = buildProjectExportFileName(projectDirectory)
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  } catch (err) {
    console.error('导出项目失败:', err)
    ElMessage.error('导出项目失败，请稍后重试')
  } finally {
    exportingProject.value = false
  }
}

const handleEditorSaved = async (projectId: string) => {
  await loadProjects(projectId)
}

type ProjectNodeDropType = 'before' | 'after' | 'inner' | 'none'
interface ProjectTreeDragNode {
  data: ProjectFileTreeNode
}

/** 项目根展示节点不能拖动，避免把整个上传目录改名/移动。 */
const allowProjectNodeDrag = (node: ProjectTreeDragNode) =>
  canManageProjectFiles.value && !node.data.virtual

const clearSelectedProjectFile = () => {
  selectedProjectFilePath.value = ''
  projectFileContent.value = ''
  projectFileContentLoaded.value = false
  resetProjectFileEditing()
}

const confirmDiscardProjectFileEdit = async (): Promise<boolean> => {
  if (!projectFileDirty.value) return true
  try {
    await ElMessageBox.confirm(
      '文件修改尚未保存，继续操作将丢失这些修改。确定继续？',
      '未保存的文件修改',
      { type: 'warning', confirmButtonText: '继续', cancelButtonText: '取消' }
    )
    return true
  } catch {
    return false
  }
}

const resetProjectFileEditing = () => {
  editingProjectFile.value = false
  projectFileDraft.value = ''
}

const startProjectFileEdit = () => {
  if (!selectedProjectFileCanEdit.value) return
  projectFileDraft.value = projectFileContent.value
  editingProjectFile.value = true
}

const cancelProjectFileEdit = async () => {
  if (!editingProjectFile.value) return
  if (!(await confirmDiscardProjectFileEdit())) return
  resetProjectFileEditing()
}

const saveProjectFile = async () => {
  if (
    !project.value ||
    !selectedProjectFilePath.value ||
    !selectedProjectFileCanEdit.value ||
    savingProjectFile.value
  ) {
    return
  }
  const projectId = project.value.project_id
  const filePath = selectedProjectFilePath.value
  const content = projectFileDraft.value
  savingProjectFile.value = true
  try {
    const res = await putProjectFileContent(projectId, filePath, content)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '保存项目文件失败')
      return
    }
    projectFileContent.value = content
    project.value = {
      ...project.value,
      project_files: currentFiles.value.map(item =>
        item.path === filePath ? { ...item, ...res.data } : item
      )
    }
    resetProjectFileEditing()
    ElMessage.success('项目文件已保存')
  } catch (err) {
    console.error('保存项目文件失败:', err)
  } finally {
    savingProjectFile.value = false
  }
}

const selectProjectRoot = async () => {
  if (!(await confirmDiscardProjectFileEdit())) return
  activeDirectoryPath.value = ''
  selectedProjectNodeKey.value = ''
  clearSelectedProjectFile()
}

const selectProjectDirectory = (directoryPath: string) => {
  activeDirectoryPath.value = directoryPath
  selectedProjectNodeKey.value = directoryPath ? `dir:${directoryPath}` : ''
  clearSelectedProjectFile()
}

const handleProjectNodeClick = async (node: ProjectFileTreeNode) => {
  if (node.type === 'dir') {
    if (!(await confirmDiscardProjectFileEdit())) return
    selectProjectDirectory(node.path)
    return
  }
  if (
    typeof node.rowKey !== 'string' ||
    node.rowKey === selectedProjectFilePath.value
  ) {
    return
  }
  if (!(await confirmDiscardProjectFileEdit())) return
  activeDirectoryPath.value = projectPathParent(node.rowKey)
  selectedProjectNodeKey.value = node.key
  selectedProjectFilePath.value = node.rowKey
  projectFileViewMode.value = 'preview'
}

const refreshProjectFiles = async (): Promise<boolean> => {
  if (!project.value) return false
  try {
    const res = await getAdminProjectFiles(project.value.project_id)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '刷新项目文件失败')
      return false
    }
    const files = res.data.files || []
    const directories = res.data.directories || []
    project.value = {
      ...project.value,
      project_files: files,
      project_directories: directories,
      project_file_count: files.length,
      directory_count: directories.length
    }
    if (selectedProjectFilePath.value && !files.some(item => item.path === selectedProjectFilePath.value)) {
      clearSelectedProjectFile()
      selectedProjectNodeKey.value = ''
    }
    if (
      activeDirectoryPath.value &&
      !directories.some(item => item.path === activeDirectoryPath.value)
    ) {
      activeDirectoryPath.value = ''
    }
    return true
  } catch (err) {
    console.error('刷新项目文件失败:', err)
    return false
  }
}

const promptProjectNodeName = async (
  title: string,
  defaultName = ''
): Promise<string> => {
  try {
    const result = await ElMessageBox.prompt('请输入名称', title, {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      inputValue: defaultName,
      inputPattern: /\S/,
      inputErrorMessage: '名称不能为空'
    })
    const value = String(result.value || '').trim()
    const error = validateProjectNodeName(value)
    if (error) {
      ElMessage.warning(error)
      return ''
    }
    return value
  } catch {
    return ''
  }
}

const createDirectoryAt = async (parentPath: string) => {
  if (!project.value || !canManageProjectFiles.value) return
  const name = await promptProjectNodeName('新建目录')
  if (!name) return
  const directoryPath = joinProjectPath(parentPath, name)
  try {
    const res = await createProjectDirectory(project.value.project_id, directoryPath)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '创建目录失败')
      return
    }
    activeDirectoryPath.value = directoryPath
    await refreshProjectFiles()
    selectedProjectNodeKey.value = `dir:${directoryPath}`
    ElMessage.success('目录已创建')
  } catch (err) {
    console.error('创建项目目录失败:', err)
  }
}

const currentProjectFileBytes = computed(() =>
  currentFiles.value.reduce((total, item) => total + item.size, 0)
)
const uploadResultCounts = computed(() => ({
  success: uploadResults.value.filter(item => item.status === 'success').length,
  failed: uploadResults.value.filter(item => item.status === 'failed').length,
  skipped: uploadResults.value.filter(item => item.status === 'skipped').length
}))
const pendingUploadBytes = computed(() =>
  (pendingUpload.value?.files || []).reduce((total, item) => total + item.file.size, 0)
)

/** 选择文件后先弹清单确认，确认后才真正上传。 */
const prepareProjectUpload = (
  rawFiles: File[],
  targetDirectory: string,
  preserveRelativePath: boolean
) => {
  if (!project.value || !canManageProjectFiles.value || rawFiles.length === 0) return
  const files = rawFiles.map(file => ({
    file,
    relativePath: preserveRelativePath ? projectDirectoryImportPath(file) : file.name
  }))
  const acceptedBytes = files
    .filter(item => {
      const extension = projectFileExtension(item.file.name)
      return PROJECT_FILE_TYPES.includes(extension) && item.file.size <= PROJECT_FILE_MAX_SIZE
    })
    .reduce((total, item) => total + item.file.size, 0)
  if (currentProjectFileBytes.value + acceptedBytes > PROJECT_FILES_MAX_SIZE) {
    ElMessage.warning('上传后项目文件总大小会超过 50MB')
    return
  }
  pendingUpload.value = { files, targetDirectory }
  uploadResults.value = []
  uploadDialogPhase.value = 'confirm'
  uploadDialogVisible.value = true
}

const closeUploadDialog = () => {
  uploadDialogVisible.value = false
  pendingUpload.value = null
  uploadResults.value = []
  uploadDialogPhase.value = 'confirm'
}

const confirmUpload = async () => {
  const pending = pendingUpload.value
  if (!pending || !project.value) return
  const projectId = project.value.project_id
  const results: UploadResultRow[] = []
  uploadingProjectFiles.value = true
  try {
    for (const item of pending.files) {
      const targetPath = joinProjectPath(pending.targetDirectory, item.relativePath)
      const extension = projectFileExtension(item.file.name)
      if (!PROJECT_FILE_TYPES.includes(extension)) {
        results.push({ path: targetPath, status: 'skipped', error: '不支持的文件类型' })
        continue
      }
      if (item.file.size > PROJECT_FILE_MAX_SIZE) {
        results.push({ path: targetPath, status: 'skipped', error: '文件超过 20MB' })
        continue
      }
      try {
        const content = await readProjectFileContent(item.file)
        const res = await putProjectFileContent(projectId, targetPath, content)
        if (res.status === 'success') {
          results.push({ path: targetPath, status: 'success', error: '' })
        } else {
          results.push({ path: targetPath, status: 'failed', error: res.msg || '上传失败' })
        }
      } catch (err) {
        console.error('上传项目文件失败:', item.relativePath, err)
        results.push({ path: targetPath, status: 'failed', error: '上传失败' })
      }
    }
  } finally {
    uploadingProjectFiles.value = false
  }
  uploadResults.value = results
  uploadDialogPhase.value = 'done'
  await refreshProjectFiles()
}

const openProjectFilePicker = (directoryPath = activeDirectoryPath.value) => {
  if (!canManageProjectFiles.value || uploadingProjectFiles.value) return
  activeDirectoryPath.value = directoryPath
  projectFileInputRef.value?.click()
}

const openProjectDirectoryPicker = (directoryPath = activeDirectoryPath.value) => {
  if (!canManageProjectFiles.value || uploadingProjectFiles.value) return
  activeDirectoryPath.value = directoryPath
  projectDirectoryInputRef.value?.click()
}

const handleProjectFileInputChange = (event: Event) => {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  prepareProjectUpload(files, activeDirectoryPath.value, false)
}

const handleProjectDirectoryInputChange = (event: Event) => {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  prepareProjectUpload(files, activeDirectoryPath.value, true)
}

// 重命名与移动走同一个接口，只差提示文案
const performProjectNodeMove = async (
  sourcePath: string,
  targetPath: string,
  action: 'move' | 'rename' = 'move'
) => {
  if (!project.value || !canManageProjectFiles.value || sourcePath === targetPath) return
  const successMessage = action === 'rename' ? '已重命名' : '已移动'
  const failureMessage = action === 'rename' ? '重命名失败' : '移动失败'
  if (
    selectedProjectFilePath.value &&
    isProjectPathInside(selectedProjectFilePath.value, sourcePath) &&
    !(await confirmDiscardProjectFileEdit())
  ) {
    return
  }
  movingProjectNodePath.value = sourcePath
  try {
    const res = await moveProjectNode(project.value.project_id, sourcePath, targetPath)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || failureMessage)
      return
    }
    if (selectedProjectFilePath.value && isProjectPathInside(selectedProjectFilePath.value, sourcePath)) {
      selectedProjectFilePath.value = rewriteProjectPathAfterMove(
        selectedProjectFilePath.value,
        sourcePath,
        targetPath
      )
      selectedProjectNodeKey.value = `file:${selectedProjectFilePath.value}`
    }
    if (activeDirectoryPath.value && isProjectPathInside(activeDirectoryPath.value, sourcePath)) {
      activeDirectoryPath.value = rewriteProjectPathAfterMove(
        activeDirectoryPath.value,
        sourcePath,
        targetPath
      )
      if (!selectedProjectFilePath.value) {
        selectedProjectNodeKey.value = `dir:${activeDirectoryPath.value}`
      }
    }
    await refreshProjectFiles()
    ElMessage.success(successMessage)
  } catch (err) {
    console.error('移动项目文件或目录失败:', err)
    await refreshProjectFiles()
  } finally {
    movingProjectNodePath.value = ''
  }
}

/** 指针是否落在文件树的空白处（不在任何节点行上，含行的缩进与展开箭头区域）。 */
const isProjectTreeBlankArea = (event: DragEvent) =>
  !(event.target as HTMLElement | null)?.closest('.el-tree-node__content')

const allowProjectFileDrop = (
  draggingNode: ProjectTreeDragNode,
  dropNode: ProjectTreeDragNode,
  dropType: ProjectNodeDropType
) => {
  if (!canManageProjectFiles.value || dropType !== 'inner' || dropNode.data.type !== 'dir') {
    return false
  }
  const sourcePath = draggingNode.data.path
  const targetPath = dropNode.data.path
  if (!sourcePath || sourcePath === targetPath) return false
  // 目标路径为空表示项目根展示节点，允许把节点拖回根目录
  return draggingNode.data.type !== 'dir' || !isProjectPathInside(targetPath, sourcePath)
}

const handleProjectNodeDrop = async (
  draggingNode: ProjectTreeDragNode,
  dropNode: ProjectTreeDragNode,
  dropType: ProjectNodeDropType
) => {
  if (dropType !== 'inner' || projectRootDropHandled) return
  const targetPath = joinProjectPath(dropNode.data.path, projectPathBaseName(draggingNode.data.path))
  await performProjectNodeMove(draggingNode.data.path, targetPath)
}

const handleProjectNodeDragStart = (node: ProjectTreeDragNode) => {
  draggingProjectNodePath.value = node.data.path
  projectRootDropHandled = false
}

const handleProjectNodeDragEnd = () => {
  draggingProjectNodePath.value = ''
  externalDropTargetKey.value = ''
}

const renameProjectNode = async (node: ProjectFileTreeNode) => {
  const name = await promptProjectNodeName('重命名', node.label)
  if (!name || name === node.label) return
  const targetPath = joinProjectPath(projectPathParent(node.path), name)
  await performProjectNodeMove(node.path, targetPath, 'rename')
}

const deleteProjectNode = async (node: ProjectFileTreeNode) => {
  if (!project.value || !canManageProjectFiles.value) return
  if (
    selectedProjectFilePath.value &&
    isProjectPathInside(selectedProjectFilePath.value, node.path) &&
    !(await confirmDiscardProjectFileEdit())
  ) {
    return
  }
  const message =
    node.type === 'dir'
      ? `确定删除目录“${node.path}”及其中全部文件？`
      : `确定删除文件“${node.path}”？`
  try {
    await ElMessageBox.confirm(message, '删除', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      confirmButtonClass: 'el-button--danger'
    })
  } catch {
    return
  }
  try {
    const res =
      node.type === 'dir'
        ? await deleteProjectDirectory(project.value.project_id, node.path)
        : await deleteProjectFileContent(project.value.project_id, node.path)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '删除失败')
      return
    }
    if (selectedProjectFilePath.value && isProjectPathInside(selectedProjectFilePath.value, node.path)) {
      clearSelectedProjectFile()
      selectedProjectNodeKey.value = ''
    }
    if (activeDirectoryPath.value && isProjectPathInside(activeDirectoryPath.value, node.path)) {
      activeDirectoryPath.value = projectPathParent(node.path)
    }
    await refreshProjectFiles()
    ElMessage.success(node.type === 'dir' ? '目录已删除' : '文件已删除')
  } catch (err) {
    console.error('删除项目文件或目录失败:', err)
  }
}

const handleProjectNodeCommand = (command: string, node: ProjectFileTreeNode) => {
  if (command === 'new-directory') {
    void createDirectoryAt(node.type === 'dir' ? node.path : projectPathParent(node.path))
  } else if (command === 'upload-file') {
    openProjectFilePicker(node.type === 'dir' ? node.path : projectPathParent(node.path))
  } else if (command === 'upload-directory') {
    openProjectDirectoryPicker(node.type === 'dir' ? node.path : projectPathParent(node.path))
  } else if (command === 'rename') {
    void renameProjectNode(node)
  } else if (command === 'delete') {
    void deleteProjectNode(node)
  }
}

const externalDragTargetDirectory = (event: DragEvent): string => {
  const element = (event.target as HTMLElement | null)?.closest<HTMLElement>(
    '[data-project-node-path]'
  )
  if (!element) return ''
  const path = element.dataset.projectNodePath || ''
  return element.dataset.projectNodeType === 'dir' ? path : projectPathParent(path)
}

/** 节点行对应的放置目标目录 key，外部文件拖入时用于高亮。 */
const projectNodeTargetKey = (node: ProjectFileTreeNode) =>
  `dir:${node.type === 'dir' ? node.path : projectPathParent(node.path)}`

const handleProjectTreeDragOver = (event: DragEvent) => {
  if (!canManageProjectFiles.value) return
  if (draggingProjectNodePath.value) {
    // 内部拖动：节点行以外的空白处即项目根目录。只有取消 dragover，浏览器才会派发 drop
    if (isProjectTreeBlankArea(event)) {
      event.preventDefault()
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
    }
    return
  }
  if (!event.dataTransfer?.types.includes('Files')) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy'
  externalDropTargetKey.value = `dir:${externalDragTargetDirectory(event)}`
}

const handleProjectTreeDragLeave = (event: DragEvent) => {
  const related = event.relatedTarget as Node | null
  if (!related || !(event.currentTarget as HTMLElement).contains(related)) {
    externalDropTargetKey.value = ''
  }
}

const handleProjectTreeDrop = (event: DragEvent) => {
  const files = Array.from(event.dataTransfer?.files || [])
  if (files.length > 0) {
    event.preventDefault()
    event.stopPropagation()
    const targetDirectory = externalDragTargetDirectory(event)
    externalDropTargetKey.value = ''
    prepareProjectUpload(files, targetDirectory, false)
    return
  }
  const sourcePath = draggingProjectNodePath.value
  if (!sourcePath || !isProjectTreeBlankArea(event)) return
  event.preventDefault()
  event.stopPropagation()
  // 空白处的 drop 先于 dragend 触发；el-tree 在 dragend 时还会按最后悬停的节点补一次移动，
  // 打上标记后那次补发的 node-drop 不再执行
  projectRootDropHandled = true
  void performProjectNodeMove(sourcePath, projectPathBaseName(sourcePath))
}

const resetMemberForm = () => {
  memberForm.user_name = ''
  memberForm.remark_text = ''
}

const openAddMember = () => {
  editingMemberIndex.value = null
  resetMemberForm()
  memberDialogVisible.value = true
}

const openEditMember = (row: MemberRow) => {
  const index = memberRows.value.indexOf(row)
  if (index < 0) return
  editingMemberIndex.value = index
  memberForm.user_name = row.user_name
  memberForm.remark_text = row.remark_text || ''
  memberDialogVisible.value = true
}

const persistMemberRows = async (nextRows: MemberRow[], successMessage: string) => {
  if (!project.value || !canManageProject.value) return false
  savingMembers.value = true
  try {
    const res = await replaceProjectPermissions(
      project.value.project_id,
      nextRows.map(item => ({
        user_name: item.user_name,
        remark_text: item.remark_text || ''
      }))
    )
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '保存项目成员失败')
      return false
    }
    members.value = res.data.permissions || []
    memberRows.value = members.value.map(item => ({ ...item }))
    ElMessage.success(successMessage)
    return true
  } catch (err) {
    console.error('保存项目成员失败:', err)
    return false
  } finally {
    savingMembers.value = false
  }
}

const saveMemberDraft = async () => {
  const userName = memberForm.user_name.trim()
  if (!userName) {
    ElMessage.warning('请填写用户名')
    return
  }
  const editingIndex = editingMemberIndex.value
  const duplicateIndex = memberRows.value.findIndex(
    (item, index) =>
      item.user_name.toLowerCase() === userName.toLowerCase() && index !== editingIndex
  )
  if (duplicateIndex >= 0) {
    ElMessage.warning('该用户已在项目成员中')
    return
  }
  const nextRow: ChatDataProjectPermissionPayload = {
    user_name: userName,
    remark_text: (memberForm.remark_text || '').trim()
  }
  const nextRows = [...memberRows.value]
  if (editingIndex === null) {
    nextRows.push(nextRow)
  } else {
    nextRows.splice(editingIndex, 1, nextRow)
  }
  const saved = await persistMemberRows(
    nextRows,
    editingIndex === null ? '成员已添加' : '成员已保存'
  )
  if (saved) memberDialogVisible.value = false
}

const removeMemberDraft = async (row: MemberRow) => {
  await persistMemberRows(
    memberRows.value.filter(item => item !== row),
    '成员已移除'
  )
}

const MEMBER_REMARK_PREVIEW_LENGTH = 20
const memberRemarkPreview = (remarkText: string): string =>
  remarkText.length > MEMBER_REMARK_PREVIEW_LENGTH
    ? `${remarkText.slice(0, MEMBER_REMARK_PREVIEW_LENGTH)}…`
    : remarkText

defineExpose({ ensureLoaded })
</script>

<template>
  <div class="flex h-full min-h-0 flex-col overflow-hidden">
    <div class="flex min-h-0 flex-1 overflow-hidden">
      <aside class="flex w-80 shrink-0 flex-col border-r border-slate-100 bg-slate-50/40">
        <div class="flex items-center gap-1.5 border-b border-slate-100 px-2 py-2">
          <el-input
            v-model="keyword"
            size="small"
            clearable
            placeholder="搜索项目名称、ID、描述或负责人"
            class="min-w-0 flex-1"
          />
          <el-button
            size="small"
            circle
            :icon="Refresh"
            :loading="loading"
            title="刷新项目"
            @click="refreshCurrent"
          />
          <el-button size="small" type="primary" round :icon="Plus" @click="openCreateProject">
            新建项目
          </el-button>
        </div>
        <div v-loading="loading" class="min-h-0 flex-1 overflow-y-auto p-2">
          <div
            v-for="item in filteredProjects"
            :key="item.project_id"
            role="button"
            tabindex="0"
            :class="[
              'mb-2 w-full rounded-md border px-3 py-2.5 text-left transition-colors',
              item.project_id === selectedProjectId
                ? 'border-blue-200 bg-white shadow-sm'
                : 'border-transparent hover:border-slate-200 hover:bg-white'
            ]"
            @click="selectProject(item)"
            @keydown.enter.prevent="selectProject(item)"
            @keydown.space.prevent="selectProject(item)"
          >
            <div class="flex items-start gap-2">
              <div class="min-w-0 flex-1">
                <div
                  :class="[
                    'truncate text-xs font-medium',
                    item.project_id === selectedProjectId ? 'text-blue-700' : 'text-slate-700'
                  ]"
                >
                  {{ item.project_name }}
                </div>
              </div>
              <div
                v-if="item.project_id === selectedProjectId"
                class="flex shrink-0 items-center gap-1"
                @click.stop
              >
                <el-button
                  size="small"
                  circle
                  class="!m-0 !h-6 !w-6 !p-0"
                  :icon="Refresh"
                  :loading="loading"
                  title="刷新项目"
                  @click.stop="refreshCurrent"
                />
                <el-button
                  v-if="canManageProject"
                  size="small"
                  circle
                  type="danger"
                  plain
                  class="!m-0 !h-6 !w-6 !p-0"
                  :icon="Delete"
                  :loading="deletingProject"
                  title="删除项目"
                  @click.stop="deleteCurrentProject"
                />
                <el-button
                  v-if="canManageProject"
                  size="small"
                  circle
                  type="primary"
                  plain
                  class="!m-0 !h-6 !w-6 !p-0"
                  :icon="EditPen"
                  title="编辑项目"
                  @click.stop="openEditProject"
                />
              </div>
            </div>
            <div class="mt-1.5 truncate text-[11px] text-slate-400">
              负责人 {{ item.owner_user_name || item.owner_user_id || '-' }}
            </div>
          </div>
          <div
            v-if="!loading && filteredProjects.length === 0"
            class="px-3 py-10 text-center text-xs text-slate-400"
          >
            {{ keyword ? '没有匹配的项目' : '暂无项目' }}
          </div>
        </div>
      </aside>

      <main v-loading="detailLoading" class="flex min-w-0 flex-1 flex-col overflow-hidden">
        <div
          v-if="!project"
          class="flex h-full flex-col items-center justify-center gap-3 text-slate-400"
        >
          <i class="fa-regular fa-folder-open text-3xl"></i>
          <div class="text-sm">选择项目或新建项目</div>
        </div>

        <template v-else>
          <div class="shrink-0 border-b border-slate-100 px-5">
            <div class="flex h-10 min-w-0 items-center gap-3">
              <h3 class="max-w-[45%] shrink-0 truncate text-sm font-semibold text-slate-800">
                {{ project.project_name }}
              </h3>
              <div
                v-if="project.description"
                class="min-w-0 flex-1 truncate text-xs text-slate-500"
                :title="project.description"
              >
                {{ project.description }}
              </div>
            </div>

            <div class="flex items-center gap-1 border-b border-transparent">
              <button
                v-for="tab in [
                  { key: 'overview', label: '项目概览' },
                  { key: 'members', label: `成员 (${memberRows.length})` }
                ]"
                :key="tab.key"
                type="button"
                :class="[
                  'border-b-2 px-3 py-1.5 text-xs transition-colors',
                  activeTab === tab.key
                    ? 'border-blue-500 text-blue-600'
                    : 'border-transparent text-slate-500 hover:text-slate-700'
                ]"
                @click="activeTab = tab.key as DetailTab"
              >
                {{ tab.label }}
              </button>
            </div>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto p-5">
            <template v-if="activeTab === 'overview'">
              <section>
                <div class="mb-2 text-xs font-medium text-slate-500">项目信息</div>
                <dl class="grid grid-cols-2 gap-x-10 gap-y-3 text-xs">
                  <div class="grid min-w-0 grid-cols-[88px_minmax(0,1fr)] gap-x-3">
                    <dt class="text-slate-400">项目 ID</dt>
                    <dd class="break-all font-mono text-slate-600">{{ project.project_id }}</dd>
                  </div>
                  <div class="grid min-w-0 grid-cols-[88px_minmax(0,1fr)] gap-x-3">
                    <dt class="text-slate-400">项目负责人</dt>
                    <dd class="truncate text-slate-700">
                      {{ project.owner_user_name || project.owner_user_id }}
                    </dd>
                  </div>
                  <div class="grid min-w-0 grid-cols-[88px_minmax(0,1fr)] gap-x-3">
                    <dt class="text-slate-400">绑定插件</dt>
                    <dd class="text-slate-600">{{ project.plugin_names?.length || 0 }} 个</dd>
                  </div>
                  <div class="grid min-w-0 grid-cols-[88px_minmax(0,1fr)] gap-x-3">
                    <dt class="text-slate-400">项目来源</dt>
                    <dd class="truncate text-slate-700">
                      {{
                        project.source_label
                          ? `${project.source_label} · ${projectDisplayDirectory(project) || Object.values(project.bindings || {})[0]}`
                          : '目录导入'
                      }}
                    </dd>
                  </div>
                  <div
                    v-if="project.source_label"
                    class="grid min-w-0 grid-cols-[88px_minmax(0,1fr)] gap-x-3"
                  >
                    <dt class="text-slate-400">来源资产</dt>
                    <dd class="flex min-w-0 items-center gap-2 text-slate-600">
                      <span class="truncate">按{{ project.source_label }}生成，可手动刷新</span>
                      <el-button
                        size="small"
                        circle
                        class="!m-0 !h-6 !w-6 !p-0"
                        :icon="Refresh"
                        :loading="assetDiffLoading"
                        title="刷新来源资产"
                        @click="openAssetRefresh"
                      />
                    </dd>
                  </div>
                  <div class="grid min-w-0 grid-cols-[88px_minmax(0,1fr)] gap-x-3">
                    <dt class="text-slate-400">创建时间</dt>
                    <dd class="text-slate-600">{{ project.create_time || '-' }}</dd>
                  </div>
                  <div class="grid min-w-0 grid-cols-[88px_minmax(0,1fr)] gap-x-3">
                    <dt class="text-slate-400">更新时间</dt>
                    <dd class="text-slate-600">{{ project.update_time || '-' }}</dd>
                  </div>
                </dl>
              </section>

              <section class="mt-4 border-t border-slate-100 pt-4">
                <div class="mb-2">
                  <div class="flex items-center gap-1.5">
                    <div class="text-xs font-medium text-slate-500">项目文件</div>
                    <el-tooltip content="刷新文件" placement="top">
                      <el-button
                        size="small"
                        circle
                        :icon="Refresh"
                        title="刷新文件"
                        @click="refreshProjectFiles"
                      />
                    </el-tooltip>
                    <el-tooltip content="导出项目文件 ZIP" placement="top">
                      <el-button
                        size="small"
                        circle
                        :icon="Download"
                        :loading="exportingProject"
                        title="导出项目文件 ZIP"
                        @click="exportCurrentProject()"
                      />
                    </el-tooltip>
                  </div>
                  <div class="mt-0.5 truncate text-[11px] text-slate-400">
                    {{ currentFiles.length }} 个文件
                  </div>
                </div>
                <input
                  ref="projectFileInputRef"
                  type="file"
                  multiple
                  class="hidden"
                  data-project-file-input="true"
                  :accept="PROJECT_FILE_TYPES.join(',')"
                  @change="handleProjectFileInputChange"
                />
                <input
                  ref="projectDirectoryInputRef"
                  type="file"
                  multiple
                  webkitdirectory
                  directory
                  class="hidden"
                  data-project-directory-input="true"
                  @change="handleProjectDirectoryInputChange"
                />
                <div
                  ref="projectFileSplitRef"
                  class="grid h-[420px] min-h-0 overflow-hidden rounded-md border border-slate-200"
                  :style="{
                    gridTemplateColumns: `${projectFileTreeWidth}px ${PROJECT_FILE_SPLITTER_WIDTH}px minmax(0, 1fr)`
                  }"
                >
                  <aside
                    class="flex min-h-0 flex-col bg-slate-50/50"
                    data-qa="admin-project-tree"
                    @dragover="handleProjectTreeDragOver"
                    @dragleave="handleProjectTreeDragLeave"
                    @drop="handleProjectTreeDrop"
                  >
                    <div
                      class="min-h-0 flex-1 overflow-y-auto p-2"
                      @click.self="selectProjectRoot"
                    >
                      <el-tree
                        :key="projectFileTreeRenderKey"
                        :data="projectFileTree"
                        node-key="key"
                        :default-expanded-keys="defaultExpandedProjectKeys"
                        highlight-current
                        empty-text=""
                        :current-node-key="selectedProjectNodeKey"
                        :expand-on-click-node="false"
                        :draggable="canManageProjectFiles"
                        :allow-drag="allowProjectNodeDrag"
                        :allow-drop="allowProjectFileDrop"
                        @node-click="handleProjectNodeClick"
                        @node-drop="handleProjectNodeDrop"
                        @node-drag-start="handleProjectNodeDragStart"
                        @node-drag-end="handleProjectNodeDragEnd"
                      >
                        <template #default="{ data }">
                          <div
                            :data-project-node-path="data.path"
                            :data-project-node-type="data.type"
                            :class="[
                              'flex min-w-0 flex-1 items-center gap-1.5 rounded px-1 py-0.5 text-xs',
                              externalDropTargetKey === projectNodeTargetKey(data)
                                ? 'bg-blue-50 text-blue-700'
                                : ''
                            ]"
                          >
                            <i
                              :class="
                                data.type === 'dir'
                                  ? 'fa-regular fa-folder text-amber-500'
                                  : 'fa-regular fa-file-lines text-slate-400'
                              "
                              class="w-3 shrink-0 text-[11px]"
                            ></i>
                            <span class="min-w-0 flex-1 truncate" :title="data.path">
                              {{ data.label }}
                            </span>
                            <span
                              v-if="data.type === 'file'"
                              class="w-[48px] shrink-0 text-right text-[10px] tabular-nums text-slate-400"
                            >
                              {{ formatFileSize(data.size) }}
                            </span>
                            <span
                              v-else
                              class="shrink-0 text-[10px] tabular-nums text-slate-400"
                            >
                              {{ data.fileCount || 0 }} 个文件
                            </span>
                            <el-dropdown
                              v-if="canManageProjectFiles"
                              trigger="click"
                              class="shrink-0"
                              @click.stop
                              @command="handleProjectNodeCommand($event, data)"
                            >
                              <el-button
                                link
                                size="small"
                                class="!h-5 !w-5 !p-0"
                                :icon="MoreFilled"
                                title="文件操作"
                                @click.stop
                              />
                              <template #dropdown>
                                <el-dropdown-menu>
                                  <template v-if="data.type === 'dir'">
                                    <el-dropdown-item command="new-directory">新建子目录</el-dropdown-item>
                                    <el-dropdown-item command="upload-file">上传文件到此处</el-dropdown-item>
                                    <el-dropdown-item command="upload-directory">上传目录到此处</el-dropdown-item>
                                    <template v-if="!data.virtual">
                                      <el-dropdown-item divided command="rename">重命名</el-dropdown-item>
                                      <el-dropdown-item command="delete">删除目录</el-dropdown-item>
                                    </template>
                                  </template>
                                  <template v-else>
                                    <el-dropdown-item command="rename">重命名</el-dropdown-item>
                                    <el-dropdown-item command="delete">删除文件</el-dropdown-item>
                                  </template>
                                </el-dropdown-menu>
                              </template>
                            </el-dropdown>
                          </div>
                        </template>
                      </el-tree>
                      <div
                        v-if="currentFiles.length === 0 && currentDirectories.length === 0"
                        class="flex flex-col items-center gap-2 px-2 py-8 text-center text-xs text-slate-400"
                      >
                        <span>{{ canManageProjectFiles ? '暂无文件，可导入目录' : '暂无文件' }}</span>
                        <div v-if="canManageProjectFiles" class="flex items-center gap-2">
                          <el-button
                            size="small"
                            type="primary"
                            :icon="Upload"
                            :loading="uploadingProjectFiles"
                            @click="openProjectDirectoryPicker('')"
                          >
                            导入目录
                          </el-button>
                        </div>
                      </div>
                    </div>
                  </aside>
                  <div
                    class="group flex cursor-col-resize select-none items-center justify-center bg-slate-100 transition-colors hover:bg-blue-100"
                    :class="{ 'bg-blue-200': resizingProjectFileTree }"
                    role="separator"
                    aria-orientation="vertical"
                    :aria-valuemin="PROJECT_FILE_TREE_MIN_WIDTH"
                    :aria-valuemax="PROJECT_FILE_TREE_MAX_WIDTH"
                    :aria-valuenow="projectFileTreeWidth"
                    title="拖动调整左右宽度，双击恢复默认"
                    data-qa="admin-project-splitter"
                    @pointerdown="startProjectFileTreeResize"
                    @dblclick="resetProjectFileTreeWidth"
                  >
                    <span class="h-8 w-0.5 rounded-full bg-slate-300 transition-colors group-hover:bg-blue-400"></span>
                  </div>
                  <div v-if="selectedProjectFilePath" class="flex min-h-0 min-w-0 flex-col">
                    <div class="flex shrink-0 items-center gap-3 border-b border-slate-100 px-3 py-2">
                      <span class="min-w-0 flex-1 truncate font-mono text-xs text-slate-600">
                        {{ selectedProjectFilePath }}
                      </span>
                      <span class="shrink-0 text-[11px] text-slate-400">
                        {{ selectedProjectFileSizeLabel }}
                      </span>
                      <div
                        v-if="selectedProjectFileIsMarkdown && !editingProjectFile"
                        class="flex shrink-0 overflow-hidden rounded border border-slate-200 leading-none"
                      >
                        <button
                          type="button"
                          class="px-2 py-1 text-[11px] transition-colors"
                          :class="projectFileViewMode === 'preview' ? 'bg-blue-50 text-blue-600' : 'text-slate-500 hover:bg-slate-50'"
                          @click="projectFileViewMode = 'preview'"
                        >
                          预览
                        </button>
                        <button
                          type="button"
                          class="px-2 py-1 text-[11px] transition-colors"
                          :class="projectFileViewMode === 'source' ? 'bg-blue-50 text-blue-600' : 'text-slate-500 hover:bg-slate-50'"
                          @click="projectFileViewMode = 'source'"
                        >
                          源码
                        </button>
                      </div>
                      <template v-if="editingProjectFile">
                        <el-tag v-if="projectFileDirty" size="small" type="warning" effect="plain">
                          未保存
                        </el-tag>
                        <el-button
                          size="small"
                          :disabled="savingProjectFile"
                          @click="cancelProjectFileEdit"
                        >
                          取消
                        </el-button>
                        <el-button
                          size="small"
                          type="primary"
                          :loading="savingProjectFile"
                          :disabled="!projectFileDirty"
                          @click="saveProjectFile"
                        >
                          保存
                        </el-button>
                      </template>
                      <el-button
                        v-else-if="selectedProjectFileCanEdit"
                        size="small"
                        @click="startProjectFileEdit"
                      >
                        编辑
                      </el-button>
                    </div>
                    <div
                      v-if="projectFileContentLoading"
                      class="flex min-h-0 flex-1 items-center justify-center bg-slate-50 text-xs text-slate-400"
                    >
                      文件加载中...
                    </div>
                    <textarea
                      v-else-if="editingProjectFile"
                      v-model="projectFileDraft"
                      class="min-h-0 flex-1 resize-none border-0 bg-white p-4 font-mono text-xs leading-6 text-slate-700 outline-none"
                      spellcheck="false"
                      data-qa="admin-project-file-editor"
                    ></textarea>
                    <OfficePreviewFrame
                      v-else-if="selectedProjectFileIsOffice && projectOfficePreviewHtml"
                      :html="projectOfficePreviewHtml"
                      :file-path="selectedProjectFilePath"
                      :file-name="selectedProjectFilePath.split('/').pop() || selectedProjectFilePath"
                      :annotations-enabled="false"
                    />
                    <div
                      v-else-if="
                        selectedProjectFileIsOffice &&
                        loadingProjectOfficePreviewKey === selectedProjectOfficePreviewKey
                      "
                      class="flex min-h-0 flex-1 items-center justify-center bg-slate-50 text-xs text-slate-400"
                    >
                      Office 文件加载中...
                    </div>
                    <div
                      v-else-if="selectedProjectFileIsOffice"
                      class="flex min-h-0 flex-1 flex-col items-center justify-center gap-2 bg-slate-50 text-xs text-slate-400"
                    >
                      <span v-if="projectOfficePreviewReason === 'preview_too_large'">
                        文件过大，暂不支持预览。
                      </span>
                      <span v-else>当前环境不能预览 Office 文件。</span>
                    </div>
                    <div
                      v-else-if="selectedProjectFileIsImage && selectedProjectFileDataUrl"
                      class="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-slate-50 p-2"
                    >
                      <img
                        :src="selectedProjectFileDataUrl"
                        :alt="selectedProjectFilePath"
                        class="max-h-full max-w-full object-contain"
                      />
                    </div>
                    <iframe
                      v-else-if="selectedProjectFileIsPdf && selectedProjectFileDataUrl"
                      :src="selectedProjectFileDataUrl"
                      class="m-0 min-h-0 w-full flex-1 border-0 bg-white"
                      :title="selectedProjectFilePath"
                    ></iframe>
                    <div
                      v-else-if="selectedProjectFileIsMarkdown && projectFileViewMode === 'preview'"
                      class="min-h-0 flex-1 overflow-y-auto bg-white"
                    >
                      <MarkdownFilePreview :content="selectedProjectFileContent" />
                    </div>
                    <CodeFilePreview
                      v-else
                      :content="selectedProjectFileContent"
                      :language="selectedProjectFileLanguage"
                      class="min-h-0 flex-1"
                    />
                  </div>
                  <div v-else class="flex items-center justify-center text-xs text-slate-400">
                    从左侧选择文件查看内容
                  </div>
                </div>
              </section>
            </template>

            <template v-else>
              <div class="mb-3 flex items-center justify-between">
                <div>
                  <div class="text-sm font-medium text-slate-700">项目成员</div>
                  <div class="mt-1 text-xs text-slate-400">
                    每次工具调用都会实时校验成员权限
                  </div>
                </div>
                <div v-if="canManageProject" class="flex items-center gap-2">
                  <el-button size="small" :icon="Plus" @click="openAddMember">
                    添加成员
                  </el-button>
                </div>
              </div>
              <el-table :data="pagedMemberRows" size="small" border>
                <el-table-column prop="user_name" label="用户名" min-width="140">
                  <template #default="{ row }">{{ row.user_name || '-' }}</template>
                </el-table-column>
                <el-table-column label="创建人" min-width="110">
                  <template #default="{ row }">{{ row.create_by_name || '-' }}</template>
                </el-table-column>
                <el-table-column label="创建时间" min-width="160">
                  <template #default="{ row }">{{ row.create_time || '-' }}</template>
                </el-table-column>
                <el-table-column label="修改人" min-width="110">
                  <template #default="{ row }">{{ row.update_by_name || '-' }}</template>
                </el-table-column>
                <el-table-column label="更新时间" min-width="160">
                  <template #default="{ row }">{{ row.update_time || '-' }}</template>
                </el-table-column>
                <el-table-column label="备注" min-width="180">
                  <template #default="{ row }">
                    <span v-if="!row.remark_text">-</span>
                    <el-tooltip
                      v-else
                      :content="row.remark_text"
                      placement="top"
                      :show-after="200"
                    >
                      <span class="cursor-default">{{ memberRemarkPreview(row.remark_text) }}</span>
                    </el-tooltip>
                  </template>
                </el-table-column>
                <el-table-column label="操作" width="130" fixed="right">
                  <template #default="{ row }">
                    <template v-if="canManageProject">
                      <el-button link size="small" @click="openEditMember(row)">
                        编辑
                      </el-button>
                      <el-button
                        link
                        size="small"
                        type="danger"
                        :icon="Delete"
                        @click="removeMemberDraft(row)"
                      >
                        移除
                      </el-button>
                    </template>
                  </template>
                </el-table-column>
              </el-table>
              <div v-if="memberRows.length > 0" class="mt-3 flex shrink-0 justify-end">
                <el-pagination
                  v-model:current-page="memberPage"
                  v-model:page-size="memberPageSize"
                  :total="memberRows.length"
                  :page-sizes="[10, 20, 50, 100]"
                  layout="total, sizes, prev, pager, next"
                  size="small"
                  background
                />
              </div>
            </template>
          </div>
        </template>
      </main>
    </div>

    <el-dialog
      v-model="assetDialogVisible"
      title="刷新来源资产"
      :width="'min(680px, 94vw)'"
      :close-on-click-modal="!assetRefreshing"
      append-to-body
    >
      <div v-if="assetDiff" class="space-y-3 text-xs text-slate-600">
        <div class="text-[11px] text-slate-400">
          {{ assetDiff.source_label }} 本次渲染 {{ assetDiff.rendered_file_count }} 个文件；
          只写入缺失文件，已存在且内容不同、以及平台不再生成的文件需要显式确认。
        </div>
        <div class="flex flex-wrap gap-2">
          <el-tag size="small" type="success">新增 {{ assetDiff.counts.added }}</el-tag>
          <el-tag size="small" type="warning">内容不同 {{ assetDiff.counts.changed }}</el-tag>
          <el-tag size="small" type="danger">待删除 {{ assetDiff.counts.deleted }}</el-tag>
        </div>
        <div
          v-for="group in assetDiffGroups"
          :key="group.key"
          class="rounded border border-slate-200 p-2"
        >
          <div class="mb-1 text-[11px] font-medium text-slate-500">{{ group.label }}</div>
          <div class="max-h-32 overflow-y-auto font-mono text-[11px] text-slate-600">
            <div v-for="path in group.paths" :key="path">{{ path }}</div>
          </div>
        </div>
        <div v-if="assetDiff.truncated" class="text-[11px] text-slate-400">
          文件较多，列表只展示前 50 个；完整数量以上方统计为准。
        </div>
        <div v-if="assetDiffNeedsConfirm" class="space-y-2 rounded border border-amber-200 bg-amber-50 p-2">
          <el-checkbox v-if="assetDiff.counts.deleted > 0" v-model="assetConfirmDelete" size="small">
            确认删除平台不再生成的文件（{{ assetDiff.counts.deleted }} 个）
          </el-checkbox>
          <el-checkbox
            v-if="assetDiff.counts.changed > 0"
            v-model="assetOverwriteConflicts"
            size="small"
          >
            确认覆盖内容不同的现有文件（{{ assetDiff.counts.changed }} 个）
          </el-checkbox>
        </div>
      </div>
      <template #footer>
        <div class="flex justify-end gap-2">
          <el-button size="small" :disabled="assetRefreshing" @click="assetDialogVisible = false">
            取消
          </el-button>
          <el-button
            size="small"
            type="primary"
            :loading="assetRefreshing"
            :disabled="assetRefreshDisabled"
            @click="applyAssetRefresh"
          >
            执行刷新
          </el-button>
        </div>
      </template>
    </el-dialog>

    <ProjectEditorDialog ref="editorRef" @saved="handleEditorSaved" />

    <el-dialog
      v-model="memberDialogVisible"
      :title="editingMemberIndex === null ? '添加项目成员' : '编辑项目成员'"
      width="min(460px, 92vw)"
      append-to-body
    >
      <div class="space-y-3">
        <div>
          <div class="mb-1 text-xs text-slate-500">用户名</div>
          <el-input
            v-model="memberForm.user_name"
            size="small"
            :disabled="editingMemberIndex !== null"
            placeholder="请输入平台用户名"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">备注（可选）</div>
          <el-input
            v-model="memberForm.remark_text"
            size="small"
            maxlength="255"
            show-word-limit
            placeholder="例如：数据组负责人，临时授权"
          />
        </div>
      </div>
      <template #footer>
        <el-button size="small" :disabled="savingMembers" @click="memberDialogVisible = false">取消</el-button>
        <el-button size="small" type="primary" :loading="savingMembers" @click="saveMemberDraft">确定</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="uploadDialogVisible"
      :title="uploadDialogPhase === 'confirm' ? '确认导入文件' : '导入结果'"
      width="min(620px, 92vw)"
      :close-on-click-modal="!uploadingProjectFiles"
      :close-on-press-escape="!uploadingProjectFiles"
      :show-close="!uploadingProjectFiles"
      append-to-body
      @closed="closeUploadDialog"
    >
      <div v-if="uploadDialogPhase === 'confirm'" class="mb-2 text-xs text-slate-500">
        共 {{ pendingUpload?.files.length || 0 }} 个文件，合计
        {{ formatFileSize(pendingUploadBytes) }}
      </div>
      <div v-else class="mb-2 flex items-center gap-3 text-xs text-slate-500">
        <span>成功 {{ uploadResultCounts.success }}</span>
        <span>失败 {{ uploadResultCounts.failed }}</span>
        <span>跳过 {{ uploadResultCounts.skipped }}</span>
      </div>
      <div class="max-h-[50vh] overflow-y-auto rounded border border-slate-200">
        <template v-if="uploadDialogPhase === 'confirm'">
          <div
            v-for="item in pendingUpload?.files || []"
            :key="item.relativePath"
            class="flex items-start gap-2 border-b border-slate-100 px-2 py-1.5 text-xs last:border-b-0"
          >
            <span class="min-w-0 flex-1 break-all text-slate-600">{{ item.relativePath }}</span>
            <span class="shrink-0 tabular-nums text-slate-400">
              {{ formatFileSize(item.file.size) }}
            </span>
          </div>
        </template>
        <template v-else>
          <div
            v-for="item in uploadResults"
            :key="`${item.status}:${item.path}`"
            class="flex items-start gap-2 border-b border-slate-100 px-2 py-1.5 text-xs last:border-b-0"
          >
            <el-tag
              size="small"
              :type="item.status === 'success' ? 'success' : item.status === 'failed' ? 'danger' : 'info'"
              effect="plain"
            >
              {{ item.status === 'success' ? '成功' : item.status === 'failed' ? '失败' : '跳过' }}
            </el-tag>
            <span class="min-w-0 flex-1 break-all text-slate-600">{{ item.path }}</span>
            <span v-if="item.error" class="shrink-0 text-red-500">{{ item.error }}</span>
          </div>
        </template>
      </div>
      <template #footer>
        <template v-if="uploadDialogPhase === 'confirm'">
          <el-button size="small" :disabled="uploadingProjectFiles" @click="closeUploadDialog">
            取消
          </el-button>
          <el-button
            size="small"
            type="primary"
            :loading="uploadingProjectFiles"
            @click="confirmUpload"
          >
            确认导入
          </el-button>
        </template>
        <el-button v-else size="small" type="primary" @click="closeUploadDialog">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>
