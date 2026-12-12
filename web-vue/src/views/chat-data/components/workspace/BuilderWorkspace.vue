<script setup lang="ts">
/**
 * 可视化查询工作区：左侧语义模型/数据表侧栏 + 右侧查询构建器。
 * 状态由页面 provide 的 useChatDataWorkspace 提供，组件只负责布局与子组件事件接线。
 */
import { ref } from 'vue'
import QueryBuilder from '../QueryBuilder/index.vue'
import BuilderSidebar from '../sidebars/BuilderSidebar.vue'
import AssistantWorkspace from './AssistantWorkspace.vue'
import { useChatDataWorkspace } from '../../composables/useChatDataWorkspace'
import type { BuilderDragFieldData } from '../../types'

const {
  options,
  datasources,
  selectedDatasourceId,
  currentDatasource,
  selectedSemanticConfigId,
  currentSemanticConfig,
  enabledSemanticConfigs,
  loadingSemanticConfigs,
  loadSemanticConfigs,
  selectSemanticConfig,
  initialBuilderConfig,
  executionTargets,
  selectedMemberDatasourceIds,
  showContextBar,
  contextSummary,
  openContextSelector,
} = useChatDataWorkspace()

const tabs = [{ key: 'tables', label: '语义模型' }]

const queryBuilderRef = ref<InstanceType<typeof QueryBuilder> | null>(null)

// BuilderSidebar 拖拽 / 快捷添加事件转给查询构建器
const handleDragStart = (type: 'field', data: BuilderDragFieldData, event: DragEvent) => {
  queryBuilderRef.value?.handleSidebarDragStart(type, data, event)
}
const handleDragEnd = () => {
  queryBuilderRef.value?.handleSidebarDragEnd()
}
const handleAddDimension = (data: BuilderDragFieldData) => {
  queryBuilderRef.value?.addFieldToDimension(data)
}
const handleAddMetric = (data: BuilderDragFieldData) => {
  queryBuilderRef.value?.addFieldToAggregation(data)
}
</script>

<template>
  <AssistantWorkspace
    :tabs="tabs"
    active-tab="tables"
    :show-footer="showContextBar"
    :context-summary="contextSummary"
    @open-context="openContextSelector"
  >
    <div class="sidebar-unified-shell h-full">
      <BuilderSidebar
        :datasource="currentDatasource"
        :semantic-config="currentSemanticConfig"
        :semantic-configs="enabledSemanticConfigs"
        :selected-dataset-id="selectedSemanticConfigId"
        :tables="currentDatasource?.ds_tables || []"
        :loading="loadingSemanticConfigs"
        @drag-start="handleDragStart"
        @drag-end="handleDragEnd"
        @add-dimension="handleAddDimension"
        @add-metric="handleAddMetric"
        @dataset-change="selectSemanticConfig"
        @refresh-semantic-configs="loadSemanticConfigs"
      />
    </div>

    <template #content>
      <QueryBuilder
        ref="queryBuilderRef"
        :datasource-id="selectedDatasourceId"
        :datasource="currentDatasource"
        :datasources="datasources"
        :semantic-config-id="selectedSemanticConfigId"
        :semantic-config="currentSemanticConfig"
        :semantic-configs="enabledSemanticConfigs"
        :initial-builder-config="initialBuilderConfig"
        :execution-targets="executionTargets"
        :execution-target-multiple="true"
        :selected-member-datasource-ids="selectedMemberDatasourceIds"
        :on-sql-change="options?.onSqlChange"
        :hide-chart-panel="!!options?.hideBuilderChartPanel"
        hide-execution-target-selector
        hide-sidebar
        class="h-full"
        @datasource-change="selectedDatasourceId = $event"
        @semantic-config-change="selectSemanticConfig"
        @update:selected-member-datasource-ids="selectedMemberDatasourceIds = $event"
      />
    </template>
  </AssistantWorkspace>
</template>
