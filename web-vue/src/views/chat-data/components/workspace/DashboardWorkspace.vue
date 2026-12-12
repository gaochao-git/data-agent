<script setup lang="ts">
/**
 * 数据看板工作区：左侧看板列表 + 右侧看板编辑器。
 * 未选中看板时主内容区给出选择提示（与原页面行为一致）。
 */
import DashboardPanel from '../sidebars/DashboardPanel.vue'
import DashboardEditor from '../Dashboard/DashboardEditor.vue'
import AssistantWorkspace from './AssistantWorkspace.vue'
import { useChatDataWorkspace } from '../../composables/useChatDataWorkspace'

const {
  datasources,
  selectedDatasourceId,
  currentUser,
  dashboards,
  activeDashboardId,
  loadingDefaultDashboard,
  closeDashboard,
  handleDashboardsChange,
} = useChatDataWorkspace()

const tabs = [{ key: 'dashboard', label: '数据看板' }]
</script>

<template>
  <AssistantWorkspace :tabs="tabs" active-tab="dashboard">
    <div class="sidebar-unified-shell h-full">
      <DashboardPanel
        :selected-dashboard-id="activeDashboardId"
        :dashboards="dashboards"
        :loading="loadingDefaultDashboard"
        :current-user-id="currentUser.id"
        @open-dashboard="activeDashboardId = $event"
        @dashboards-change="handleDashboardsChange"
      />
    </div>

    <template #content>
      <DashboardEditor
        v-if="activeDashboardId"
        :key="activeDashboardId"
        :dashboard-id="activeDashboardId"
        :datasource-id="selectedDatasourceId"
        :datasources="datasources"
        :current-user-id="currentUser.id"
        class="h-full"
        @close="closeDashboard"
      />
      <div v-else class="flex h-full items-center justify-center text-sm text-slate-400">
        请选择左侧数据看板
      </div>
    </template>
  </AssistantWorkspace>
</template>
