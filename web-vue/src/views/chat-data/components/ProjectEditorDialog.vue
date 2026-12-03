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
  updateProject
} from '../api'
import type { ChatDataProject } from '../types/project'
import {
  isProjectBinaryContent,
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
  status: 'success' | 'failed'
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
const selectedFileKey = ref<number | null>(null)
const fileViewMode = ref<'edit' | 'preview'>('edit')
const projectDirectoryInputRef = ref<HTMLInputElement | null>(null)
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
const selectedFileIsMarkdown = computed(() => {
  const file = selectedFile.value
  if (!file || isProjectBinaryContent(file.content)) return false
  const extension = file.path.split('.').pop()?.toLowerCase() || ''
  return extension === 'md' || extension === 'markdown'
})
const selectedFileIsBinary = computed(
  () => Boolean(selectedFile.value && isProjectBinaryContent(selectedFile.value.content))
)
const fileTree = computed(() => buildProjectFileTree(fileRows.value))
const fileRowMap = computed(() => new Map(fileRows.value.map(row => [row.key, row])))
const projectFileRow = (rowKey?: string | number) =>
  fileRowMap.value.get(Number(rowKey)) || null
const successfulFileCount = computed(
  () => fileRows.value.filter(row => row.status === 'success').length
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
  selectedFileKey.value = null
  fileViewMode.value = 'edit'
}

const addFileRow = (path = '', content = '', status: ProjectFileRow['status'] = 'success', error = '') => {
  const row = { key: nextFileKey++, path, content, status, error }
  fileRows.value.push(row)
  selectedFileKey.value = row.key
  fileViewMode.value = 'edit'
  return row
}

const removeFileRow = (index: number) => {
  const removedKey = fileRows.value[index]?.key
  fileRows.value.splice(index, 1)
  if (fileRows.value.length === 0) {
    selectedFileKey.value = null
    fileViewMode.value = 'edit'
    if (!isCreateProject.value) addFileRow()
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
  fileRows.value = Object.entries(project.project_files || {})
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([path, content]) => ({
      key: nextFileKey++,
      path,
      content,
      status: 'success' as const,
      error: ''
    }))
  if (fileRows.value.length === 0) addFileRow()
  selectedFileKey.value = fileRows.value[0]?.key || null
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
  const existingIndex = fileRows.value.findIndex(row => row.path === path)
  if (existingIndex >= 0 && fileRows.value[existingIndex]) {
    Object.assign(fileRows.value[existingIndex], { content, status, error })
    selectedFileKey.value = fileRows.value[existingIndex].key
    return
  }
  selectedFileKey.value = addFileRow(path, content, status, error).key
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
}

const addAndSelectFile = () => {
  addFileRow()
}

const buildProjectFiles = (): Record<string, string> => {
  const files: Record<string, string> = {}
  fileRows.value.forEach(row => {
    if (row.status !== 'success') return
    const path = row.path.trim().replace(/\\/g, '/')
    if (!path && !row.content) return
    files[path] = row.content
  })
  return files
}

const validate = (): string => {
  if (isCreateProject.value && !form.project_name.trim()) return '请填写项目名称'
  if (!isCreateProject.value && !projectId.value) return '项目标识缺失'
  const incomingRows = fileRows.value.filter(
    row => row.status === 'success' && (row.path.trim() || row.content)
  )
  const paths = incomingRows.map(row => row.path.trim().replace(/\\/g, '/'))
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
  const fileSizes = incomingRows.map(row => projectFileContentBytes(row.content))
  if (fileSizes.some(size => size < 0)) return '项目文件内容格式异常'
  if (fileSizes.some(size => size > PROJECT_FILE_MAX_SIZE)) {
    return '单个项目文件不能超过 20MB'
  }
  const totalBytes = fileSizes.reduce((total, size) => total + size, 0)
  if (totalBytes > PROJECT_FILES_MAX_SIZE) return '项目文件总大小不能超过 50MB'
  return ''
}

const submit = async () => {
  const projectFiles = buildProjectFiles()
  const validationError = validate()
  if (validationError) {
    ElMessage.warning(validationError)
    return
  }
  const configPayload = {
    project_files: projectFiles,
    plugin_names: form.plugin_names
  }
  saving.value = true
  try {
    if (isCreateProject.value) {
      const res = await createProject({
        ...configPayload,
        project_name: form.project_name.trim(),
        description: form.description.trim()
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
    const res = await updateProject(projectId.value, {
      ...configPayload,
      project_name: form.project_name.trim(),
      description: form.description.trim()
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
                    {{
                      formatByteSize(
                        projectFileContentBytes(projectFileRow(data.rowKey)?.content || '')
                      )
                    }}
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
              />
              <span class="shrink-0 text-[11px] text-slate-400">
                {{ formatByteSize(projectFileContentBytes(selectedFile.content)) }}
              </span>
              <div
                v-if="!selectedFileIsBinary"
                class="flex shrink-0 overflow-hidden rounded border border-slate-200 leading-none"
              >
                <button
                  type="button"
                  class="px-2 py-1 text-[11px] transition-colors"
                  :class="fileViewMode === 'edit' ? 'bg-blue-50 text-blue-600' : 'text-slate-500 hover:bg-slate-50'"
                  @click="fileViewMode = 'edit'"
                >
                  编辑
                </button>
                <button
                  type="button"
                  class="px-2 py-1 text-[11px] transition-colors disabled:cursor-not-allowed disabled:text-slate-300"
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
            <textarea
              v-if="selectedFileIsBinary"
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
