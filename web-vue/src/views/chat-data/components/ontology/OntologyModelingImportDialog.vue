<script setup lang="ts">
/**
 * 物理源本体建模文件导入（zip bundle）。
 * 压缩包内需恰好一个建模主文件（format: chatdata.ontology-modeling）与全部对象文件
 * （format: chatdata.ontology-object）；格式校验全部在服务端完成，前端只做体积与后缀拦截。
 */
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  applyAdminOntologyModelingZip,
  previewAdminOntologyModelingZip,
  type OntologyModelingApplyResult,
  type OntologyModelingPreviewResult,
} from '../../api'

const visible = defineModel<boolean>('visible', { default: false })

const emit = defineEmits<{
  imported: [result: OntologyModelingApplyResult]
}>()

/** 与后端 MAX_ARCHIVE_BYTES 保持一致：超过 20MB 直接在前端拦下。 */
const MAX_ZIP_BYTES = 20 * 1024 * 1024

const zipFile = ref<File | null>(null)
const previewing = ref(false)
const applying = ref(false)
const preview = ref<OntologyModelingPreviewResult | null>(null)

/** 预览只对当前压缩包有效：换包即清空预览，因此这里无需再比对签名。 */
const canApply = computed(() => Boolean(preview.value?.can_apply && preview.value.digest))
/** 导入模式按本体整体决定：本体不存在整包新建，已存在整包覆盖更新。 */
const bundleModeLabel = computed(() =>
  preview.value?.ontology.action === 'update' ? '整包覆盖更新' : '整包新建',
)
const applyConfirmText = computed(() => {
  const current = preview.value
  if (!current) return ''
  const summary = `将${bundleModeLabel.value}本体「${current.ontology.display_name || current.ontology.ontology_name}」：`
    + `${current.summary.object_count} 个对象类型、${current.summary.relation_count} 条关系。`
  const unbound = current.scope.bound ? '' : '本次未声明数据源组，导入后需在对象编辑中绑定数据源。'
  return `${summary}${unbound}确认继续？`
})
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
  zipFile.value = null
  previewing.value = false
  applying.value = false
  preview.value = null
}

watch(visible, value => {
  if (value) {
    resetState()
  }
})

const clearPreview = () => {
  preview.value = null
}

const handleFileChange = (event: Event) => {
  const input = event.target as HTMLInputElement
  const picked = input.files?.[0] || null
  input.value = ''
  if (!picked) return
  if (!/\.zip$/i.test(picked.name)) {
    ElMessage.warning('只支持 .zip 压缩包')
    return
  }
  if (picked.size > MAX_ZIP_BYTES) {
    ElMessage.warning('压缩包不能超过 20MB')
    return
  }
  zipFile.value = picked
  clearPreview()
}

const clearZip = () => {
  zipFile.value = null
  clearPreview()
}

const handlePreview = async () => {
  const file = zipFile.value
  if (!file) {
    ElMessage.warning('请先选择建模 .zip 压缩包')
    return
  }
  previewing.value = true
  try {
    const res = await previewAdminOntologyModelingZip(file)
    if (res.status !== 'success' || !res.data) {
      ElMessage.error(res.msg || '建模文件预览失败')
      return
    }
    preview.value = res.data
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
  const file = zipFile.value
  const current = preview.value
  if (!file || !current || !canApply.value) return
  try {
    await ElMessageBox.confirm(
      applyConfirmText.value,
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
    const res = await applyAdminOntologyModelingZip(file, current.digest)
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
        只需上传一个建模 zip：包内需包含一个主文件（
        <code class="mx-1 font-mono text-[11px] text-slate-700">format: chatdata.ontology-modeling</code>
        ）与全部对象文件（
        <code class="mx-1 font-mono text-[11px] text-slate-700">format: chatdata.ontology-object</code>
        ）；无法识别的文件会被拒绝。
      </div>

      <div class="mb-2 flex flex-wrap items-center gap-2">
        <label
          class="flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-slate-200 bg-white px-3 text-xs text-slate-600 transition-colors hover:bg-slate-50"
          :class="{ 'pointer-events-none opacity-50': previewing || applying }"
        >
          <i class="fa-solid fa-file-zipper text-[10px]"></i>
          选择 ZIP 压缩包
          <input
            type="file"
            accept=".zip,application/zip"
            class="hidden"
            data-testid="ontology-modeling-file"
            @change="handleFileChange"
          />
        </label>
        <span class="min-w-0 flex-1 truncate text-xs text-slate-400">
          {{ zipFile ? zipFile.name : '支持 .zip，最大 20MB' }}
        </span>
        <el-tag v-if="zipFile" size="small" effect="plain" type="info">
          {{ Math.max(1, Math.round(zipFile.size / 1024)) }} KB
        </el-tag>
        <el-button
          v-if="zipFile"
          size="small"
          :disabled="previewing || applying"
          @click="clearZip"
        >
          清空
        </el-button>
        <el-button
          type="primary"
          size="small"
          :loading="previewing"
          :disabled="applying || !zipFile"
          data-testid="ontology-modeling-preview"
          @click="handlePreview"
        >
          预览校验
        </el-button>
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
            <el-tag
              size="small"
              effect="plain"
              :type="preview.ontology.action === 'update' ? 'warning' : 'success'"
            >
              {{ bundleModeLabel }}
            </el-tag>
            <span class="ml-auto font-mono text-[10px] text-slate-300">
              {{ preview.digest.slice(0, 12) }}
            </span>
          </div>

          <div class="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 text-xs text-slate-500 md:grid-cols-4">
            <div>
              数据源组
              <div v-if="preview.scope.datasource_group_name" class="mt-0.5 font-medium text-slate-700">
                {{ preview.scope.datasource_group_name }}
              </div>
              <div v-else class="mt-0.5 font-medium text-amber-600">
                未绑定（导入后可在对象编辑中绑定）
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
                        {{ item.physical_source
                          ? `${item.physical_source.database}.${item.physical_source.table}`
                          : '未声明 physical_source' }}
                      </div>
                      <div
                        v-if="item.binding_status === 'bound'"
                        class="truncate font-mono text-[10px] text-slate-400"
                      >
                        {{ item.physical_table }}
                        <span v-if="item.source_kind">
                          · {{ item.source_kind === 'view' ? 'View' : '物理表' }}
                        </span>
                      </div>
                      <div
                        v-else-if="item.binding_status === 'unresolved'"
                        class="truncate font-mono text-[10px] text-red-400"
                      >
                        未匹配物理表或 View
                      </div>
                      <div v-else class="truncate font-mono text-[10px] text-amber-500">
                        导入后可在对象编辑中绑定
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
