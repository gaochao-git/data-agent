<script setup lang="ts">
/**
 * 后台管理 · 通用智能体项目。
 * 左侧展示全部项目与快捷操作，右侧维护项目文件、插件和成员。
 */
import { computed, reactive, ref, watch } from 'vue'
import { Delete, EditPen, Plus, Refresh } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import ProjectEditorDialog from './ProjectEditorDialog.vue'
import CodeFilePreview from './conversation/CodeFilePreview.vue'
import MarkdownFilePreview from './conversation/MarkdownFilePreview.vue'
import OfficePreviewFrame from './conversation/OfficePreviewFrame.vue'
import {
  deleteProject,
  getProject,
  getProjectFileContent,
  getProjectOfficeHtmlPreview,
  getProjectMembers,
  getProjects,
  replaceProjectMembers
} from '../api'
import type {
  ChatDataProject,
  ChatDataProjectFileEntry,
  ChatDataProjectMember,
  ChatDataProjectMemberPayload,
  ChatDataProjectRole
} from '../types/project'
import {
  PROJECT_ROLE_OPTIONS,
  projectRoleLabel
} from '../utils/projectAdmin'
import {
  isProjectBinaryContent,
  projectFileContentBytes,
  projectFilePreviewDataUrl
} from '../utils/projectFiles'
import { buildProjectFileTree } from '../utils/projectFileTree'
import type { ProjectFileTreeNode } from '../utils/projectFileTree'
import { getPreviewFileKind } from '../utils'

type DetailTab = 'overview' | 'members'

const loading = ref(false)
const detailLoading = ref(false)
const hasLoaded = ref(false)
const keyword = ref('')
const projects = ref<ChatDataProject[]>([])
const selectedProjectId = ref('')
const project = ref<ChatDataProject | null>(null)
const members = ref<ChatDataProjectMember[]>([])
const activeTab = ref<DetailTab>('overview')
const editorRef = ref<InstanceType<typeof ProjectEditorDialog> | null>(null)

const memberRows = ref<ChatDataProjectMemberPayload[]>([])
const membersDirty = ref(false)
const savingMembers = ref(false)
const deletingProject = ref(false)
const memberDialogVisible = ref(false)
const editingMemberIndex = ref<number | null>(null)
const memberForm = reactive<ChatDataProjectMemberPayload>({
  user_id: '',
  user_name: '',
  role: 'member'
})

const selectedProjectFilePath = ref('')
const projectFileViewMode = ref<'preview' | 'source'>('preview')
const projectOfficePreviewHtml = ref('')
const projectOfficePreviewReason = ref('')
const loadingProjectOfficePreviewKey = ref('')
let officePreviewRequestId = 0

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
const currentFileMap = computed(
  () => new Map(currentFiles.value.map(item => [item.path, item] as const))
)
const projectFileTree = computed(() =>
  buildProjectFileTree(currentFiles.value.map(item => ({ key: item.path, path: item.path })))
)
// 详情接口只返回清单，正文按选中文件单独拉取，避免一次传输整个项目
const projectFileContent = ref('')
const projectFileContentLoading = ref(false)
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
const ownerMember = computed(() =>
  memberRows.value.find(item => item.role === 'owner') || null
)
const manageableMemberRows = computed(() =>
  memberRows.value.filter(item => item.role !== 'owner')
)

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
      const res = await getProjectOfficeHtmlPreview(projectId, filePath)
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
    if (!projectId || !filePath || getPreviewFileKind(filePath) === 'office') {
      // Office 走服务端 HTML 预览，不需要把二进制正文拉到前端
      projectFileContentLoading.value = false
      return
    }
    projectFileContentLoading.value = true
    try {
      const res = await getProjectFileContent(projectId, filePath)
      if (requestId !== projectFileContentRequestId) return
      if (res.status !== 'success') {
        ElMessage.error(res.msg || '读取项目文件失败')
        return
      }
      projectFileContent.value = res.data.content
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

const roleTagType = (role: ChatDataProjectRole | '') => {
  if (role === 'owner') return 'danger'
  if (role === 'admin') return 'warning'
  if (!role || role === 'viewer') return 'info'
  return 'success'
}

const clearProject = () => {
  project.value = null
  selectedProjectFilePath.value = ''
  members.value = []
  memberRows.value = []
  membersDirty.value = false
}

const loadProjectData = async (projectId: string) => {
  detailLoading.value = true
  try {
    const [detailRes, membersRes] = await Promise.all([
      getProject(projectId),
      getProjectMembers(projectId)
    ])
    if (detailRes.status !== 'success') {
      ElMessage.error(detailRes.msg || '获取项目详情失败')
      return
    }
    project.value = detailRes.data
    selectedProjectFilePath.value = project.value.project_files?.[0]?.path || ''
    projectFileViewMode.value = 'preview'
    members.value =
      membersRes.status === 'success' ? membersRes.data.members || [] : []
    memberRows.value = members.value.map(item => ({
      user_id: item.user_id,
      user_name: item.user_name,
      role: item.role
    }))
    membersDirty.value = false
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
  if (membersDirty.value && !preferredProjectId) {
    const confirmed = await confirmDiscardMembers()
    if (!confirmed) return
  }
  loading.value = true
  try {
    const res = await getProjects()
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

const confirmDiscardMembers = async (): Promise<boolean> => {
  if (!membersDirty.value) return true
  try {
    await ElMessageBox.confirm(
      '成员修改尚未保存，继续操作将丢失这些修改。确定继续？',
      '未保存的成员修改',
      { type: 'warning', confirmButtonText: '继续', cancelButtonText: '取消' }
    )
    return true
  } catch {
    return false
  }
}

const selectProject = async (item: ChatDataProject) => {
  if (item.project_id === selectedProjectId.value) return
  const confirmed = await confirmDiscardMembers()
  if (!confirmed) return
  activeTab.value = 'overview'
  await loadProjectData(item.project_id)
}

const refreshCurrent = async () => {
  const confirmed = await confirmDiscardMembers()
  if (!confirmed) return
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

const deleteCurrentProject = async () => {
  if (!project.value) return
  try {
    await ElMessageBox.confirm(
      `确定删除项目“${project.value.project_name}”？项目文件会一并删除。`,
      '删除项目',
      {
        type: 'warning',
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

const handleEditorSaved = async (projectId: string) => {
  await loadProjects(projectId)
}

const selectProjectFile = (node: ProjectFileTreeNode) => {
  if (node.type !== 'file' || typeof node.rowKey !== 'string') return
  selectedProjectFilePath.value = node.rowKey
  projectFileViewMode.value = 'preview'
}

const resetMemberForm = () => {
  memberForm.user_id = ''
  memberForm.user_name = ''
  memberForm.role = 'member'
}

const openAddMember = () => {
  editingMemberIndex.value = null
  resetMemberForm()
  memberDialogVisible.value = true
}

const openEditMember = (index: number) => {
  const row = memberRows.value[index]
  if (!row || row.role === 'owner') return
  editingMemberIndex.value = index
  memberForm.user_id = row.user_id
  memberForm.user_name = row.user_name
  memberForm.role = row.role
  memberDialogVisible.value = true
}

const saveMemberDraft = () => {
  const userId = memberForm.user_id.trim()
  if (!userId) {
    ElMessage.warning('请填写用户 ID')
    return
  }
  const duplicateIndex = memberRows.value.findIndex(
    (item, index) => item.user_id === userId && index !== editingMemberIndex.value
  )
  if (duplicateIndex >= 0) {
    ElMessage.warning('该用户已在项目成员中')
    return
  }
  const nextRow: ChatDataProjectMemberPayload = {
    user_id: userId,
    user_name: memberForm.user_name.trim(),
    role: memberForm.role === 'owner' ? 'member' : memberForm.role
  }
  if (editingMemberIndex.value === null) {
    memberRows.value.push(nextRow)
  } else {
    memberRows.value.splice(editingMemberIndex.value, 1, nextRow)
  }
  membersDirty.value = true
  memberDialogVisible.value = false
}

const removeMemberDraft = (index: number) => {
  const row = memberRows.value[index]
  if (!row || row.role === 'owner') return
  memberRows.value.splice(index, 1)
  membersDirty.value = true
}

const saveMembers = async () => {
  if (!project.value || !canManageProject.value) return
  savingMembers.value = true
  try {
    const res = await replaceProjectMembers(
      project.value.project_id,
      manageableMemberRows.value.map(item => ({
        user_id: item.user_id,
        user_name: item.user_name,
        role: item.role
      }))
    )
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '保存项目成员失败')
      return
    }
    members.value = res.data.members || []
    memberRows.value = members.value.map(item => ({
      user_id: item.user_id,
      user_name: item.user_name,
      role: item.role
    }))
    membersDirty.value = false
    ElMessage.success('项目成员已保存')
  } catch (err) {
    console.error('保存项目成员失败:', err)
  } finally {
    savingMembers.value = false
  }
}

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
                    <dt class="text-slate-400">当前角色</dt>
                    <dd>
                      <el-tag size="small" :type="roleTagType(project.role)" effect="plain">
                        {{ projectRoleLabel(project.role) }}
                      </el-tag>
                    </dd>
                  </div>
                  <div class="grid min-w-0 grid-cols-[88px_minmax(0,1fr)] gap-x-3">
                    <dt class="text-slate-400">绑定插件</dt>
                    <dd class="text-slate-600">{{ project.plugin_names?.length || 0 }} 个</dd>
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
                <div class="mb-2 flex items-center justify-between">
                  <div class="text-xs font-medium text-slate-500">项目文件</div>
                  <span class="text-[11px] text-slate-400">{{ currentFiles.length }} 个</span>
                </div>
                <div class="grid h-[420px] min-h-0 grid-cols-[240px_minmax(0,1fr)] overflow-hidden rounded-md border border-slate-200">
                  <aside class="min-h-0 overflow-y-auto border-r border-slate-200 bg-slate-50/50 p-2">
                    <el-tree
                      :data="projectFileTree"
                      node-key="key"
                      default-expand-all
                      highlight-current
                      :current-node-key="selectedProjectFilePath ? `file:${selectedProjectFilePath}` : ''"
                      :expand-on-click-node="false"
                      @node-click="selectProjectFile"
                    >
                      <template #default="{ data }">
                        <div class="flex min-w-0 items-center gap-1.5 py-0.5 text-xs">
                          <i
                            :class="
                              data.type === 'dir'
                                ? 'fa-regular fa-folder text-amber-500'
                                : 'fa-regular fa-file-lines text-slate-400'
                            "
                            class="w-3 shrink-0 text-[11px]"
                          ></i>
                          <span class="truncate">{{ data.label }}</span>
                        </div>
                      </template>
                    </el-tree>
                    <div v-if="currentFiles.length === 0" class="px-2 py-8 text-center text-xs text-slate-400">
                      暂无文件
                    </div>
                  </aside>
                  <div v-if="selectedProjectFilePath" class="flex min-h-0 min-w-0 flex-col">
                    <div class="flex shrink-0 items-center gap-3 border-b border-slate-100 px-3 py-2">
                      <span class="min-w-0 flex-1 truncate font-mono text-xs text-slate-600">
                        {{ selectedProjectFilePath }}
                      </span>
                      <span class="shrink-0 text-[11px] text-slate-400">
                        {{ selectedProjectFileSizeLabel }}
                      </span>
                      <div
                        v-if="selectedProjectFileIsMarkdown"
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
                    </div>
                    <div
                      v-if="projectFileContentLoading"
                      class="flex min-h-0 flex-1 items-center justify-center bg-slate-50 text-xs text-slate-400"
                    >
                      文件加载中...
                    </div>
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
                  <el-tag v-if="membersDirty" size="small" type="warning" effect="plain">
                    有未保存修改
                  </el-tag>
                  <el-button size="small" :icon="Plus" @click="openAddMember">
                    添加成员
                  </el-button>
                  <el-button
                    size="small"
                    type="primary"
                    :loading="savingMembers"
                    :disabled="!membersDirty"
                    @click="saveMembers"
                  >
                    保存成员
                  </el-button>
                </div>
              </div>
              <el-table :data="memberRows" size="small" border>
                <el-table-column prop="user_id" label="用户 ID" min-width="180">
                  <template #default="{ row }">
                    <span class="font-mono text-xs">{{ row.user_id }}</span>
                  </template>
                </el-table-column>
                <el-table-column prop="user_name" label="用户名称" min-width="150">
                  <template #default="{ row }">{{ row.user_name || '-' }}</template>
                </el-table-column>
                <el-table-column label="角色" width="110">
                  <template #default="{ row }">
                    <el-tag size="small" :type="roleTagType(row.role)" effect="plain">
                      {{ projectRoleLabel(row.role) }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="操作" width="130">
                  <template #default="{ row, $index }">
                    <template v-if="canManageProject && row.role !== 'owner'">
                      <el-button link size="small" @click="openEditMember($index)">
                        编辑
                      </el-button>
                      <el-button
                        link
                        size="small"
                        type="danger"
                        :icon="Delete"
                        @click="removeMemberDraft($index)"
                      >
                        移除
                      </el-button>
                    </template>
                    <span v-else class="text-xs text-slate-400">不可修改</span>
                  </template>
                </el-table-column>
              </el-table>
              <div v-if="ownerMember" class="mt-2 text-[11px] text-slate-400">
                项目所有者始终保留，不会被成员保存操作移除。
              </div>
            </template>
          </div>
        </template>
      </main>
    </div>

    <ProjectEditorDialog ref="editorRef" @saved="handleEditorSaved" />

    <el-dialog
      v-model="memberDialogVisible"
      :title="editingMemberIndex === null ? '添加项目成员' : '编辑项目成员'"
      width="min(460px, 92vw)"
      append-to-body
    >
      <div class="space-y-3">
        <div>
          <div class="mb-1 text-xs text-slate-500">用户 ID</div>
          <el-input
            v-model="memberForm.user_id"
            size="small"
            :disabled="editingMemberIndex !== null"
            placeholder="请输入平台用户 ID"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">用户名称</div>
          <el-input
            v-model="memberForm.user_name"
            size="small"
            placeholder="用于成员列表展示"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">项目角色</div>
          <el-select v-model="memberForm.role" size="small" class="!w-full">
            <el-option
              v-for="item in PROJECT_ROLE_OPTIONS.filter(option => option.value !== 'owner')"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </div>
      </div>
      <template #footer>
        <el-button size="small" @click="memberDialogVisible = false">取消</el-button>
        <el-button size="small" type="primary" @click="saveMemberDraft">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>
