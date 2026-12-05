<script setup lang="ts">
/**
 * 后台管理 · 智能体人工评测。
 * 业务人员维护评测集，测试人员在实际智能体中测试后填写任务描述、环境说明和测试结果。
 */
import { computed, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import AdminPanelToolbar from './AdminPanelToolbar.vue'
import {
  createAgentEvaluationRun,
  deleteAgentEvaluationCaseSet,
  deleteAgentEvaluationRun,
  getAgentEvaluationCaseSet,
  getAgentEvaluationRun,
  listAgentEvaluationCaseSets,
  listAgentEvaluationRuns,
  saveAgentEvaluationCaseSet,
  saveAgentEvaluationRun,
  updateAgentEvaluationTaskStatus
} from '../api'
import type { AgentEvaluationCaseSet, AgentEvaluationRun, AgentEvaluationTaskStatus } from '../api'

type PanelTab = 'caseSets' | 'runs'

const TASK_STATUS_META: Record<AgentEvaluationTaskStatus, { label: string; tagType: 'info' | 'warning' | 'success' }> = {
  not_started: { label: '未开始', tagType: 'info' },
  in_progress: { label: '进行中', tagType: 'warning' },
  completed: { label: '已完成', tagType: 'success' }
}

const TASK_STATUS_OPTIONS = Object.entries(TASK_STATUS_META).map(([value, meta]) => ({
  value: value as AgentEvaluationTaskStatus,
  label: meta.label
}))

const getTaskStatusMeta = (status?: AgentEvaluationTaskStatus) =>
  TASK_STATUS_META[status || 'not_started'] || TASK_STATUS_META.not_started

const DEFAULT_MARKDOWN = `# 本体智能问数基准测试
case1:
问题: 财付通现在有多少笔订单？
答案: 5000 笔

case2:
问题: 财付通的订单总金额是多少？
答案: 11,470,653.63
`

const activeTab = ref<PanelTab>('caseSets')
const hasLoaded = ref(false)

const caseSets = ref<AgentEvaluationCaseSet[]>([])
const caseSetsLoading = ref(false)
const caseEditorVisible = ref(false)
const caseEditorSaving = ref(false)
const editingCaseSetId = ref('')
const caseSetName = ref('')
const caseMarkdown = ref(DEFAULT_MARKDOWN)

const runs = ref<AgentEvaluationRun[]>([])
const runsLoading = ref(false)
const runsTotal = ref(0)
const runsPage = ref(1)
const runsPageSize = ref(20)
const runCaseSetFilter = ref('')

const createRunVisible = ref(false)
const creatingRun = ref(false)
const createRunCaseSetId = ref('')
const createRunTaskDescription = ref('')

const runDialogVisible = ref(false)
const runSaving = ref(false)
const taskStatusUpdatingId = ref('')
const currentRun = ref<AgentEvaluationRun | null>(null)
const editableTaskDescription = ref('')
const editableEnvDescription = ref('')
const editableTaskStatus = ref<AgentEvaluationTaskStatus>('not_started')
const editableTaskResult = ref('')

const caseSetNameMap = computed(() => {
  const map = new Map<string, string>()
  for (const item of caseSets.value) map.set(item.case_set_id, item.case_set_name)
  return map
})

const loadCaseSets = async () => {
  caseSetsLoading.value = true
  try {
    const res = await listAgentEvaluationCaseSets()
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '获取评测集失败')
      return
    }
    caseSets.value = res.data.case_sets || []
  } catch (err) {
    console.error('获取智能体评测集失败:', err)
    ElMessage.error('获取评测集失败，请稍后重试')
  } finally {
    caseSetsLoading.value = false
  }
}

const loadRuns = async () => {
  runsLoading.value = true
  try {
    const res = await listAgentEvaluationRuns({
      case_set_id: runCaseSetFilter.value || undefined,
      page: runsPage.value,
      page_size: runsPageSize.value
    })
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '获取测试记录失败')
      return
    }
    runs.value = res.data.runs || []
    runsTotal.value = res.data.total || 0
  } catch (err) {
    console.error('获取智能体测试记录失败:', err)
    ElMessage.error('获取测试记录失败，请稍后重试')
  } finally {
    runsLoading.value = false
  }
}

const ensureLoaded = async () => {
  if (hasLoaded.value) return
  await Promise.all([loadCaseSets(), loadRuns()])
  hasLoaded.value = true
}

const switchTab = async (tab: string | number) => {
  activeTab.value = tab as PanelTab
  if (tab === 'caseSets') {
    await loadCaseSets()
  } else {
    await Promise.all([loadCaseSets(), loadRuns()])
  }
}

const openNewCaseSet = () => {
  editingCaseSetId.value = ''
  caseSetName.value = ''
  caseMarkdown.value = DEFAULT_MARKDOWN
  caseEditorVisible.value = true
}

const openEditCaseSet = async (row: AgentEvaluationCaseSet) => {
  try {
    const res = await getAgentEvaluationCaseSet(row.case_set_id)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '获取评测集详情失败')
      return
    }
    editingCaseSetId.value = res.data.case_set_id
    caseSetName.value = res.data.case_set_name
    caseMarkdown.value = res.data.case_markdown || ''
    caseEditorVisible.value = true
  } catch (err) {
    console.error('获取评测集详情失败:', err)
    ElMessage.error('获取评测集详情失败，请稍后重试')
  }
}

const saveCaseSet = async () => {
  if (!caseSetName.value.trim() || !caseMarkdown.value.trim()) {
    ElMessage.warning('请填写评测集名称和 Markdown')
    return
  }
  caseEditorSaving.value = true
  try {
    const res = await saveAgentEvaluationCaseSet({
      case_set_id: editingCaseSetId.value || undefined,
      case_set_name: caseSetName.value.trim(),
      case_markdown: caseMarkdown.value
    })
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '保存评测集失败')
      return
    }
    editingCaseSetId.value = res.data.case_set_id
    ElMessage.success('评测集已保存')
    caseEditorVisible.value = false
    await loadCaseSets()
  } catch (err) {
    console.error('保存智能体评测集失败:', err)
    ElMessage.error('保存评测集失败，请稍后重试')
  } finally {
    caseEditorSaving.value = false
  }
}

const removeCaseSet = async (row: AgentEvaluationCaseSet) => {
  try {
    await ElMessageBox.confirm(
      `确定删除评测集“${row.case_set_name}”？已有测试记录不会被删除。`,
      '删除评测集',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  try {
    const res = await deleteAgentEvaluationCaseSet(row.case_set_id)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '删除评测集失败')
      return
    }
    ElMessage.success('评测集已删除')
    await loadCaseSets()
  } catch (err) {
    console.error('删除智能体评测集失败:', err)
    ElMessage.error('删除评测集失败，请稍后重试')
  }
}

const openCreateRun = () => {
  if (!caseSets.value.length) {
    ElMessage.warning('请先创建评测集')
    return
  }
  createRunCaseSetId.value = runCaseSetFilter.value || caseSets.value[0]?.case_set_id || ''
  createRunTaskDescription.value = ''
  createRunVisible.value = true
}

const createRun = async () => {
  if (!createRunCaseSetId.value) {
    ElMessage.warning('请选择评测集')
    return
  }
  if (!createRunTaskDescription.value.trim()) {
    ElMessage.warning('请填写任务描述')
    return
  }
  creatingRun.value = true
  try {
    const res = await createAgentEvaluationRun({
      case_set_id: createRunCaseSetId.value,
      task_description: createRunTaskDescription.value.trim()
    })
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '创建测试记录失败')
      return
    }
    createRunVisible.value = false
    activeTab.value = 'runs'
    await loadRuns()
    await openRun(res.data.run_id)
  } catch (err) {
    console.error('创建智能体测试记录失败:', err)
    ElMessage.error('创建测试记录失败，请稍后重试')
  } finally {
    creatingRun.value = false
  }
}

const openRun = async (runId: string) => {
  try {
    const res = await getAgentEvaluationRun(runId)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '获取测试记录失败')
      return
    }
    currentRun.value = res.data
    editableTaskDescription.value = res.data.task_description
    editableEnvDescription.value = res.data.env_description
    editableTaskStatus.value = res.data.task_status || 'not_started'
    editableTaskResult.value = res.data.task_result
    runDialogVisible.value = true
  } catch (err) {
    console.error('获取智能体测试记录失败:', err)
    ElMessage.error('获取测试记录失败，请稍后重试')
  }
}

const isAgentEvaluationTaskStatus = (value: unknown): value is AgentEvaluationTaskStatus =>
  typeof value === 'string' && value in TASK_STATUS_META

const handleTaskStatusChange = async (row: AgentEvaluationRun, command: string | number | object) => {
  if (!isAgentEvaluationTaskStatus(command) || command === row.task_status || taskStatusUpdatingId.value) return
  taskStatusUpdatingId.value = row.run_id
  try {
    const res = await updateAgentEvaluationTaskStatus(row.run_id, command)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '更新任务状态失败')
      return
    }
    const index = runs.value.findIndex(item => item.run_id === row.run_id)
    if (index >= 0) runs.value[index] = res.data
    if (currentRun.value?.run_id === row.run_id) currentRun.value = res.data
    ElMessage.success('任务状态已更新')
  } catch (err) {
    console.error('更新智能体任务状态失败:', err)
    ElMessage.error('更新任务状态失败，请稍后重试')
  } finally {
    taskStatusUpdatingId.value = ''
  }
}

const saveRun = async () => {
  if (!currentRun.value) return
  if (!editableTaskDescription.value.trim()) {
    ElMessage.warning('请填写任务描述')
    return
  }
  if (!editableEnvDescription.value.trim()) {
    ElMessage.warning('请填写环境说明')
    return
  }
  runSaving.value = true
  try {
    const res = await saveAgentEvaluationRun(currentRun.value.run_id, {
      task_description: editableTaskDescription.value.trim(),
      env_description: editableEnvDescription.value.trim(),
      task_status: editableTaskStatus.value,
      task_result: editableTaskResult.value.trim()
    })
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '保存测试记录失败')
      return
    }
    currentRun.value = res.data
    editableTaskDescription.value = res.data.task_description
    editableEnvDescription.value = res.data.env_description
    editableTaskStatus.value = res.data.task_status || 'not_started'
    editableTaskResult.value = res.data.task_result
    ElMessage.success('测试记录已保存')
    runDialogVisible.value = false
    await loadRuns()
  } catch (err) {
    console.error('保存智能体测试记录失败:', err)
    ElMessage.error('保存测试记录失败，请稍后重试')
  } finally {
    runSaving.value = false
  }
}

const removeRun = async (row: AgentEvaluationRun) => {
  try {
    await ElMessageBox.confirm('确定删除这条测试记录？', '删除测试记录', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消'
    })
  } catch {
    return
  }
  try {
    const res = await deleteAgentEvaluationRun(row.run_id)
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '删除测试记录失败')
      return
    }
    ElMessage.success('测试记录已删除')
    await loadRuns()
  } catch (err) {
    console.error('删除智能体测试记录失败:', err)
    ElMessage.error('删除测试记录失败，请稍后重试')
  }
}

const handleRunsPageChange = async (page: number) => {
  runsPage.value = page
  await loadRuns()
}

const handleRunsSizeChange = async (size: number) => {
  runsPageSize.value = size
  runsPage.value = 1
  await loadRuns()
}

const handleRunFilterChange = async () => {
  runsPage.value = 1
  await loadRuns()
}

defineExpose({ ensureLoaded })
</script>

<template>
  <div class="flex h-full min-h-0 flex-col overflow-hidden">
    <el-tabs v-model="activeTab" class="evaluation-tabs shrink-0 px-4" @tab-change="switchTab">
      <el-tab-pane label="评测集" name="caseSets" />
      <el-tab-pane label="测试记录" name="runs" />
    </el-tabs>

    <template v-if="activeTab === 'caseSets'">
      <AdminPanelToolbar>
        <el-button size="small" :loading="caseSetsLoading" @click="loadCaseSets">
          <i class="fa-solid fa-rotate-right mr-1 text-[10px]"></i>刷新
        </el-button>
        <template #actions>
          <el-button type="primary" size="small" @click="openNewCaseSet">
            <i class="fa-solid fa-plus mr-1 text-[10px]"></i>新建评测集
          </el-button>
        </template>
      </AdminPanelToolbar>

      <div class="min-h-0 flex-1 px-4 pb-4">
        <el-table :data="caseSets" v-loading="caseSetsLoading" size="small" height="100%" empty-text="暂无评测集">
          <el-table-column prop="case_set_name" label="评测集" min-width="260" show-overflow-tooltip />
          <el-table-column label="创建人" width="130" show-overflow-tooltip>
            <template #default="{ row }">{{ row.create_by_name || row.create_by || '-' }}</template>
          </el-table-column>
          <el-table-column label="更新人" width="130" show-overflow-tooltip>
            <template #default="{ row }">{{ row.update_by_name || row.update_by || '-' }}</template>
          </el-table-column>
          <el-table-column prop="update_time" label="更新时间" width="170" />
          <el-table-column label="操作" width="170" fixed="right">
            <template #default="{ row }">
              <el-button link size="small" @click="openEditCaseSet(row)">
                <i class="fa-solid fa-pen mr-1 text-[10px]"></i>编辑
              </el-button>
              <el-button link type="danger" size="small" @click="removeCaseSet(row)">
                <i class="fa-solid fa-trash mr-1 text-[10px]"></i>删除
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </template>

    <template v-else>
      <AdminPanelToolbar>
        <el-select
          v-model="runCaseSetFilter"
          size="small"
          clearable
          placeholder="全部评测集"
          class="!w-56"
          @change="handleRunFilterChange"
        >
          <el-option
            v-for="item in caseSets"
            :key="item.case_set_id"
            :label="item.case_set_name"
            :value="item.case_set_id"
          />
        </el-select>
        <el-button size="small" :loading="runsLoading" @click="loadRuns">
          <i class="fa-solid fa-rotate-right mr-1 text-[10px]"></i>刷新
        </el-button>
        <template #actions>
          <el-button type="primary" size="small" @click="openCreateRun">
            <i class="fa-solid fa-plus mr-1 text-[10px]"></i>新建任务
          </el-button>
        </template>
      </AdminPanelToolbar>

      <div class="flex min-h-0 flex-1 flex-col px-4 pb-4">
        <div class="min-h-0 flex-1">
          <el-table :data="runs" v-loading="runsLoading" size="small" height="100%" empty-text="暂无测试记录">
            <el-table-column label="评测集" min-width="180" show-overflow-tooltip>
              <template #default="{ row }">{{ caseSetNameMap.get(row.case_set_id) || row.case_set_id }}</template>
            </el-table-column>
            <el-table-column label="任务描述" min-width="240" show-overflow-tooltip>
              <template #default="{ row }">{{ row.task_description || '-' }}</template>
            </el-table-column>
            <el-table-column label="状态" width="100">
              <template #default="{ row }">
                <el-dropdown
                  trigger="click"
                  :disabled="taskStatusUpdatingId === row.run_id"
                  @command="handleTaskStatusChange(row, $event)"
                >
                  <el-tag
                    size="small"
                    effect="plain"
                    tabindex="0"
                    class="cursor-pointer select-none"
                    :type="getTaskStatusMeta(row.task_status).tagType"
                  >
                    {{ getTaskStatusMeta(row.task_status).label }}
                    <i
                      :class="taskStatusUpdatingId === row.run_id ? 'fa-solid fa-spinner fa-spin' : 'fa-solid fa-chevron-down'"
                      class="ml-1 text-[8px]"
                    ></i>
                  </el-tag>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item
                        v-for="item in TASK_STATUS_OPTIONS"
                        :key="item.value"
                        :command="item.value"
                        :disabled="row.task_status === item.value"
                      >
                        {{ item.label }}
                      </el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </template>
            </el-table-column>
            <el-table-column label="创建人" width="120" show-overflow-tooltip>
              <template #default="{ row }">{{ row.create_by_name || row.create_by || '-' }}</template>
            </el-table-column>
            <el-table-column label="更新人" width="120" show-overflow-tooltip>
              <template #default="{ row }">{{ row.update_by_name || row.update_by || '-' }}</template>
            </el-table-column>
            <el-table-column prop="update_time" label="更新时间" width="170" />
            <el-table-column label="操作" width="150" fixed="right">
              <template #default="{ row }">
                <el-button link size="small" @click="openRun(row.run_id)">
                  <i class="fa-solid fa-pen-to-square mr-1 text-[10px]"></i>填写记录
                </el-button>
                <el-button link type="danger" size="small" @click="removeRun(row)">
                  <i class="fa-solid fa-trash text-[10px]"></i>
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
        <div class="flex shrink-0 justify-end pt-2">
          <el-pagination
            v-model:current-page="runsPage"
            :page-size="runsPageSize"
            :page-sizes="[10, 20, 50, 100]"
            :total="runsTotal"
            layout="total, sizes, prev, pager, next"
            size="small"
            background
            @current-change="handleRunsPageChange"
            @size-change="handleRunsSizeChange"
          />
        </div>
      </div>
    </template>

    <el-dialog
      v-model="caseEditorVisible"
      width="min(920px, 94vw)"
      :title="editingCaseSetId ? '编辑评测集' : '新建评测集'"
      append-to-body
    >
      <div class="space-y-3">
        <el-input v-model="caseSetName" maxlength="128" show-word-limit placeholder="评测集名称" />
        <el-input
          v-model="caseMarkdown"
          type="textarea"
          :rows="18"
          resize="vertical"
          placeholder="# 评测集&#10;case1:&#10;问题: 问题内容&#10;答案: 标准答案"
        />
      </div>
      <template #footer>
        <el-button @click="caseEditorVisible = false">关闭</el-button>
        <el-button type="primary" :loading="caseEditorSaving" @click="saveCaseSet">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="createRunVisible" width="min(920px, 94vw)" title="新建任务" append-to-body>
      <el-form label-width="120px" label-position="left">
        <el-form-item label="选择评测集" required>
          <el-select v-model="createRunCaseSetId" class="w-full" placeholder="请选择评测集" filterable>
            <el-option
              v-for="item in caseSets"
              :key="item.case_set_id"
              :label="item.case_set_name"
              :value="item.case_set_id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="任务描述" required>
          <el-input
            v-model="createRunTaskDescription"
            type="textarea"
            :rows="5"
            maxlength="128"
            show-word-limit
            placeholder="说明本次测试是为了验证什么问题或功能"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createRunVisible = false">取消</el-button>
        <el-button type="primary" :loading="creatingRun" @click="createRun">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="runDialogVisible"
      width="min(920px, 94vw)"
      append-to-body
      destroy-on-close
    >
      <template #header>
        <span class="truncate text-base font-medium text-slate-800">
          {{ currentRun ? (caseSetNameMap.get(currentRun.case_set_id) || currentRun.case_set_id) : '测试记录' }}
        </span>
      </template>

      <div class="space-y-4">
        <div>
          <div class="mb-1 text-xs text-slate-500">任务状态</div>
          <el-radio-group v-model="editableTaskStatus" size="small">
            <el-radio-button v-for="item in TASK_STATUS_OPTIONS" :key="item.value" :value="item.value">
              {{ item.label }}
            </el-radio-button>
          </el-radio-group>
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">任务描述</div>
          <el-input
            v-model="editableTaskDescription"
            type="textarea"
            :rows="2"
            maxlength="128"
            show-word-limit
            placeholder="说明本次测试是为了验证什么问题或功能"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">环境说明</div>
          <el-input
            v-model="editableEnvDescription"
            type="textarea"
            :rows="3"
            maxlength="1000"
            show-word-limit
            placeholder="填写模型、版本、数据源和部署环境"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">测试结果</div>
          <el-input
            v-model="editableTaskResult"
            type="textarea"
            :rows="14"
            resize="vertical"
            maxlength="2000000"
            placeholder="填写本次人工测试结果"
          />
        </div>
      </div>

      <template #footer>
        <el-button @click="runDialogVisible = false">关闭</el-button>
        <el-button type="primary" :loading="runSaving" @click="saveRun">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.evaluation-tabs :deep(.el-tabs__header) {
  margin-bottom: 0;
}
</style>
