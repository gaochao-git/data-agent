<script setup lang="ts">
/**
 * 属性 → 物理列映射器：以对象已有属性为行，逐行显式选择物理列。
 * 属性定义（展示名/类型/主键/标题）由属性编辑器维护，这里只建立映射，不再从物理列反向生成属性；
 * 应用映射时，父表单会把源表列备注回填到仍为空的属性描述中，不覆盖人工已填写的描述。
 */
import { computed, ref, watch } from 'vue'
import type { PropType } from 'vue'
import { ElMessage } from 'element-plus'
import type { OntologyPropertyItem, TableInfo } from '../../types'
import { compatibleOntologyValueTypeFromColumn } from './ontologyTableImport'

const props = defineProps({
  table: { type: Object as PropType<TableInfo>, required: true },
  properties: { type: Array as PropType<OntologyPropertyItem[]>, required: true },
  mappings: { type: Object as PropType<Record<string, string>>, required: true },
})

interface ApplyOptions {
  silent?: boolean
}

const emit = defineEmits<{ apply: [mappings: Record<string, string>, options?: ApplyOptions] }>()

const draft = ref<Record<string, string>>({})

const rows = computed(() =>
  props.properties
    .filter((property) => !property.derivation && property.property_name.trim())
    .map((property) => ({
      name: property.property_name.trim(),
      displayName: property.display_name.trim() || property.property_name.trim(),
      valueType: property.value_type,
    })),
)

const columnNames = computed(() => props.table.columns.map((column) => column.name))
const mappedCount = computed(() => rows.value.filter((row) => !!draft.value[row.name]).length)

const rebuildDraft = () => {
  const columns = new Set(columnNames.value)
  const next: Record<string, string> = {}
  for (const row of rows.value) {
    const current = props.mappings[row.name]
    next[row.name] = current && columns.has(current) ? current : ''
  }
  draft.value = next
}

watch(() => [props.table, props.properties, props.mappings], rebuildDraft, {
  deep: true,
  immediate: true,
})

const columnType = (name: string) =>
  props.table.columns.find((column) => column.name === name)?.type || ''

const isCompatible = (valueType: string, columnName: string) => {
  const expected = compatibleOntologyValueTypeFromColumn(columnType(columnName))
  if (!expected) return true
  return valueType === expected || (valueType === 'enum' && expected === 'String')
}

const collectMappings = (notify: boolean): Record<string, string> | null => {
  const next: Record<string, string> = {}
  const owners = new Map<string, string>()
  for (const row of rows.value) {
    const columnName = (draft.value[row.name] || '').trim()
    if (!columnName) continue
    if (!columnNames.value.includes(columnName)) {
      if (notify) ElMessage.warning(`属性 ${row.name} 选择的物理列不存在: ${columnName}`)
      return null
    }
    const owner = owners.get(columnName)
    if (owner) {
      if (notify) ElMessage.warning(`物理列 ${columnName} 已被属性 ${owner} 映射，同一列不能重复映射`)
      return null
    }
    if (!isCompatible(row.valueType, columnName)) {
      if (notify) {
        ElMessage.warning(
          `属性 ${row.name} 类型 ${row.valueType} 与物理列 ${columnName} 类型 ${columnType(columnName)} 不兼容`,
        )
      }
      return null
    }
    owners.set(columnName, row.name)
    next[row.name] = columnName
  }
  return next
}

const mappingsEqual = (left: Record<string, string>, right: Record<string, string>): boolean => {
  const leftEntries = Object.entries(left)
    .filter(([, value]) => value)
    .sort(([a], [b]) => a.localeCompare(b))
  const rightEntries = Object.entries(right)
    .filter(([, value]) => value)
    .sort(([a], [b]) => a.localeCompare(b))
  return JSON.stringify(leftEntries) === JSON.stringify(rightEntries)
}

const applyMappings = () => {
  const next = collectMappings(true)
  if (!next) return
  emit('apply', next)
}

/** 保存前把尚未点击“应用映射”的草稿合并到父表单；校验不通过时由组件负责提示。 */
const syncMappings = (): boolean => {
  const next = collectMappings(true)
  if (!next) return false
  if (!mappingsEqual(next, props.mappings)) emit('apply', next, { silent: true })
  return true
}

defineExpose({ syncMappings })
</script>

<template>
  <div class="mt-3 overflow-hidden rounded-md border border-slate-200 bg-white">
    <div
      class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50 px-3 py-2"
    >
      <div class="flex min-w-0 items-center gap-2">
        <span class="text-xs font-medium text-slate-700">属性映射</span>
        <span class="text-[11px] text-slate-400">
          共 {{ rows.length }} 个属性 · 已映射 {{ mappedCount }} 个
        </span>
      </div>
      <el-button
        size="small"
        type="primary"
        data-testid="ontology-mapping-apply"
        :disabled="rows.length === 0"
        @click="applyMappings"
      >
        应用映射 {{ mappedCount }}
      </el-button>
    </div>

    <div class="max-h-[360px] overflow-auto">
      <table class="w-full min-w-[480px] table-fixed border-separate border-spacing-0 text-[11px]">
        <thead>
          <tr class="sticky top-0 z-[1] bg-slate-50 text-left text-[11px] font-medium text-slate-500">
            <th class="border-b border-slate-100 px-3 py-1.5">属性名</th>
            <th class="w-[240px] border-b border-slate-100 px-3 py-1.5">物理列</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.name" data-testid="ontology-mapping-row" class="align-middle">
            <td class="border-b border-slate-100 px-3 py-1.5">
              <div class="truncate font-mono text-slate-700" :title="row.name">{{ row.name }}</div>
              <div v-if="row.displayName !== row.name" class="truncate text-[10px] text-slate-400">
                {{ row.displayName }}
              </div>
            </td>
            <td class="border-b border-slate-100 px-3 py-1.5">
              <el-select
                v-model="draft[row.name]"
                size="small"
                clearable
                filterable
                placeholder="未映射"
                data-testid="ontology-mapping-select"
              >
                <el-option v-for="name in columnNames" :key="name" :label="name" :value="name" />
              </el-select>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="rows.length === 0" class="px-3 py-8 text-center text-xs text-slate-400">
        当前对象还没有可映射的普通属性，请先在属性编辑器里添加属性
      </div>
    </div>
    <div class="border-t border-slate-100 bg-white px-3 py-1.5 text-[11px] text-slate-400">
      选择后可直接保存，保存时会自动应用映射并回填空白属性描述；也可先点击“应用映射”检查映射。留空表示暂不映射。
    </div>
  </div>
</template>
