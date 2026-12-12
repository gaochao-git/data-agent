<script setup lang="ts">
/**
 * 语义模型配置页签：顶部数据源组/语义模型选择条 + 全宽建模面板。
 * 该页签不占用左侧栏空间，正文用整页宽度。
 */
import { computed } from 'vue'
import SemanticConfigPanel from '../SemanticConfigPanel.vue'
import { useChatDataWorkspace } from '../../composables/useChatDataWorkspace'
import { formatSemanticConfigOptionLabel } from '../../utils'
import { resolveDatasourceType } from '../../utils/datasourceSchema'

const emit = defineEmits<{
  close: []
}>()

const {
  datasources,
  selectedDatasourceId,
  metricSemanticConfigs,
  metricSelectedSemanticConfigId,
  currentMetricSemanticConfig,
  loadingMetricSemanticConfigs,
  creatingMetricConfig,
  metricConfigPanelKey,
  metricConfigDatasource,
  canCreateUserSemanticModel,
  loadMetricSemanticConfigs,
  loadSemanticConfigs,
  createMetricConfig,
} = useChatDataWorkspace()

const handleConfigChange = () => {
  void loadMetricSemanticConfigs()
  void loadSemanticConfigs()
}

// 下拉收起后输入框展示选中项文案：序号按完整列表口径，与下拉选项一致
const currentMetricConfigLabel = computed(() => {
  const config = currentMetricSemanticConfig.value
  if (!config) return ''
  const index = metricSemanticConfigs.value.findIndex(item => item.id === config.id)
  return formatSemanticConfigOptionLabel(config, index)
})
</script>

<template>
  <div class="flex h-full min-h-0 flex-col overflow-hidden bg-[#F5F7FA]">
    <div class="flex h-12 shrink-0 flex-nowrap items-center gap-3 border-b border-slate-200 bg-white px-4">
      <span class="shrink-0 whitespace-nowrap text-[13px] font-medium text-slate-700">数据源组</span>
      <select
        v-model="selectedDatasourceId"
        class="h-8 w-[320px] max-w-[28vw] shrink-0 rounded-lg border border-slate-200 bg-white px-3 text-[13px] text-slate-800 outline-none"
      >
        <option v-if="datasources.length === 0" value="">暂无数据源</option>
        <option v-for="ds in datasources" :key="ds.id" :value="ds.id">
          {{ ds.group_name }}
        </option>
      </select>
      <span class="ml-4 shrink-0 whitespace-nowrap text-[13px] font-medium text-slate-700">语义模型</span>
      <el-select
        v-model="metricSelectedSemanticConfigId"
        class="min-w-0 flex-1"
        filterable
        :loading="loadingMetricSemanticConfigs"
        :disabled="loadingMetricSemanticConfigs || metricSemanticConfigs.length === 0"
        :title="currentMetricConfigLabel"
        placeholder="请选择语义模型"
        loading-text="加载中"
        no-data-text="暂无语义模型"
        fit-input-width
        popper-class="chatdata-semantic-config-select-popper"
      >
        <el-option
          v-for="(config, configIndex) in metricSemanticConfigs"
          :key="config.id"
          :value="config.id"
          :label="formatSemanticConfigOptionLabel(config, configIndex)"
          :title="formatSemanticConfigOptionLabel(config, configIndex)"
        />
      </el-select>
      <!-- 页签可见性已由功能开关统一控制（关闭时整页签隐藏），按钮恢复为常显，避免开关双重裁决 -->
      <button
        class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border-none bg-blue-500 text-[13px] text-white transition-all hover:bg-blue-600 disabled:cursor-not-allowed disabled:opacity-60"
        title="新建语义模型"
        :disabled="!selectedDatasourceId || creatingMetricConfig"
        @click="createMetricConfig"
      >
        <i :class="['fa-solid', creatingMetricConfig ? 'fa-spinner fa-spin' : 'fa-plus']"></i>
      </button>
    </div>

    <div class="min-h-0 flex-1">
      <SemanticConfigPanel
        v-if="selectedDatasourceId"
        :key="`${selectedDatasourceId}-${metricConfigPanelKey}`"
        :datasource-id="selectedDatasourceId"
        :datasource-name="metricConfigDatasource?.group_name || ''"
        :datasource-type="resolveDatasourceType(metricConfigDatasource)"
        :tables="metricConfigDatasource?.ds_tables || []"
        :selected-config-id="metricSelectedSemanticConfigId"
        :allow-create="canCreateUserSemanticModel"
        hide-dataset-selector
        embedded
        @config-change="handleConfigChange"
        @update:selected-config-id="metricSelectedSemanticConfigId = $event"
        @close="emit('close')"
      />
      <div v-else class="flex h-full items-center justify-center text-sm text-slate-400">
        请选择数据源组
      </div>
    </div>
  </div>
</template>
