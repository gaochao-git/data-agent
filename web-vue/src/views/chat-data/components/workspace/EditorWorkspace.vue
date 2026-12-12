<script setup lang="ts">
/**
 * SQL 查询工作区：左侧数据表侧栏 + 右侧 SQL 编辑器。
 * 状态由页面 provide 的 useChatDataWorkspace 提供，组件只负责布局与子组件事件接线。
 */
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import SqlEditor from '../SqlEditor.vue'
import EditorSidebar from '../sidebars/EditorSidebar.vue'
import AssistantWorkspace from './AssistantWorkspace.vue'
import { useChatDataWorkspace } from '../../composables/useChatDataWorkspace'

const {
  options,
  selectedDatasourceId,
  currentDatasource,
  loadingDatasources,
  loadingDatasourceSchema,
  tableSchema,
  loadDatasourceSchema,
  executionTargets,
  selectedMemberDatasourceIds,
  showContextBar,
  contextSummary,
  openContextSelector,
} = useChatDataWorkspace()

const tabs = [{ key: 'tables', label: '数据表' }]

const sqlEditorRef = ref<InstanceType<typeof SqlEditor> | null>(null)

const handleInsertTable = (tableName: string) => {
  sqlEditorRef.value?.insertTableName(tableName)
}
const handleInsertColumn = (tableName: string, columnName: string) => {
  sqlEditorRef.value?.insertColumnName(tableName, columnName)
}

// 手动刷新侧栏表列表：强制绕过 schema 缓存重新拉取当前数据源的表结构
const handleRefreshTables = async () => {
  const datasourceId = String(selectedDatasourceId.value || '').trim()
  if (!datasourceId) return
  const refreshed = await loadDatasourceSchema(datasourceId, true)
  if (refreshed) {
    ElMessage.success('表列表已更新')
  } else {
    ElMessage.error('刷新表列表失败，请稍后重试')
  }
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
      <EditorSidebar
        :datasource="currentDatasource"
        :loading="loadingDatasources"
        :refreshing="loadingDatasourceSchema"
        @insert-table="handleInsertTable"
        @insert-column="handleInsertColumn"
        @refresh="handleRefreshTables"
      />
    </div>

    <template #content>
      <SqlEditor
        ref="sqlEditorRef"
        :datasource-id="selectedDatasourceId"
        :datasource="currentDatasource"
        :table-schema="tableSchema"
        :initial-sql="options?.initialSql"
        :execution-targets="executionTargets"
        :execution-target-multiple="true"
        :selected-member-datasource-ids="selectedMemberDatasourceIds"
        :on-sql-change="options?.onSqlChange"
        hide-execution-target-selector
        hide-sidebar
        class="h-full"
        @update:selected-member-datasource-ids="selectedMemberDatasourceIds = $event"
      />
    </template>
  </AssistantWorkspace>
</template>
