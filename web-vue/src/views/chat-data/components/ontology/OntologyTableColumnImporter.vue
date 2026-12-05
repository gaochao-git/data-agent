<script setup lang="ts">
/**
 * 物理表/View 列批量导入器：一次展示全部列，默认勾选尚未映射的列。
 * 导入只增改明确勾选的列，不因取消勾选删除已有属性或映射。
 */
import { computed, ref, watch } from 'vue'
import type { PropType } from 'vue'
import { ElMessage } from 'element-plus'
import type { ColumnInfo, OntologyPropertyItem, TableInfo } from '../../types'
import {
  compatibleOntologyValueTypeFromColumn,
  ontologyValueTypeFromColumn,
  uniqueTablePropertyName,
  type TableColumnImportItem,
} from './ontologyTableImport'
import { ONTOLOGY_NAME_PATTERN, ONTOLOGY_VALUE_TYPES } from './ontologyMeta'

interface TableImportRow {
  column: ColumnInfo
  property: OntologyPropertyItem
  originalPropertyName: string
  imported: boolean
  selected: boolean
}

const props = defineProps({
  table: { type: Object as PropType<TableInfo>, required: true },
  properties: { type: Array as PropType<OntologyPropertyItem[]>, required: true },
  mappings: { type: Object as PropType<Record<string, string>>, required: true },
  frozenNames: { type: Array as PropType<string[]>, default: () => [] },
})

const emit = defineEmits<{ apply: [items: TableColumnImportItem[]] }>()

const rows = ref<TableImportRow[]>([])

const frozenTitleName = computed(() => {
  const frozen = new Set(props.frozenNames)
  return (
    props.properties.find((property) => property.is_title && frozen.has(property.property_name))
      ?.property_name || ''
  )
})

const isRowFrozen = (row: TableImportRow) =>
  !!row.originalPropertyName && props.frozenNames.includes(row.originalPropertyName)

const canSelectRow = (row: TableImportRow) => !isRowFrozen(row)
const selectableRows = computed(() => rows.value.filter(canSelectRow))
const selectedRows = computed(() => rows.value.filter((row) => row.selected))
const allSelectableSelected = computed(
  () => selectableRows.value.length > 0 && selectableRows.value.every((row) => row.selected),
)
const someSelectableSelected = computed(
  () => selectableRows.value.some((row) => row.selected) && !allSelectableSelected.value,
)

const propertyStatus = (row: TableImportRow) => {
  if (row.imported) return '已导入'
  return row.originalPropertyName ? '已有属性' : '待导入'
}

const buildRows = () => {
  const normalProperties = props.properties.filter((property) => !property.derivation)
  const propertyByName = new Map(
    normalProperties.map((property) => [property.property_name, property]),
  )
  const mappingPropertyByColumn = new Map<string, string>()
  for (const [propertyName, columnName] of Object.entries(props.mappings)) {
    if (!mappingPropertyByColumn.has(columnName) && propertyByName.has(propertyName)) {
      mappingPropertyByColumn.set(columnName, propertyName)
    }
  }

  const usedNames = new Set(
    normalProperties.map((property) => property.property_name).filter(Boolean),
  )
  const claimedProperties = new Set<string>()
  const primaryKeys = new Set((props.table.primary_keys || []).flat())
  const primaryKeyColumns = props.table.columns.filter((column) => primaryKeys.has(column.name))
  const hasPrimaryKeyColumn = primaryKeyColumns.length > 0
  const fallbackIdentifierColumn =
    primaryKeyColumns[0]?.name || props.table.columns[0]?.name || ''
  let hasIdentifier = normalProperties.some(
    (property) => property.property_name && property.is_identifier,
  )
  let hasTitle = normalProperties.some((property) => property.property_name && property.is_title)

  rows.value = props.table.columns.map((column, index) => {
    const mappedPropertyName = mappingPropertyByColumn.get(column.name) || ''
    let existing = mappedPropertyName ? propertyByName.get(mappedPropertyName) : undefined
    if (!existing) {
      const direct = propertyByName.get(column.name)
      if (direct && !claimedProperties.has(direct.property_name)) existing = direct
    }
    if (existing) claimedProperties.add(existing.property_name)

    const isNew = !existing
    const identifierDefault =
      isNew &&
      !hasIdentifier &&
      (hasPrimaryKeyColumn
        ? primaryKeys.has(column.name)
        : column.name === fallbackIdentifierColumn)
    const titleDefault = isNew && !hasTitle && column.name === fallbackIdentifierColumn
    if (identifierDefault) hasIdentifier = true
    if (titleDefault) hasTitle = true

    const propertyName =
      existing?.property_name ||
      uniqueTablePropertyName(column, index, usedNames) ||
      `column_${index + 1}`
    const property: OntologyPropertyItem = existing
      ? { ...existing, render_hints: { ...(existing.render_hints || {}) } }
      : {
          property_name: propertyName,
          display_name: column.name.trim(),
          description: '',
          value_type: ontologyValueTypeFromColumn(column.type),
          enum_ref: '',
          render_hints: {},
          is_identifier: identifierDefault,
          is_title: titleDefault,
        }
    const imported = !!mappedPropertyName && !!existing
    return {
      column,
      property,
      originalPropertyName: existing?.property_name || '',
      imported,
      selected: !imported,
    }
  })
}

watch(() => [props.table, props.properties, props.mappings, props.frozenNames], buildRows, {
  deep: true,
  immediate: true,
})

const toggleAll = (event: Event) => {
  const checked = (event.target as HTMLInputElement).checked
  for (const row of selectableRows.value) row.selected = checked
}

const toggleRow = (row: TableImportRow, event: Event) => {
  row.selected = (event.target as HTMLInputElement).checked
}

const toggleTitle = (row: TableImportRow, event: Event) => {
  const checked = (event.target as HTMLInputElement).checked
  row.property.is_title = checked
  if (!checked) return
  for (const other of rows.value) {
    if (other !== row && other.property.is_title && !isRowFrozen(other)) {
      other.property.is_title = false
      other.selected = true
    }
  }
}

const onValueTypeChange = (row: TableImportRow) => {
  if (row.property.value_type === 'Decimal') row.property.is_identifier = false
}

const validateSelectedRows = (): string | null => {
  if (selectedRows.value.length === 0) return '请至少勾选一列'

  const replacedNames = new Set(
    selectedRows.value.map((row) => row.originalPropertyName).filter(Boolean),
  )
  const effectiveProperties = props.properties.filter(
    (property) =>
      !property.derivation && property.property_name && !replacedNames.has(property.property_name),
  )
  const names = new Set(effectiveProperties.map((property) => property.property_name))

  for (const row of selectedRows.value) {
    const name = row.property.property_name.trim()
    if (!ONTOLOGY_NAME_PATTERN.test(name)) {
      ElMessage.warning(
        `物理列 ${row.column.name} 的属性名仅允许字母、数字、下划线，长度 1-128`,
      )
      return 'invalid property name'
    }
    if (names.has(name)) {
      ElMessage.warning(`属性名重复: ${name}`)
      return 'duplicate property name'
    }
    if (row.property.value_type === 'Decimal' && row.property.is_identifier) {
      ElMessage.warning(`物理列 ${row.column.name} 为 Decimal，不能作为标识属性`)
      return 'decimal identifier'
    }
    const expectedType = compatibleOntologyValueTypeFromColumn(row.column.type)
    const isCompatibleEnum = row.property.value_type === 'enum' && expectedType === 'String'
    if (expectedType && row.property.value_type !== expectedType && !isCompatibleEnum) {
      ElMessage.warning(
        `属性 ${name} 类型 ${row.property.value_type} 与物理列 ${row.column.name} 类型 ${row.column.type} 不兼容`,
      )
      return 'incompatible column type'
    }
    names.add(name)
  }

  const titles = [
    ...effectiveProperties.filter((property) => property.is_title),
    ...selectedRows.value.map((row) => row.property).filter((property) => property.is_title),
  ]
  if (titles.length > 1) {
    ElMessage.warning('对象类型至多一个标题属性')
    return 'multiple titles'
  }
  if (
    !effectiveProperties.some((property) => property.is_identifier) &&
    !selectedRows.value.some((row) => row.property.is_identifier)
  ) {
    ElMessage.warning('导入后至少需要一个标识属性（主键）')
    return 'missing identifier'
  }
  return null
}

const applySelection = () => {
  if (validateSelectedRows()) return
  emit(
    'apply',
    selectedRows.value.map((row) => ({
      column_name: row.column.name,
      original_property_name: row.originalPropertyName,
      property: {
        ...row.property,
        property_name: row.property.property_name.trim(),
        display_name: row.property.display_name.trim(),
        render_hints: { ...(row.property.render_hints || {}) },
      },
    })),
  )
}
</script>

<template>
  <div class="mt-3 overflow-hidden rounded-md border border-slate-200 bg-white">
    <div
      class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50 px-3 py-2"
    >
      <div class="flex min-w-0 items-center gap-2">
        <span class="text-xs font-medium text-slate-700">物理列</span>
        <span class="text-[11px] text-slate-400">
          共 {{ rows.length }} 列 · 已映射 {{ rows.filter((row) => row.imported).length }} 列
        </span>
      </div>
      <div class="flex items-center gap-2">
        <label class="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-500">
          <input
            type="checkbox"
            data-testid="ontology-import-select-all"
            :checked="allSelectableSelected"
            :indeterminate="someSelectableSelected"
            :disabled="selectableRows.length === 0"
            @change="toggleAll"
          />
          全选
        </label>
        <el-button
          size="small"
          type="primary"
          data-testid="ontology-import-apply"
          :disabled="selectedRows.length === 0"
          @click="applySelection"
        >
          <i class="fa-solid fa-file-import text-[11px]"></i>
          导入选中 {{ selectedRows.length }} 列
        </el-button>
      </div>
    </div>

    <div class="max-h-[360px] overflow-auto">
      <table class="w-full min-w-[920px] table-fixed border-separate border-spacing-0 text-[11px]">
        <thead>
          <tr
            class="sticky top-0 z-[1] bg-slate-50 text-left text-[11px] font-medium text-slate-500"
          >
            <th class="w-9 border-b border-slate-100 px-2 py-1.5"></th>
            <th class="w-[170px] border-b border-slate-100 px-2 py-1.5">物理列</th>
            <th class="w-[94px] border-b border-slate-100 px-2 py-1.5">数据类型</th>
            <th class="w-[150px] border-b border-slate-100 px-2 py-1.5">属性 API 名</th>
            <th class="w-[132px] border-b border-slate-100 px-2 py-1.5">展示名</th>
            <th class="w-[104px] border-b border-slate-100 px-2 py-1.5">本体类型</th>
            <th class="w-12 border-b border-slate-100 px-1 py-1.5 text-center">主键</th>
            <th class="w-12 border-b border-slate-100 px-1 py-1.5 text-center">标题</th>
            <th class="w-[76px] border-b border-slate-100 px-2 py-1.5">状态</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in rows"
            :key="row.column.name"
            data-testid="ontology-import-row"
            class="align-middle"
            :class="row.imported ? 'bg-slate-50/50' : ''"
          >
            <td class="border-b border-slate-100 px-2 py-1.5 text-center">
              <input
                type="checkbox"
                data-testid="ontology-import-select"
                :checked="row.selected"
                :disabled="!canSelectRow(row)"
                @change="toggleRow(row, $event)"
              />
            </td>
            <td class="border-b border-slate-100 px-2 py-1.5">
              <div class="truncate font-mono text-slate-700" :title="row.column.name">
                {{ row.column.name }}
              </div>
            </td>
            <td class="border-b border-slate-100 px-2 py-1.5">
              <span class="block truncate text-slate-500" :title="row.column.type || '-'">
                {{ row.column.type || '-' }}
              </span>
            </td>
            <td class="border-b border-slate-100 px-2 py-1.5">
              <el-input
                v-model="row.property.property_name"
                size="small"
                maxlength="128"
                placeholder="属性名"
                class="font-mono"
                data-testid="ontology-import-property-name"
                :disabled="isRowFrozen(row)"
              />
            </td>
            <td class="border-b border-slate-100 px-2 py-1.5">
              <el-input
                v-model="row.property.display_name"
                size="small"
                maxlength="128"
                placeholder="展示名"
                data-testid="ontology-import-display-name"
              />
            </td>
            <td class="border-b border-slate-100 px-2 py-1.5">
              <el-select
                v-model="row.property.value_type"
                size="small"
                :empty-values="[null, undefined]"
                data-testid="ontology-import-value-type"
                @change="onValueTypeChange(row)"
              >
                <el-option
                  v-for="type in ONTOLOGY_VALUE_TYPES"
                  :key="type"
                  :label="type"
                  :value="type"
                />
              </el-select>
            </td>
            <td class="border-b border-slate-100 px-1 py-1.5 text-center">
              <input
                v-model="row.property.is_identifier"
                type="checkbox"
                data-testid="ontology-import-identifier"
                :disabled="isRowFrozen(row) || row.property.value_type === 'Decimal'"
                :title="
                  row.property.value_type === 'Decimal' ? 'Decimal 不能作为标识属性' : undefined
                "
              />
            </td>
            <td class="border-b border-slate-100 px-1 py-1.5 text-center">
              <input
                type="checkbox"
                :checked="row.property.is_title"
                data-testid="ontology-import-title"
                :disabled="
                  isRowFrozen(row) ||
                  (!!frozenTitleName && frozenTitleName !== row.originalPropertyName)
                "
                @change="toggleTitle(row, $event)"
              />
            </td>
            <td class="border-b border-slate-100 px-2 py-1.5">
              <el-tag
                size="small"
                effect="plain"
                :type="row.imported ? 'info' : row.originalPropertyName ? 'warning' : 'success'"
              >
                {{ propertyStatus(row) }}
              </el-tag>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="rows.length === 0" class="px-3 py-8 text-center text-xs text-slate-400">
        物理表或 View 暂无列
      </div>
    </div>
    <div class="border-t border-slate-100 bg-white px-3 py-1.5 text-[11px] text-slate-400">
      取消勾选只跳过本次导入，不会删除已有属性或映射
    </div>
  </div>
</template>
