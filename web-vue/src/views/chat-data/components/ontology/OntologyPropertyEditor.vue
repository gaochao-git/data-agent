<script setup lang="ts">
/**
 * 本体属性集编辑器：普通属性行内编辑 + 表达式派生属性。
 * 表达式派生只计算当前对象行内字段；关系聚合属于对象查询，不在这里建模。
 */
import { computed, ref, watch } from 'vue'
import type { PropType } from 'vue'
import { ElMessage } from 'element-plus'
import type { DatasourceColumnDictPayload } from '../../api'
import type { OntologyPropertyItem } from '../../types'
import ColumnDictEditDialog from '../semantic/ColumnDictEditDialog.vue'
import {
  hasPropertyDictionary,
  resolvePropertyDictionaryTarget,
  type PropertyDictionaryTarget
} from './ontologyDictionary'
import { ONTOLOGY_VALUE_TYPES } from './ontologyMeta'

const props = defineProps({
  // 属性行（父组件持有，就地编辑）
  rows: { type: Array as PropType<OntologyPropertyItem[]>, required: true },
  // certified 冻结名单：名单内的既有属性禁止删除/改名/改主键标记（对齐后端门禁）
  frozenNames: { type: Array as PropType<string[]>, default: () => [] }
})

// 属性改名/删除要同步映射键（父组件持有映射行，由表单统一处理）
const emit = defineEmits<{
  propertyRenamed: [oldName: string, newName: string]
  propertyRemoved: [propertyName: string]
  removeRow: [index: number]
  addDerived: [item: OntologyPropertyItem],
  updateDerived: [payload: { index: number; item: OntologyPropertyItem }]
}>()

const isFrozen = (name: string) => props.frozenNames.includes(name)
const isDerived = (row: OntologyPropertyItem) => !!(row.derivation && row.derivation.kind)
const isLegacyDerived = (row: OntologyPropertyItem) =>
  isDerived(row) && row.derivation?.kind !== 'expression'

const normalRows = computed(() => props.rows.map((row, index) => ({ row, index })).filter(item => !isDerived(item.row)))
const derivedRows = computed(() => props.rows.map((row, index) => ({ row, index })).filter(item => isDerived(item.row)))

// 冻结的标题键不可被其他行顶掉：认证后标题键随主键组合一起冻结
const titleLocked = computed(() => props.rows.some(row => isFrozen(row.property_name) && row.is_title))

// 增删由父组件持有数组完成（子组件不直接改 props）：添加按钮在父组件，删除通过事件回传索引。
const removeRow = (index: number) => {
  const removedName = (props.rows[index]?.property_name || '').trim()
  emit('removeRow', index)
  if (removedName) emit('propertyRemoved', removedName)
}

// 属性名改名前后的快照：el-input 的 change 只在失焦/回车触发，避免输入过程中逐字符联动映射
const nameAtFocus = new WeakMap<OntologyPropertyItem, string>()

const onNameFocus = (row: OntologyPropertyItem) => {
  nameAtFocus.set(row, (row.property_name || '').trim())
}

const onNameChange = (row: OntologyPropertyItem) => {
  const oldName = nameAtFocus.get(row) ?? ''
  nameAtFocus.delete(row)
  const newName = (row.property_name || '').trim()
  if (oldName && newName && oldName !== newName) emit('propertyRenamed', oldName, newName)
}

// 值类型切走 enum 时清空历史引用：后端只允许 enum 携带该兼容字段；
// Decimal 为浮点/小数类型，禁止作为标识属性（主键组合），切换时同步取消标识标记
const onValueTypeChange = (row: OntologyPropertyItem) => {
  if (row.value_type !== 'enum') row.enum_ref = ''
  if (row.value_type === 'Decimal') row.is_identifier = false
}

// 标题键至多一个：勾选某行时只取消其他「未冻结」行的标题标记，
// 冻结行的标题键属于认证门禁（改动会被后端拒绝），不能被本地编辑顶掉。
const onTitleChange = (row: OntologyPropertyItem, checked: boolean | string | number) => {
  if (!checked) return
  props.rows.forEach(item => {
    if (item !== row && !isFrozen(item.property_name)) item.is_title = false
  })
}

const onIdentifierChange = (row: OntologyPropertyItem, checked: boolean | string | number) => {
  if (!checked) return
  // 主键唯一：勾选新的标识属性时取消其它行的标识，不产生联合主键
  props.rows.forEach(item => {
    if (item !== row && !isFrozen(item.property_name)) item.is_identifier = false
  })
}

// 物理列字典只有一个权威入口：本体页只负责定位并复用语义模型的管理弹窗。
const dictionaryDialogVisible = ref(false)
const dictionaryTarget = ref<PropertyDictionaryTarget>({
  datasourceId: '',
  tableName: '',
  columnName: ''
})

const openPropertyDictionary = (row: OntologyPropertyItem) => {
  const target = resolvePropertyDictionaryTarget(row.dictionary_source)
  if (!target) {
    ElMessage.warning('无法定位物理列字典来源')
    return
  }
  dictionaryTarget.value = target
  dictionaryDialogVisible.value = true
}

const onPropertyDictionarySaved = (payload: DatasourceColumnDictPayload) => {
  const target = dictionaryTarget.value
  const row = props.rows.find(item => {
    const source = resolvePropertyDictionaryTarget(item.dictionary_source)
    return (
      source?.datasourceId === target.datasourceId &&
      source.tableName === target.tableName &&
      source.columnName === target.columnName
    )
  })
  if (!row) return
  row.dictionary = {
    enum_ref: payload.enum_ref || '',
    enum_values: payload.enum_values || [],
    storage_format: payload.storage_format || '',
    unit: payload.unit || ''
  }
}

// ---------- 表达式派生 ----------

const BUILTIN_VALUE_TYPES = ONTOLOGY_VALUE_TYPES.filter(type => type !== 'enum')

const showDerivedForm = ref(false)
const editingDerivedIndex = ref(-1)
const derivedError = ref('')
const derivedForm = ref({
  property_name: '',
  display_name: '',
  description: '',
  value_type: 'String' as (typeof BUILTIN_VALUE_TYPES)[number],
  expression: ''
})
const canUseDerived = computed(() =>
  normalRows.value.some(item => item.row.property_name.trim())
)

const openDerivedForm = (row?: OntologyPropertyItem, index = -1) => {
  if (!canUseDerived.value || (row && isLegacyDerived(row))) return
  editingDerivedIndex.value = index
  showDerivedForm.value = true
  derivedError.value = ''
  derivedForm.value = {
    property_name: row?.property_name || '',
    display_name: row?.display_name || '',
    description: row?.description || '',
    value_type: (row?.value_type && row.value_type !== 'enum' ? row.value_type : 'String') as
      (typeof BUILTIN_VALUE_TYPES)[number],
    expression: row?.derivation?.expression || ''
  }
}

const submitDerived = () => {
  const name = derivedForm.value.property_name.trim()
  if (!/^[A-Za-z0-9_]{1,128}$/.test(name)) {
    derivedError.value = '属性名仅允许字母、数字、下划线，长度 1-128'
    return
  }
  const duplicateIndex = props.rows.findIndex(row => row.property_name === name)
  if (duplicateIndex >= 0 && duplicateIndex !== editingDerivedIndex.value) {
    derivedError.value = `属性API名重复: ${name}`
    return
  }
  const expression = derivedForm.value.expression.trim()
  if (!expression) {
    derivedError.value = '请填写派生表达式'
    return
  }
  if (expression.length > 4000) {
    derivedError.value = '派生表达式不能超过 4000 字符'
    return
  }
  derivedError.value = ''
  const derivation: NonNullable<OntologyPropertyItem['derivation']> = {
    kind: 'expression',
    expression
  }
  const item: OntologyPropertyItem = {
    property_name: name,
    display_name: derivedForm.value.display_name.trim(),
    description: derivedForm.value.description.trim(),
    value_type: derivedForm.value.value_type,
    enum_ref: '',
    render_hints: {},
    is_identifier: false,
    is_title: false,
    derivation
  }
  if (editingDerivedIndex.value >= 0) {
    emit('updateDerived', { index: editingDerivedIndex.value, item })
  } else {
    emit('addDerived', item)
  }
  editingDerivedIndex.value = -1
  showDerivedForm.value = false
}

const derivationSummary = (row: OntologyPropertyItem) => {
  const derivation = row.derivation
  if (!derivation) return ''
  if (derivation.kind === 'expression') return derivation.expression || ''
  const operator = derivation.operator || (derivation.kind === 'select' ? 'select' : '')
  const target = derivation.target_property ? ` · ${derivation.target_property}` : ''
  const filters = (derivation.filters || [])
    .map(item => `${item.property} ${item.operator} ${(item.values?.length ? item.values.join(',') : item.value) || ''}`)
    .join('，')
  const period = derivation.period ? ` · 近${derivation.period.days}天(${derivation.period.time_property})` : ''
  return `${derivation.relation_type_name || '-'} · ${operator}${target}${period}${filters ? ` · ${filters}` : ''}`
}

defineExpose({ openDerivedForm })

watch(showDerivedForm, value => {
  if (!value) derivedError.value = ''
})

</script>

<template>
  <div class="flex flex-col gap-1.5">
    <!-- 表头 -->
    <div class="flex items-center gap-2 text-[11px] font-medium text-slate-400">
      <span class="w-36 shrink-0">属性名</span>
      <span class="w-28 shrink-0">展示名</span>
      <span class="w-28 shrink-0">值类型</span>
      <span class="w-14 shrink-0 text-center">主键</span>
      <span class="w-14 shrink-0 text-center">标题</span>
      <span class="w-20 shrink-0 text-center">数据字典</span>
      <span class="min-w-0 flex-1">描述</span>
      <span class="w-8 shrink-0"></span>
    </div>
    <!-- 属性行 -->
    <div v-for="{ row, index } in normalRows" :key="index" class="flex items-center gap-2">
      <el-input
        v-model="row.property_name"
        size="small"
        :disabled="isFrozen(row.property_name) || isDerived(row)"
        placeholder="如 order_no"
        class="!w-36 shrink-0 font-mono"
        @focus="onNameFocus(row)"
        @change="onNameChange(row)"
      />
      <el-input v-model="row.display_name" size="small" placeholder="展示名" class="!w-28 shrink-0" />
      <el-tooltip v-if="isDerived(row)" content="派生属性：只读、查询时计算、不映射物理列" placement="top">
        <el-tag size="small" type="warning" effect="plain" class="shrink-0">派生</el-tag>
      </el-tooltip>
      <el-select
        v-model="row.value_type"
        size="small"
        class="!w-28 shrink-0"
        :disabled="isDerived(row)"
        :empty-values="[null, undefined]"
        @change="onValueTypeChange(row)"
      >
        <el-option v-for="t in ONTOLOGY_VALUE_TYPES" :key="t" :label="t" :value="t" />
      </el-select>
      <div class="flex w-14 shrink-0 justify-center">
        <el-checkbox
          v-model="row.is_identifier"
          :disabled="isFrozen(row.property_name) || row.value_type === 'Decimal' || isDerived(row)"
          :title="row.value_type === 'Decimal' ? 'Decimal 为浮点/小数类型，禁止作为标识属性' : undefined"
          @change="(checked: boolean | string | number) => onIdentifierChange(row, checked)"
        />
      </div>
      <div class="flex w-14 shrink-0 justify-center">
        <el-checkbox
          v-model="row.is_title"
          :disabled="isFrozen(row.property_name) || (titleLocked && !row.is_title) || isDerived(row)"
          @change="(checked: boolean | string | number) => onTitleChange(row, checked)"
        />
      </div>
      <div class="flex w-20 shrink-0 justify-center">
        <el-button
          v-if="hasPropertyDictionary(row.dictionary)"
          size="small"
          plain
          type="primary"
          class="!h-7 max-w-full !px-2"
          :title="
            row.dictionary_source
              ? `查看 ${row.dictionary_source.table}.${row.dictionary_source.column} 的数据字典`
              : '查看数据字典'
          "
          @click="openPropertyDictionary(row)"
        >
          <i class="fa-solid fa-book text-[10px]"></i>
          <span class="truncate">详情</span>
        </el-button>
        <el-tooltip
          v-else-if="row.value_type === 'enum'"
          :content="
            row.enum_ref
              ? `历史属性引用 ${row.enum_ref}；物化以物理列数据字典为准`
              : '保存并绑定物理表或 View 后，物化时继承映射物理列的数据字典'
          "
          placement="top"
        >
          <el-tag size="small" effect="plain" :type="row.enum_ref ? 'info' : 'warning'" class="max-w-full">
            <span class="block truncate">{{ row.enum_ref || '待物化' }}</span>
          </el-tag>
        </el-tooltip>
        <span v-else class="text-[11px] text-slate-400">-</span>
      </div>
      <el-input v-model="row.description" size="small" maxlength="255" placeholder="属性描述（可选）" class="min-w-0 flex-1" />
      <div class="w-8 shrink-0 text-right">
        <el-button
          link
          size="small"
          type="danger"
          :disabled="isFrozen(row.property_name)"
          @click="removeRow(index)"
        >
          <i class="fa-solid fa-trash text-[11px]"></i>
        </el-button>
      </div>
    </div>
    <div
      v-if="normalRows.length === 0"
      class="rounded border border-dashed border-slate-200 py-4 text-center text-xs text-slate-400"
    >
      暂无普通属性，请至少添加一个标识属性作为主键
    </div>
    <div v-if="canUseDerived || derivedRows.length" class="mt-3 border-t border-slate-200 pt-3">
      <div class="mb-1.5 flex items-center justify-between">
        <span class="text-[11px] font-medium text-slate-600">
          派生属性
          <span class="ml-1 font-normal text-slate-400">（仅当前对象行内字段的只读表达式）</span>
        </span>
        <el-button
          link
          size="small"
          type="primary"
          class="!p-0 text-[11px]"
          :disabled="!canUseDerived"
          @click="openDerivedForm()"
        >
          <i class="fa-solid fa-wand-magic-sparkles text-[10px]"></i> 添加派生属性
        </el-button>
      </div>
      <div
        v-for="{ row, index } in derivedRows"
        :key="`derived-${index}`"
        class="flex flex-wrap items-center gap-2 border-t border-slate-100 py-1.5 pl-2 first:border-t-0"
      >
        <span class="w-40 shrink-0 truncate font-mono text-[11px] text-slate-700">{{ row.property_name }}</span>
        <span class="w-28 shrink-0 truncate text-[11px] text-slate-600">{{ row.display_name || '-' }}</span>
        <el-tag size="small" :type="isLegacyDerived(row) ? 'info' : 'warning'" effect="plain">
          {{ isLegacyDerived(row) ? '旧关系派生' : '表达式' }}
        </el-tag>
        <span class="text-[11px] text-slate-500">{{ row.value_type }}</span>
        <span class="w-32 shrink-0 truncate text-[11px] text-slate-500">{{ row.description || '-' }}</span>
        <span class="min-w-0 flex-1 truncate text-[11px] text-slate-400">{{ derivationSummary(row) }}</span>
        <el-button
          v-if="!isLegacyDerived(row)"
          link
          size="small"
          type="primary"
          @click="openDerivedForm(row, index)"
        >
          编辑
        </el-button>
        <span v-else class="text-[11px] text-slate-400">只读兼容</span>
        <el-button link size="small" type="danger" @click="removeRow(index)">
          <i class="fa-solid fa-trash text-[11px]"></i>
        </el-button>
      </div>
    </div>

    <el-dialog
      v-model="showDerivedForm"
      :title="editingDerivedIndex >= 0 ? '编辑派生属性' : '添加派生属性'"
      width="680px"
      append-to-body
      destroy-on-close
    >
      <div class="mb-2 rounded-md border border-slate-200 bg-slate-50 p-2 text-[11px] leading-5 text-slate-500">
        表达式只使用当前对象字段，不支持关联和聚合。
      </div>
      <div class="grid grid-cols-2 gap-2">
        <el-input
          v-model="derivedForm.property_name"
          size="small"
          placeholder="属性名（如 discounted_amount）"
          class="font-mono"
        />
        <el-input v-model="derivedForm.display_name" size="small" placeholder="展示名" />
        <el-select v-model="derivedForm.value_type" size="small" placeholder="值类型">
          <el-option v-for="type in BUILTIN_VALUE_TYPES" :key="type" :label="type" :value="type" />
        </el-select>
        <el-input v-model="derivedForm.description" size="small" placeholder="解释（可选）" />
      </div>
      <div class="mt-3">
        <div class="mb-1 text-[11px] text-slate-500">表达式</div>
        <el-input
          v-model="derivedForm.expression"
          type="textarea"
          :rows="4"
          maxlength="4000"
          show-word-limit
          class="font-mono"
          placeholder="CASE WHEN status = 'paid' THEN amount * 2 ELSE 0 END"
        />
      </div>
      <div v-if="derivedError" class="mt-1.5 text-[11px] text-red-600">{{ derivedError }}</div>
      <template #footer>
        <el-button size="small" @click="showDerivedForm = false">取消</el-button>
        <el-button size="small" type="primary" @click="submitDerived">
          {{ editingDerivedIndex >= 0 ? '保存修改' : '添加' }}
        </el-button>
      </template>
    </el-dialog>

    <ColumnDictEditDialog
      v-model:visible="dictionaryDialogVisible"
      :datasource-id="dictionaryTarget.datasourceId"
      :table-name="dictionaryTarget.tableName"
      :column-name="dictionaryTarget.columnName"
      admin-mode
      @saved="onPropertyDictionarySaved"
    />
  </div>
</template>
