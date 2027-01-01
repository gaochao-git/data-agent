<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useMermaidRenderer } from '../../composables/useMermaidRenderer'
import {
  copySkill,
  createSkill,
  deleteSkill,
  deleteSkillVersionFile,
  favoriteSkill,
  getSkill,
  getSkillVersionFile,
  getSkillVersionFiles,
  getSkillVersionOfficeHtmlPreview,
  getSkillVersionRawFile,
  getSkills,
  getSkillVersion,
  getSkillVersions,
  publishSkill,
  rollbackSkillVersion,
  saveSkillVersionFile,
  unfavoriteSkill,
  updateSkill,
  uploadSkillVersionFile
} from '../../api'
import type { SkillInfo, SkillVersionInfo } from '../../types'
import { getPreviewFileKind, getSkillCreatorLabel, IMAGE_PREVIEW_MIME, renderMarkdown } from '../../utils'

// 平台技能固定目录只有 references 与 assets；scripts（可执行脚本）因安全顾虑已整体移除
type SkillFileDir = 'references' | 'assets'
type SkillFileForm = {
  dir_name: SkillFileDir
  file_path: string
  content: string
}
type SkillFileTreeNode = {
  key: string
  label: string
  path: string
  type: 'root' | 'dir' | 'skill' | 'file'
  dirName?: SkillFileDir
  children: SkillFileTreeNode[]
}

const props = defineProps<{
  initialSkillId?: string | null
}>()

// 新建技能改为对话式创建：把事件抛给宿主（conversation/Conversation），由它关闭弹窗、
// 挂上 skill-creator 技能并预填输入框（对齐 WorkBuddy 的 skill-creator 体验）。
// 手写表单仅保留给「编辑」场景。
const emit = defineEmits<{
  (e: 'createWithAssistant'): void
}>()

const skills = ref<SkillInfo[]>([])
const selectedSkill = ref<(SkillInfo & { content?: string }) | null>(null)
const skillVersions = ref<SkillVersionInfo[]>([])
const selectedVersion = ref<SkillVersionInfo | null>(null)
const skillFiles = ref<Record<SkillFileDir, string[]>>({ references: [], assets: [] })
const loading = ref(false)
const versionLoading = ref(false)
const fileLoading = ref(false)
const fileSaving = ref(false)
const saving = ref(false)
const activeScope = ref<'all' | 'favorites' | 'mine' | 'system'>('all')
const keyword = ref('')
const showCreatePanel = ref(false)
const contentViewMode = ref<'markdown' | 'text'>('markdown')
const editingSkillId = ref<string | null>(null)
const selectedFileNode = ref<{ type: 'skill' | 'file'; dir_name?: SkillFileDir; file_path: string } | null>(null)
const selectedFileEditing = ref(false)
const fileForm = reactive<SkillFileForm>({
  dir_name: 'references',
  file_path: '',
  content: '',
})

const form = reactive({
  skill_name: '',
  skill_title: '',
  skill_desc: '',
  skill_category: 'custom',
  visibility_type: 'private' as 'private' | 'global',
  content: '',
})

const scopeOptions = [
  { key: 'all', label: '全部' },
  { key: 'favorites', label: '收藏' },
  { key: 'mine', label: '我的' },
  { key: 'system', label: '系统' },
] as const

const displayedSkills = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return skills.value
  return skills.value.filter((skill) => {
    const content = `${skill.name} ${skill.title || ''} ${skill.description || ''}`.toLowerCase()
    return content.includes(text)
  })
})

const displayedContent = computed(() => selectedVersion.value?.content ?? selectedSkill.value?.content ?? '')
const currentVersionNo = computed(() => selectedVersion.value?.skill_version_no || selectedSkill.value?.draft_version_no || selectedSkill.value?.current_version_no || 0)
const editableVersionNo = computed(() => selectedSkill.value?.draft_version_no || selectedSkill.value?.current_version_no || currentVersionNo.value)
const canManageSkill = (skill?: SkillInfo | null) => Boolean(skill?.can_manage)
const canManageFiles = computed(() => Boolean(
  canManageSkill(selectedSkill.value)
  && currentVersionNo.value
  && (!selectedVersion.value || selectedVersion.value.version_publish_status === 'draft')
))
const canShowFileTree = computed(() => Boolean(selectedSkill.value?.source === 'system' || canManageSkill(selectedSkill.value)))
const selectedFileTitle = computed(() => selectedFileNode.value?.file_path || 'SKILL.md')
const selectedFileContent = computed(() => selectedFileNode.value ? fileForm.content : displayedContent.value)
const displayedContentHtml = computed(() => renderMarkdown(selectedFileContent.value || '暂无内容'))

// markdown 预览里的 ```mermaid 代码块渲染为图表
const skillMarkdownRef = ref<HTMLElement | null>(null)
const { schedule: scheduleMermaid } = useMermaidRenderer(() => skillMarkdownRef.value)
watch(displayedContentHtml, scheduleMermaid, { immediate: true })
const canEditSelectedFile = computed(() => Boolean(canManageFiles.value && selectedFileNode.value && selectedFileEditing.value))

// ---- 二进制 / Office 文件预览（与主对话工作区预览同一套类型判定与渲染方式）----
// 预览类型常量来自 utils/filePreview.ts（与 conversation/Conversation 共用，唯一来源）。
// 图片/PDF 走 raw 端点拿 blob；docx/xlsx/pptx 走 office-preview 端点拿服务端 OfficeCLI 渲染的 HTML。
const selectedFileKind = computed(() => (selectedFileNode.value?.type === 'file' && selectedFileNode.value.file_path
  ? getPreviewFileKind(selectedFileNode.value.file_path)
  : 'text'))
const selectedFileIsBinary = computed(() => selectedFileKind.value !== 'text')
const binaryPreviewLoading = ref(false)
const binaryPreview = ref<{ kind: 'image' | 'pdf'; url: string } | null>(null)
const officePreviewHtml = ref<string | null>(null)
const officePreviewReason = ref<string | null>(null)

const clearBinaryPreview = () => {
  if (binaryPreview.value) {
    URL.revokeObjectURL(binaryPreview.value.url)
    binaryPreview.value = null
  }
  officePreviewHtml.value = null
  officePreviewReason.value = null
  binaryPreviewLoading.value = false
}

// 选中文件被清空（关闭/删除/切版本）时回收 blob URL；文件间切换的清理在 openFileContent 内做
watch(selectedFileNode, (node) => {
  if (!node) clearBinaryPreview()
})

// 请求序号：快速连续点击不同二进制文件时，只让最后一次请求的结果生效，
// 避免慢请求后到覆盖新文件预览（与主对话工作区预览的 requestSequence 同思路）
let binaryPreviewRequestSeq = 0

const loadBinaryPreview = async (skillId: string, versionNo: number, dirName: SkillFileDir, filePath: string) => {
  const kind = getPreviewFileKind(filePath)
  const requestSeq = ++binaryPreviewRequestSeq
  binaryPreviewLoading.value = true
  officePreviewHtml.value = null
  officePreviewReason.value = null
  binaryPreview.value = null
  try {
    if (kind === 'image' || kind === 'pdf') {
      const blob = await getSkillVersionRawFile(skillId, versionNo, { dir_name: dirName, file_path: filePath })
      if (requestSeq !== binaryPreviewRequestSeq) return
      // raw 端点业务错误也走 HTTP 200 + JSON 体（blob 拦截器不检查业务码），
      // 不识别的话 JSON 会被当作图片字节渲染成裂图
      if (blob.type.includes('application/json')) {
        const text = await blob.text()
        let msg = ''
        try {
          msg = JSON.parse(text)?.msg || ''
        } catch {
          msg = ''
        }
        throw new Error(msg || '文件预览失败')
      }
      const ext = filePath.split('.').pop()?.toLowerCase() || ''
      const mime = IMAGE_PREVIEW_MIME[ext]
      const url = URL.createObjectURL(mime ? new Blob([blob], { type: mime }) : blob)
      binaryPreview.value = { kind, url }
    } else if (kind === 'office') {
      const response = await getSkillVersionOfficeHtmlPreview(skillId, versionNo, { dir_name: dirName, file_path: filePath })
      if (requestSeq !== binaryPreviewRequestSeq) return
      const preview = response.data
      if (preview?.available && preview.html) {
        officePreviewHtml.value = preview.html
      } else {
        officePreviewReason.value = preview?.reason || 'preview_failed'
      }
    }
  } catch (err) {
    if (requestSeq !== binaryPreviewRequestSeq) return
    const errObj = err as { response?: { data?: { msg?: string } }; message?: string }
    const detail = errObj?.response?.data?.msg || (errObj?.message && errObj.message !== 'error' ? errObj.message : '')
    // 拦截器对业务错误码已弹过 ElNotification（reject 的 message 是通用 'error'），此时不重复提示
    if (detail) ElMessage.error(detail)
    officePreviewReason.value = 'preview_failed'
  } finally {
    if (requestSeq === binaryPreviewRequestSeq) {
      binaryPreviewLoading.value = false
    }
  }
}
const canDeleteSkill = (skill?: SkillInfo | null) => Boolean(
  canManageSkill(skill)
)
const canCopySkill = (skill?: SkillInfo | null) => Boolean(
  skill?.source === 'user'
)
const getSkillDirectoryName = computed(() => selectedSkill.value?.name || selectedSkill.value?.skill_id || 'skill')
const skillDirDescriptions: Record<SkillFileDir, string> = {
  references: '参考文档、说明和知识材料',
  assets: '图片、示例数据、配置等素材',
}
const getSkillDirDescription = (dirName?: SkillFileDir) => (dirName ? skillDirDescriptions[dirName] || '' : '')
const canCreateFileInDir = (dirName?: SkillFileDir) => Boolean(dirName)
const canAccessFileDir = (dirName?: SkillFileDir) => Boolean(dirName)
const availableFileDirs: SkillFileDir[] = ['references', 'assets']
const buildFixedDirNode = (dirName: SkillFileDir, files: string[]): SkillFileTreeNode => {
  const root: SkillFileTreeNode = {
    key: dirName,
    label: dirName,
    path: '',
    type: 'dir',
    dirName,
    children: [],
  }
  const findOrCreateDir = (parent: SkillFileTreeNode, label: string, path: string) => {
    let node = parent.children.find(item => item.type === 'dir' && item.label === label)
    if (!node) {
      node = { key: `${dirName}:${path}`, label, path, type: 'dir', dirName, children: [] }
      parent.children.push(node)
    }
    return node
  }
  files.forEach((filePath) => {
    const parts = String(filePath || '').split('/').filter(Boolean)
    if (parts.length === 0) return
    let parent = root
    let currentPath = ''
    parts.forEach((part, index) => {
      currentPath = currentPath ? `${currentPath}/${part}` : part
      if (index === parts.length - 1) {
        parent.children.push({ key: `${dirName}:${currentPath}`, label: part, path: currentPath, type: 'file', dirName, children: [] })
      } else {
        parent = findOrCreateDir(parent, part, currentPath)
      }
    })
  })
  const sortNodes = (nodes: SkillFileTreeNode[]) => {
    nodes.sort((a, b) => {
      if (a.type !== b.type) return a.type === 'dir' ? -1 : 1
      return a.label.localeCompare(b.label)
    })
    nodes.forEach(node => sortNodes(node.children))
  }
  sortNodes(root.children)
  return root
}
const fileTree = computed<SkillFileTreeNode[]>(() => [{
  key: 'skill-root',
  label: getSkillDirectoryName.value,
  path: '',
  type: 'root',
  children: [
    { key: 'skill-root:SKILL.md', label: 'SKILL.md', path: 'SKILL.md', type: 'skill', children: [] },
    buildFixedDirNode('references', skillFiles.value.references || selectedSkill.value?.references || []),
    buildFixedDirNode('assets', skillFiles.value.assets || selectedSkill.value?.assets || []),
  ],
}])
const getSkillStatusLabel = (skill?: SkillInfo | null) => {
  if (!skill) return '-'
  if (skill.source === 'system') return '已发布'
  if (skill.publish_status === 'published') return '已发布'
  if (skill.publish_status === 'disabled') return '已停用'
  return '草稿'
}

const getSkillDraftLabel = (skill?: SkillInfo | null) => {
  if (!skill?.has_draft) return ''
  return `草稿 v${skill.draft_version_no || ''}`
}

const getVisibilityLabel = (visibility?: string) => {
  return visibility === 'global' ? '全局' : '私有'
}

const canActivateVersion = (version: SkillVersionInfo) => {
  return Boolean(canManageSkill(selectedSkill.value) && !version.current && version.version_publish_status === 'published')
}

const getVersionStateLabel = (version: SkillVersionInfo) => {
  if (version.version_publish_status === 'draft') return '草稿'
  if (version.version_publish_status === 'disabled') return '停用'
  return ''
}

const formatVersionMeta = (version: SkillVersionInfo) => {
  const operator = version.update_by_name || version.create_by_name || '-'
  const time = version.update_time || version.create_time || '-'
  return `${operator} · ${time}`
}

const selectDraftVersion = async () => {
  const draftNo = selectedSkill.value?.draft_version_no || 0
  if (!draftNo) return
  const draft = skillVersions.value.find(item => item.skill_version_no === draftNo)
  if (draft) {
    await selectVersion(draft)
  } else {
    selectedVersion.value = null
  }
}

const resetForm = () => {
  form.skill_name = ''
  form.skill_title = ''
  form.skill_desc = ''
  form.skill_category = 'custom'
  form.visibility_type = 'private'
  form.content = ''
}

// 旧「手写新建」入口已下线（新建改走对话式，见 emit('createWithAssistant')）。
// 表单本体保留给「编辑」；如需恢复手写新建，取消注释并把模板新建按钮的
// @click 改回 openCreatePanel 即可。
// const openCreatePanel = () => {
//   editingSkillId.value = null
//   resetForm()
//   showCreatePanel.value = true
// }

const openEditPanel = () => {
  const skill = selectedSkill.value
  if (!skill || !canManageSkill(skill)) return
  editingSkillId.value = skill.skill_id || skill.name
  form.skill_name = skill.name || ''
  form.skill_title = skill.title || skill.name || ''
  form.skill_desc = skill.description || ''
  form.skill_category = skill.category || 'custom'
  form.visibility_type = skill.visibility_type === 'global' ? 'global' : 'private'
  form.content = ''
  showCreatePanel.value = true
}

const loadSkills = async () => {
  loading.value = true
  try {
    const response = await getSkills({ scope: activeScope.value })
    skills.value = response.data?.skills || []
    if (selectedSkill.value && !skills.value.some(item => item.name === selectedSkill.value?.name || item.skill_id === selectedSkill.value?.skill_id)) {
      selectedSkill.value = null
      skillVersions.value = []
      selectedVersion.value = null
    }
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '加载技能失败')
    skills.value = []
  } finally {
    loading.value = false
  }
}

const loadSkillVersions = async (skill: SkillInfo) => {
  const skillId = skill.skill_id || skill.name
  if (!skillId || !canManageSkill(skill)) {
    skillVersions.value = []
    selectedVersion.value = null
    return
  }
  versionLoading.value = true
  try {
    const response = await getSkillVersions(skillId)
    skillVersions.value = response.data?.versions || []
    selectedVersion.value = null
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '加载版本失败')
    skillVersions.value = []
    selectedVersion.value = null
  } finally {
    versionLoading.value = false
  }
}

const loadSkillFiles = async () => {
  const skillId = selectedSkill.value?.skill_id || selectedSkill.value?.name
  const versionNo = currentVersionNo.value
  if (!skillId || !canManageSkill(selectedSkill.value) || !versionNo) {
    skillFiles.value = {
      references: selectedSkill.value?.references || [],
      assets: selectedSkill.value?.assets || [],
    }
    return
  }
  fileLoading.value = true
  try {
    const response = await getSkillVersionFiles(skillId, versionNo)
    skillFiles.value = {
      references: response.data?.references || [],
      assets: response.data?.assets || [],
    }
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '加载技能文件失败')
    skillFiles.value = { references: [], assets: [] }
  } finally {
    fileLoading.value = false
  }
}

const selectSkill = async (skill: SkillInfo) => {
  try {
    const response = await getSkill(skill.skill_id || skill.name)
    selectedSkill.value = response.data ? { ...skill, ...response.data } : skill
    await loadSkillVersions(selectedSkill.value)
    await loadSkillFiles()
    selectedFileNode.value = null
    selectedFileEditing.value = false
    resetFileForm()
    contentViewMode.value = 'markdown'
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '加载技能详情失败')
  }
}

const selectSkillById = async (skillId?: string | null) => {
  const targetId = String(skillId || '').trim()
  if (!targetId) return
  if (!skills.value.length) {
    await loadSkills()
  }
  const matched = skills.value.find(skill => skill.skill_id === targetId || skill.name === targetId)
  if (matched) {
    await selectSkill(matched)
  }
}

const selectVersion = async (version: SkillVersionInfo) => {
  const skillId = selectedSkill.value?.skill_id || selectedSkill.value?.name
  if (!skillId) return
  try {
    const response = await getSkillVersion(skillId, version.skill_version_no)
    selectedVersion.value = response.data || version
    await loadSkillFiles()
    selectedFileNode.value = null
    selectedFileEditing.value = false
    resetFileForm()
    contentViewMode.value = 'markdown'
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '加载版本内容失败')
  }
}

const resetFileForm = () => {
  fileForm.dir_name = 'references'
  fileForm.file_path = ''
  fileForm.content = ''
}

const getDefaultFileName = (dirName: SkillFileDir) => {
  if (dirName === 'assets') return 'new_file.txt'
  return 'new_doc.md'
}

const openCreateFilePanel = (dirName: SkillFileDir, parentPath = '') => {
  if (!canCreateFileInDir(dirName)) return
  resetFileForm()
  fileForm.dir_name = dirName
  fileForm.file_path = parentPath ? `${parentPath}/${getDefaultFileName(dirName)}` : getDefaultFileName(dirName)
  fileForm.content = ''
  selectedFileNode.value = { type: 'file', dir_name: dirName, file_path: fileForm.file_path }
  selectedFileEditing.value = true
  contentViewMode.value = 'text'
}

// ---- 文件上传（references / assets 目录）----
const fileUploadInputRef = ref<HTMLInputElement | null>(null)
const uploadTargetDir = ref<SkillFileDir | null>(null)
const fileUploading = ref(false)

const triggerUploadFile = (dirName: SkillFileDir) => {
  if (!canManageFiles.value) return
  uploadTargetDir.value = dirName
  fileUploadInputRef.value?.click()
}

const handleFileSelected = async (event: Event) => {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = '' // 重置以便同一文件可重复选择
  const dirName = uploadTargetDir.value
  if (!file || !dirName) return
  const skillId = selectedSkill.value?.skill_id || selectedSkill.value?.name
  const versionNo = editableVersionNo.value
  if (!skillId || !versionNo) {
    ElMessage.warning('请先选择技能版本')
    uploadTargetDir.value = null
    return
  }
  fileUploading.value = true
  try {
    await uploadSkillVersionFile(skillId, versionNo, { dir_name: dirName, file })
    ElMessage.success(`已上传 ${file.name}`)
    // 上传可能在服务端新建了草稿版本，刷新技能与版本后重新拉取文件列表
    const skillResponse = await getSkill(skillId)
    if (skillResponse.data) {
      selectedSkill.value = { ...selectedSkill.value, ...skillResponse.data }
      await loadSkillVersions(selectedSkill.value)
      await selectDraftVersion()
    }
    await loadSkillFiles()
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '上传文件失败')
  } finally {
    fileUploading.value = false
    uploadTargetDir.value = null
  }
}

const selectSkillContentFile = (editing = false) => {
  selectedFileNode.value = { type: 'skill', file_path: 'SKILL.md' }
  selectedFileEditing.value = editing
  fileForm.dir_name = 'references'
  fileForm.file_path = 'SKILL.md'
  fileForm.content = editing ? (selectedSkill.value?.content || '') : (displayedContent.value || '')
  contentViewMode.value = editing ? 'text' : 'markdown'
}

const openFileContent = async (dirName: SkillFileDir, filePath: string, editing = false) => {
  if (!canAccessFileDir(dirName)) return
  const skillId = selectedSkill.value?.skill_id || selectedSkill.value?.name
  const versionNo = editing ? editableVersionNo.value : currentVersionNo.value
  if (!skillId || !versionNo) return
  const kind = getPreviewFileKind(filePath)
  if (kind !== 'text' && editing) {
    ElMessage.warning('二进制文件不支持在线编辑')
    return
  }
  clearBinaryPreview()
  try {
    if (kind !== 'text') {
      // 图片/PDF/Office：走 raw / office-preview 预览链路，不读文本内容
      fileForm.dir_name = dirName
      fileForm.file_path = filePath
      fileForm.content = ''
      selectedFileNode.value = { type: 'file', dir_name: dirName, file_path: filePath }
      selectedFileEditing.value = false
      void loadBinaryPreview(skillId, versionNo, dirName, filePath)
      return
    }
    const response = await getSkillVersionFile(skillId, versionNo, { dir_name: dirName, file_path: filePath })
    fileForm.dir_name = dirName
    fileForm.file_path = filePath
    fileForm.content = response.data?.content || ''
    selectedFileNode.value = { type: 'file', dir_name: dirName, file_path: filePath }
    selectedFileEditing.value = editing
    contentViewMode.value = editing ? 'text' : 'markdown'
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '读取文件失败')
  }
}

const handleSaveFile = async () => {
  if (!canEditSelectedFile.value) {
    ElMessage.warning('系统技能文件仅支持查看')
    return
  }
  const skillId = selectedSkill.value?.skill_id || selectedSkill.value?.name
  const versionNo = currentVersionNo.value
  if (!skillId || !versionNo || !fileForm.file_path.trim()) {
    ElMessage.warning('请填写文件路径')
    return
  }
  fileSaving.value = true
  try {
    if (selectedFileNode.value?.type === 'skill') {
      await updateSkill(skillId, {
        skill_title: selectedSkill.value?.title || selectedSkill.value?.name || '',
        skill_desc: selectedSkill.value?.description || '',
        skill_category: selectedSkill.value?.category || 'custom',
        visibility_type: selectedSkill.value?.visibility_type === 'global' ? 'global' : 'private',
        content: fileForm.content,
      })
    } else {
      await saveSkillVersionFile(skillId, versionNo, {
        dir_name: fileForm.dir_name,
        file_path: fileForm.file_path.trim(),
        content: fileForm.content,
      })
    }
    ElMessage.success('文件已保存')
    const previousNode = selectedFileNode.value ? { ...selectedFileNode.value } : null
    const previousEditing = selectedFileEditing.value
    const previousMode = contentViewMode.value
    const response = await getSkill(skillId)
    if (response.data) {
      selectedSkill.value = { ...selectedSkill.value, ...response.data }
    }
    if (selectedSkill.value) {
      await loadSkillVersions(selectedSkill.value)
    }
    await selectDraftVersion()
    await loadSkillFiles()
    if (previousNode?.type === 'skill') {
      selectSkillContentFile(previousEditing)
    } else if (previousNode?.type === 'file' && previousNode.dir_name) {
      await openFileContent(previousNode.dir_name, previousNode.file_path, previousEditing)
    }
    contentViewMode.value = previousMode
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '保存文件失败')
  } finally {
    fileSaving.value = false
  }
}

const handleDeleteFile = async (dirName: SkillFileDir, filePath: string) => {
  if (!canAccessFileDir(dirName)) return
  const skillId = selectedSkill.value?.skill_id || selectedSkill.value?.name
  const versionNo = currentVersionNo.value
  if (!skillId || !versionNo) return
  try {
    await deleteSkillVersionFile(skillId, versionNo, { dir_name: dirName, file_path: filePath })
    ElMessage.success('文件已删除')
    const response = await getSkill(skillId)
    if (response.data) {
      selectedSkill.value = { ...selectedSkill.value, ...response.data }
      await loadSkillVersions(selectedSkill.value)
      await selectDraftVersion()
    }
    if (selectedFileNode.value?.type === 'file' && selectedFileNode.value.dir_name === dirName && selectedFileNode.value.file_path === filePath) {
      selectedFileNode.value = null
      selectedFileEditing.value = false
      resetFileForm()
    }
    await loadSkillFiles()
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '删除文件失败')
  }
}

const handleCreate = async () => {
  if (!editingSkillId.value && !form.skill_name.trim()) {
    ElMessage.warning('请填写技能名')
    return
  }
  if (!form.skill_title.trim()) {
    ElMessage.warning('请填写标题')
    return
  }
  if (!editingSkillId.value && !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(form.skill_name.trim())) {
    ElMessage.warning('技能名称仅支持小写字母、数字和中划线，不能以中划线开头、结尾或连续出现')
    return
  }
  if (!editingSkillId.value && (form.skill_name.trim().length < 3 || form.skill_name.trim().length > 64)) {
    ElMessage.warning('技能名称长度需在 3-64 之间')
    return
  }
  saving.value = true
  try {
    const response = editingSkillId.value
      ? await updateSkill(editingSkillId.value, {
        skill_title: form.skill_title,
        skill_desc: form.skill_desc,
        skill_category: form.skill_category,
        visibility_type: form.visibility_type,
      })
      : await createSkill({
        skill_name: form.skill_name.trim(),
        skill_title: form.skill_title,
        skill_desc: form.skill_desc,
        skill_category: form.skill_category,
        visibility_type: form.visibility_type,
        content: form.content,
      })
    ElMessage.success(editingSkillId.value ? '已保存' : '已创建草稿')
    showCreatePanel.value = false
    editingSkillId.value = null
    resetForm()
    await loadSkills()
    if (response.data) {
      selectedSkill.value = response.data
      await loadSkillVersions(selectedSkill.value)
      await loadSkillFiles()
      contentViewMode.value = 'markdown'
    }
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || (editingSkillId.value ? '保存技能失败' : '创建技能失败'))
  } finally {
    saving.value = false
  }
}

const handlePublish = async (skill: SkillInfo) => {
  const skillId = skill.skill_id || skill.name
  if (!skillId) return
  try {
    const response = await publishSkill(skillId)
    ElMessage.success('已发布')
    await loadSkills()
    if (response.data) {
      selectedSkill.value = response.data
      await loadSkillVersions(selectedSkill.value)
      await loadSkillFiles()
      contentViewMode.value = 'markdown'
    }
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '发布失败')
  }
}

const handleActivateVersion = async (version: SkillVersionInfo) => {
  const skillId = selectedSkill.value?.skill_id || selectedSkill.value?.name
  if (!skillId || !canActivateVersion(version)) return
  try {
    const response = await rollbackSkillVersion(skillId, version.skill_version_no)
    ElMessage.success(`已选择 v${version.skill_version_no} 为当前版本`)
    await loadSkills()
    if (response.data) {
      selectedSkill.value = response.data
      await loadSkillVersions(selectedSkill.value)
      selectedVersion.value = null
      await loadSkillFiles()
      contentViewMode.value = 'markdown'
    }
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '选择版本失败')
  }
}

const toggleFavorite = async (skill: SkillInfo, event?: MouseEvent) => {
  event?.stopPropagation()
  const skillId = skill.skill_id || skill.name
  if (!skillId) return
  try {
    const response = skill.favorite ? await unfavoriteSkill(skillId) : await favoriteSkill(skillId)
    if (response.status !== 'success') {
      ElMessage.error(response.msg || '操作失败')
      return
    }
    const favorite = response.data?.favorite ?? !skill.favorite
    skill.favorite = favorite
  } catch (err: any) {
    // 业务错误已由 axios 拦截器弹出具体原因（Error('error')），这里只兜底未被拦截的错误
    if (err?.message !== 'error') {
      ElMessage.error(err?.response?.data?.msg || '操作失败')
    }
  }
}

const handleDeleteSkill = async (skill?: SkillInfo | null, event?: MouseEvent) => {
  event?.stopPropagation()
  const targetSkill = skill || selectedSkill.value
  const skillId = targetSkill?.skill_id || targetSkill?.name
  if (!skillId || !canDeleteSkill(targetSkill)) return
  try {
    await ElMessageBox.confirm(
      `确定删除技能「${targetSkill?.title || targetSkill?.name || skillId}」吗？`,
      '删除技能',
      {
        confirmButtonText: '删除',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
  } catch {
    return
  }
  try {
    await deleteSkill(skillId)
    ElMessage.success('技能已删除')
    if (selectedSkill.value?.skill_id === targetSkill?.skill_id || selectedSkill.value?.name === targetSkill?.name) {
      selectedSkill.value = null
      selectedVersion.value = null
      skillVersions.value = []
      skillFiles.value = { references: [], assets: [] }
      selectedFileNode.value = null
      selectedFileEditing.value = false
      resetFileForm()
    }
    await loadSkills()
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '删除技能失败')
  }
}

const handleCopySkill = async (skill: SkillInfo, event?: MouseEvent) => {
  event?.stopPropagation()
  const skillId = skill.skill_id || skill.name
  if (!skillId || !canCopySkill(skill)) return
  try {
    await ElMessageBox.confirm(
      `确定复制技能「${skill.title || skill.name || skillId}」吗？复制后会生成一个私有草稿副本。`,
      '复制技能',
      {
        confirmButtonText: '复制',
        cancelButtonText: '取消',
        type: 'info',
      },
    )
  } catch {
    return
  }
  try {
    const response = await copySkill(skillId)
    ElMessage.success('技能已复制')
    await loadSkills()
    if (response.data) {
      selectedSkill.value = response.data
      await loadSkillVersions(selectedSkill.value)
      await loadSkillFiles()
      selectedFileNode.value = null
      selectedFileEditing.value = false
      resetFileForm()
      contentViewMode.value = 'markdown'
    }
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.msg || '复制技能失败')
  }
}

onMounted(() => {
  loadSkills().then(() => selectSkillById(props.initialSkillId))
})

watch(() => props.initialSkillId, (skillId) => {
  selectSkillById(skillId)
})
</script>

<template>
  <div class="skill-manager h-full min-h-0 flex bg-[#F7F8FA]">
    <aside class="w-[420px] shrink-0 border-r border-slate-200 bg-white flex flex-col min-h-0">
      <div class="px-4 py-3 border-b border-slate-100">
        <div class="flex items-center justify-between gap-2">
          <div>
            <h3 class="m-0 text-sm font-semibold text-slate-800">技能管理</h3>
            <p class="m-0 mt-1 text-xs text-slate-400">系统技能、用户技能和收藏</p>
          </div>
          <button type="button" class="h-8 px-3 rounded-lg border-none bg-[#1677FF] text-xs text-white" @click="emit('createWithAssistant')">新建</button>
        </div>
        <div class="mt-3 flex items-center gap-1 rounded-lg bg-slate-100 p-1">
          <button
            v-for="item in scopeOptions"
            :key="item.key"
            :class="[
              'h-7 flex-1 rounded-md border-none text-xs transition-all',
              activeScope === item.key ? 'bg-white text-slate-800 shadow-sm' : 'text-slate-500 hover:text-slate-700'
            ]"
            @click="activeScope = item.key; loadSkills()"
          >
            {{ item.label }}
          </button>
        </div>
        <input
          v-model="keyword"
          class="mt-3 h-9 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm outline-none focus:border-blue-300"
          placeholder="搜索技能"
        />
      </div>

      <div class="flex-1 min-h-0 overflow-y-auto p-3">
        <div v-if="loading" class="py-8 text-center text-xs text-slate-400">加载中...</div>
        <div v-else-if="displayedSkills.length === 0" class="py-8 text-center text-xs text-slate-400">暂无技能</div>
        <button
          v-for="skill in displayedSkills"
          v-else
          :key="skill.skill_id || skill.name"
          :class="[
            'mb-2 w-full rounded-lg border px-3 py-3 text-left transition-all',
            selectedSkill?.name === skill.name ? 'border-blue-200 bg-blue-50' : 'border-slate-100 bg-white hover:border-slate-200 hover:bg-slate-50'
          ]"
          @click="selectSkill(skill)"
        >
          <div class="flex items-start gap-2">
            <div class="min-w-0 flex-1">
              <div class="flex min-w-0 items-center gap-2">
                <span class="min-w-0 flex-1 truncate text-sm font-medium text-slate-800">{{ skill.title || skill.name }}</span>
                <span class="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">{{ getSkillCreatorLabel(skill) }}</span>
              </div>
              <div class="mt-1 truncate text-xs text-slate-400">{{ skill.description || skill.name }}</div>
            </div>
            <div class="flex h-6 shrink-0 items-center justify-end gap-1">
              <button
                v-if="canCopySkill(skill)"
                type="button"
                class="h-6 w-6 rounded border-none bg-transparent text-slate-300 hover:bg-blue-50 hover:text-blue-500"
                title="复制技能"
                @click="handleCopySkill(skill, $event)"
              >
                <i class="fa-regular fa-copy"></i>
              </button>
              <button
                v-if="canDeleteSkill(skill)"
                type="button"
                class="h-6 w-6 rounded border-none bg-transparent text-slate-300 hover:bg-red-50 hover:text-red-500"
                title="删除技能"
                @click="handleDeleteSkill(skill, $event)"
              >
                <i class="fa-regular fa-trash-can"></i>
              </button>
              <button v-if="skill.source === 'user'" type="button" class="h-6 w-6 rounded border-none bg-transparent text-slate-300 hover:bg-amber-50 hover:text-amber-400" :title="skill.favorite ? '取消收藏' : '收藏'" @click="toggleFavorite(skill, $event)">
                <i :class="skill.favorite ? 'fa-solid fa-star text-amber-400' : 'fa-regular fa-star'"></i>
              </button>
            </div>
          </div>
        </button>
      </div>

    </aside>

    <main class="flex-1 min-w-0 min-h-0 overflow-hidden">
      <div v-if="showCreatePanel" class="h-full overflow-y-auto bg-white p-5">
        <div class="mb-4 flex items-center justify-between">
          <h3 class="m-0 text-base font-semibold text-slate-800">{{ editingSkillId ? '编辑用户技能' : '新建用户技能' }}</h3>
          <button type="button" class="border-none bg-transparent text-sm text-slate-400 hover:text-slate-600" @click="showCreatePanel = false; editingSkillId = null">关闭</button>
        </div>
        <div class="grid grid-cols-2 gap-4">
          <label class="text-xs text-slate-500">
            技能名称
            <input
              v-model="form.skill_name"
              :disabled="Boolean(editingSkillId)"
              class="mt-1 h-9 w-full rounded-lg border border-slate-200 px-3 text-sm text-slate-800 outline-none placeholder:text-slate-300 disabled:bg-slate-50 disabled:text-slate-400"
              placeholder="小写字母和中划线，需以字母开头和结尾"
            />
          </label>
          <label class="text-xs text-slate-500">标题<input v-model="form.skill_title" class="mt-1 h-9 w-full rounded-lg border border-slate-200 px-3 text-sm text-slate-800 outline-none" /></label>
          <label class="text-xs text-slate-500">可见范围<select v-model="form.visibility_type" class="mt-1 h-9 w-full rounded-lg border border-slate-200 px-3 text-sm text-slate-800 outline-none"><option value="private">私有</option><option value="global">全局</option></select></label>
        </div>
        <label class="mt-4 block text-xs text-slate-500">描述<input v-model="form.skill_desc" class="mt-1 h-9 w-full rounded-lg border border-slate-200 px-3 text-sm text-slate-800 outline-none" /></label>
        <label v-if="!editingSkillId" class="mt-4 block text-xs text-slate-500">技能内容<textarea v-model="form.content" class="mt-1 h-[360px] w-full resize-none rounded-lg border border-slate-200 p-3 font-mono text-sm text-slate-800 outline-none" placeholder="# 技能说明"></textarea></label>
        <div v-else class="mt-4 rounded-lg border border-blue-100 bg-blue-50/60 px-3 py-2 text-xs text-slate-500">
          文件内容请在下方文件目录中选择文件后，通过预览/源码区域修改。
        </div>
        <div class="mt-4 flex justify-end gap-2">
          <button type="button" class="h-9 px-4 rounded-lg border border-slate-200 bg-white text-sm text-slate-600" @click="showCreatePanel = false; editingSkillId = null">取消</button>
          <button type="button" class="h-9 px-4 rounded-lg border-none bg-[#1677FF] text-sm text-white disabled:opacity-50" :disabled="saving" @click="handleCreate">{{ editingSkillId ? '保存' : '保存草稿' }}</button>
        </div>
      </div>

      <div v-else-if="selectedSkill" class="h-full overflow-y-auto bg-white p-5">
        <div class="mb-4 flex items-start justify-between gap-4">
          <div class="min-w-0">
            <div class="flex items-center gap-2">
              <h3 class="m-0 truncate text-base font-semibold text-slate-800">{{ selectedSkill.title || selectedSkill.name }}</h3>
              <span class="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-500">{{ selectedSkill.source === 'system' ? '系统技能' : selectedSkill.source === 'plugin' ? '插件技能' : '用户技能' }}</span>
            </div>
            <p class="m-0 mt-1 text-sm text-slate-500">{{ selectedSkill.description || '暂无描述' }}</p>
          </div>
          <button
            v-if="canManageSkill(selectedSkill)"
            type="button"
            class="h-8 shrink-0 rounded border border-slate-200 bg-white px-3 text-xs text-slate-600 hover:bg-slate-50"
            @click="openEditPanel"
          >
            编辑元数据
          </button>
        </div>
        <div class="mb-4 grid grid-cols-1 gap-3 text-xs">
          <div class="rounded-lg bg-slate-50 p-3"><div class="text-slate-400">可见范围</div><div class="mt-1 truncate text-slate-700">{{ getVisibilityLabel(selectedSkill.visibility_type) }}</div></div>
        </div>
        <div v-if="canManageSkill(selectedSkill)" class="mb-4 rounded-lg border border-slate-200 bg-white p-3">
          <div class="mb-2 flex items-center justify-between">
            <div class="flex items-center gap-2 text-xs font-medium text-slate-700">
              <span>版本</span>
            </div>
            <div v-if="versionLoading" class="text-xs text-slate-400">加载中...</div>
          </div>
          <div v-if="!versionLoading && skillVersions.length === 0" class="text-xs text-slate-400">暂无版本</div>
          <div v-else class="skill-version-list space-y-2 pr-1">
            <div
              v-for="version in skillVersions"
              :key="version.skill_version_no"
              :class="[
                'flex items-center gap-3 rounded-lg border px-3 py-2 text-xs',
                selectedVersion?.skill_version_no === version.skill_version_no ? 'border-blue-200 bg-blue-50 text-blue-700' : 'border-slate-200 bg-slate-50 text-slate-600'
              ]"
            >
              <label v-if="version.version_publish_status === 'published'" class="flex shrink-0 cursor-pointer items-center gap-2 text-xs text-slate-700">
                <input
                  type="radio"
                  class="h-4 w-4 cursor-pointer accent-blue-600"
                  name="skill-active-version"
                  :checked="version.current"
                  :disabled="version.current"
                  @change="handleActivateVersion(version)"
                />
                <span>选择</span>
              </label>
              <div v-else class="w-[74px] shrink-0 text-xs text-amber-600">{{ getVersionStateLabel(version) }}</div>
              <div class="min-w-0 flex-1 truncate">
                <span class="font-medium">v{{ version.skill_version_no }}</span>
                <span class="ml-4 text-slate-400">{{ formatVersionMeta(version) }}</span>
              </div>
              <div class="flex shrink-0 items-center gap-2">
                <button
                  type="button"
                  class="h-7 rounded border border-slate-200 bg-white px-3 text-xs text-slate-600 hover:bg-slate-50"
                  @click="selectVersion(version)"
                >
                  查看
                </button>
                <button
                  v-if="version.version_publish_status === 'draft'"
                  type="button"
                  class="h-7 rounded border-none bg-[#1677FF] px-3 text-xs text-white"
                  @click="handlePublish(selectedSkill)"
                >
                  发布
                </button>
              </div>
            </div>
          </div>
        </div>
        <div v-if="canShowFileTree" class="mb-4 rounded-lg border border-slate-200 bg-white p-3">
          <div class="mb-3 flex items-center justify-between">
            <div class="text-xs font-medium text-slate-700">文件目录</div>
            <div v-if="fileLoading" class="text-xs text-slate-400">加载中...</div>
          </div>
          <div class="rounded-lg bg-slate-50 p-3">
            <el-tree
              class="skill-file-tree"
              :data="fileTree"
              node-key="key"
              default-expand-all
              :expand-on-click-node="false"
            >
              <template #default="{ node, data }">
                <div class="flex min-w-0 flex-1 items-center gap-2 text-xs">
                  <i :class="(data.type === 'root' || data.type === 'dir') ? 'fa-regular fa-folder text-amber-500' : 'fa-regular fa-file-lines text-slate-400'"></i>
                  <button
                    type="button"
                    :class="[
                      'min-w-0 flex-1 truncate border-none bg-transparent text-left font-mono',
                      data.type === 'file' ? 'text-slate-700 hover:text-blue-600' : 'text-slate-500'
                    ]"
                    @click="data.type === 'skill' ? selectSkillContentFile(false) : (data.type === 'file' && data.dirName && openFileContent(data.dirName, data.path, false))"
                  >
                    {{ node.label }}
                  </button>
                  <span
                    v-if="data.type === 'dir' && data.path === '' && data.dirName"
                    class="shrink-0 text-xs text-slate-400"
                  >
                    {{ getSkillDirDescription(data.dirName) }}
                  </span>
                  <button
                    v-if="canManageFiles && data.type === 'dir' && data.dirName && canCreateFileInDir(data.dirName)"
                    type="button"
                    class="h-6 rounded border border-slate-200 bg-white px-2 text-xs text-slate-600"
                    @click="openCreateFilePanel(data.dirName, data.path)"
                  >
                    新增
                  </button>
                  <button
                    v-if="canManageFiles && data.type === 'dir' && data.path === '' && data.dirName"
                    type="button"
                    class="h-6 rounded border border-slate-200 bg-white px-2 text-xs text-slate-600"
                    @click="triggerUploadFile(data.dirName)"
                  >
                    上传
                  </button>
                  <button
                    v-if="canManageFiles && data.type === 'skill'"
                    type="button"
                    class="shrink-0 border-none bg-transparent text-slate-400 hover:text-blue-600"
                    @click.stop="selectSkillContentFile(true)"
                  >
                    编辑
                  </button>
                  <button
                    v-if="canManageFiles && data.type === 'file' && data.dirName && getPreviewFileKind(data.path) === 'text'"
                    type="button"
                    class="shrink-0 border-none bg-transparent text-slate-400 hover:text-blue-600"
                    @click.stop="openFileContent(data.dirName, data.path, true)"
                  >
                    编辑
                  </button>
                  <button
                    v-if="canManageFiles && data.type === 'file' && data.dirName"
                    type="button"
                    class="shrink-0 border-none bg-transparent text-slate-300 hover:text-red-500"
                    @click.stop="handleDeleteFile(data.dirName, data.path)"
                  >
                    删除
                  </button>
                </div>
              </template>
            </el-tree>
          </div>
          <!-- 上传走原生 input：点击目录节点「上传」触发，选择后调 uploadSkillVersionFile -->
          <input
            ref="fileUploadInputRef"
            type="file"
            class="hidden"
            @change="handleFileSelected"
          >
        </div>
        <div class="mb-2 flex items-center justify-between gap-2">
          <div class="min-w-0 truncate font-mono text-xs text-slate-500">{{ selectedFileNode ? selectedFileTitle : 'SKILL.md' }}</div>
          <div v-if="!selectedFileIsBinary" class="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-1">
            <button
              type="button"
              :class="[
                'h-7 rounded-md border-none px-3 text-xs transition-all',
                contentViewMode === 'markdown' ? 'bg-white text-slate-800 shadow-sm' : 'text-slate-500 hover:text-slate-700'
              ]"
              @click="contentViewMode = 'markdown'"
            >
              预览
            </button>
            <button
              type="button"
              :class="[
                'h-7 rounded-md border-none px-3 text-xs transition-all',
                contentViewMode === 'text' ? 'bg-white text-slate-800 shadow-sm' : 'text-slate-500 hover:text-slate-700'
              ]"
              @click="contentViewMode = 'text'"
            >
              源码
            </button>
          </div>
        </div>
        <!-- 二进制 / Office 预览：渲染方式与主对话工作区预览一致（blob img/iframe、office srcdoc sandbox） -->
        <div v-if="selectedFileIsBinary" class="min-h-[420px] overflow-auto rounded-lg border border-slate-200 bg-white">
          <div v-if="binaryPreviewLoading" class="flex h-[420px] items-center justify-center text-xs text-slate-400">文件加载中...</div>
          <div v-else-if="selectedFileKind === 'image' && binaryPreview?.url" class="flex h-[420px] items-center justify-center overflow-auto p-2">
            <img :src="binaryPreview.url" :alt="selectedFileTitle" class="max-h-full max-w-full object-contain" />
          </div>
          <iframe
            v-else-if="selectedFileKind === 'pdf' && binaryPreview?.url"
            :src="binaryPreview.url"
            class="m-0 h-[420px] min-w-0 w-full rounded-md border-0 bg-white"
            title="PDF 预览"
          ></iframe>
          <iframe
            v-else-if="selectedFileKind === 'office' && officePreviewHtml"
            :srcdoc="officePreviewHtml"
            sandbox="allow-scripts"
            class="h-[420px] min-w-0 w-full border-0 bg-white"
            title="Office 文件预览"
          ></iframe>
          <div v-else-if="officePreviewReason === 'preview_too_large'" class="flex h-[420px] items-center justify-center text-xs text-slate-400">文件过大，暂不支持预览。</div>
          <div v-else class="flex h-[420px] items-center justify-center text-xs text-slate-400">当前环境不能预览该文件。</div>
        </div>
        <div
          v-else-if="contentViewMode === 'markdown'"
          ref="skillMarkdownRef"
          class="skill-markdown min-h-[420px] rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm leading-relaxed text-slate-700"
          v-html="displayedContentHtml"
        ></div>
        <div v-else>
          <div v-if="canEditSelectedFile && selectedFileNode?.type === 'file'" class="mb-2 grid grid-cols-[160px_1fr] gap-3">
            <label class="text-xs text-slate-500">目录<select v-model="fileForm.dir_name" class="mt-1 h-8 w-full rounded border border-slate-200 bg-white px-2 text-xs outline-none"><option v-for="dirName in availableFileDirs" :key="dirName" :value="dirName">{{ dirName }}</option></select></label>
            <label class="text-xs text-slate-500">文件路径<input v-model="fileForm.file_path" class="mt-1 h-8 w-full rounded border border-slate-200 bg-white px-2 font-mono text-xs outline-none" placeholder="请输入文件名或相对路径，例如 guide.md" /></label>
          </div>
          <textarea
            v-if="canEditSelectedFile"
            v-model="fileForm.content"
            class="min-h-[420px] w-full resize-y rounded-lg border border-slate-200 bg-slate-50 p-4 font-mono text-sm leading-relaxed text-slate-700 outline-none focus:border-blue-300"
          ></textarea>
          <pre
            v-else
            class="m-0 min-h-[420px] overflow-auto whitespace-pre-wrap rounded-lg border border-slate-200 bg-slate-50 p-4 font-mono text-sm leading-relaxed text-slate-700"
          >{{ selectedFileContent || '暂无内容' }}</pre>
          <div v-if="canEditSelectedFile" class="mt-3 flex justify-end">
            <button type="button" class="h-8 rounded border-none bg-[#1677FF] px-3 text-xs text-white disabled:opacity-50" :disabled="fileSaving" @click="handleSaveFile">保存文件</button>
          </div>
        </div>
      </div>

      <div v-else class="flex h-full items-center justify-center text-sm text-slate-400">请选择一个技能</div>
    </main>
  </div>
</template>

<style scoped>
.skill-manager button {
  appearance: none;
  font: inherit;
  cursor: pointer;
}

.skill-version-list {
  display: block;
  max-height: 160px !important;
  overflow-x: hidden;
  overflow-y: auto !important;
}

.skill-file-tree {
  background: transparent;
}

.skill-file-tree :deep(.el-tree-node__content) {
  min-height: 30px;
  border-radius: 6px;
}

.skill-file-tree :deep(.el-tree-node__content:hover) {
  background: #fff;
}

.skill-markdown :deep(h1) {
  margin: 0 0 18px;
  font-size: 22px;
  font-weight: 700;
  line-height: 1.35;
  color: #1e293b;
}

.skill-markdown :deep(h2) {
  margin: 24px 0 12px;
  font-size: 18px;
  font-weight: 700;
  line-height: 1.4;
  color: #1e293b;
}

.skill-markdown :deep(h3) {
  margin: 18px 0 10px;
  font-size: 15px;
  font-weight: 700;
  color: #334155;
}

.skill-markdown :deep(p) {
  margin: 0 0 12px;
}

.skill-markdown :deep(ul),
.skill-markdown :deep(ol) {
  margin: 0 0 12px 20px;
  padding: 0;
}

.skill-markdown :deep(li) {
  margin: 4px 0;
}

.skill-markdown :deep(code) {
  border-radius: 4px;
  background: #e2e8f0;
  padding: 1px 5px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  font-size: 0.92em;
}

.skill-markdown :deep(pre) {
  margin: 12px 0;
  overflow: auto;
  border-radius: 8px;
  background: #0f172a;
  padding: 12px;
  color: #e2e8f0;
}

.skill-markdown :deep(pre code) {
  background: transparent;
  padding: 0;
  color: inherit;
}

.skill-markdown :deep(blockquote) {
  margin: 12px 0;
  border-left: 3px solid #bfdbfe;
  padding-left: 12px;
  color: #64748b;
}
</style>
