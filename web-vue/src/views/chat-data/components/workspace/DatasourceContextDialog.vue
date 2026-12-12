<script setup lang="ts">
/**
 * 数据源组 / 执行对象选择弹窗：辅助查询底栏上下文条的编辑入口。
 * 打开状态与草稿态都在页面工作区状态里，弹窗只负责渲染与确认。
 */
import ExecutionTargetPicker from '../ExecutionTargetPicker.vue'
import { useChatDataWorkspace } from '../../composables/useChatDataWorkspace'

const {
  showContextSelectorDialog,
  datasources,
  draftSelectedDatasourceId,
  draftSelectedMemberDatasourceIds,
  draftExecutionTargets,
  canChangeDraftDatasource,
  datasourceSelectLockReason,
  confirmContextSelector,
} = useChatDataWorkspace()
</script>

<template>
  <el-dialog
    v-model="showContextSelectorDialog"
    width="520px"
    title="选择数据源组和执行对象"
  >
    <div class="space-y-4">
      <div>
        <div class="mb-2 text-[13px] font-medium text-slate-700">当前数据源组</div>
        <el-select
          v-model="draftSelectedDatasourceId"
          class="w-full"
          :disabled="!canChangeDraftDatasource"
          placeholder="请选择数据源组"
          filterable
        >
          <el-option
            v-for="ds in datasources"
            :key="ds.id"
            :value="ds.id"
            :label="ds.group_name || ds.id"
          />
        </el-select>
        <div
          v-if="datasourceSelectLockReason"
          class="mt-1.5 flex items-start gap-1.5 text-xs text-slate-500"
        >
          <i class="fa-solid fa-circle-info mt-0.5 shrink-0 text-[11px]"></i>
          <span>{{ datasourceSelectLockReason }}</span>
        </div>
      </div>

      <div>
        <div class="mb-2 text-[13px] font-medium text-slate-700">执行对象</div>
        <ExecutionTargetPicker
          v-if="draftExecutionTargets.length > 0"
          v-model="draftSelectedMemberDatasourceIds"
          :targets="draftExecutionTargets"
          :multiple="true"
          inline
        />
        <div
          v-else
          class="flex h-10 items-center rounded-lg border border-slate-200 bg-slate-50 px-3 text-[13px] text-slate-800"
        >
          {{ draftExecutionTargets[0]?.label || '暂无执行对象' }}
        </div>
      </div>
    </div>

    <template #footer>
      <div class="flex items-center justify-end gap-2">
        <button
          class="h-9 rounded-lg border border-slate-200 bg-white px-4 text-[13px] text-slate-600 transition-all hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
          @click="showContextSelectorDialog = false"
        >
          取消
        </button>
        <button
          class="h-9 rounded-lg border border-[#1677FF] bg-[#1677FF] px-4 text-[13px] text-white transition-all hover:bg-[#3d8bfd] disabled:cursor-not-allowed disabled:opacity-60"
          @click="confirmContextSelector"
        >
          确定
        </button>
      </div>
    </template>
  </el-dialog>
</template>
