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
import type {
  AgentEvaluationCase,
  AgentEvaluationCaseSet,
  AgentEvaluationRun,
  AgentEvaluationRunResult,
  AgentEvaluationTaskStatus
} from '../api'

type PanelTab = 'caseSets' | 'runs'

interface EditableCase {
  uid: number
  case_no: string
  question_text: string
  expected_answer: string
  remark_text: string
}

let caseRowUid = 0

const createEditableCase = (partial: Partial<EditableCase> = {}): EditableCase => ({
  uid: ++caseRowUid,
  case_no: partial.case_no || '',
  question_text: partial.question_text || '',
  expected_answer: partial.expected_answer || '',
  remark_text: partial.remark_text || ''
})

const activeTab = ref<PanelTab>('caseSets')
const hasLoaded = ref(false)

const caseSets = ref<AgentEvaluationCaseSet[]>([])
const caseSetsLoading = ref(false)
const caseEditorVisible = ref(false)
const caseEditorSaving = ref(false)
const editingCaseSetId = ref('')
const caseSetName = ref('')
const caseRows = ref<EditableCase[]>([])
const focusedCaseUid = ref<number | null>(null)
const focusedResultField = ref('')
const pasteDialogVisible = ref(false)
const pasteText = ref('')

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
const currentRun = ref<AgentEvaluationRun | null>(null)
const editableTaskDescription = ref('')
const editableEnvDescription = ref('')
const editableTaskResult = ref('')
const editableResults = ref<AgentEvaluationRunResult[]>([])
const editableTaskStatus = ref<AgentEvaluationTaskStatus>('not_started')

const TASK_STATUS_OPTIONS: Array<{ value: AgentEvaluationTaskStatus; label: string }> = [
  { value: 'not_started', label: '未开始' },
  { value: 'in_progress', label: '进行中' },
  { value: 'completed', label: '已完成' }
]

const calcAccuracy = (passed: number, tested: number) =>
  tested ? Math.round((passed / tested) * 1000) / 10 : null

const runSummary = computed(() => {
  const passed = editableResults.value.filter((item) => item.result_status === 'passed').length
  const failed = editableResults.value.filter((item) => item.result_status === 'failed').length
  const tested = passed + failed
  return {
    passed,
    failed,
    tested,
    total: editableResults.value.length,
    accuracy: calcAccuracy(passed, tested)
  }
})

const formatAccuracy = (row: AgentEvaluationRun) => {
  const tested = row.case_tested || 0
  const passed = row.case_passed || 0
  return `${calcAccuracy(passed, tested) ?? 0}%（${passed}/${tested}）`
}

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

const switchTab = (tab: string | number) => {
  // 首次进入由 ensureLoaded 统一加载两个页签数据；切换页签不重复请求
  activeTab.value = tab as PanelTab
}

const openNewCaseSet = () => {
  editingCaseSetId.value = ''
  caseSetName.value = ''
  caseRows.value = [createEditableCase()]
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
    caseRows.value = (res.data.cases || []).map((item) => createEditableCase(item))
    if (!caseRows.value.length) caseRows.value = [createEditableCase()]
    caseEditorVisible.value = true
  } catch (err) {
    console.error('获取评测集详情失败:', err)
    ElMessage.error('获取评测集详情失败，请稍后重试')
  }
}

const addCaseRow = () => {
  caseRows.value.push(createEditableCase())
}

const removeCaseRow = (index: number) => {
  caseRows.value.splice(index, 1)
}

const moveCaseRow = (index: number, offset: number) => {
  const target = index + offset
  const rows = caseRows.value
  if (target < 0 || target >= rows.length) return
  const current = rows[index]
  const neighbor = rows[target]
  if (!current || !neighbor) return
  rows[index] = neighbor
  rows[target] = current
}

const openPasteDialog = () => {
  pasteText.value = ''
  pasteDialogVisible.value = true
}

const parsePastedCases = (text: string): AgentEvaluationCase[] => {
  const lines = text.replace(/\r\n/g, '\n').split('\n').filter((line) => line.trim())
  if (!lines.length) return []
  const firstCells = (lines[0] ?? '').split('\t').map((cell) => cell.trim())
  const headerLabels = ['编号', '问题', '标准答案', '答案', '备注']
  const hasHeader = firstCells.some((cell) => headerLabels.includes(cell))
  return (hasHeader ? lines.slice(1) : lines)
    .map((line) => {
      const cells = line.split('\t').map((cell) => cell.trim())
      if (cells.length >= 4) {
        return {
          case_no: cells[0] ?? '',
          question_text: cells[1] ?? '',
          expected_answer: cells[2] ?? '',
          remark_text: cells[3] ?? ''
        }
      }
      if (cells.length === 3) {
        return {
          case_no: cells[0] ?? '',
          question_text: cells[1] ?? '',
          expected_answer: cells[2] ?? '',
          remark_text: ''
        }
      }
      return { case_no: '', question_text: cells[0] || '', expected_answer: cells[1] || '', remark_text: '' }
    })
    .filter((item) => item.question_text || item.expected_answer)
}

const applyPaste = () => {
  const pasted = parsePastedCases(pasteText.value)
  if (!pasted.length) {
    ElMessage.warning('没有解析到可追加的用例')
    return
  }
  caseRows.value.push(...pasted.map((item) => createEditableCase(item)))
  pasteDialogVisible.value = false
  ElMessage.success(`已追加 ${pasted.length} 条用例`)
}

const buildCasePayload = (): AgentEvaluationCase[] | null => {
  const declared = caseRows.value.map((row) => row.case_no.trim()).filter(Boolean)
  if (declared.length !== new Set(declared).size) {
    ElMessage.warning('用例编号重复，请检查后重试')
    return null
  }
  const used = new Set(declared)
  let counter = 0
  const payload: AgentEvaluationCase[] = []
  for (const row of caseRows.value) {
    const questionText = row.question_text.trim()
    const expectedAnswer = row.expected_answer.trim()
    if (!questionText || !expectedAnswer) {
      ElMessage.warning('每条用例的问题和标准答案都不能为空')
      return null
    }
    let caseNo = row.case_no.trim()
    if (!caseNo) {
      counter += 1
      while (used.has(`case${counter}`)) counter += 1
      caseNo = `case${counter}`
      used.add(caseNo)
    }
    payload.push({
      case_no: caseNo,
      question_text: questionText,
      expected_answer: expectedAnswer,
      remark_text: row.remark_text.trim(),
      sort_no: payload.length
    })
  }
  if (!payload.length) {
    ElMessage.warning('至少添加一条评测用例')
    return null
  }
  return payload
}

const saveCaseSet = async () => {
  if (!caseSetName.value.trim()) {
    ElMessage.warning('请填写评测集名称')
    return
  }
  const cases = buildCasePayload()
  if (!cases) return
  caseEditorSaving.value = true
  try {
    const res = await saveAgentEvaluationCaseSet({
      case_set_id: editingCaseSetId.value || undefined,
      case_set_name: caseSetName.value.trim(),
      cases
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
    editableResults.value = (res.data.results || []).map((item) => ({ ...item }))
    runDialogVisible.value = true
  } catch (err) {
    console.error('获取智能体测试记录失败:', err)
    ElMessage.error('获取测试记录失败，请稍后重试')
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
  for (const item of editableResults.value) {
    if (item.result_status !== 'not_run' && !item.actual_answer.trim()) {
      ElMessage.warning(`用例 ${item.case_no} 未填写实际结果`)
      return
    }
  }
  runSaving.value = true
  try {
    const res = await saveAgentEvaluationRun(currentRun.value.run_id, {
      task_description: editableTaskDescription.value.trim(),
      env_description: editableEnvDescription.value.trim(),
      task_status: editableTaskStatus.value,
      task_result: editableTaskResult.value.trim(),
      results: editableResults.value.map((item) => ({
        case_no: item.case_no,
        actual_answer: item.actual_answer.trim(),
        result_status: item.result_status,
        fail_reason: item.fail_reason.trim()
      }))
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
    editableResults.value = (res.data.results || []).map((item) => ({ ...item }))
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

const updateRunStatus = async (row: AgentEvaluationRun, next: AgentEvaluationTaskStatus) => {
  if (!next || next === row.task_status) return
  try {
    const res = await updateAgentEvaluationTaskStatus(row.run_id, { task_status: next })
    if (res.status !== 'success') {
      ElMessage.error(res.msg || '更新测试状态失败')
      return
    }
    row.task_status = res.data.task_status
    if (currentRun.value?.run_id === row.run_id) currentRun.value = res.data
    ElMessage.success('测试状态已更新')
  } catch (err: any) {
    // 业务错误已由 axios 拦截器弹出具体原因，这里只兜底未被拦截的错误
    console.error('更新智能体测试状态失败:', err)
    if (err?.message !== 'error') {
      ElMessage.error('更新测试状态失败，请稍后重试')
    }
  }
}

const handleStatusChange = (row: AgentEvaluationRun, value: unknown) => {
  void updateRunStatus(row, value as AgentEvaluationTaskStatus)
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
          <el-table-column label="用例数" width="90">
            <template #default="{ row }">{{ row.case_count ?? 0 }}</template>
          </el-table-column>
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
            <el-table-column label="状态" width="120">
              <template #default="{ row }">
                <el-select
                  :model-value="row.task_status || 'not_started'"
                  size="small"
                  @change="handleStatusChange(row, $event)"
                >
                  <el-option
                    v-for="item in TASK_STATUS_OPTIONS"
                    :key="item.value"
                    :label="item.label"
                    :value="item.value"
                  />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="准确率" width="150">
              <template #default="{ row }">
                <el-tag
                  v-if="row.case_tested"
                  size="small"
                  effect="plain"
                  :type="row.case_failed ? 'warning' : 'success'"
                >
                  {{ formatAccuracy(row) }}
                </el-tag>
                <span v-else class="text-xs text-slate-400">未测试</span>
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
      width="min(1180px, 96vw)"
      :title="editingCaseSetId ? '编辑评测集' : '新建评测集'"
      append-to-body
    >
      <div class="space-y-3">
        <el-input v-model="caseSetName" maxlength="128" show-word-limit placeholder="评测集名称" />
        <div class="flex items-center gap-2">
          <el-button size="small" @click="addCaseRow">
            <i class="fa-solid fa-plus mr-1 text-[10px]"></i>新增用例
          </el-button>
          <el-button size="small" @click="openPasteDialog">
            <i class="fa-solid fa-table-cells-large mr-1 text-[10px]"></i>从 Excel 粘贴
          </el-button>
          <span class="ml-auto text-xs text-gray-500">共 {{ caseRows.length }} 条</span>
        </div>
        <el-table
          :data="caseRows"
          row-key="uid"
          class="eval-edit-table"
          size="small"
          max-height="52vh"
          empty-text="暂无用例"
        >
          <el-table-column label="编号" width="120">
            <template #default="{ row }">
              <el-input v-model="row.case_no" size="small" placeholder="自动生成" />
            </template>
          </el-table-column>
          <el-table-column label="问题" min-width="280">
            <template #default="{ row }">
              <el-input
                v-model="row.question_text"
                type="textarea"
                :rows="1"
                :autosize="focusedCaseUid === row.uid ? { minRows: 1, maxRows: 8 } : false"
                size="small"
                placeholder="请输入问题"
                @focus="focusedCaseUid = row.uid"
                @blur="focusedCaseUid = null"
              />
            </template>
          </el-table-column>
          <el-table-column label="标准答案" min-width="280">
            <template #default="{ row }">
              <el-input
                v-model="row.expected_answer"
                type="textarea"
                :rows="1"
                :autosize="focusedCaseUid === row.uid ? { minRows: 1, maxRows: 8 } : false"
                size="small"
                placeholder="请输入标准答案"
                @focus="focusedCaseUid = row.uid"
                @blur="focusedCaseUid = null"
              />
            </template>
          </el-table-column>
          <el-table-column label="备注" width="160">
            <template #default="{ row }">
              <el-input v-model="row.remark_text" size="small" placeholder="可选" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="110" fixed="right">
            <template #default="{ $index }">
              <el-button link size="small" :disabled="$index === 0" @click="moveCaseRow($index, -1)">
                <i class="fa-solid fa-arrow-up text-[10px]"></i>
              </el-button>
              <el-button
                link
                size="small"
                :disabled="$index === caseRows.length - 1"
                @click="moveCaseRow($index, 1)"
              >
                <i class="fa-solid fa-arrow-down text-[10px]"></i>
              </el-button>
              <el-button link type="danger" size="small" @click="removeCaseRow($index)">
                <i class="fa-solid fa-trash text-[10px]"></i>
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <template #footer>
        <el-button @click="caseEditorVisible = false">关闭</el-button>
        <el-button type="primary" :loading="caseEditorSaving" @click="saveCaseSet">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="pasteDialogVisible" width="min(720px, 94vw)" title="从 Excel 粘贴用例" append-to-body>
      <div class="space-y-3">
        <el-input
          v-model="pasteText"
          type="textarea"
          :rows="12"
          resize="vertical"
          placeholder="从 Excel 复制后粘贴：列顺序为 编号 / 问题 / 标准答案 / 备注；只有两列时按 问题 / 标准答案 解析。表头会自动识别。"
        />
        <p class="text-xs text-gray-500">粘贴内容会追加到当前用例列表末尾，空行会被忽略。</p>
      </div>
      <template #footer>
        <el-button @click="pasteDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="applyPaste">追加</el-button>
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
            :autosize="{ minRows: 1, maxRows: 4 }"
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
      width="min(1280px, 96vw)"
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
          <div class="mb-1 text-xs text-slate-500">任务描述</div>
          <el-input
            v-model="editableTaskDescription"
            type="textarea"
            :autosize="{ minRows: 1, maxRows: 3 }"
            maxlength="128"
            show-word-limit
            placeholder="说明本次测试是为了验证什么问题或功能"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">任务状态</div>
          <el-select v-model="editableTaskStatus" class="!w-40">
            <el-option
              v-for="item in TASK_STATUS_OPTIONS"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">环境说明</div>
          <el-input
            v-model="editableEnvDescription"
            type="textarea"
            :autosize="{ minRows: 1, maxRows: 4 }"
            maxlength="1000"
            show-word-limit
            placeholder="填写模型、版本、数据源和部署环境"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">批次备注</div>
          <el-input
            v-model="editableTaskResult"
            type="textarea"
            :autosize="{ minRows: 1, maxRows: 6 }"
            resize="vertical"
            maxlength="2000000"
            placeholder="填写本次测试的整体说明；逐条结论在下方用例结果中维护"
          />
        </div>
        <div>
          <div class="mb-2 flex flex-wrap items-center gap-3">
            <span class="text-xs text-slate-500">用例结果</span>
            <el-tag v-if="runSummary.tested" size="small" type="success" effect="plain">
              准确率 {{ runSummary.accuracy }}%（{{ runSummary.passed }}/{{ runSummary.tested }}）
            </el-tag>
            <span class="text-xs text-slate-400">
              共 {{ runSummary.total }} 条，已测 {{ runSummary.tested }} 条
            </span>
          </div>
          <el-alert
            v-if="currentRun && !editableResults.length"
            type="info"
            :closable="false"
            show-icon
            title="该记录创建于结构化改造前，未生成用例明细；仍可在上方填写批次备注。"
          />
          <el-table
            v-else
            :data="editableResults"
            row-key="case_no"
            class="eval-edit-table"
            size="small"
            max-height="40vh"
            empty-text="暂无用例"
          >
            <el-table-column label="编号" prop="case_no" width="100" />
            <el-table-column label="问题" min-width="200">
              <template #default="{ row }">
                <el-input
                  v-model="row.question_text"
                  type="textarea"
                  :rows="1"
                  :autosize="
                    focusedResultField === `question:${row.case_no}`
                      ? { minRows: 1, maxRows: 8 }
                      : false
                  "
                  class="eval-readonly-input"
                  size="small"
                  readonly
                  @focus="focusedResultField = `question:${row.case_no}`"
                  @blur="focusedResultField = ''"
                />
              </template>
            </el-table-column>
            <el-table-column label="标准答案" min-width="170">
              <template #default="{ row }">
                <el-input
                  v-model="row.expected_answer"
                  type="textarea"
                  :rows="1"
                  :autosize="
                    focusedResultField === `expected:${row.case_no}`
                      ? { minRows: 1, maxRows: 8 }
                      : false
                  "
                  class="eval-readonly-input"
                  size="small"
                  readonly
                  @focus="focusedResultField = `expected:${row.case_no}`"
                  @blur="focusedResultField = ''"
                />
              </template>
            </el-table-column>
            <el-table-column label="实际结果" min-width="220">
              <template #default="{ row }">
                <el-input
                  v-model="row.actual_answer"
                  type="textarea"
                  :rows="1"
                  :autosize="
                    focusedResultField === `actual:${row.case_no}`
                      ? { minRows: 1, maxRows: 8 }
                      : false
                  "
                  size="small"
                  placeholder="填写实际结果"
                  @focus="focusedResultField = `actual:${row.case_no}`"
                  @blur="focusedResultField = ''"
                />
              </template>
            </el-table-column>
            <el-table-column label="结果" width="110">
              <template #default="{ row }">
                <el-select v-model="row.result_status" size="small">
                  <el-option label="未测" value="not_run" />
                  <el-option label="通过" value="passed" />
                  <el-option label="不通过" value="failed" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="不通过原因" width="170">
              <template #default="{ row }">
                <el-input
                  v-model="row.fail_reason"
                  size="small"
                  :disabled="row.result_status !== 'failed'"
                  placeholder="可选"
                />
              </template>
            </el-table-column>
          </el-table>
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

/* 编辑表格内的输入框默认只占一行高度，随内容自动增高 */
.eval-edit-table :deep(.el-textarea__inner) {
  min-height: 30px;
  padding-top: 4px;
  padding-bottom: 4px;
  line-height: 20px;
}

.eval-edit-table :deep(.el-table__cell) {
  padding-top: 4px;
  padding-bottom: 4px;
}

/* 只读的用例内容：浅灰底提示不可编辑，同时保留选中复制 */
.eval-edit-table :deep(.eval-readonly-input .el-textarea__inner) {
  background-color: var(--el-fill-color-light);
  cursor: default;
}
</style>
