<script setup lang="ts">
/**
 * 物理源本体建模文件导入。
 * 主文件声明数据源组与对象清单/关系；每个对象可放在独立对象文件里由主文件 ref 引用。
 * 后台解析表/View 并校验，前端只负责收集主文件与对象文件正文。
 */
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  applyAdminOntologyModeling,
  previewAdminOntologyModeling,
  type OntologyModelingApplyResult,
  type OntologyModelingBundleFile,
  type OntologyModelingPreviewResult,
} from '../../api'

const visible = defineModel<boolean>('visible', { default: false })

const emit = defineEmits<{
  imported: [result: OntologyModelingApplyResult]
}>()

const MAX_FILE_BYTES = 2 * 1024 * 1024
const MAX_CONTENT_CHARS = 2_000_000
const MAIN_FORMAT_PATTERN = /^\s*format:\s*['"]?chatdata\.ontology-modeling['"]?(?:\s+#.*)?\s*$/m
const OBJECT_FORMAT_PATTERN = /^\s*format:\s*['"]?chatdata\.ontology-object['"]?(?:\s+#.*)?\s*$/m

const content = ref('')
const files = ref<OntologyModelingBundleFile[]>([])
const sourceName = ref('')
const previewing = ref(false)
const applying = ref(false)
const preview = ref<OntologyModelingPreviewResult | null>(null)
const previewedContent = ref('')
const previewedFileSignature = ref('')

const fileSignature = computed(() => JSON.stringify(files.value))
const contentDirty = computed(
  () =>
    Boolean(preview.value)
    && (content.value !== previewedContent.value || fileSignature.value !== previewedFileSignature.value),
)
const canApply = computed(
  () =>
    Boolean(preview.value?.can_apply && preview.value.digest)
    && !contentDirty.value,
)
const previewState = computed(() => {
  if (!preview.value) return null
  if (!preview.value.can_apply) {
    return { label: '存在阻断问题', type: 'error' as const }
  }
  if (preview.value.warnings.length) {
    return { label: '可导入，有警告', type: 'warning' as const }
  }
  return { label: '校验通过', type: 'success' as const }
})

const resetState = () => {
  content.value = ''
  files.value = []
  sourceName.value = ''
  previewing.value = false
  applying.value = false
  preview.value = null
  previewedContent.value = ''
  previewedFileSignature.value = ''
}

watch(visible, value => {
  if (value) {
    resetState()
  }
})

const clearPreview = () => {
  preview.value = null
  previewedContent.value = ''
  previewedFileSignature.value = ''
}

const readTextFile = (file: File) =>
  new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error(file.name))
    reader.readAsText(file)
  })

/** 多选文件只给文件名，目录选择给相对路径；去掉用户选中的根目录名。 */
const bundleFilePath = (file: File) => {
  const relative = (file as File & { webkitRelativePath?: string }).webkitRelativePath || ''
  const segments = relative.split('/').filter(Boolean)
  if (segments.length > 1) return segments.slice(1).join('/')
  return segments[0] || file.name
}

const readSelectedFile = async (file: File): Promise<string | null> => {
  if (!/\.ya?ml$/i.test(file.name)) {
    ElMessage.warning(`请选择 .yaml 或 .yml 文件：${file.name}`)
    return null
  }
  if (file.size > MAX_FILE_BYTES) {
    ElMessage.warning(`单个建模文件不能超过 2MB：${file.name}`)
    return null
  }
  try {
    const text = await readTextFile(file)
    if (text.length > MAX_CONTENT_CHARS) {
      ElMessage.warning(`单个文件正文不能超过 2,000,000 字符：${file.name}`)
      return null
    }
    return text
  } catch {
    ElMessage.error(`读取文件失败: ${file.name}`)
    return null
  }
}

const handleFileChange = async (event: Event) => {
  const input = event.target as HTMLInputElement
  const picked = Array.from(input.files || [])
  input.value = ''
  if (!picked.length) return
  const bundleFiles: OntologyModelingBundleFile[] = []
  let mainFile: { name: string; text: string } | null = null
  let mainCount = 0
  for (const file of picked) {
    const text = await readSelectedFile(file)
    if (text === null) return
    if (MAIN_FORMAT_PATTERN.test(text)) {
      mainCount += 1
      mainFile = { name: file.name, text }
      continue
    }
    if (!OBJECT_FORMAT_PATTERN.test(text)) {
      ElMessage.warning(`无法识别建模文件类型：${file.name}`)
      return
    }
    bundleFiles.push({ path: bundleFilePath(file), content: text })
  }
  if (mainCount === 0 || !mainFile) {
    ElMessage.warning('请同时选择主文件（format: chatdata.ontology-modeling）')
    return
  }
  if (mainCount > 1) {
    ElMessage.warning('一次只能提交一个主文件')
    return
  }
  content.value = mainFile.text
  sourceName.value = mainFile.name
  files.value = bundleFiles
  clearPreview()
}

const clearContent = () => {
  content.value = ''
  files.value = []
  sourceName.value = ''
  clearPreview()
}

const handlePreview = async () => {
  if (!content.value.trim()) {
    ElMessage.warning('请选择文件或粘贴建模 YAML 主文件')
    return
  }
  previewing.value = true
  try {
    const res = await previewAdminOntologyModeling(content.value, files.value)
    if (res.status !== 'success' || !res.data) {
      ElMessage.error(res.msg || '建模文件预览失败')
      return
    }
    preview.value = res.data
    previewedContent.value = content.value
    previewedFileSignature.value = fileSignature.value
    if (res.data.can_apply) {
      ElMessage.success(
        res.data.warnings.length ? '预览完成，存在需要确认的警告' : '预览完成，可以导入',
      )
    } else {
      ElMessage.warning(`预览完成，存在 ${res.data.blocking_issues.length} 个阻断问题`)
    }
  } catch (err) {
    console.error('预览本体建模文件失败:', err)
    ElMessage.error('预览本体建模文件失败')
  } finally {
    previewing.value = false
  }
}

const handleApply = async () => {
  const current = preview.value
  if (!current || !canApply.value) return
  try {
    await ElMessageBox.confirm(
      `将导入本体「${current.ontology.display_name || current.ontology.ontology_name}」：`
        + `${current.summary.object_count} 个对象类型、${current.summary.relation_count} 条关系。确认继续？`,
      '确认导入本体建模文件',
      {
        type: 'warning',
        confirmButtonText: '确认导入',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }
  applying.value = true
  try {
    const res = await applyAdminOntologyModeling(content.value, current.digest, files.value)
    if (res.status !== 'success' || !res.data) {
      ElMessage.error(res.msg || '导入本体建模文件失败')
      return
    }
    ElMessage.success(
      `导入完成：${res.data.objects.length} 个对象类型、${res.data.relations.length} 条关系`,
    )
    emit('imported', res.data)
    visible.value = false
  } catch (err) {
    console.error('导入本体建模文件失败:', err)
    ElMessage.error('导入本体建模文件失败')
  } finally {
    applying.value = false
  }
}

const actionText = (action: string) => {
  if (action === 'create') return '新建'
  if (action === 'update') return '更新'
  if (action === 'reuse') return '复用'
  return action
}
</script>

<template>
  <el-dialog
    v-model="visible"
    title="导入本体建模文件"
    width="min(1040px, 96vw)"
    :close-on-click-modal="false"
    destroy-on-close
  >
    <div class="max-h-[70vh] overflow-y-auto pr-1">
      <div class="mb-3 rounded-md border border-blue-100 bg-blue-50/60 px-3 py-2 text-xs text-slate-600">
        数据源组以主文件顶层的
        <code class="mx-1 font-mono text-[11px] text-slate-700">datasource_group_name</code>
        为准；主文件的
        <code class="mx-1 font-mono text-[11px] text-slate-700">objects[].ref</code>
        引用对象文件，可一次多选主文件与全部对象文件。
      </div>

      <div class="mb-2 flex flex-wrap items-center gap-2">
        <label
          class="flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-slate-200 bg-white px-3 text-xs text-slate-600 transition-colors hover:bg-slate-50"
          :class="{ 'pointer-events-none opacity-50': previewing || applying }"
        >
          <i class="fa-solid fa-file-import text-[10px]"></i>
          选择 YAML（可多选）
          <input
            type="file"
            accept=".yaml,.yml"
            multiple
            class="hidden"
            data-testid="ontology-modeling-file"
            @change="handleFileChange"
          />
        </label>
        <span class="min-w-0 flex-1 truncate text-xs text-slate-400">
          {{ sourceName || '支持 .yaml / .yml，单文件最大 2MB；也可直接粘贴主文件正文' }}
        </span>
        <el-tag v-if="files.length" size="small" effect="plain" type="info">
          {{ files.length }} 个对象文件
        </el-tag>
        <el-button
          v-if="content"
          size="small"
          :disabled="previewing || applying"
          @click="clearContent"
        >
          清空
        </el-button>
        <el-button
          type="primary"
          size="small"
          :loading="previewing"
          :disabled="applying || !content.trim()"
          data-testid="ontology-modeling-preview"
          @click="handlePreview"
        >
          预览校验
        </el-button>
      </div>

      <textarea
        v-model="content"
        data-testid="ontology-modeling-content"
        class="h-56 w-full resize-y rounded-md border border-slate-200 bg-slate-50/50 p-3 font-mono text-xs leading-5 text-slate-700 outline-none focus:border-blue-400 focus:bg-white"
        placeholder="format: chatdata.ontology-modeling"
        spellcheck="false"
      ></textarea>

      <div v-if="contentDirty" class="mt-2">
        <el-alert
          title="文件内容已变化，请重新预览后再导入"
          type="warning"
          :closable="false"
          show-icon
        />
      </div>

      <template v-if="preview">
        <div class="mt-4 rounded-lg border border-slate-200 bg-white p-4">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-sm font-medium text-slate-800">
              {{ preview.ontology.display_name || preview.ontology.ontology_name }}
            </span>
            <span class="font-mono text-[11px] text-slate-400">
              {{ preview.ontology.ontology_name }}
            </span>
            <el-tag v-if="previewState" :type="previewState.type" size="small" effect="plain">
              {{ previewState.label }}
            </el-tag>
            <span class="ml-auto font-mono text-[10px] text-slate-300">
              {{ preview.digest.slice(0, 12) }}
            </span>
          </div>

          <div class="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 text-xs text-slate-500 md:grid-cols-4">
            <div>
              数据源组
              <div class="mt-0.5 font-medium text-slate-700">
                {{ preview.scope.datasource_group_name }}
              </div>
            </div>
            <div>
              对象类型
              <div class="mt-0.5 font-medium text-slate-700">
                {{ preview.summary.object_count }} 个
              </div>
            </div>
            <div>
              关系类型
              <div class="mt-0.5 font-medium text-slate-700">
                {{ preview.summary.relation_count }} 条
              </div>
            </div>
            <div>
              物理来源
              <div class="mt-0.5 font-medium text-slate-700">
                {{ preview.summary.physical_source_count }} 个
              </div>
            </div>
          </div>

          <div class="mt-4 border-t border-slate-100 pt-3">
            <div class="mb-2 text-xs font-medium text-slate-600">对象类型</div>
            <div class="overflow-hidden rounded border border-slate-100">
              <table class="w-full table-fixed text-left text-xs">
                <thead class="bg-slate-50 text-[11px] text-slate-400">
                  <tr>
                    <th class="w-16 px-2 py-1.5 font-medium">动作</th>
                    <th class="px-2 py-1.5 font-medium">对象类型</th>
                    <th class="px-2 py-1.5 font-medium">物理来源</th>
                    <th class="w-20 px-2 py-1.5 text-right font-medium">属性</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="item in preview.objects"
                    :key="item.object_type_name"
                    class="border-t border-slate-100"
                  >
                    <td class="px-2 py-1.5">
                      <el-tag size="small" effect="plain">{{ actionText(item.action) }}</el-tag>
                    </td>
                    <td class="min-w-0 px-2 py-1.5">
                      <div class="truncate font-mono text-slate-700">
                        {{ item.object_type_name }}
                      </div>
                      <div class="truncate text-[11px] text-slate-400">
                        {{ item.display_name }}
                      </div>
                    </td>
                    <td class="min-w-0 px-2 py-1.5">
                      <div class="truncate font-mono text-[11px] text-slate-500">
                        {{ item.physical_source.database }}.{{ item.physical_source.table }}
                      </div>
                      <div class="truncate font-mono text-[10px] text-slate-400">
                        {{ item.physical_table || '未匹配物理表或 View' }}
                        <span v-if="item.source_kind">
                          · {{ item.source_kind === 'view' ? 'View' : '物理表' }}
                        </span>
                      </div>
                    </td>
                    <td class="px-2 py-1.5 text-right text-slate-500">
                      {{ item.property_count }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <div v-if="preview.relations.length" class="mt-3 border-t border-slate-100 pt-3">
            <div class="mb-2 text-xs font-medium text-slate-600">关系类型</div>
            <div class="flex flex-col gap-1">
              <div
                v-for="item in preview.relations"
                :key="item.relation_type_name"
                class="flex items-center gap-2 rounded border border-slate-100 bg-slate-50/60 px-2 py-1.5 text-xs"
              >
                <el-tag size="small" effect="plain">{{ actionText(item.action) }}</el-tag>
                <span class="font-mono text-slate-700">{{ item.relation_type_name }}</span>
                <span class="min-w-0 truncate text-[11px] text-slate-400">
                  {{ item.from_object_type_name }} → {{ item.to_object_type_name }}
                </span>
              </div>
            </div>
          </div>
        </div>

        <div v-if="preview.blocking_issues.length" class="mt-3">
          <el-alert
            :title="`${preview.blocking_issues.length} 个阻断问题`"
            type="error"
            :closable="false"
            show-icon
          />
          <div class="mt-1 overflow-hidden rounded border border-red-100">
            <div
              v-for="issue in preview.blocking_issues"
              :key="`${issue.code}:${issue.subject}:${issue.message}`"
              class="border-b border-red-50 px-3 py-2 text-xs text-red-700 last:border-b-0"
            >
              <span class="mr-2 font-mono text-[10px] text-red-400">{{ issue.code }}</span>
              {{ issue.message }}
            </div>
          </div>
        </div>

        <div v-if="preview.warnings.length" class="mt-3">
          <el-alert
            :title="`${preview.warnings.length} 个警告`"
            type="warning"
            :closable="false"
            show-icon
          />
          <div class="mt-1 overflow-hidden rounded border border-amber-100">
            <div
              v-for="issue in preview.warnings"
              :key="`${issue.code}:${issue.subject}:${issue.message}`"
              class="border-b border-amber-50 px-3 py-2 text-xs text-amber-700 last:border-b-0"
            >
              <span class="mr-2 font-mono text-[10px] text-amber-400">{{ issue.code }}</span>
              {{ issue.message }}
            </div>
          </div>
        </div>
      </template>
    </div>

    <template #footer>
      <el-button :disabled="applying" @click="visible = false">取消</el-button>
      <el-button
        type="primary"
        :loading="applying"
        :disabled="!canApply || previewing"
        data-testid="ontology-modeling-apply"
        @click="handleApply"
      >
        确认导入
      </el-button>
    </template>
  </el-dialog>
</template>
