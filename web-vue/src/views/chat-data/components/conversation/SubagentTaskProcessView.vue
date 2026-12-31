<script setup lang="ts">
/**
 * 子智能体会话详情：轮次来自子会话历史接口，每一轮复用主对话消息列表。
 *
 * 历史事件与主对话 `history_events` 同构；过程事件随历史页一起返回，点击「工作
 * 过程」直接展开。当前活跃轮次仍接子智能体 SSE，但同样把 trail 投影成事件后交给
 * 同一个消息构建器。
 */
import { computed, onMounted, watch } from 'vue'
import type { PropType } from 'vue'
import type {
  ChatDataTokenUsage,
  ExecutionTargetOption,
  SessionHistoryEvent,
  SubagentTaskRecord,
  SubagentTokenUsage,
  ToolCallInfo,
} from '../../types'
import { isSubagentTaskActive } from '../../composables/useSubagentTasks'
import { useSubagentTaskStream } from '../../composables/useSubagentTaskStream'
import { useToolTiming } from '../../composables/useToolTiming'
import { resolveSubagentContextUsage } from '../../utils/subagentUsage'
import { subagentStatusMeta } from '../../utils/subagentStatus'
import { buildSubagentTrailEvents } from '../../utils/subagentHistory'
import SubagentTrail from './SubagentTrail.vue'
import ToolCallDetailPanel from './ToolCallDetailPanel.vue'

const props = defineProps({
  task: { type: Object as PropType<SubagentTaskRecord>, required: true },
  turns: { type: Array as PropType<SubagentTaskRecord[]>, default: () => [] },
  historyEvents: { type: Array as PropType<SessionHistoryEvent[]>, default: () => [] },
  conversationId: { type: String as PropType<string | null>, default: null },
  datasourceId: { type: String, default: '' },
  executionTargets: { type: Array as PropType<ExecutionTargetOption[]>, default: () => [] },
  onSave: { type: Function as PropType<(sql: string, chartType: string, memberDatasourceId?: string, memberDatasourceIds?: string[]) => void>, default: undefined },
  activeToolCallId: { type: String as PropType<string | null>, default: null },
  viewMode: { type: String as PropType<'agent' | 'generic'>, default: 'agent' },
  hasEarlierTurns: { type: Boolean, default: false },
  loadingEarlier: { type: Boolean, default: false },
  historyLoading: { type: Boolean, default: false },
  historyFailed: { type: Boolean, default: false },
})

const emit = defineEmits<{
  selectTool: [toolCall: ToolCallInfo]
  usageUpdated: [taskId: string, usage: ChatDataTokenUsage | null]
  loadEarlier: []
  retryHistory: []
  refreshHistory: []
}>()

const active = computed(() => isSubagentTaskActive(props.task))
const sessionTasks = computed(() => (props.turns.length ? props.turns : [props.task]))
const startedAtMs = (task: SubagentTaskRecord): number | null => {
  const value = Date.parse(task.started_at || task.created_at || '')
  return Number.isFinite(value) ? value : null
}
const endedAtMs = (task: SubagentTaskRecord): number | null => {
  if (isSubagentTaskActive(task)) return null
  const value = Date.parse(task.finished_at || task.updated_at || '')
  return Number.isFinite(value) ? value : null
}
const startedAt = computed(() => startedAtMs(props.task))
const endedAt = computed(() => endedAtMs(props.task))
const { elapsedMs, isRunning } = useToolTiming(() => startedAt.value, () => endedAt.value)

const stream = useSubagentTaskStream(
  () => props.task.task_id,
  () => props.conversationId,
  () => active.value,
)

const isCurrentTask = (task: SubagentTaskRecord): boolean => task.task_id === props.task.task_id
const trailForTask = (task: SubagentTaskRecord) => {
  const persisted = task.result_meta?.subagent_trail || []
  const candidate = isCurrentTask(task) && active.value && stream.trail.value.length
    ? stream.trail.value
    : (persisted.length ? persisted : (isCurrentTask(task) ? stream.trail.value : []))
  return candidate
}
const compactionsForTask = (task: SubagentTaskRecord) => {
  const persisted = task.result_meta?.subagent_compactions || []
  if (isCurrentTask(task) && active.value && stream.compactions.value.length) return stream.compactions.value
  return persisted.length ? persisted : (isCurrentTask(task) ? stream.compactions.value : [])
}
const contextUsageForTask = (task: SubagentTaskRecord) => {
  const persisted = task.result_meta?.subagent_context_usage || task.progress?.context_usage
  if (isCurrentTask(task) && active.value && stream.contextUsage.value) return stream.contextUsage.value
  return persisted || (isCurrentTask(task) ? stream.contextUsage.value : null)
}
const tokenUsageDetailForTask = (task: SubagentTaskRecord) => (
  isCurrentTask(task)
    ? (stream.tokenUsageDetail.value || task.result_meta?.subagent_token_usage_detail)
    : task.result_meta?.subagent_token_usage_detail
)
const tokenUsageForTask = (task: SubagentTaskRecord): SubagentTokenUsage | null => {
  const persisted = task.result_meta?.subagent_token_usage
  if (isCurrentTask(task) && active.value && stream.tokenUsage.value) return stream.tokenUsage.value
  return persisted || (isCurrentTask(task) ? stream.tokenUsage.value || null : null)
}
const elapsedForTask = (task: SubagentTaskRecord): number | null => {
  if (isCurrentTask(task)) return elapsedMs.value
  const started = startedAtMs(task)
  const ended = endedAtMs(task)
  return started !== null && ended !== null ? Math.max(ended - started, 0) : null
}
const superstepsForTask = (task: SubagentTaskRecord): number => (
  task.result_meta?.subagent_supersteps ?? task.progress?.supersteps ?? 0
)
const recursionLimitForTask = (task: SubagentTaskRecord): number => (
  task.result_meta?.subagent_recursion_limit
  ?? task.progress?.recursion_limit
  ?? (isCurrentTask(task) ? stream.recursionLimit.value || 0 : 0)
)
const liveSuperstepsForTask = (task: SubagentTaskRecord): number | null => (
  isCurrentTask(task) ? stream.liveSupersteps.value : null
)
const hasConversationForTask = (task: SubagentTaskRecord): boolean => Boolean(
  task.description
  || task.report
  || task.report === undefined
  || task.error
  || task.result_meta?.trail_available
  || trailForTask(task).length
  || isSubagentTaskActive(task),
)

const usageForPanel = computed<ChatDataTokenUsage | null>(() => (
  resolveSubagentContextUsage(
    contextUsageForTask(props.task),
    tokenUsageDetailForTask(props.task),
  )
))
const taskResultText = (task: SubagentTaskRecord): string => {
  const report = String(task.report || '').trim()
  const error = String(task.error || '').trim()
  if (report && error && task.status !== 'completed') return `${report}\n\n错误：${error}`
  if (report) return report
  if (error) return `错误：${error}`
  if (isSubagentTaskActive(task)) return ''
  return `任务${subagentStatusMeta(task.status).label}，无结果内容。`
}
const toolCallForTask = (task: SubagentTaskRecord): ToolCallInfo => ({
  tool_call_id: task.parent_tool_call_id || task.task_id,
  tool_name: 'subagent',
  status: isSubagentTaskActive(task) ? 'running' : task.status === 'completed' ? 'completed' : 'error',
  args: {
    action: 'dispatch',
    subagent_type: task.subagent_type,
    description: task.description,
    background: task.execution_mode !== 'sync',
    label: task.label,
  },
  result: taskResultText(task),
  started_at_ms: startedAtMs(task),
  ended_at_ms: endedAtMs(task),
  subagentTrail: trailForTask(task),
  subagentError: task.error || '',
  subagentContextUsage: contextUsageForTask(task) || undefined,
  subagentTokenUsage: tokenUsageForTask(task) || undefined,
  subagentCompactions: compactionsForTask(task),
  subagentTokenUsageDetail: tokenUsageDetailForTask(task),
})

/** 活跃轮次：实时 trail 投影成历史事件；其余轮次使用服务端历史事件。 */
const liveEventsByTurn = computed<Record<string, SessionHistoryEvent[]>>(() => {
  const task = sessionTasks.value.find(item => isCurrentTask(item))
  if (!task || !active.value || !stream.trail.value.length) return {}
  const events = buildSubagentTrailEvents({
    task,
    trail: stream.trail.value,
    terminal: false,
  })
  return { [task.task_id]: events }
})
const eventsForTask = (task: SubagentTaskRecord): SessionHistoryEvent[] => {
  const live = liveEventsByTurn.value[task.task_id]
  if (live) return live
  return props.historyEvents.filter(event => event.turn_id === task.task_id)
}
const activeSessionTurnId = computed(() => (
  sessionTasks.value.find(item => isSubagentTaskActive(item))?.task_id || null
))
const hasConversation = computed(() => sessionTasks.value.some(hasConversationForTask))

// 当前活跃任务收口后刷新历史页，避免停留在收口前的轻量/实时快照。
watch(active, (next, previous) => {
  if (previous && !next) emit('refreshHistory')
})

watch(usageForPanel, usage => emit('usageUpdated', props.task.task_id, usage))
onMounted(() => emit('usageUpdated', props.task.task_id, usageForPanel.value))
</script>

<template>
  <div class="flex flex-col gap-3" data-subagent-task-detail>
    <div
      v-if="historyLoading"
      class="flex items-center gap-2 rounded-xl border border-dashed border-slate-200 px-3.5 py-4 text-[12px] text-slate-500"
      data-subagent-history-loading
    >
      <i class="fa-solid fa-spinner fa-spin text-slate-400"></i>
      <span>正在加载历史消息...</span>
    </div>
    <div
      v-else-if="historyFailed"
      class="flex items-center gap-2 rounded-xl border border-dashed border-rose-200 bg-rose-50/40 px-3.5 py-4 text-[12px] text-rose-500"
      data-subagent-history-failed
    >
      <i class="fa-regular fa-circle-exclamation"></i>
      <span>历史消息加载失败</span>
      <button
        type="button"
        class="border-none bg-transparent p-0 text-[12px] font-medium text-rose-600 underline"
        data-subagent-history-retry
        @click="emit('retryHistory')"
      >重试</button>
    </div>
    <template v-else-if="hasConversation">
      <div v-if="hasEarlierTurns" class="flex justify-center">
        <button
          type="button"
          class="inline-flex h-8 items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3.5 text-[12px] text-slate-500 shadow-sm transition-colors hover:bg-slate-50 hover:text-blue-600 disabled:cursor-wait disabled:opacity-60"
          :disabled="loadingEarlier"
          data-subagent-load-earlier
          @click="emit('loadEarlier')"
        >
          <i :class="loadingEarlier ? 'fa-solid fa-spinner fa-spin' : 'fa-solid fa-arrow-up'" class="text-[10px]"></i>
          <span>{{ loadingEarlier ? '正在加载更早轮次...' : '加载更早轮次' }}</span>
        </button>
      </div>
      <div
        v-for="(turn, index) in sessionTasks"
        :key="turn.task_id"
        class="flex flex-col gap-3"
        data-subagent-turn
      >
        <SubagentTrail
          v-if="viewMode === 'agent'"
          :tool-call="toolCallForTask(turn)"
          :conversation-id="conversationId"
          :datasource-id="datasourceId"
          :execution-targets="executionTargets"
          :on-save="onSave"
          :active-tool-call-id="activeToolCallId"
          :elapsed-ms="elapsedForTask(turn)"
          :timing-running="isRunning && turn.task_id === task.task_id"
          :token-usage="tokenUsageForTask(turn)"
          :live-speed="isCurrentTask(turn) ? stream.liveSpeed.value : null"
          :supersteps="superstepsForTask(turn)"
          :recursion-limit="recursionLimitForTask(turn)"
          :live-supersteps="liveSuperstepsForTask(turn)"
          :task-id="turn.task_id"
          :events="eventsForTask(turn)"
          :active-turn-id="activeSessionTurnId"
          :has-active-run="Boolean(activeSessionTurnId)"
          :running="isRunning && turn.task_id === task.task_id"
          show-without-trail
          @select-tool="emit('selectTool', $event)"
        />
        <div v-else class="flex flex-col gap-2" data-subagent-task-tool-detail>
          <div v-if="sessionTasks.length > 1" class="px-1 text-[11px] font-medium text-slate-400">
            第 {{ turn.turn_index || index + 1 }} 轮
          </div>
          <ToolCallDetailPanel
            :tool-call="toolCallForTask(turn)"
            :conversation-id="conversationId || ''"
          />
        </div>
      </div>
    </template>
    <div v-else class="flex items-center gap-2 rounded-xl border border-dashed border-slate-200 px-3.5 py-4 text-[12px] text-slate-500">
      <i class="fa-regular fa-message text-slate-400"></i>
      <span>暂无过程记录</span>
    </div>
  </div>
</template>
