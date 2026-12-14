<script setup lang="ts">
/**
 * 项目创建 / 配置编辑弹窗。
 *
 * 创建时先选项目来源：导入目录（内容由用户维护）或绑定业务端口声明的来源
 * （创建即物化该来源的资产）。来源创建后不可更换；项目文件统一在项目详情右侧维护。
 */
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { createProject, getAdminPlugins, getAdminProjectSourceSpecs, updateProject } from '../api'
import type { ChatDataProject, ChatDataProjectSourceSpec } from '../types/project'

type EditorMode = 'create-project' | 'edit-project'

/** 来源选择器里的「导入目录」固定项；其余选项来自端口声明的来源。 */
const DIRECTORY_SOURCE = 'directory'

interface EditorForm {
  project_name: string
  description: string
  plugin_names: string[]
  /** DIRECTORY_SOURCE 或某个来源的 binding_key。 */
  source: string
  binding_value: string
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
const sourceSpecs = ref<ChatDataProjectSourceSpec[]>([])

const form = reactive<EditorForm>({
  project_name: '',
  description: '',
  plugin_names: [],
  source: DIRECTORY_SOURCE,
  binding_value: ''
})

const isCreateProject = computed(() => mode.value === 'create-project')
const dialogTitle = computed(() => (isCreateProject.value ? '新建项目' : '编辑项目'))

const sourceOptions = computed(() => [
  { value: DIRECTORY_SOURCE, label: '导入目录' },
  ...sourceSpecs.value.map(spec => ({ value: spec.binding_key, label: spec.label }))
])

const currentSpec = computed(
  () => sourceSpecs.value.find(spec => spec.binding_key === form.source) || null
)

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

const resetForm = () => {
  form.project_name = ''
  form.description = ''
  form.plugin_names = []
  form.source = DIRECTORY_SOURCE
  form.binding_value = ''
}

const loadOptions = async () => {
  if (loadingOptions.value) return
  loadingOptions.value = true
  try {
    const [pluginRes, specRes] = await Promise.all([
      getAdminPlugins({ limit: 200, offset: 0 }),
      getAdminProjectSourceSpecs()
    ])
    if (pluginRes.status === 'success') {
      plugins.value = (pluginRes.data.plugins || []).map(item => ({
        name: item.name,
        display_name: item.display_name || item.name,
        enabled: item.enabled
      }))
    }
    if (specRes.status === 'success') {
      sourceSpecs.value = specRes.data || []
    }
  } catch (err) {
    console.error('加载项目可选配置失败:', err)
  } finally {
    loadingOptions.value = false
  }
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
  form.plugin_names = [...(project.plugin_names || [])]
  const bindingKey = Object.keys(project.bindings || {})[0] || ''
  form.source = bindingKey || DIRECTORY_SOURCE
  form.binding_value = (bindingKey && project.bindings[bindingKey]) || ''
  visible.value = true
  void loadOptions()
}

const submit = async () => {
  if (isCreateProject.value && !form.project_name.trim()) {
    ElMessage.warning('请填写项目名称')
    return
  }
  if (!isCreateProject.value && !projectId.value) {
    ElMessage.warning('项目标识缺失')
    return
  }
  const bindSource = isCreateProject.value && form.source !== DIRECTORY_SOURCE
  if (bindSource && !form.binding_value) {
    ElMessage.warning('请选择要导入的来源')
    return
  }
  saving.value = true
  try {
    const payload = {
      project_name: form.project_name.trim(),
      description: form.description.trim(),
      plugin_names: form.plugin_names,
      ...(bindSource ? { bindings: { [form.source]: form.binding_value } } : {})
    }
    const res = isCreateProject.value
      ? await createProject(payload)
      : await updateProject(projectId.value, payload)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || (isCreateProject.value ? '创建项目失败' : '保存项目配置失败'))
      return
    }
    visible.value = false
    ElMessage.success(isCreateProject.value ? '项目已创建' : '项目配置已保存')
    emit('saved', res.data.project_id, isCreateProject.value)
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
    :width="'min(760px, 96vw)'"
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

    <section class="rounded-md border border-slate-200 bg-slate-50/40 px-3 py-2.5">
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
          <div class="mt-1 text-[10px] text-slate-400">目录名在创建/首次导入后固定，改名只影响展示</div>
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
        <div class="mb-1 text-[11px] text-slate-500">项目来源</div>
        <el-radio-group v-model="form.source" size="small" :disabled="!isCreateProject">
          <el-radio v-for="item in sourceOptions" :key="item.value" :value="item.value">
            {{ item.label }}
          </el-radio>
        </el-radio-group>
        <div v-if="currentSpec" class="mt-2 flex items-center gap-2">
          <el-select
            v-model="form.binding_value"
            size="small"
            filterable
            :loading="loadingOptions"
            :disabled="!isCreateProject"
            :placeholder="`选择${currentSpec.label}`"
            class="!w-full"
          >
            <el-option
              v-for="item in currentSpec.candidates"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </div>
        <div class="mt-1 text-[11px] text-slate-400">
          {{
            currentSpec
              ? '创建时以来源名作为项目目录并物化资产，后续可手动刷新；一个来源只能创建一个项目，来源创建后不可更换。'
              : '项目内容由用户在详情右侧导入目录或上传文件；目录型项目不能再绑定来源。'
          }}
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
      <div v-if="isCreateProject && form.source === DIRECTORY_SOURCE" class="mt-2 text-[11px] text-slate-400">
        项目文件可在创建后于项目详情右侧导入目录或上传文件。
      </div>
    </section>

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
