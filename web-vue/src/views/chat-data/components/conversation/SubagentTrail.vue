<script setup lang="ts">
/**
 * 子智能体一轮过程：只做「事件 → Message[]」适配，列表与气泡完全复用主对话的
 * `ConversationMessageList → MessageItem`。
 *
 * - 历史：`events` 来自子会话历史接口，与主对话 history_events 同构，统一走
 *   `buildHistoryMessagesFromEvents`；过程事件随页返回，点击「工作过程」直接展开；
 * - 前台子智能体（主对话工具详情）：仍是主对话事件里的 trail 快照，继续走
 *   `buildSubagentMessages`。
 */
import type { PropType } from 'vue'
import { computed } from 'vue'
import type {
  ExecutionTargetOption,
  Message,
  SessionHistoryEvent,
  SubagentTokenUsage,
  ToolCallInfo,
} from '../../types'
import { buildHistoryMessagesFromEvents } from '../../composables/useConversationHistory'
import { buildSubagentMessages, getAssistantCopyText, hasSubagentTrail } from '../../utils/messageView'
import { shouldInlineRenderQueryResult } from '../../utils/semanticTool'
import { formatDateTimeValue } from '../../utils'
import { buildSubagentTokenUsageRows, buildSubagentTokenUsageText } from '../../utils/subagentUsage'
import ConversationMessageList from './ConversationMessageList.vue'
import MessageFooter from './messages/MessageFooter.vue'

const props = defineProps({
  toolCall: { type: Object as PropType<ToolCallInfo>, required: true },
  conversationId: { type: String as PropType<string | null>, default: null },
  datasourceId: { type: String, default: '' },
  executionTargets: { type: Array as PropType<ExecutionTargetOption[]>, default: () => [] },
  onSave: { type: Function as PropType<(sql: string, chartType: string, memberDatasourceId?: string, memberDatasourceIds?: string[]) => void>, default: undefined },
  activeToolCallId: { type: String as PropType<string | null>, default: null },
  elapsedMs: { type: Number as PropType<number | null>, default: null },
  timingRunning: { type: Boolean, default: false },
  tokenUsage: { type: Object as PropType<SubagentTokenUsage | null>, default: null },
  liveSpeed: { type: Number as PropType<number | null>, default: null },
  supersteps: { type: Number, default: 0 },
  recursionLimit: { type: Number, default: 0 },
  liveSupersteps: { type: Number as PropType<number | null>, default: null },
  /** 后台任务详情没有 trail 时也要展示任务书/报告；前台工具详情保持原口径 */
  showWithoutTrail: { type: Boolean, default: false },
  /** 子会话历史里的轮次 ID，用于把运行态标到当前回合。 */
  taskId: { type: String, default: '' },
  /** 历史页面返回的完整事件；缺省表示前台 trail 模式。 */
  events: { type: Array as PropType<SessionHistoryEvent[]>, default: undefined },
  /** 历史事件构建器需要区分活动轮次，避免把未完成工具误标为终止。 */
  activeTurnId: { type: String as PropType<string | null>, default: null },
  hasActiveRun: { type: Boolean, default: false },
  /** 当前轮次仍在运行：用于消息流式态与工作过程默认展开。 */
  running: { type: Boolean, default: false },
})

const emit = defineEmits<{
  selectTool: [toolCall: ToolCallInfo]
}>()

const eventsMode = computed(() => props.events !== undefined)
const currentEvents = computed<SessionHistoryEvent[]>(() => props.events ?? [])

/** 压缩卡之前的助手段全部归入工作过程，最终回答只保留最后一次压缩之后的内容。 */
const foldAssistantBeforeCompaction = (list: Message[]): Message[] => {
  let compactionAfter = false
  const folded = [...list]
  for (let index = folded.length - 1; index >= 0; index -= 1) {
    const message = folded[index]
    if (!message) continue
    if (message.role === 'context_compression') {
      compactionAfter = true
      continue
    }
    if (message.role === 'assistant' && compactionAfter) {
      folded[index] = { ...message, forceWorkProcess: true }
    }
  }
  return folded
}

const messages = computed<Message[]>(() => {
  if (eventsMode.value) {
    const list = foldAssistantBeforeCompaction(
      buildHistoryMessagesFromEvents(currentEvents.value, props.activeTurnId, props.hasActiveRun),
    )
    if (!props.running) return list
    return list.map(message => (
      message.role === 'assistant' && (!props.taskId || message.turnId === props.taskId)
        ? { ...message, isStreaming: true }
        : message
    ))
  }
  return buildSubagentMessages(props.toolCall)
})
const tokenUsageText = computed(() => buildSubagentTokenUsageText(props.tokenUsage))
const tokenUsageRows = computed(() => buildSubagentTokenUsageRows(props.tokenUsage))

/** 每轮只在最后一条助手消息上挂 footer，压缩切出的中间段不重复展示整轮统计。 */
const lastAssistantId = computed(() => (
  [...messages.value].reverse().find(message => message.role === 'assistant')?.id || ''
))
const showFooterFor = (message: Message): boolean => (
  message.role === 'assistant'
  && message.id === lastAssistantId.value
  && !message.isStreaming
  && Boolean(message.segments?.length || message.content || message.error)
)
const hasRenderableContent = computed(() => (
  eventsMode.value
    ? currentEvents.value.length > 0
    : hasSubagentTrail(props.toolCall)
))
</script>

<template>
  <div
    v-if="messages.length && (showWithoutTrail || hasRenderableContent)"
    data-subagent-process
    class="flex flex-col gap-3"
  >
    <ConversationMessageList
      :messages="messages"
      :conversation-id="conversationId"
      :datasource-id="datasourceId"
      :execution-targets="executionTargets"
      :on-save="onSave"
      :active-tool-call-id="activeToolCallId"
      :should-inline-render-result="shouldInlineRenderQueryResult"
      :run-active="timingRunning"
      :live-generation-speed="timingRunning ? liveSpeed : null"
      :live-supersteps="timingRunning ? liveSupersteps : null"
      :live-superstep-limit="recursionLimit || null"
      :live-elapsed-ms="timingRunning ? elapsedMs : null"
      :show-footers="false"
      :enable-selection-quote="false"
      fill-width
      @select-tool="emit('selectTool', $event)"
    >
      <template #after-message="{ message }">
        <MessageFooter
          v-if="showFooterFor(message)"
          :timestamp="formatDateTimeValue(message.timestamp)"
          :copy-text="getAssistantCopyText(message)"
          :duration-ms="timingRunning ? null : elapsedMs"
          :usage-text="tokenUsageText"
          :usage-model="tokenUsage?.model || ''"
          :usage-rows="tokenUsageRows"
          :usage-speed="tokenUsage?.tokens_per_second || 0"
          :supersteps="supersteps"
          :recursion-limit="recursionLimit"
          :show-ai-notice="false"
        />
      </template>
    </ConversationMessageList>
  </div>
</template>
