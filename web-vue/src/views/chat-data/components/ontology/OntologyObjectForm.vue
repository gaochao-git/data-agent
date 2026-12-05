<script setup lang="ts">
/**
 * 本体对象类型创建/编辑弹窗：元数据 + 属性集 + 映射一次性整体提交（对齐后端 upsert 语义）。
 * 门禁交互：certified 冻结主键/标题键并禁删属性；映射/主键/标题键变更属破坏性，
 * 提交前弹显式确认（confirm_destructive=true）；deprecated 对象禁止编辑。
 */
import { computed, ref, watch } from 'vue'
import type { PropType } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  getAdminDatasources,
  getAdminDatasourceTables,
  getAdminOntologyObjectType,
  setAdminOntologySourceBinding,
  upsertAdminOntologyObjectType,
} from '../../api'
import type {
  DataSource,
  OntologyItem,
  OntologyObjectTypeItem,
  OntologyPropertyItem,
  TableInfo,
} from '../../types'
import OntologyTableColumnImporter from './OntologyTableColumnImporter.vue'
import OntologyPropertyEditor from './OntologyPropertyEditor.vue'
import { mergeTableColumnImports, type TableColumnImportItem } from './ontologyTableImport'
import { ONTOLOGY_NAME_PATTERN } from './ontologyMeta'

const props = defineProps({
  // 编辑的对象名；空串表示新建
  objectTypeName: { type: String, default: '' },
  // 本体清单（父组件加载；对象类型挂本体=纯导航归属，不约束映射组）
  ontologies: { type: Array as PropType<OntologyItem[]>, default: () => [] },
  // 新建时的预选本体（树右键「新增对象」从本体节点发起）
  defaultOntologyId: { type: Number as PropType<number | null>, default: null },
  // "数据源组ID::物理表" → 已绑定对象类型（一源一对象类型）
  occupiedSourceTables: { type: Object as PropType<Record<string, string>>, default: () => ({}) },
})

const emit = defineEmits<{ saved: [] }>()

const visible = defineModel<boolean>('visible', { default: false })

const loading = ref(false)
const saving = ref(false)
const editing = computed(() => !!props.objectTypeName)

// 既有对象元信息（编辑态回显状态门禁用）
const loadedDetail = ref<OntologyObjectTypeItem | null>(null)

const formName = ref('')
const formDisplayName = ref('')
const formDescription = ref('')
const formWriteMode = ref<'read_only' | 'action_writable' | 'action_created'>('read_only')
const formOntologyId = ref<number | null>(null)
const propertyRows = ref<OntologyPropertyItem[]>([])
const propertyEditorRef = ref<InstanceType<typeof OntologyPropertyEditor> | null>(null)
const datasourceGroups = ref<DataSource[]>([])
const selectedDatasourceGroupId = ref('')
const sourceTableOptions = ref<TableInfo[]>([])
const sourceTableLoading = ref(false)
const sourcePhysicalTable = ref('')
const sourceMappings = ref<Record<string, string>>({})
let sourceTableRequestId = 0

const selectedDatasourceGroup = computed(
  () => datasourceGroups.value.find((item) => item.id === selectedDatasourceGroupId.value) || null,
)
const boundTable = computed<TableInfo | null>(() => {
  const binding = loadedDetail.value?.source_binding
  if (
    !binding ||
    binding.datasource_group_id !== selectedDatasourceGroupId.value ||
    binding.physical_table !== sourcePhysicalTable.value
  ) {
    return null
  }
  const columnTypes = binding.column_types || {}
  const columnNames = Object.keys(columnTypes).length
    ? Object.keys(columnTypes)
    : [...new Set(Object.values(binding.column_mappings || {}).filter(Boolean))]
  return {
    table_name: binding.physical_table,
    description: '',
    table_type: binding.source_kind,
    columns: columnNames.map((name) => ({
      name,
      type: columnTypes[name] || '',
      description: '',
    })),
  }
})
const tableOptions = computed<TableInfo[]>(() => {
  const options = [...sourceTableOptions.value]
  if (boundTable.value && !options.some((table) => table.table_name === boundTable.value?.table_name)) {
    options.unshift(boundTable.value)
  }
  return options
})
const selectedTable = computed(
  () => tableOptions.value.find((item) => item.table_name === sourcePhysicalTable.value) || null,
)
const sourceTableUnavailable = computed(
  () =>
    !sourceTableLoading.value &&
    Boolean(sourcePhysicalTable.value) &&
    (!selectedDatasourceGroupId.value || !selectedTable.value),
)
const sourceTableKey = (table: TableInfo) => `${selectedDatasourceGroupId.value}::${table.table_name}`
const isTableOccupied = (table: TableInfo) => {
  const owner = props.occupiedSourceTables[sourceTableKey(table)]
  return !!owner && owner !== props.objectTypeName
}
const tableLabel = (table: TableInfo) =>
  table.table_type === 'view' ? `${table.table_name} · View` : table.table_name

const datasourceGroupLabel = (group: DataSource) => {
  const memberCount = group.member_datasource_ids?.length ?? group.member_sources?.length ?? 0
  return memberCount
    ? `${group.group_name || group.id} · ${memberCount} 机构`
    : group.group_name || group.id
}

const loadDatasourceGroups = async () => {
  try {
    const res = await getAdminDatasources({ include_tables: false })
    datasourceGroups.value = res.status === 'success' ? res.data.datasources || [] : []
  } catch (err) {
    datasourceGroups.value = []
    console.error('加载数据源组失败:', err)
  }
}

const loadDatasourceTables = async (groupId: string) => {
  const normalizedGroupId = groupId.trim()
  const requestId = ++sourceTableRequestId
  sourceTableOptions.value = []
  if (!normalizedGroupId) {
    sourceTableLoading.value = false
    return
  }
  sourceTableLoading.value = true
  try {
    const res = await getAdminDatasourceTables(normalizedGroupId)
    if (requestId !== sourceTableRequestId || selectedDatasourceGroupId.value !== normalizedGroupId) return
    sourceTableOptions.value = res.status === 'success' ? res.data.tables || [] : []
  } catch (err) {
    if (requestId === sourceTableRequestId) sourceTableOptions.value = []
    console.error('加载数据源组物理表失败:', err)
  } finally {
    if (requestId === sourceTableRequestId) sourceTableLoading.value = false
  }
}

const handleDatasourceGroupChange = () => {
  sourcePhysicalTable.value = ''
  sourceMappings.value = {}
  void loadDatasourceTables(selectedDatasourceGroupId.value)
}

const syncSourceMappings = () => {
  const table = selectedTable.value
  if (!table) return
  const columns = new Set((table.columns || []).map((item) => item.name))
  const next: Record<string, string> = {}
  for (const property of propertyRows.value) {
    const name = property.property_name.trim()
    if (!name || property.derivation) continue
    const current = sourceMappings.value[name]
    if (current && columns.has(current)) next[name] = current
    else if (columns.has(name)) next[name] = name
  }
  sourceMappings.value = next
}

// 行增删由持有数组的父组件完成（子编辑器通过事件回传，避免直接改 props）
const addPropertyRow = () => {
  propertyRows.value.push({
    property_name: '',
    display_name: '',
    description: '',
    value_type: 'String',
    enum_ref: '',
    render_hints: {},
    is_identifier: propertyRows.value.length === 0,
    is_title: propertyRows.value.length === 0,
  })
}

const removePropertyRow = (index: number) => {
  propertyRows.value.splice(index, 1)
}

const renamePropertyMapping = (oldName: string, newName: string) => {
  const columnName = sourceMappings.value[oldName]
  if (!columnName || oldName === newName) return
  delete sourceMappings.value[oldName]
  sourceMappings.value[newName] = columnName
}

const removePropertyMapping = (propertyName: string) => {
  delete sourceMappings.value[propertyName]
}

const applyTableColumnImport = (items: TableColumnImportItem[]) => {
  const result = mergeTableColumnImports(
    propertyRows.value,
    sourceMappings.value,
    items,
    frozenNames.value,
  )
  propertyRows.value = result.properties
  sourceMappings.value = result.mappings
  const changed = result.addedCount + result.updatedCount
  ElMessage.success(`已应用 ${changed} 个物理列，请检查后保存对象`)
}

// 派生属性行：由编辑器校验与组装，父组件只负责持有数组（与普通属性行同管道提交）
const addDerivedRow = (item: OntologyPropertyItem) => {
  propertyRows.value.push(item)
}
const updateDerivedRow = (payload: { index: number; item: OntologyPropertyItem }) => {
  propertyRows.value.splice(payload.index, 1, payload.item)
}

// 本体下拉标签：展示名（API 名）；本体不绑组，映射候选不限组
const ontologyLabel = (ontology: OntologyItem) =>
  ontology.display_name
    ? `${ontology.display_name} (${ontology.ontology_name})`
    : ontology.ontology_name

// certified 冻结名单：既有属性禁删禁改名禁改主键/标题标记
const frozenNames = computed(() =>
  loadedDetail.value?.status === 'certified'
    ? (loadedDetail.value.properties || []).map((p) => p.property_name)
    : [],
)

const resetForm = () => {
  formName.value = ''
  formDisplayName.value = ''
  formDescription.value = ''
  formWriteMode.value = 'read_only'
  formOntologyId.value = props.defaultOntologyId
  propertyRows.value = [
    {
      property_name: '',
      display_name: '',
      description: '',
      value_type: 'String',
      enum_ref: '',
      render_hints: {},
      is_identifier: true,
      is_title: true,
    },
  ]
  datasourceGroups.value = []
  selectedDatasourceGroupId.value = ''
  sourceTableRequestId += 1
  sourceTableOptions.value = []
  sourceTableLoading.value = false
  sourcePhysicalTable.value = ''
  sourceMappings.value = {}
  loadedDetail.value = null
}

const openLoad = async () => {
  resetForm()
  loading.value = true
  try {
    if (!props.objectTypeName) {
      await loadDatasourceGroups()
      return
    }
    const [_, res] = await Promise.all([
      loadDatasourceGroups(),
      getAdminOntologyObjectType(props.objectTypeName),
    ])
    if (res.status !== 'success' || !res.data) {
      ElMessage.error(res.msg || '获取对象类型详情失败')
      visible.value = false
      return
    }
    const detail = res.data
    loadedDetail.value = detail
    formName.value = detail.object_type_name
    formDisplayName.value = detail.display_name
    formDescription.value = detail.description
    formWriteMode.value = detail.write_mode || 'read_only'
    formOntologyId.value = detail.ontology_id ?? null
    propertyRows.value = (detail.properties || []).map((item) => ({
      ...item,
      render_hints: { ...(item.render_hints || {}) },
    }))
    if (detail.source_binding) {
      sourcePhysicalTable.value = detail.source_binding.physical_table
      const derivedNames = new Set(
        propertyRows.value.filter((row) => row.derivation).map((row) => row.property_name),
      )
      sourceMappings.value = Object.fromEntries(
        Object.entries(detail.source_binding.column_mappings || {}).filter(
          ([name]) => !derivedNames.has(name),
        ),
      )
      const datasourceGroupId = detail.source_binding.datasource_group_id
      if (datasourceGroupId) {
        selectedDatasourceGroupId.value = datasourceGroupId
        void loadDatasourceTables(datasourceGroupId)
      }
    }
  } catch (err) {
    // 拦截器已弹出具体错误原因，不再重复提示
    console.error('获取本体对象类型详情失败:', err)
    visible.value = false
  } finally {
    loading.value = false
  }
}

watch(visible, (value) => {
  if (value) void openLoad()
})

// ---------- 破坏性变更检测 ----------

const destructiveActions = computed(() => {
  const detail = loadedDetail.value
  if (!detail) return []
  const actions: string[] = []
  const oldIds = (detail.properties || [])
    .filter((p) => p.is_identifier)
    .map((p) => p.property_name)
    .sort()
  const newIds = propertyRows.value
    .filter((p) => p.is_identifier)
    .map((p) => p.property_name)
    .sort()
  const oldTitles = (detail.properties || [])
    .filter((p) => p.is_title)
    .map((p) => p.property_name)
    .sort()
  const newTitles = propertyRows.value
    .filter((p) => p.is_title)
    .map((p) => p.property_name)
    .sort()
  if (
    JSON.stringify(oldIds) !== JSON.stringify(newIds) ||
    JSON.stringify(oldTitles) !== JSON.stringify(newTitles)
  ) {
    actions.push('主键组合或标题键变更')
  }
  return actions
})

// ---------- 提交 ----------

const validateForm = (): string => {
  if (!formName.value.trim()) return '请填写对象类型名'
  if (!ONTOLOGY_NAME_PATTERN.test(formName.value.trim()))
    return '对象类型名仅允许字母、数字、下划线，长度 1-128'
  if (!formDisplayName.value.trim()) return '请填写展示名'
  const rows = propertyRows.value
  if (rows.length === 0) return '对象类型至少需要一个属性'
  const seen = new Set<string>()
  let identifierCount = 0
  let titleCount = 0
  for (const row of rows) {
    const name = row.property_name.trim()
    if (!name) return '属性名不能为空'
    if (!ONTOLOGY_NAME_PATTERN.test(name))
      return `属性名 ${name} 仅允许字母、数字、下划线，长度 1-128`
    if (seen.has(name)) return `属性名重复: ${name}`
    seen.add(name)
    if (row.value_type === 'Decimal' && row.is_identifier)
      return `属性 ${name} 为 Decimal，浮点/小数类型禁止作为标识属性（主键）`
    if (row.is_identifier) identifierCount += 1
    if (row.is_title) titleCount += 1
  }
  if (identifierCount < 1) return '对象类型至少需要一个标识属性（主键），禁止用自增行号当主键'
  if (titleCount > 1) return '对象类型至多一个标题属性'

  return ''
}

const saveObject = async () => {
  const problem = validateForm()
  if (problem) {
    ElMessage.warning(problem)
    return
  }
  // 破坏性变更显式确认（对齐后端 confirm_destructive 门禁）
  let confirmDestructive = false
  if (editing.value && destructiveActions.value.length > 0) {
    try {
      await ElMessageBox.confirm(
        `以下变更属于破坏性变更：${destructiveActions.value.join('、')}。可能影响已发布的本体资产与下游消费，确定继续？`,
        '破坏性变更确认',
        { type: 'warning', confirmButtonText: '继续提交', cancelButtonText: '取消' },
      )
      confirmDestructive = true
    } catch {
      return
    }
  }
  saving.value = true
  try {
    const res = await upsertAdminOntologyObjectType(formName.value.trim(), {
      display_name: formDisplayName.value.trim(),
      description: formDescription.value.trim(),
      write_mode: formWriteMode.value,
      ontology_id: formOntologyId.value,
      properties: propertyRows.value.map((row) => ({
        property_name: row.property_name.trim(),
        display_name: row.display_name.trim(),
        description: row.description.trim(),
        value_type: row.value_type,
        // enum_ref 仅保留历史兼容；物化枚举以映射物理列的数据字典为准，非 enum 仍不得携带该字段
        enum_ref: row.value_type === 'enum' ? row.enum_ref.trim() : '',
        render_hints: { ...row.render_hints },
        is_identifier: row.is_identifier,
        is_title: row.is_title,
        // 派生属性只读、查询时计算：编辑既有派生属性时必须原样回传，避免保存时清空 derivation_json；
        // 普通属性不携带该键，后端按「未显式传」保留既有定义。
        ...(row.derivation ? { derivation: row.derivation } : {}),
      })),
      allow_overwrite: editing.value,
      confirm_destructive: confirmDestructive,
    })
    if (res.status === 'success') {
      if (sourcePhysicalTable.value && formWriteMode.value !== 'action_created') {
        const binding = await setAdminOntologySourceBinding(formName.value.trim(), {
          datasource_group_id: selectedDatasourceGroupId.value,
          physical_table: sourcePhysicalTable.value,
          source_kind:
            selectedTable.value?.table_type === 'view' ||
            loadedDetail.value?.source_binding?.source_kind === 'view'
              ? 'view'
              : 'table',
          column_mappings: sourceMappings.value,
        })
        if (binding.status !== 'success') {
          ElMessage.error(binding.msg || '对象已保存，但数据源绑定失败')
          return
        }
      }
      ElMessage.success('保存成功')
      visible.value = false
      emit('saved')
    } else {
      ElMessage.error(res.msg || '保存失败')
    }
  } catch (err) {
    // 拦截器已弹出具体错误原因（如一源一对象类型冲突、枚举不存在），不再重复提示
    console.error('保存本体对象类型失败:', err)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog
    v-model="visible"
    width="min(1080px, 96vw)"
    :append-to-body="true"
    :close-on-click-modal="false"
  >
    <template #header>
      <span class="text-base font-medium text-slate-800">
        {{ editing ? `编辑对象类型：${objectTypeName}` : '新建对象类型' }}
      </span>
      <span
        v-if="loadedDetail?.status === 'certified'"
        class="ml-2 rounded bg-amber-50 px-1.5 py-0.5 text-[11px] text-amber-600"
      >
        已认证：主键/标题键冻结，禁止删除属性；如需结构性变更请先降级
      </span>
    </template>

    <div v-loading="loading" class="flex max-h-[72vh] flex-col gap-4 overflow-y-auto pr-1">
      <!-- 基本信息 -->
      <div class="grid grid-cols-2 gap-3">
        <div>
          <div class="mb-1 text-xs text-slate-500">对象类型名（创建后不可改）</div>
          <el-input
            v-model="formName"
            size="small"
            :disabled="editing"
            placeholder="仅字母、数字、下划线"
            class="font-mono"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">展示名</div>
          <el-input
            v-model="formDisplayName"
            size="small"
            maxlength="128"
            placeholder="用户可见名称，如 订单"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">所属本体（纯导航归属，不影响取数）</div>
          <el-select
            v-model="formOntologyId"
            size="small"
            filterable
            clearable
            :empty-values="[null, undefined]"
            placeholder="选择本体"
            class="!w-full"
          >
            <el-option
              v-for="ontology in ontologies"
              :key="ontology.id"
              :label="ontologyLabel(ontology)"
              :value="ontology.id"
            />
          </el-select>
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">描述</div>
          <el-input
            v-model="formDescription"
            size="small"
            maxlength="1024"
            placeholder="对象类型业务含义（进入 agent 上下文）"
          />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">
            写性
            <span
              v-if="
                editing && loadedDetail?.write_mode && loadedDetail.write_mode !== formWriteMode
              "
              class="ml-1 text-amber-600"
              >（变更：{{ loadedDetail.write_mode }} → {{ formWriteMode }}）</span
            >
          </div>
          <el-select v-model="formWriteMode" size="small" class="!w-full">
            <el-option label="只读（默认）" value="read_only" />
            <el-option label="可 Action 编辑（覆盖层，不改源库）" value="action_writable" />
            <el-option label="动作对象（无源，仅 Action 创建）" value="action_created" />
          </el-select>
          <div v-if="formWriteMode === 'action_created'" class="mt-1 text-[11px] text-amber-600">
            动作对象不绑定物理表或 View，行存业务库动作表，仅由 Action 创建
          </div>
        </div>
      </div>

      <!-- 对象属性（普通属性 + 派生属性） -->
      <div class="rounded-lg border border-slate-200 bg-white p-3">
        <div class="mb-2 flex items-center justify-between gap-3 border-b border-slate-100 pb-2">
          <div class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span class="text-xs font-semibold text-slate-700">对象属性</span>
            <span class="text-[11px] text-slate-400">
              至少一个标识属性作主键；至多一个标题属性。枚举含义继承物理列数据字典；表达式派生只计算当前对象字段。
            </span>
          </div>
          <el-button size="small" type="primary" link class="shrink-0" @click="addPropertyRow">
            <i class="fa-solid fa-plus text-[11px]"></i> 添加属性
          </el-button>
        </div>
        <OntologyPropertyEditor
          ref="propertyEditorRef"
          :rows="propertyRows"
          :frozen-names="frozenNames"
          @remove-row="removePropertyRow"
          @property-renamed="renamePropertyMapping"
          @property-removed="removePropertyMapping"
          @add-derived="addDerivedRow"
          @update-derived="updateDerivedRow"
        />
      </div>

      <!-- 数据源绑定：数据源组内的物理表或 View 直接作为对象查询落点 -->
      <div class="rounded-lg border border-slate-100 bg-slate-50/40 p-3">
        <div class="flex items-start justify-between gap-3">
          <div class="flex flex-col">
            <span class="text-xs font-medium text-slate-700">对象数据源</span>
            <span class="text-[11px] text-slate-400">
              先选择数据源组，再从组内选择物理表或 View；一张表只能支撑一个对象类型
            </span>
          </div>
        </div>

        <div class="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <div class="mb-1 text-xs text-slate-500">数据源组</div>
            <el-select
              v-model="selectedDatasourceGroupId"
              data-testid="ontology-datasource-group"
              size="small"
              clearable
              filterable
              placeholder="选择数据源组"
              class="w-full"
              @change="handleDatasourceGroupChange"
            >
              <el-option
                v-for="group in datasourceGroups"
                :key="group.id"
                :label="datasourceGroupLabel(group)"
                :value="group.id"
              />
            </el-select>
          </div>
          <div>
            <div class="mb-1 flex items-center justify-between gap-2">
              <span class="text-xs text-slate-500">物理表 / View</span>
              <span class="text-[11px] text-slate-400">同一张表只能绑定一个对象类型</span>
            </div>
            <el-select
              v-model="sourcePhysicalTable"
              data-testid="ontology-source-table"
              size="small"
              clearable
              filterable
              :loading="sourceTableLoading"
              :disabled="!selectedDatasourceGroupId"
              :placeholder="
                sourceTableLoading
                  ? '正在加载物理表...'
                  : selectedDatasourceGroupId
                    ? '选择该组下的物理表或 View'
                    : '请先选择数据源组'
              "
              class="w-full"
              @change="syncSourceMappings"
            >
              <el-option
                v-for="table in tableOptions"
                :key="table.table_name"
                :label="tableLabel(table)"
                :value="table.table_name"
                :disabled="isTableOccupied(table)"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="truncate">{{ tableLabel(table) }}</span>
                  <span
                    v-if="isTableOccupied(table)"
                    class="shrink-0 text-[11px] text-slate-400"
                  >
                    已绑定 {{ props.occupiedSourceTables[sourceTableKey(table)] }}
                  </span>
                </div>
              </el-option>
            </el-select>
          </div>
        </div>
        <div
          v-if="sourceTableUnavailable"
          class="mt-2 rounded-md border border-amber-100 bg-amber-50 px-3 py-2 text-[11px] text-amber-700"
        >
          当前物理表或 View 已不在数据源组元数据中，请重新选择数据源组和来源
        </div>

        <OntologyTableColumnImporter
          v-if="selectedTable"
          :table="selectedTable"
          :properties="propertyRows"
          :mappings="sourceMappings"
          :frozen-names="frozenNames"
          @apply="applyTableColumnImport"
        />
        <div
          v-else
          class="mt-3 rounded-md border border-dashed border-slate-200 px-3 py-4 text-center text-[11px] text-slate-400"
        >
          {{
            sourceTableLoading
              ? '正在加载该数据源组的物理表或 View'
              : selectedDatasourceGroupId
              ? '该数据源组暂无可用物理表或 View'
              : '先选择数据源组，再选择物理表或 View'
          }}
        </div>
        <div
          v-if="propertyRows.some((item) => item.derivation)"
          class="mt-2 rounded-md border border-amber-100 bg-amber-50 px-3 py-2 text-[11px] text-amber-700"
        >
          派生属性不直接映射物理列；表达式可以引用下方已映射的普通属性，关系聚合请使用对象查询指标。
        </div>
      </div>
    </div>

    <template #footer>
      <el-button size="small" @click="visible = false">取消</el-button>
      <el-button type="primary" size="small" :loading="saving" @click="saveObject">保存</el-button>
    </template>
  </el-dialog>
</template>
