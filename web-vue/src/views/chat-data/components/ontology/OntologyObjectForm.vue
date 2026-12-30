<script setup lang="ts">
/**
 * 本体对象类型创建/编辑表单（弹窗或右侧内联）：元数据 + 属性集 + 映射一次性整体提交（对齐后端 upsert 语义）。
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
import OntologyFormSurface from './OntologyFormSurface.vue'
import OntologyPropertyColumnMapper from './OntologyPropertyColumnMapper.vue'
import OntologyPropertyEditor from './OntologyPropertyEditor.vue'
import { ONTOLOGY_NAME_PATTERN } from './ontologyMeta'

const props = defineProps({
  // 编辑的对象名；空串表示新建
  objectTypeName: { type: String, default: '' },
  // 编辑对象的所属本体（对象类型名只在本体内唯一，跨本体同名必须按本体取详情/存绑定）
  objectTypeOntologyId: { type: Number as PropType<number | null>, default: null },
  // 本体清单（父组件加载；对象类型挂本体=纯导航归属，映射组受所属本体的单一数据源组约束）
  ontologies: { type: Array as PropType<OntologyItem[]>, default: () => [] },
  // 新建时的预选本体（树右键「新增对象」从本体节点发起）
  defaultOntologyId: { type: Number as PropType<number | null>, default: null },
  // "数据源组ID::物理表" → 已绑定对象类型（一源一对象类型）
  occupiedSourceTables: { type: Object as PropType<Record<string, string>>, default: () => ({}) },
  // 本体 → 已使用数据源组；同一本体只允许一个数据源组
  ontologyDatasourceGroups: { type: Object as PropType<Record<string, string[]>>, default: () => ({}) },
  // 为 true 时由右侧详情区承载（新建与编辑场景），不渲染弹窗
  inline: { type: Boolean, default: false },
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
const formOntologyId = ref<number | null>(null)
const propertyRows = ref<OntologyPropertyItem[]>([])
const propertyEditorRef = ref<InstanceType<typeof OntologyPropertyEditor> | null>(null)
const datasourceGroups = ref<DataSource[]>([])
const selectedDatasourceGroupId = ref('')
const sourceTableOptions = ref<TableInfo[]>([])
const sourceTableLoading = ref(false)
const sourcePhysicalTable = ref('')
const sourceMappings = ref<Record<string, string>>({})
const mappingRef = ref<InstanceType<typeof OntologyPropertyColumnMapper> | null>(null)

const ontologyGroupIds = computed(() => {
  const ontologyId = formOntologyId.value
  if (ontologyId === null || ontologyId === undefined) return []
  return props.ontologyDatasourceGroups[String(ontologyId)] || []
})
const ontologyFixedDatasourceGroupId = computed(() =>
  ontologyGroupIds.value.length === 1 ? ontologyGroupIds.value[0]! : '',
)
const ontologyMixedDatasourceGroups = computed(() => ontologyGroupIds.value.length > 1)
const ontologyFixedDatasourceGroupLabel = computed(() => {
  const group = datasourceGroups.value.find(item => item.id === ontologyFixedDatasourceGroupId.value)
  return group?.group_name || ontologyFixedDatasourceGroupId.value
})
const datasourceGroupOptions = computed(() => {
  const fixedGroupId = ontologyFixedDatasourceGroupId.value
  if (!fixedGroupId) return datasourceGroups.value
  return datasourceGroups.value.filter(
    group => group.id === fixedGroupId || group.id === selectedDatasourceGroupId.value,
  )
})
let sourceTableRequestId = 0

// 标题带本体名：对象类型名只在本体内唯一，跨本体同名时靠它区分当前编辑的是哪一个
const editingOntologyLabel = computed(() => {
  const ontologyId = formOntologyId.value ?? props.objectTypeOntologyId
  const ontology = props.ontologies.find((item) => item.id === ontologyId)
  return ontology ? ontology.display_name || ontology.ontology_name : ''
})
const formTitle = computed(() => {
  if (!editing.value) return '新建对象类型'
  const label = editingOntologyLabel.value
  return label ? `编辑对象类型：${props.objectTypeName} · ${label}` : `编辑对象类型：${props.objectTypeName}`
})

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
// 占用表按「本体 + 组 + 表」定位：一源一对象类型只在本体内生效，跨本体可各自绑定同一张表
const sourceTableKey = (table: TableInfo) =>
  `${formOntologyId.value ?? 'none'}::${selectedDatasourceGroupId.value}::${table.table_name}`
const isTableOccupied = (table: TableInfo) => {
  const owner = props.occupiedSourceTables[sourceTableKey(table)]
  return !!owner && owner !== props.objectTypeName
}
const tableLabel = (table: TableInfo) =>
  table.table_type === 'view' ? `${table.table_name} · View` : table.table_name

// 空态提示要区分「组内确实没有表」和「表都已被本体内其他对象占用」，否则会误导成无可用数据源
const sourceTableHint = computed(() => {
  if (sourceTableLoading.value) return '正在加载该数据源组的物理表或 View'
  if (!selectedDatasourceGroupId.value) return '先选择数据源组，再选择物理表或 View'
  if (sourceTableOptions.value.length === 0) return '该数据源组暂无可用物理表或 View'
  return '请选择该数据源组下的物理表或 View（灰显项已被本体内其他对象类型占用）'
})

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
  syncDatasourceGroupWithOntology()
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

/** 同一本体只允许一个数据源组：已有绑定时自动锁定并加载该组表清单。 */
const syncDatasourceGroupWithOntology = () => {
  const fixedGroupId = ontologyFixedDatasourceGroupId.value
  if (!fixedGroupId || selectedDatasourceGroupId.value === fixedGroupId) return
  selectedDatasourceGroupId.value = fixedGroupId
  sourceTableRequestId += 1
  sourceTableOptions.value = []
  sourceTableLoading.value = false
  sourcePhysicalTable.value = ''
  sourceMappings.value = {}
  void loadDatasourceTables(fixedGroupId)
}

watch(
  () => [formOntologyId.value, props.ontologyDatasourceGroups],
  () => {
    if (visible.value) syncDatasourceGroupWithOntology()
  },
  { deep: true },
)

// 切换物理表：列映射必须重新显式选择，避免沿用上一张表的同名映射造成错配
const handleTableChange = () => {
  sourceMappings.value = {}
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

// 映射器只回传「属性名 → 物理列」；应用映射时把源表列备注回填到仍为空的属性描述
const applyColumnMappings = (
  mappings: Record<string, string>,
  options: { silent?: boolean } = {},
) => {
  sourceMappings.value = { ...mappings }
  const columnByName = new Map(
    (selectedTable.value?.columns || []).map((column) => [column.name, column]),
  )
  let backfilled = 0
  for (const row of propertyRows.value) {
    const columnName = mappings[row.property_name.trim()]
    if (!columnName || row.description.trim()) continue
    const columnDescription = (columnByName.get(columnName)?.description || '').trim()
    // 数据源元数据在列无 comment 时会用列名兜底，不能把这种兜底值当成业务备注。
    if (!columnDescription || columnDescription === columnName) continue
    row.description = columnDescription
    backfilled += 1
  }
  if (!options.silent) {
    ElMessage.success(
      backfilled > 0
        ? `已应用 ${Object.keys(mappings).length} 个属性映射，并回填 ${backfilled} 个属性描述，请检查后保存对象`
        : `已应用 ${Object.keys(mappings).length} 个属性映射，请检查后保存对象`,
    )
  }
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
      getAdminOntologyObjectType(props.objectTypeName, props.objectTypeOntologyId),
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
    actions.push('主键或标题键变更')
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
  if (identifierCount !== 1) return '对象类型必须且只能有一个标识属性（主键唯一，不支持联合主键）'
  if (titleCount > 1) return '对象类型至多一个标题属性'
  if (
    ontologyFixedDatasourceGroupId.value &&
    sourcePhysicalTable.value &&
    selectedDatasourceGroupId.value !== ontologyFixedDatasourceGroupId.value
  ) {
    return `当前本体只能使用数据源组 ${ontologyFixedDatasourceGroupLabel.value}，请重新选择该数据源组`
  }
  // 映射不自动带出：选了物理表就必须逐个属性显式选择映射列，避免"看起来已配好"直接落库
  if (sourcePhysicalTable.value) {
    const missing = propertyRows.value
      .filter((row) => !row.derivation)
      .map((row) => row.property_name.trim())
      .filter((name) => name && !sourceMappings.value[name])
    if (missing.length > 0) return `已选择物理表，请为以下属性显式选择映射列：${missing.join('、')}`
  }

  return ''
}

const saveObject = async () => {
  if (mappingRef.value && !mappingRef.value.syncMappings()) return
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
      if (sourcePhysicalTable.value) {
        const binding = await setAdminOntologySourceBinding(formName.value.trim(), {
          ontology_id: formOntologyId.value,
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
  <OntologyFormSurface
    v-model="visible"
    :inline="inline"
    width="min(1080px, 96vw)"
  >
    <template #header>
      <span class="text-base font-medium text-slate-800">
        {{ formTitle }}
      </span>
      <span
        v-if="loadedDetail?.status === 'certified'"
        class="ml-2 rounded bg-amber-50 px-1.5 py-0.5 text-[11px] text-amber-600"
      >
        已认证：主键/标题键冻结，禁止删除属性；如需结构性变更请先降级
      </span>
    </template>

    <div
      v-loading="loading"
      :class="inline ? 'flex flex-col gap-4 pr-1' : 'flex max-h-[72vh] flex-col gap-4 overflow-y-auto pr-1'"
    >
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
            maxlength="255"
            placeholder="对象类型业务含义（进入 agent 上下文）"
          />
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
              同一本体只能使用一个数据源组；先选择数据源组，再从组内选择物理表或 View；一张表只能支撑一个对象类型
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
                v-for="group in datasourceGroupOptions"
                :key="group.id"
                :label="datasourceGroupLabel(group)"
                :value="group.id"
              />
            </el-select>
            <div v-if="ontologyFixedDatasourceGroupId" class="mt-1 text-[11px] text-slate-400">
              当前本体限定数据源组：{{ ontologyFixedDatasourceGroupLabel }}
            </div>
            <div v-else-if="ontologyMixedDatasourceGroups" class="mt-1 text-[11px] text-amber-600">
              本体现有多个历史数据源组（{{ ontologyGroupIds.join('、') }}），请先统一；未改绑的已有对象仍可保存，新增或改绑到其他组会被拒绝
            </div>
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
              @change="handleTableChange"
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

        <OntologyPropertyColumnMapper
          v-if="selectedTable"
          ref="mappingRef"
          :table="selectedTable"
          :properties="propertyRows"
          :mappings="sourceMappings"
          @apply="applyColumnMappings"
        />
        <div
          v-else
          class="mt-3 rounded-md border border-dashed border-slate-200 px-3 py-4 text-center text-[11px] text-slate-400"
        >
          {{
            sourceTableHint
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
  </OntologyFormSurface>
</template>
