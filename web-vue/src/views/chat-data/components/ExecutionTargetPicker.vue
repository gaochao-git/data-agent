<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { ExecutionTargetOption } from '../types'

interface Props {
  modelValue: string[]
  targets: ExecutionTargetOption[]
  multiple?: boolean
  compact?: boolean
  fullWidth?: boolean
  hideIcon?: boolean
  inline?: boolean
  rootLabel?: string
}

const props = withDefaults(defineProps<Props>(), {
  multiple: true,
  compact: false,
  fullWidth: false,
  hideIcon: false,
  inline: false,
  rootLabel: '数据源组',
})

const emit = defineEmits<{
  'update:modelValue': [value: string[]]
}>()

const visible = ref(false)
const searchText = ref('')
const pendingSelectedIds = ref<string[]>([])
const selectedIdSet = computed(() => new Set(pendingSelectedIds.value))
const getTargetName = (target: ExecutionTargetOption) => target.org_name || target.label || target.member_datasource_id
const getTargetOrgCode = (target: ExecutionTargetOption) => target.org_code || target.member_datasource_id || '-'
const getTargetDataZoneLabel = (target: ExecutionTargetOption) => {
  if (target.data_zone === 'external') return '外部数据区'
  if (target.data_zone === 'internal') return '内部数据区'
  return ''
}
const getTargetDataZoneBadgeClass = (target: ExecutionTargetOption) => {
  if (target.data_zone === 'external') return 'border-amber-200 bg-amber-50 text-amber-700'
  if (target.data_zone === 'internal') return 'border-emerald-200 bg-emerald-50 text-emerald-700'
  return ''
}
const filteredTargets = computed(() => {
  const keyword = searchText.value.trim().toLowerCase()
  if (!keyword) return props.targets
  return props.targets.filter((item) => {
    const label = String(getTargetName(item)).toLowerCase()
    const orgCode = String(getTargetOrgCode(item)).toLowerCase()
    const dataZone = `${item.data_zone || ''} ${getTargetDataZoneLabel(item)}`.toLowerCase()
    return label.includes(keyword) || orgCode.includes(keyword) || dataZone.includes(keyword)
  })
})

// 搜索态下全选/清空只作用于当前筛出的执行对象，避免误选中或误清空被筛选隐藏的机构。
const allSelected = computed(() => (
  filteredTargets.value.length > 0
  && filteredTargets.value.every(item => selectedIdSet.value.has(item.member_datasource_id))
))
const hasFilteredSelection = computed(() => (
  filteredTargets.value.some(item => selectedIdSet.value.has(item.member_datasource_id))
))
const partiallySelected = computed(() => hasFilteredSelection.value && !allSelected.value)

const selectedSummary = computed(() => {
  const selectedTargets = props.targets.filter(item => props.modelValue.includes(item.member_datasource_id))
  if (selectedTargets.length === 0) return '未选择'
  if (selectedTargets.length === 1) return selectedTargets[0]?.label || '已选择 1 个'
  return `${selectedTargets[0]?.label || '已选择'} 等 ${selectedTargets.length} 个`
})

const syncPendingSelection = () => {
  const matchedIds = props.modelValue.filter(id =>
    props.targets.some(item => item.member_datasource_id === id)
  )
  pendingSelectedIds.value = props.multiple ? matchedIds : matchedIds.slice(0, 1)
}

watch(
  () => [props.modelValue.join(','), props.targets.map(item => item.member_datasource_id).join(',')],
  () => {
    syncPendingSelection()
  },
  { immediate: true }
)

watch(
  () => props.targets.map(item => item.member_datasource_id).join(','),
  () => {
    // 切换数据源组后执行对象列表整体变化，清掉旧搜索词，避免新组只显示“无匹配”。
    searchText.value = ''
  },
)

const openDialog = () => {
  syncPendingSelection()
  searchText.value = ''
  visible.value = true
}

const handleToggleSelect = (datasourceId: string, checked: boolean) => {
  let nextValue: string[] = []
  if (checked && !props.multiple) {
    nextValue = [datasourceId]
  } else if (checked) {
    nextValue = Array.from(new Set([...pendingSelectedIds.value, datasourceId]))
  } else {
    nextValue = pendingSelectedIds.value.filter(id => id !== datasourceId)
  }
  pendingSelectedIds.value = nextValue
  if (props.inline) {
    emit('update:modelValue', nextValue)
  }
}

const handleSelectAll = () => {
  if (!props.multiple) return
  if (filteredTargets.value.length === 0) return
  const nextValue = Array.from(new Set([
    ...pendingSelectedIds.value,
    ...filteredTargets.value.map(item => item.member_datasource_id),
  ]))
  pendingSelectedIds.value = nextValue
  if (props.inline) {
    emit('update:modelValue', nextValue)
  }
}

const handleClearAll = () => {
  const filteredIds = new Set(filteredTargets.value.map(item => item.member_datasource_id))
  const nextValue = pendingSelectedIds.value.filter(id => !filteredIds.has(id))
  pendingSelectedIds.value = nextValue
  if (props.inline) {
    emit('update:modelValue', nextValue)
  }
}

const handleRootToggle = (checked: boolean) => {
  if (!props.multiple) return
  if (checked) {
    handleSelectAll()
  } else {
    handleClearAll()
  }
}

const toggleRowSelection = (datasourceId: string) => {
  if (!props.multiple) {
    handleToggleSelect(datasourceId, true)
    return
  }
  handleToggleSelect(datasourceId, !selectedIdSet.value.has(datasourceId))
}

const handleConfirm = () => {
  if (props.targets.length > 0 && pendingSelectedIds.value.length === 0) {
    ElMessage.warning('请选择执行对象')
    return
  }
  emit('update:modelValue', pendingSelectedIds.value)
  visible.value = false
}
</script>

<template>
  <div v-if="inline">
    <div class="rounded-lg border border-slate-200 bg-white">
      <div class="flex min-h-11 items-center gap-3 border-b border-slate-100 px-3 text-[13px] text-slate-700">
        <input
          v-if="multiple"
          type="checkbox"
          class="shrink-0"
          :disabled="filteredTargets.length === 0"
          :title="searchText.trim() ? '全选当前筛选结果' : '全选执行对象'"
          :checked="allSelected"
          :indeterminate.prop="partiallySelected"
          data-testid="execution-target-select-all"
          @change="handleRootToggle(($event.target as HTMLInputElement).checked)"
        />
        <i class="fa-solid fa-database shrink-0 text-[13px] text-slate-400"></i>
        <span class="min-w-0 max-w-[40%] truncate font-medium" :title="rootLabel">{{ rootLabel }}</span>
        <div class="flex h-8 min-w-0 flex-1 items-center gap-2 rounded-md border border-slate-200 bg-white px-2.5">
          <i class="fa-solid fa-magnifying-glass shrink-0 text-[11px] text-slate-400"></i>
          <input
            v-model="searchText"
            type="text"
            class="min-w-0 flex-1 border-none bg-transparent text-[12px] text-slate-700 outline-none placeholder:text-slate-400"
            placeholder="搜索机构名称或编码"
            aria-label="搜索执行对象"
            data-testid="execution-target-search"
          />
          <button
            v-if="searchText"
            type="button"
            class="flex h-5 w-5 shrink-0 items-center justify-center rounded text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-600"
            title="清空搜索"
            aria-label="清空搜索"
            data-testid="execution-target-search-clear"
            @click="searchText = ''"
          >
            <i class="fa-solid fa-xmark text-[11px]"></i>
          </button>
        </div>
        <span class="shrink-0 text-[12px] text-slate-400">{{ pendingSelectedIds.length }}/{{ targets.length }}</span>
      </div>

      <div class="max-h-[420px] overflow-auto py-1">
        <div
          v-for="target in filteredTargets"
          :key="target.member_datasource_id"
          class="ml-4 flex min-h-10 cursor-pointer items-center gap-3 px-3 py-2 text-[13px] text-slate-700 transition-colors hover:bg-slate-50"
          data-testid="execution-target-row"
          @click="toggleRowSelection(target.member_datasource_id)"
        >
          <input
            :type="multiple ? 'checkbox' : 'radio'"
            :checked="selectedIdSet.has(target.member_datasource_id)"
            name="execution-target-inline"
            @click.stop
            @change="handleToggleSelect(target.member_datasource_id, ($event.target as HTMLInputElement).checked)"
          />
          <span class="flex min-w-0 flex-1 items-center gap-2">
            <span class="min-w-0 truncate" :title="getTargetName(target)">{{ getTargetName(target) }}</span>
            <span
              v-if="getTargetDataZoneLabel(target)"
              :class="[
                'shrink-0 whitespace-nowrap rounded border px-1.5 py-0.5 text-[11px] leading-none',
                getTargetDataZoneBadgeClass(target),
              ]"
              data-zone-badge
            >{{ getTargetDataZoneLabel(target) }}</span>
          </span>
          <span class="max-w-[180px] shrink-0 truncate font-mono text-[12px] text-slate-500" :title="getTargetOrgCode(target)">
            {{ getTargetOrgCode(target) }}
          </span>
        </div>
        <div v-if="filteredTargets.length === 0" class="px-4 py-8 text-center text-[13px] text-slate-400">
          暂无匹配执行对象
        </div>
      </div>
    </div>
  </div>

  <template v-else>
    <button
      :class="[
        'flex items-center gap-2 border border-[#e3e5eb] rounded bg-white text-[#21252C] cursor-pointer transition-all duration-150 hover:bg-[#f0f1f3]',
        compact ? 'h-[28px] px-2.5 text-[12px]' : 'h-[24px] px-3 text-[12px] max-w-[320px]',
        fullWidth ? 'w-full min-w-0' : ''
      ]"
      @click="openDialog"
    >
      <i v-if="!hideIcon" class="fa-solid fa-database text-[11px] text-[#6b7280]"></i>
      <span class="truncate">{{ selectedSummary }}</span>
      <i class="fa-solid fa-angle-down text-[10px] text-[#9ca3af]"></i>
    </button>

    <el-dialog v-model="visible" title="选择执行对象" width="520px" append-to-body>
      <div class="flex items-center justify-between mb-3">
        <div v-if="multiple" class="flex items-center gap-2">
          <button
            class="h-8 px-3 border rounded text-[12px] cursor-pointer transition-all duration-150 border-[#e5e7eb] bg-white text-[#374151] disabled:opacity-50 disabled:cursor-not-allowed"
            :disabled="filteredTargets.length === 0 || allSelected"
            :title="searchText.trim() ? '全选当前筛选结果' : '全选执行对象'"
            @click="handleSelectAll"
          >
            全选
          </button>
          <button
            class="h-8 px-3 border rounded text-[12px] cursor-pointer transition-all duration-150 border-[#e5e7eb] bg-white text-[#374151] disabled:opacity-50 disabled:cursor-not-allowed"
            :disabled="!hasFilteredSelection"
            :title="searchText.trim() ? '清空当前筛选结果' : '清空已选执行对象'"
            @click="handleClearAll"
          >
            清空
          </button>
        </div>
        <span class="text-[12px] text-[#6b7280]">
          {{ multiple ? `已选 ${pendingSelectedIds.length} 个` : (selectedSummary === '未选择' ? '未选择执行对象' : `当前：${selectedSummary}`) }}
        </span>
      </div>

      <div class="mb-3 flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 h-9">
        <i class="fa-solid fa-magnifying-glass text-[12px] text-slate-400"></i>
        <input
          v-model="searchText"
          type="text"
          class="flex-1 border-none bg-transparent text-[13px] text-slate-700 outline-none"
          placeholder="搜索执行对象"
        />
      </div>

      <el-table :data="filteredTargets" border max-height="420" @row-click="(row: ExecutionTargetOption) => toggleRowSelection(row.member_datasource_id)">
        <el-table-column label="选择" width="72" align="center">
          <template #default="{ row }">
            <input
              :type="multiple ? 'checkbox' : 'radio'"
              :checked="selectedIdSet.has(row.member_datasource_id)"
              name="execution-target-dialog"
              @click.stop
              @change="handleToggleSelect(row.member_datasource_id, ($event.target as HTMLInputElement).checked)"
            />
          </template>
        </el-table-column>
        <el-table-column prop="org_name" label="名称" min-width="180">
          <template #default="{ row }">
            <span class="flex min-w-0 items-center gap-2">
              <span class="min-w-0 truncate">{{ getTargetName(row) }}</span>
              <span
                v-if="getTargetDataZoneLabel(row)"
                :class="[
                  'shrink-0 whitespace-nowrap rounded border px-1.5 py-0.5 text-[11px] leading-none',
                  getTargetDataZoneBadgeClass(row),
                ]"
                data-zone-badge
              >{{ getTargetDataZoneLabel(row) }}</span>
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="org_code" label="机构编码" min-width="160">
          <template #default="{ row }">
            {{ getTargetOrgCode(row) }}
          </template>
        </el-table-column>
      </el-table>

      <template #footer>
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" @click="handleConfirm">确定</el-button>
      </template>
    </el-dialog>
  </template>
</template>
