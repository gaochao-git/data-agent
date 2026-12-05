<script setup lang="ts">
/**
 * 项目创建 / 配置编辑弹窗。
 */
import { computed, reactive, ref } from 'vue'
import { Delete, Plus, Upload } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  createProject,
  getAdminPlugins,
  getAdminProjectFileContent,
  updateProject
} from '../api'
import type {
  ChatDataProject,
  ChatDataProjectDirectoryEntry,
  ChatDataProjectFileChangePayload
} from '../types/project'
import {
  isProjectBinaryContent,
  isProjectBinaryFilePath,
  normalizeProjectFilePath,
  projectFileContentBytes,
  projectDirectoryImportPath,
  readProjectFileContent
} from '../utils/projectFiles'
import { buildProjectFileTree } from '../utils/projectFileTree'
import type { ProjectFileTreeNode } from '../utils/projectFileTree'
import {
  PROJECT_FILE_MAX_SIZE,
  PROJECT_FILES_MAX_SIZE,
  PROJECT_FILE_TYPES
} from '../utils/uploadLimits'
import MarkdownFilePreview from './conversation/MarkdownFilePreview.vue'

type EditorMode = 'create-project' | 'edit-project'

interface EditorForm {
  project_name: string
  description: string
  plugin_names: string[]
}

interface ProjectFileRow {
  key: number
  path: string
  content: string
  /** 正文是否已就绪：清单行初始为 false，选中后按需拉取 */
  loaded: boolean
  /** 服务端已有该文件，决定删除/改名是否要走接口 */
  persisted: boolean
  /** 服务端上的原始路径，用于识别改名 */
  originalPath: string
  /** 正文或路径有未保存改动 */
  dirty: boolean
  /** 清单给出的字节数，正文未加载时用于展示与总量校验 */
  size: number
  status: 'success' | 'failed' | 'pending'
  error: string
}

const emit = defineEmits<{
  saved: [projectId: string, created: boolean]
}>()

const visible = ref(false)
const saving = ref(false)
const loadingOptions = ref(false)
const mode = ref<EditorMode>('create-project')
const projectId = ref('')
const plugins = ref<Array<{ name: string; display_name: string; enabled: boolean }>>([])
const fileRows = ref<ProjectFileRow[]>([])
const projectDirectories = ref<ChatDataProjectDirectoryEntry[]>([])
const selectedFileKey = ref<number | null>(null)
const fileViewMode = ref<'edit' | 'preview'>('edit')
const projectDirectoryInputRef = ref<HTMLInputElement | null>(null)
const loadingFileKey = ref<number | null>(null)
/** 待删除的服务端文件路径，点「保存项目」时才真正删除 */
let deletedPaths = new Set<string>()
let nextFileKey = 1

const form = reactive<EditorForm>({
  project_name: '',
  description: '',
  plugin_names: []
})

const isCreateProject = computed(() => mode.value === 'create-project')
const dialogTitle = computed(() => (isCreateProject.value ? '新建项目' : '编辑项目'))
const pluginOptions = computed(() => {
  const rows = new Map(
    plugins.value.map(item => [
      item.name,
      {
        value: item.name,
        label: item.display_name || item.name,
        disabled: !item.enabled
      }
    ])
  )
  form.plugin_names.forEach(name => {
    if (!rows.has(name)) rows.set(name, { value: name, label: name, disabled: false })
  })
  return [...rows.values()]
})
const selectedFileIndex = computed(() =>
  fileRows.value.findIndex(row => row.key === selectedFileKey.value)
)
const selectedFile = computed(() =>
  selectedFileIndex.value >= 0 ? fileRows.value[selectedFileIndex.value] || null : null
)
const selectedFileIsBinary = computed(() => {
  const file = selectedFile.value
  if (!file) return false
  // 正文未加载时按后缀判断，避免把二进制文件当成文本去渲染
  return file.loaded ? isProjectBinaryContent(file.content) : isProjectBinaryFilePath(file.path)
})
const selectedFileIsMarkdown = computed(() => {
  const file = selectedFile.value
  if (!file || selectedFileIsBinary.value) return false
  const extension = file.path.split('.').pop()?.toLowerCase() || ''
  return extension === 'md' || extension === 'markdown'
})
const fileTree = computed(() => buildProjectFileTree(fileRows.value, projectDirectories.value))
const fileRowMap = computed(() => new Map(fileRows.value.map(row => [row.key, row])))
const projectFileRow = (rowKey?: string | number) =>
  fileRowMap.value.get(Number(rowKey)) || null
const fileRowBytes = (row?: ProjectFileRow | null): number => {
  if (!row) return 0
  return row.loaded ? projectFileContentBytes(row.content) : row.size
}
const successfulFileCount = computed(
  () => fileRows.value.filter(row => row.status !== 'failed').length
)
const failedFileCount = computed(
  () => fileRows.value.filter(row => row.status === 'failed').length
)
const formatByteSize = (bytes: number): string => {
  if (bytes < 0) return '内容异常'
  if (bytes < 1024) return `${bytes} B`
  return `${(bytes / 1024).toFixed(1)} KB`
}
const resetForm = () => {
  form.project_name = ''
  form.description = ''
  form.plugin_names = []
  fileRows.value = []
  projectDirectories.value = []
  selectedFileKey.value = null
  fileViewMode.value = 'edit'
  loadingFileKey.value = null
  deletedPaths = new Set<string>()
}

const addFileRow = (
  path = '',
  content = '',
  options: Partial<
    Pick<
      ProjectFileRow,
      'loaded' | 'persisted' | 'originalPath' | 'dirty' | 'size' | 'status' | 'error'
    >
  > = {}
) => {
  const row: ProjectFileRow = {
    key: nextFileKey++,
    path,
    content,
    loaded: options.loaded ?? true,
    persisted: options.persisted ?? false,
    originalPath: options.originalPath ?? '',
    dirty: options.dirty ?? false,
    size: options.size ?? 0,
    status: options.status ?? 'success',
    error: options.error ?? ''
  }
  fileRows.value.push(row)
  selectedFileKey.value = row.key
  fileViewMode.value = 'edit'
  return row
}

/** 选中清单文件时按需拉取正文，避免打开弹窗就下载整个项目。 */
const ensureFileContent = async (row: ProjectFileRow) => {
  // 二进制文件只展示信息，正文等到改名真正需要时才补拉
  if (row.loaded || isProjectBinaryFilePath(row.path)) return
  const expectedProjectId = projectId.value
  const expectedKey = row.key
  loadingFileKey.value = expectedKey
  try {
    const res = await getAdminProjectFileContent(expectedProjectId, row.path)
    const current = fileRows.value.find(item => item.key === expectedKey)
    if (!current || projectId.value !== expectedProjectId) return
    if (res.status !== 'success') {
      current.status = 'failed'
      current.error = res.msg || '读取文件失败'
      return
    }
    current.content = res.data.content
    current.size = res.data.size
    current.loaded = true
    current.status = 'success'
    current.error = ''
  } catch (err) {
    console.error('读取项目文件失败:', err)
    const current = fileRows.value.find(item => item.key === expectedKey)
    if (current) {
      current.status = 'failed'
      current.error = '读取文件失败'
    }
  } finally {
    if (loadingFileKey.value === expectedKey) loadingFileKey.value = null
  }
}

const removeFileRow = (index: number) => {
  const removed = fileRows.value[index]
  const removedKey = removed?.key
  if (removed?.persisted && removed.originalPath) deletedPaths.add(removed.originalPath)
  fileRows.value.splice(index, 1)
  if (fileRows.value.length === 0) {
    selectedFileKey.value = null
    fileViewMode.value = 'edit'
    if (!isCreateProject.value && projectDirectories.value.length === 0) addFileRow()
    return
  }
  if (removedKey === selectedFileKey.value) {
    selectedFileKey.value = fileRows.value[Math.min(index, fileRows.value.length - 1)]?.key || null
    fileViewMode.value = 'edit'
  }
}

const removeFileByKey = (rowKey?: string | number) => {
  const index = fileRows.value.findIndex(row => row.key === Number(rowKey))
  if (index >= 0) removeFileRow(index)
}

const loadOptions = async () => {
  if (loadingOptions.value) return
  loadingOptions.value = true
  try {
    const pluginRes = await getAdminPlugins({ limit: 200, offset: 0 })
    if (pluginRes.status === 'success') {
      plugins.value = (pluginRes.data.plugins || []).map(item => ({
        name: item.name,
        display_name: item.display_name || item.name,
        enabled: item.enabled
      }))
    }
  } catch (err) {
    console.error('加载项目可选插件失败:', err)
  } finally {
    loadingOptions.value = false
  }
}

const fillProjectConfig = (project?: ChatDataProject) => {
  if (!project) return
  form.plugin_names = [...(project.plugin_names || [])]
  projectDirectories.value = [...(project.project_directories || [])]
  fileRows.value = [...(project.project_files || [])]
    .sort((left, right) => left.path.localeCompare(right.path))
    .map(entry => ({
      key: nextFileKey++,
      path: entry.path,
      content: '',
      loaded: false,
      persisted: true,
      originalPath: entry.path,
      dirty: false,
      size: entry.size,
      status: 'pending' as const,
      error: ''
    }))
  if (fileRows.value.length === 0 && projectDirectories.value.length === 0) addFileRow()
  const first = fileRows.value[0]
  selectedFileKey.value = first?.key || null
  if (first) void ensureFileContent(first)
}

const openCreate = () => {
  mode.value = 'create-project'
  projectId.value = ''
  resetForm()
  visible.value = true
  void loadOptions()
}

const openEdit = (project: ChatDataProject) => {
  mode.value = 'edit-project'
  projectId.value = project.project_id
  resetForm()
  form.project_name = project.project_name
  form.description = project.description
  fillProjectConfig(project)
  visible.value = true
  void loadOptions()
}

const upsertProjectFile = (
  path: string,
  content: string,
  status: ProjectFileRow['status'],
  error = ''
) => {
  // 重新导入同路径文件时撤销之前的删除意图
  deletedPaths.delete(path)
  const existing = fileRows.value.find(row => row.path === path)
  const imported = {
    content,
    loaded: true,
    dirty: status === 'success',
    size: status === 'success' ? projectFileContentBytes(content) : 0,
    status,
    error
  }
  if (existing) {
    Object.assign(existing, imported)
    selectedFileKey.value = existing.key
    return
  }
  selectedFileKey.value = addFileRow(path, content, imported).key
}

const importProjectFile = async (raw: File): Promise<boolean> => {
  const projectPath = projectDirectoryImportPath(raw)
  const extension = `.${raw.name.split('.').pop()?.toLowerCase() || ''}`
  if (!PROJECT_FILE_TYPES.includes(extension)) {
    upsertProjectFile(projectPath, '', 'failed', '不支持的文件类型')
    return false
  }
  if (raw.size > PROJECT_FILE_MAX_SIZE) {
    upsertProjectFile(projectPath, '', 'failed', '文件超过 20MB')
    return false
  }
  try {
    const content = await readProjectFileContent(raw)
    upsertProjectFile(projectPath, content, 'success')
    fileViewMode.value = 'edit'
    return true
  } catch (err) {
    console.error('读取项目文件失败:', err)
    upsertProjectFile(projectPath, '', 'failed', '读取文件失败')
    return false
  }
}

const openProjectDirectoryPicker = () => {
  projectDirectoryInputRef.value?.click()
}

const handleProjectDirectorySelected = async (event: Event) => {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  if (files.length === 0) return
  let imported = 0
  for (const file of files) {
    if (await importProjectFile(file)) imported += 1
  }
  const skipped = files.length - imported
  if (imported === 0) {
    ElMessage.warning('所选目录中没有可导入的文件')
  } else if (skipped > 0) {
    ElMessage.warning(`已导入 ${imported} 个文件，跳过 ${skipped} 个不支持或超限文件`)
  }
}

const handleFileNodeClick = (node: ProjectFileTreeNode) => {
  if (node.type !== 'file' || node.rowKey === undefined) return
  selectedFileKey.value = Number(node.rowKey)
  fileViewMode.value = 'edit'
  const row = fileRows.value.find(item => item.key === selectedFileKey.value)
  if (row) void ensureFileContent(row)
}

const addAndSelectFile = () => {
  addFileRow()
}

/** 创建项目时一次性提交初始文件集合；编辑项目改走单文件接口。 */
const buildProjectFiles = (): Record<string, string> => {
  const files: Record<string, string> = {}
  fileRows.value.forEach(row => {
    if (row.status !== 'success' || !row.loaded) return
    const path = normalizeProjectFilePath(row.path)
    if (!path && !row.content) return
    files[path] = row.content
  })
  return files
}

const validate = (): string => {
  if (isCreateProject.value && !form.project_name.trim()) return '请填写项目名称'
  if (!isCreateProject.value && !projectId.value) return '项目标识缺失'
  const incomingRows = fileRows.value.filter(
    row => row.status !== 'failed' && (normalizeProjectFilePath(row.path) || row.content)
  )
  const paths = incomingRows.map(row => normalizeProjectFilePath(row.path))
  if (paths.length > 200) return '项目文件最多 200 个'
  if (paths.some(path => !path)) return '请填写项目文件路径'
  if (
    paths.some(
      path =>
        path.startsWith('/') ||
        path === '.system' ||
        path.startsWith('.system/') ||
        path.split('/').includes('..')
    )
  ) {
    return '项目文件路径不能是绝对路径、.system 目录或包含 ..'
  }
  if (new Set(paths).size !== paths.length) return '项目文件路径不能重复'
  const fileSizes = incomingRows.map(row => fileRowBytes(row))
  if (fileSizes.some(size => size < 0)) return '项目文件内容格式异常'
  if (fileSizes.some(size => size > PROJECT_FILE_MAX_SIZE)) {
    return '单个项目文件不能超过 20MB'
  }
  const totalBytes = fileSizes.reduce((total, size) => total + size, 0)
  if (totalBytes > PROJECT_FILES_MAX_SIZE) return '项目文件总大小不能超过 50MB'
  return ''
}

/** 编辑态准备一次性文件变更；与项目元信息由后端原子提交。 */
const prepareChangedFiles = async (): Promise<{
  error: string
  changes: ChatDataProjectFileChangePayload[]
  deletePaths: string[]
}> => {
  // 改名等价于「写新路径 + 删旧路径」；未加载正文时先补拉，避免写空内容
  for (const row of fileRows.value) {
    if (row.status === 'failed' || !row.persisted || !row.originalPath) continue
    const path = normalizeProjectFilePath(row.path)
    if (row.originalPath === path) continue
    if (!row.loaded) {
      const read = await getAdminProjectFileContent(projectId.value, row.originalPath)
      if (read.status !== 'success') {
        return {
          error: read.msg || `读取文件失败：${row.originalPath}`,
          changes: [],
          deletePaths: []
        }
      }
      row.content = read.data.content
      row.size = read.data.size
      row.loaded = true
    }
    row.dirty = true
  }
  const changes: ChatDataProjectFileChangePayload[] = []
  for (const row of fileRows.value) {
    if (row.status === 'failed' || !row.loaded || !row.dirty) continue
    const path = normalizeProjectFilePath(row.path)
    changes.push({
      path,
      content: row.content,
      ...(row.persisted && row.originalPath && row.originalPath !== path
        ? { original_path: row.originalPath }
        : {})
    })
  }
  const livePaths = new Set(
    fileRows.value
      .filter(row => row.status !== 'failed')
      .map(row => normalizeProjectFilePath(row.path))
  )
  return {
    error: '',
    changes,
    deletePaths: [...deletedPaths].filter(path => !livePaths.has(path))
  }
}

const submit = async () => {
  const validationError = validate()
  if (validationError) {
    ElMessage.warning(validationError)
    return
  }
  saving.value = true
  try {
    if (isCreateProject.value) {
      const res = await createProject({
        project_name: form.project_name.trim(),
        description: form.description.trim(),
        plugin_names: form.plugin_names,
        project_files: buildProjectFiles()
      })
      if (res.status !== 'success') {
        ElMessage.error(res.msg || '创建项目失败')
        return
      }
      visible.value = false
      ElMessage.success('项目已创建')
      emit('saved', res.data.project_id, true)
      return
    }
    const prepared = await prepareChangedFiles()
    if (prepared.error) {
      ElMessage.error(prepared.error)
      return
    }
    const res = await updateProject(projectId.value, {
      project_name: form.project_name.trim(),
      description: form.description.trim(),
      plugin_names: form.plugin_names,
      file_changes: prepared.changes,
      delete_paths: prepared.deletePaths
    })
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '保存项目配置失败')
      return
    }
    visible.value = false
    ElMessage.success('项目配置已保存')
    emit('saved', projectId.value, false)
  } catch (err) {
    console.error('保存项目失败:', err)
  } finally {
    saving.value = false
  }
}

defineExpose({ openCreate, openEdit })
</script>

<template>
  <el-dialog
    v-model="visible"
    :width="'min(1180px, 98vw)'"
    :close-on-click-modal="!saving"
    :close-on-press-escape="!saving"
    :show-close="!saving"
    append-to-body
  >
    <template #header>
      <div class="flex items-center justify-between gap-4">
        <span class="text-base font-medium text-slate-800">{{ dialogTitle }}</span>
        <span class="text-xs text-slate-400">保存后对绑定该项目的会话生效</span>
      </div>
    </template>

    <div :class="['flex flex-col gap-3', isCreateProject ? '' : 'h-[72vh] min-h-[520px]']">
      <section class="shrink-0 rounded-md border border-slate-200 bg-slate-50/40 px-3 py-2.5">
        <div class="grid grid-cols-[minmax(220px,1.1fr)_minmax(360px,1.8fr)] gap-3">
          <div>
            <div class="mb-1 text-[11px] text-slate-500">项目名称</div>
            <el-input
              v-model="form.project_name"
              size="small"
              maxlength="128"
              show-word-limit
              placeholder="例如：支付机构监管项目"
            />
          </div>
          <div>
            <div class="mb-1 text-[11px] text-slate-500">项目描述</div>
            <el-input
              v-model="form.description"
              size="small"
              maxlength="1000"
              show-word-limit
              placeholder="说明项目目标、使用范围和数据边界"
            />
          </div>
        </div>
        <div class="mt-2">
          <div class="mb-1 text-[11px] text-slate-500">绑定插件</div>
          <el-select
            v-model="form.plugin_names"
            size="small"
            multiple
            collapse-tags
            collapse-tags-tooltip
            :max-collapse-tags="4"
            filterable
            :loading="loadingOptions"
            placeholder="不绑定插件"
            class="!w-full"
          >
            <el-option
              v-for="item in pluginOptions"
              :key="item.value"
              :label="item.label"
              :value="item.value"
              :disabled="item.disabled"
            />
          </el-select>
        </div>
      </section>

      <section
        :class="[
          'flex flex-col overflow-hidden rounded-md border border-slate-200',
          isCreateProject ? 'max-h-[320px] shrink-0' : 'min-h-0 flex-1'
        ]"
      >
        <div class="flex h-10 shrink-0 items-center justify-between border-b border-slate-200 px-3">
          <div class="flex items-center gap-2">
            <span class="text-xs font-medium text-slate-700">项目文件</span>
            <span class="text-[11px] text-slate-400">{{ successfulFileCount }} 个</span>
            <span v-if="failedFileCount > 0" class="text-[11px] text-red-500">
              失败 {{ failedFileCount }}
            </span>
            <span class="text-[11px] text-slate-400">单文件 20MB · 总计 50MB</span>
          </div>
          <div class="flex items-center gap-2">
            <el-button size="small" :icon="Upload" @click="openProjectDirectoryPicker">
              导入目录
            </el-button>
            <input
              ref="projectDirectoryInputRef"
              type="file"
              class="hidden"
              webkitdirectory
              directory
              multiple
              :accept="PROJECT_FILE_TYPES.join(',')"
              data-project-directory-input="true"
              @change="handleProjectDirectorySelected"
            />
            <el-button
              v-if="!isCreateProject"
              size="small"
              :icon="Plus"
              @click="addAndSelectFile"
            >
              新建文件
            </el-button>
          </div>
        </div>

        <div v-if="isCreateProject" class="min-h-0 flex-1 overflow-y-auto p-2">
          <el-tree
            v-if="fileRows.length > 0"
            :data="fileTree"
            node-key="key"
            default-expand-all
            :expand-on-click-node="false"
          >
            <template #default="{ data }">
              <div class="flex w-full min-w-0 flex-1 items-center gap-2 py-0.5 text-xs">
                <i
                  :class="
                    data.type === 'dir'
                      ? 'fa-regular fa-folder text-amber-500'
                      : projectFileRow(data.rowKey)?.status === 'failed'
                        ? 'fa-solid fa-circle-xmark text-red-500'
                        : 'fa-solid fa-circle-check text-emerald-500'
                  "
                  class="w-3 shrink-0 text-[11px]"
                ></i>
                <span
                  class="min-w-0 flex-1 truncate"
                  :title="projectFileRow(data.rowKey)?.path || data.label"
                >
                  {{ data.label }}
                </span>
                <template v-if="data.type === 'file'">
                  <span
                    v-if="projectFileRow(data.rowKey)?.status === 'failed'"
                    class="shrink-0 text-[11px] text-red-500"
                  >
                    {{ projectFileRow(data.rowKey)?.error }}
                  </span>
                  <span v-else class="shrink-0 text-[11px] text-slate-400">
                    {{ formatByteSize(fileRowBytes(projectFileRow(data.rowKey))) }}
                  </span>
                  <el-button
                    link
                    size="small"
                    type="danger"
                    :icon="Delete"
                    title="删除文件"
                    @click.stop="removeFileByKey(data.rowKey)"
                  />
                </template>
              </div>
            </template>
          </el-tree>
          <div v-if="fileRows.length === 0" class="py-8 text-center text-xs text-slate-400">
            暂无文件
          </div>
        </div>

        <div v-else class="grid min-h-0 flex-1 grid-cols-[270px_minmax(0,1fr)]">
          <aside class="min-h-0 overflow-y-auto border-r border-slate-200 bg-slate-50/50 p-2">
            <el-tree
              :data="fileTree"
              node-key="key"
              default-expand-all
              highlight-current
              :current-node-key="selectedFileKey ? `file:${selectedFileKey}` : ''"
              :expand-on-click-node="false"
              @node-click="handleFileNodeClick"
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
            <div v-if="fileRows.length === 0" class="px-2 py-8 text-center text-xs text-slate-400">
              暂无文件
            </div>
          </aside>

          <div v-if="selectedFile" class="flex min-h-0 min-w-0 flex-col">
            <div class="flex shrink-0 items-center gap-2 border-b border-slate-100 px-3 py-2">
              <el-input
                v-model="selectedFile.path"
                size="small"
                placeholder="文件路径，例如 context/业务说明.md"
                class="min-w-0 flex-1"
                @input="selectedFile.dirty = true"
              />
              <span class="shrink-0 text-[11px] text-slate-400">
                {{ formatByteSize(fileRowBytes(selectedFile)) }}
              </span>
              <div
                v-if="!selectedFileIsBinary"
                class="flex shrink-0 overflow-hidden rounded border border-slate-200 leading-none"
              >
                <button
                  type="button"
                  class="cursor-pointer appearance-none border-0 px-2 py-1 font-[inherit] text-[11px] leading-none transition-colors"
                  :class="fileViewMode === 'edit' ? 'bg-blue-50 text-blue-600' : 'text-slate-500 hover:bg-slate-50'"
                  @click="fileViewMode = 'edit'"
                >
                  编辑
                </button>
                <button
                  type="button"
                  class="cursor-pointer appearance-none border-0 px-2 py-1 font-[inherit] text-[11px] leading-none transition-colors disabled:cursor-not-allowed disabled:text-slate-300"
                  :class="fileViewMode === 'preview' ? 'bg-blue-50 text-blue-600' : 'text-slate-500 hover:bg-slate-50'"
                  :disabled="!selectedFileIsMarkdown"
                  @click="fileViewMode = 'preview'"
                >
                  预览
                </button>
              </div>
              <el-button
                link
                size="small"
                type="danger"
                :icon="Delete"
                title="删除文件"
                @click="removeFileRow(selectedFileIndex)"
              />
            </div>
            <div
              v-if="loadingFileKey === selectedFile.key"
              class="flex min-h-0 flex-1 items-center justify-center bg-slate-50 text-xs text-slate-400"
            >
              文件加载中...
            </div>
            <textarea
              v-else-if="selectedFileIsBinary"
              :value="''"
              class="min-h-0 flex-1 resize-none border-0 bg-slate-50 p-4 text-xs text-slate-400 outline-none"
              readonly
              placeholder="二进制项目文件，仅支持预览文件信息"
            ></textarea>
            <textarea
              v-else-if="fileViewMode === 'edit'"
              v-model="selectedFile.content"
              class="min-h-0 flex-1 resize-none border-0 bg-white p-4 font-mono text-xs leading-6 text-slate-700 outline-none"
              spellcheck="false"
              placeholder="输入文件内容"
              @input="selectedFile.dirty = true"
            ></textarea>
            <div v-else class="min-h-0 flex-1 overflow-y-auto bg-white">
              <MarkdownFilePreview :content="selectedFile.content" />
            </div>
          </div>
          <div v-else class="flex min-h-0 items-center justify-center text-xs text-slate-400">
            从左侧选择文件，或新建一个文件
          </div>
        </div>
      </section>
    </div>

    <template #footer>
      <div class="flex justify-end gap-2">
        <el-button size="small" :disabled="saving" @click="visible = false">取消</el-button>
        <el-button size="small" type="primary" :loading="saving" @click="submit">
          {{ isCreateProject ? '创建项目' : '保存项目' }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>
