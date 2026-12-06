<script setup lang="ts">
/**
 * 工具调用卡片组件
 * 展示工具名、参数、结果
 */
import { ref, computed, nextTick, watch } from 'vue'
import { format as formatSQL } from 'sql-formatter'
import { ElMessage } from 'element-plus'
import type { ExecutionTargetOption, ToolCallInfo } from '../types'
import QueryResultPanel from './QueryResultPanel.vue'
import SaveToPanelModal from './SaveToPanelModal.vue'
import { extractGeneratedSqlFromToolCall, extractQueryResultPayload, extractSemanticDslFromArgs, getQueryResultError, isQueryExecuteToolName, parseQueryResultEnvelope, resolveMcpToolTarget } from '../utils/semanticTool'
import { compactInlineText, getSubagentActionDisplayName, getSubagentDispatchArgs, getSubagentOperationArgs, getSubagentSendMessage, getToolDisplayName, getToolTechnicalDescription, formatToolTimingText, isSubagentDisplayToolName, parseFileDiffResult, isFileDiffOffloaded } from '../utils/toolDisplay'
import { extractFileWritePreview, extractStreamingFileWritePreview } from '../utils/fileWritePreview'
import FileDiffViewer from './FileDiffViewer.vue'
import FileWritePreview from './conversation/FileWritePreview.vue'
import FileWriteViewToggle from './conversation/FileWriteViewToggle.vue'
import MarkdownBlock from './conversation/messages/MarkdownBlock.vue'
import { useSaveToPanel } from '../composables/useSaveToPanel'
import { useToolTiming } from '../composables/useToolTiming'
import { isScrolledToBottom } from '../utils/scrollFollow'
import { extractPartialJsonString } from '../utils/partialJson'

interface Props {
  toolCall: ToolCallInfo
  isExpanded?: boolean
  compact?: boolean
  active?: boolean
  showRunningIndicator?: boolean
  renderQueryResultPreview?: boolean
  datasourceId?: string
  executionTargets?: ExecutionTargetOption[]
  onViewAnalysis?: () => void
  isAnalysisActive?: boolean
  conversationId?: string | null
}

const props = withDefaults(defineProps<Props>(), {
  isExpanded: false,
  compact: false,
  active: false,
  showRunningIndicator: true,
  renderQueryResultPreview: true
})

const emit = defineEmits<{
  toggleExpand: []
  select: []
}>()

// 保存到看板：共享弹窗状态与打开逻辑
const {
  showSaveModal,
  saveSql,
  saveChartType,
  saveMemberDatasourceId,
  saveMemberDatasourceIds,
  handleSaveToDashboard,
} = useSaveToPanel()


// 折叠状态
const paramsExpanded = ref(true)
const resultsExpanded = ref(true)

// 参数标签
const PARAM_LABELS: Record<string, string> = {
  metrics: '指标',
  dimensions: '维度',
  filters: '数据筛选',
  having: '分组过滤',
  order_by: '排序',
  limit: '限制条数',
  offset: '跳过条数',
  sql: 'SQL',
  result_id: '结果ID',
  chart_type: '图表类型',
  x_field: 'X轴字段',
  y_field: 'Y轴字段',
  series_field: '分组字段',
  skill_name: '技能名称',
  reference_names: '参考文档',
  file_path: '文件路径',
  command_args: '命令参数',
  intent: '执行意图',
  source_path: '源路径',
  target_path: '目标路径',
  destination_path: '目标路径',
  semantic_config_id: '语义模型ID',
  content: '内容',
  mode: '写入模式',
  max_depth: '最大深度',
  recursive: '递归删除',
  detail: '详细信息',
  pattern: '关键词',
  path: '路径',
  glob: '文件匹配',
  output_mode: '输出模式',
  dsl: '语义DSL',
  query_params: '查询参数',
  dashboard_spec: '看板规格',
  query: '用户问题',
  user_query: '用户问题',
  operation: '操作',
  field_type: '字段类型',
  datasource_id: '数据源',
  member_datasource_id: '执行机构',
  member_datasource_ids: '执行机构',
  subagent_type: '子智能体类型',
  task_id: '任务 ID',
  task_ids: '任务 ID 列表',
  agent_id: '子智能体 ID',
  wait_seconds: '等待秒数',
  background: '后台执行',
  label: '任务标题',
  decision: '审批决定',
  action: '操作',
  message: '消息'
}

// 个别工具的参数名与通用语义冲突（如 subagent 的 description 是「任务书」，
// 不代表所有工具的 description 都该这么显示），按工具维度覆盖全局表。
const TOOL_PARAM_LABEL_OVERRIDES: Record<string, Record<string, string>> = {
  subagent: { description: '任务书' }
}

const paramLabel = (key: string): string => {
  return TOOL_PARAM_LABEL_OVERRIDES[props.toolCall.tool_name]?.[key] ?? PARAM_LABELS[key] ?? key
}

// DSL 参数标签颜色
const DSL_TAG_COLORS: Record<string, { bg: string; text: string }> = {
  metrics: { bg: 'rgba(59, 130, 246, 0.1)', text: '#2563eb' },
  dimensions: { bg: 'rgba(249, 115, 22, 0.1)', text: '#ea580c' },
  filters: { bg: 'rgba(16, 185, 129, 0.1)', text: '#059669' },
  having: { bg: 'rgba(139, 92, 246, 0.1)', text: '#7c3aed' },
  order_by: { bg: 'rgba(236, 72, 153, 0.1)', text: '#db2777' }
}

// 标题链：subagent 管理动作的专用名 → 后端展示名（MCP tools.<name>.label）→ 内置映射表/完整工具名兜底
const displayName = computed(() => {
  const args = props.toolCall.args || {}
  const taskActionName = getSubagentActionDisplayName(props.toolCall.tool_name, args)
  return taskActionName
    || props.toolCall.display_name?.trim()
    || getToolDisplayName(props.toolCall.tool_name, args)
})
// 只有真正派发子智能体用机器人图标；subagent 的查询/等待/取消保持扳手。
const toolIconClass = computed(() => {
  return isSubagentDisplayToolName(props.toolCall.tool_name)
    && getSubagentDispatchArgs(props.toolCall.tool_name, props.toolCall.args || {}) !== null
    ? 'fa-robot'
    : 'fa-wrench'
})

// 状态
const isRunning = computed(() => props.toolCall.status === 'generating' || props.toolCall.status === 'running')
const isError = computed(() => props.toolCall.status === 'error')
const isCancelled = computed(() => props.toolCall.status === 'cancelled')
const isArgsStreaming = computed(() => Boolean(props.toolCall.argsStreaming && props.toolCall.argsText))
const argsPreviewText = computed(() => props.toolCall.argsText || '')

// 写入类工具：保留原有参数视图，额外提供按文件类型渲染的「格式化」内容视图。
// 生成中直接从半截 JSON 提前取 file_path/content，文件名与格式无需等参数收口。
const writePreview = computed(() => extractFileWritePreview(props.toolCall.tool_name, props.toolCall.args || {}))
const streamingWritePreview = computed(() => (
  isArgsStreaming.value
    ? extractStreamingFileWritePreview(props.toolCall.tool_name, argsPreviewText.value)
    : null
))
const activeWritePreview = computed(() => writePreview.value || streamingWritePreview.value)
const writeViewMode = ref<'formatted' | 'params'>('formatted')
const showWriteViewToggle = computed(() => Boolean(activeWritePreview.value))
const streamingWritePath = computed(() => streamingWritePreview.value?.path || '')
watch(
  () => props.toolCall.tool_call_id,
  () => { writeViewMode.value = 'formatted' },
)

/** 参数预览统一走 Markdown 的 json 代码块；围栏长度按正文里最长反引号串自适应。 */
const toJsonFence = (text: string): string => {
  const longestTicks = (text.match(/`+/g) || []).reduce((max, run) => Math.max(max, run.length), 0)
  const fence = '`'.repeat(Math.max(3, longestTicks + 1))
  return `${fence}json\n${text}\n${fence}`
}
const fullArgsMarkdown = computed(() => toJsonFence(argsPreviewText.value))

// 子智能体派发：主对话框只露任务书 description，不铺 subagent_type/label 等参数 JSON。
const isSubagentCall = computed(() => isSubagentDisplayToolName(props.toolCall.tool_name))
const subagentDescriptionStream = computed(() => (
  isSubagentCall.value ? extractPartialJsonString(argsPreviewText.value, 'description') : ''
))
const isSubagentSendStreaming = computed(() => {
  if (!isSubagentCall.value) return false
  const raw = argsPreviewText.value
  return /"action"\s*:\s*"send"/.test(raw) || /"send"\s*:\s*\{/.test(raw)
})
const subagentMessageStream = computed(() => (
  isSubagentSendStreaming.value ? extractPartialJsonString(argsPreviewText.value, 'message') : ''
))

// 紧凑模式参数预览自动贴底：参数是最新输出才有价值；用户手动上翻后暂停。
const compactArgsRef = ref<HTMLElement | null>(null)
let compactArgsPinned = true
const handleCompactArgsScroll = () => {
  const element = compactArgsRef.value
  if (element) compactArgsPinned = isScrolledToBottom(element, 24)
}
watch(
  () => props.toolCall.argsText,
  async (text) => {
    if (!props.compact || !props.toolCall.argsStreaming || !text) return
    await nextTick()
    const element = compactArgsRef.value
    if (element && compactArgsPinned) element.scrollTop = element.scrollHeight
  },
)

// 工具执行耗时与起止时间（格式化逻辑在 utils/toolDisplay 共享）
const { durationText } = useToolTiming(() => props.toolCall.started_at_ms, () => props.toolCall.ended_at_ms)
const timingTitle = computed(() => formatToolTimingText(props.toolCall.started_at_ms, props.toolCall.ended_at_ms))

const compactDescription = computed(() => {
  // 子智能体派发在主对话框只露任务书 description：类型前缀（general ·）和原始参数都不展示。
  const dispatchArgs = getSubagentDispatchArgs(props.toolCall.tool_name, props.toolCall.args || {})
  if (dispatchArgs) {
    const description = compactInlineText(dispatchArgs.description, 80)
    if (description) return description
  }
  // 追问与派发同口径：主对话框展示真正发出去的正文，而不是只展示 intent。
  const sendMessage = compactInlineText(getSubagentSendMessage(props.toolCall.tool_name, props.toolCall.args || {}), 80)
  if (sendMessage) return sendMessage
  // 文件写入生成中：file_path 通常先于 content 输出，提前把目标文件显示出来。
  if (streamingWritePath.value) return compactInlineText(streamingWritePath.value, 80)
  // 流式 intent：args 未解析完成时由 tool_progress 提前推送，长耗时工具执行中即可展示目的
  const args = props.toolCall.args || {}
  const intent = compactInlineText(args.intent, 80) || props.toolCall.streamingIntent || ''
  if (intent) return intent
  return getToolTechnicalDescription(props.toolCall.tool_name, args)
})

const generatedSql = computed(() => extractGeneratedSqlFromToolCall(props.toolCall))
const visibleError = computed(() => getQueryResultError(props.toolCall.result) || String(props.toolCall.result || '执行失败'))

const queryToolArgs = computed(() => resolveMcpToolTarget(props.toolCall.tool_name, props.toolCall.args).args)
const isQueryExecuteTool = computed(() => isQueryExecuteToolName(props.toolCall.tool_name, props.toolCall.args))

// file_write / file_edit 流式生成时的实时行数显示（对标 WorkBuddy 的 "+N -M"）；
// -M 为 file_edit 整段替换口径（old_content 行数），仅在大于 0 时展示
const isLineCountTool = computed(() =>
  props.toolCall.tool_name === 'file_write' || props.toolCall.tool_name === 'file_edit',
)

// file_diff：解析结果仅用于「查看 Diff」按钮入口与 offload 提示；+N -M 统计只在弹层内展示
const isFileDiffTool = computed(() => props.toolCall.tool_name === 'file_diff')

const fileDiffPayload = computed(() =>
  parseFileDiffResult(props.toolCall.tool_name, props.toolCall.status, props.toolCall.result),
)
const fileDiffOffloaded = computed(() =>
  isFileDiffOffloaded(props.toolCall.tool_name, props.toolCall.status, props.toolCall.result),
)
const diffViewerVisible = ref(false)

const addedLinesText = computed(() => {
  if (!isLineCountTool.value) return ''
  const lines = props.toolCall.contentLines
  if (lines == null) return ''
  return `+${lines}`
})
const removedLinesText = computed(() => {
  if (!isLineCountTool.value) return ''
  const lines = props.toolCall.removedLines
  if (lines == null || lines <= 0) return ''
  return `-${lines}`
})

// 是否可以保存到看板（查询执行完成且查询结果包含内部生成的 SQL）
const canSaveToPanel = computed(() => {
  return isQueryExecuteTool.value &&
    props.toolCall.status === 'completed' &&
    Boolean(generatedSql.value)
})

const copyText = (text: string, message: string) => {
  navigator.clipboard.writeText(text).then(() => {
    ElMessage.success(message)
  }).catch(() => {
    ElMessage.error('复制失败')
  })
}

const handleCopyParam = (key: string, value: unknown) => {
  copyText(formatParamValue(key, value), key === 'sql' ? '已复制 SQL' : '已复制 JSON')
}

const handleCopyResultSql = (sql: string) => {
  copyText(formatSql(sql), '已复制 SQL')
}

// 格式化 SQL
function formatSql(sql: string): string {
  try {
    return formatSQL(sql, {
      language: 'mysql',
      tabWidth: 2,
      keywordCase: 'upper',
      linesBetweenQueries: 2
    })
  } catch {
    return sql
  }
}

function isEmptyParamValue(value: unknown): boolean {
  if (value === null || value === undefined) return true
  if (Array.isArray(value) && value.length === 0) return true
  if (typeof value === 'object' && !Array.isArray(value) && Object.keys(value as object).length === 0) return true
  return false
}

function buildSemanticDslParam(args: Record<string, unknown>): Record<string, unknown> | null {
  if (!isQueryExecuteTool.value || Object.prototype.hasOwnProperty.call(args, 'dsl')) return null
  return extractSemanticDslFromArgs(args)
}

// 过滤要展示的参数
type DisplayParam = [key: string, value: unknown]

interface TodoItem { content: string; status: 'pending' | 'in_progress' | 'completed' }
const isWriteTodos = computed(() => props.toolCall.tool_name === 'write_todos')
const todoItems = computed<TodoItem[]>(() => {
  if (!isWriteTodos.value) return []
  const todos = (props.toolCall.args || {})?.todos
  return Array.isArray(todos)
    ? todos.filter(item => item && typeof item.content === 'string').map(item => ({
        content: String(item.content),
        status: item.status === 'completed' || item.status === 'in_progress' ? item.status : 'pending',
      }))
    : []
})

const displayParams = computed<DisplayParam[]>(() => {
  const rawArgs = props.toolCall.args || {}
  const subagentOperation = isSubagentDisplayToolName(props.toolCall.tool_name)
    ? getSubagentOperationArgs(rawArgs)
    : null
  const args = subagentOperation?.args || (isQueryExecuteTool.value ? queryToolArgs.value : rawArgs)
  const entries: DisplayParam[] = Object.entries(args).filter(([key, value]) => {
    if (key === 'visualization' || (props.toolCall.tool_name === 'write_todos' && key === 'todos')) return false
    if (value === null || value === undefined) return false
    if (Array.isArray(value) && value.length === 0) return false
    if (typeof value === 'object' && !Array.isArray(value) && Object.keys(value as object).length === 0) return false
    return true
  })
  const semanticDsl = buildSemanticDslParam(args)
  if (semanticDsl && !isEmptyParamValue(semanticDsl)) entries.push(['dsl', semanticDsl])
  if (isQueryExecuteTool.value) {
    const queryArgs = Object.fromEntries(entries)
    return Object.keys(queryArgs).length > 0 ? [['query_params', queryArgs]] : []
  }
  return entries
})

// 判断是否为 DSL 标签类型参数
function isDslTagParam(key: string): boolean {
  return ['metrics', 'dimensions', 'filters', 'having', 'order_by'].includes(key)
}

// 格式化参数值
function formatParamValue(key: string, value: unknown): string {
  if (value === null || value === undefined) return '-'
  if (typeof value === 'string') {
    if (key === 'sql') return formatSql(value)
    return value
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return '[]'
    if (typeof value[0] === 'object') return JSON.stringify(value, null, 2)
    return value.join(', ')
  }
  if (typeof value === 'object') return JSON.stringify(value, null, 2)
  return String(value)
}

// 判断是否需要代码块
function needsCodeBlock(key: string, value: unknown): boolean {
  if (key === 'sql') return true
  if (Array.isArray(value) && value.length > 0 && typeof value[0] === 'object') return true
  if (typeof value === 'object' && value !== null && !Array.isArray(value)) return true
  return false
}

// 格式化 filter 对象
function formatFilterItem(filter: unknown): string {
  if (typeof filter === 'string') return filter
  if (filter && typeof filter === 'object') {
    const f = filter as Record<string, unknown>
    const fieldName = f.field || f.dimension
    if (fieldName && f.operator) {
      const valueStr = Array.isArray(f.value) ? f.value.join(', ') : String(f.value ?? '')
      return `${fieldName} ${f.operator} ${valueStr}`
    }
    return JSON.stringify(filter)
  }
  return String(filter)
}

// 获取 DSL 标签项目
function getDslTagItems(key: string, value: unknown[]): string[] {
  return value.map((item) => {
    if (typeof item === 'string') return item
    if (key === 'filters' || key === 'having') return formatFilterItem(item)
    if (key === 'order_by' && typeof item === 'object' && item !== null) {
      const o = item as Record<string, unknown>
      return `${o.field || o.column || ''} ${o.direction || o.order || 'ASC'}`
    }
    return typeof item === 'object' ? JSON.stringify(item) : String(item)
  })
}

// 清理结果内容
function cleanResult(result: string): string {
  const text = String(result || '').trim()
  const renderFormat = parseQueryResultEnvelope(text)?.render_format
  if (renderFormat === 'table' || renderFormat === 'result_set' || renderFormat === 'none') return ''
  return text
    .replace(/<chart_config>[\s\S]*?<\/chart_config>/g, '')
    .trim()
}

type ResultPart = { type: 'text' | 'sql' | 'json'; content: string }

function formatQueryResultJson(result: string): string {
  const payload = extractQueryResultPayload(result)
  return payload ? JSON.stringify(payload, null, 2) : ''
}

// 解析结果内容，将 SQL 代码块、JSON 与普通文本分离
function parseResultContent(result: string): ResultPart[] {
  const isQueryResultTool = isQueryExecuteTool.value
  if (isQueryResultTool && !props.renderQueryResultPreview) {
    const jsonText = formatQueryResultJson(result)
    if (jsonText) return [{ type: 'json', content: jsonText }]
  }
  const cleaned = cleanResult(result)
  if (!cleaned) return []
  const parts: ResultPart[] = []
  const regex = /```(?:sql)?\s*\n?([\s\S]*?)```/g
  let lastIndex = 0
  let match

  while ((match = regex.exec(cleaned)) !== null) {
    if (match.index > lastIndex) {
      const text = cleaned.slice(lastIndex, match.index).trim()
      if (text) parts.push({ type: 'text', content: text })
    }
    parts.push({ type: 'sql', content: (match[1] || '').trim() })
    lastIndex = match.index + match[0].length
  }

  if (lastIndex < cleaned.length) {
    const text = cleaned.slice(lastIndex).trim()
    if (text) parts.push({ type: 'text', content: text })
  }

  return parts
}

// SQL 关键字列表
const SQL_KEYWORDS = [
  'SELECT', 'FROM', 'WHERE', 'AND', 'OR', 'NOT', 'IN', 'BETWEEN', 'LIKE',
  'ORDER BY', 'GROUP BY', 'HAVING', 'LIMIT', 'OFFSET', 'JOIN', 'LEFT JOIN',
  'RIGHT JOIN', 'INNER JOIN', 'OUTER JOIN', 'ON', 'AS', 'DISTINCT', 'COUNT',
  'SUM', 'AVG', 'MIN', 'MAX', 'CAST', 'CASE', 'WHEN', 'THEN', 'ELSE', 'END',
  'NULL', 'IS', 'ASC', 'DESC', 'UNION', 'ALL', 'EXISTS', 'CREATE', 'INSERT',
  'UPDATE', 'DELETE', 'SET', 'VALUES', 'INTO', 'TABLE', 'INDEX', 'VIEW',
  'Nullable', 'DATE', 'INT', 'VARCHAR', 'TEXT', 'BOOLEAN', 'FLOAT', 'DOUBLE'
]

// SQL 语法高亮解析
interface SqlToken {
  type: 'keyword' | 'string' | 'number' | 'comment' | 'text'
  value: string
}

function parseSqlTokens(sql: string): SqlToken[][] {
  const lines = sql.split('\n')
  return lines.map(line => {
    const tokens: SqlToken[] = []
    let remaining = line

    while (remaining.length > 0) {
      // 字符串（单引号）
      const stringMatch = remaining.match(/^'[^']*'/)
      if (stringMatch) {
        tokens.push({ type: 'string', value: stringMatch[0] })
        remaining = remaining.slice(stringMatch[0].length)
        continue
      }

      // 注释
      if (remaining.startsWith('--')) {
        tokens.push({ type: 'comment', value: remaining })
        remaining = ''
        continue
      }

      // 关键字
      let foundKeyword = false
      for (const keyword of SQL_KEYWORDS) {
        const regex = new RegExp(`^(${keyword})(?![a-zA-Z0-9_])`, 'i')
        const match = remaining.match(regex)
        if (match) {
          const keywordValue = match[1] || ''
          tokens.push({ type: 'keyword', value: keywordValue })
          remaining = remaining.slice(keywordValue.length)
          foundKeyword = true
          break
        }
      }
      if (foundKeyword) continue

      // 数字
      const numberMatch = remaining.match(/^\d+(\.\d+)?/)
      if (numberMatch) {
        tokens.push({ type: 'number', value: numberMatch[0] })
        remaining = remaining.slice(numberMatch[0].length)
        continue
      }

      // 普通字符
      tokens.push({ type: 'text', value: remaining[0] || '' })
      remaining = remaining.slice(1)
    }

    return tokens
  })
}

// 获取 SQL token 的 Tailwind 类
function getSqlTokenClass(type: string): string {
  const classMap: Record<string, string> = {
    keyword: 'text-blue-600 font-medium',
    string: 'text-emerald-600',
    number: 'text-amber-600',
    comment: 'text-gray-400 italic',
    text: 'text-gray-700'
  }
  return classMap[type] || 'text-gray-700'
}
</script>

<template>
  <div v-if="compact" class="group min-w-0 max-w-full">
    <div
      class="inline-flex max-w-full items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs transition-all duration-200 cursor-pointer"
      :class="[
        'border-transparent bg-transparent text-slate-400 hover:text-slate-600',
        isError ? 'border-red-200 bg-red-50 text-red-600' : '',
        isCancelled ? 'border-slate-200 bg-slate-50 text-slate-500' : ''
      ]"
      @click="emit('select')"
    >
      <i class="fa-solid transition-colors duration-200 group-hover:text-slate-600" :class="toolIconClass"></i>
      <span class="flex min-w-0 items-center" :title="[compactDescription || toolCall.tool_name, timingTitle].filter(Boolean).join(' · ')">
        <span class="shrink-0 font-semibold">{{ displayName }}</span>
        <span v-if="addedLinesText" class="ml-1.5 shrink-0 font-mono text-[11px] font-medium text-emerald-500">{{ addedLinesText }}</span>
        <span v-if="removedLinesText" class="ml-1 shrink-0 font-mono text-[11px] font-medium text-rose-500">{{ removedLinesText }}</span>
        <span v-if="compactDescription" class="ml-2 min-w-0 truncate font-mono text-[11px] font-normal text-slate-400 transition-colors duration-200 group-hover:text-slate-600">{{ compactDescription }}</span>
      </span>
      <span
        v-if="durationText"
        class="shrink-0 font-mono text-[11px] text-slate-400 transition-colors duration-200 group-hover:text-slate-600"
        :title="timingTitle"
      >{{ durationText }}</span>
      <span
        v-if="isCancelled"
        class="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500"
        :title="toolCall.result || '任务已停止'"
      >已停止</span>
      <i v-if="isRunning && showRunningIndicator" class="fa-solid fa-spinner fa-spin text-[11px] text-slate-400"></i>
      <i class="fa-solid fa-chevron-right text-[10px] text-slate-400 opacity-0 transition-all duration-200 group-hover:text-slate-600 group-hover:opacity-100"></i>
    </div>
    <!-- 参数生成中：主对话只给子智能体露任务书/追问正文，其余工具正文统一进侧边栏详情。 -->
    <div v-if="isArgsStreaming && isSubagentCall" class="mt-1.5 min-w-0">
      <div
        v-if="subagentDescriptionStream || subagentMessageStream"
        ref="compactArgsRef"
        class="tool-description-preview max-h-48 max-w-full overflow-auto rounded-md border border-slate-200 bg-slate-50"
        @scroll.passive="handleCompactArgsScroll"
      >
        <MarkdownBlock :content="subagentDescriptionStream || subagentMessageStream" />
      </div>
    </div>
  </div>
  <div
    v-else
    class="min-w-0 max-w-full rounded-xl overflow-hidden bg-white/60 border border-black/[0.04] transition-all duration-200 hover:bg-white/80"
    :class="{
      'bg-[rgba(31,130,217,0.05)] border-[rgba(31,130,217,0.15)]': isRunning
    }"
  >
    <!-- 标题栏 -->
    <div
      class="flex min-w-0 items-center justify-between px-3.5 py-2.5 cursor-pointer transition-colors duration-200 hover:bg-black/[0.03]"
      :class="{ 'bg-black/[0.02]': isExpanded }"
      @click="emit('toggleExpand')"
    >
      <div class="flex min-w-0 items-center gap-3">
        <div class="w-6 h-6 flex items-center justify-center rounded-lg bg-black/5 text-[11px] text-gray-500">
          <i class="fa-solid" :class="toolIconClass"></i>
        </div>
        <span class="min-w-0 truncate text-sm font-medium text-gray-700" :title="toolCall.tool_name">{{ displayName }}</span>
        <span v-if="addedLinesText" class="shrink-0 font-mono text-[11px] font-medium text-emerald-500">{{ addedLinesText }}</span>
        <span v-if="removedLinesText" class="ml-0 shrink-0 font-mono text-[11px] font-medium text-rose-500">{{ removedLinesText }}</span>
        <span v-if="compactDescription" class="min-w-0 truncate font-mono text-[11px] font-normal text-slate-400">{{ compactDescription }}</span>
        <span
          v-if="durationText"
          class="shrink-0 rounded bg-black/[0.04] px-1.5 py-0.5 font-mono text-[11px] text-gray-400"
          :title="timingTitle"
        >{{ durationText }}</span>
        <i v-if="isRunning && showRunningIndicator" class="fa-solid fa-spinner fa-spin text-xs text-[#1f82d9]"></i>
      </div>
      <div class="flex shrink-0 items-center gap-2">
        <i
          class="fa-solid fa-chevron-right text-xs text-gray-400 transition-transform duration-200"
          :class="{ 'rotate-90': isExpanded }"
        ></i>
      </div>
    </div>

    <!-- 内容区 -->
    <div v-if="isExpanded" class="min-w-0 px-3.5 py-2.5 border-t border-black/[0.04] bg-black/[0.02]">
      <!-- 任务计划步骤列表（write_todos 专用） -->
      <div v-if="isWriteTodos && todoItems.length > 0" class="mb-3 last:mb-0">
        <div class="flex flex-col gap-1.5 p-3 rounded-lg bg-white border border-black/[0.06]">
          <div v-for="(item, idx) in todoItems" :key="idx" class="flex items-center gap-2 text-[13px]">
            <i v-if="item.status === 'completed'" class="fa-solid fa-circle-check text-emerald-500 text-xs shrink-0"></i>
            <i v-else-if="item.status === 'in_progress'" class="fa-solid fa-spinner fa-spin text-[#1677FF] text-xs shrink-0"></i>
            <span v-else class="h-3 w-3 shrink-0 rounded-full border border-dashed border-slate-300"></span>
            <span :class="[
              item.status === 'completed' ? 'text-slate-400 line-through' : '',
              item.status === 'in_progress' ? 'text-slate-800 font-medium' : '',
              item.status === 'pending' ? 'text-slate-500' : '',
            ]" class="truncate">{{ item.content }}</span>
          </div>
        </div>
      </div>
      <!-- 写入类工具：格式化内容 / 原始参数两种视图；参数视图沿用原有结构 -->
      <div v-if="showWriteViewToggle" class="mb-2 flex items-center justify-between gap-2">
        <span class="text-xs font-medium text-gray-500">显示方式</span>
        <FileWriteViewToggle v-model="writeViewMode" />
      </div>
      <!-- 参数生成中的原始 JSON 预览：不解析半截 JSON，生成结束后切回结构化参数 -->
      <div v-if="isArgsStreaming && (!activeWritePreview || writeViewMode === 'params')" class="mb-3 last:mb-0">
        <div v-if="toolCall.argsTruncated" class="mb-1.5 text-[11px] text-gray-400">预览已截断</div>
        <div class="tool-args-preview max-h-60 max-w-full overflow-auto rounded-lg border border-slate-200 bg-slate-50">
          <MarkdownBlock :content="fullArgsMarkdown" />
        </div>
      </div>
      <!-- 写入内容格式化视图：Markdown/JSON/SQL/YAML/代码/纯文本按需渲染 -->
      <FileWritePreview
        v-else-if="activeWritePreview && writeViewMode === 'formatted'"
        class="mb-3 last:mb-0"
        :path="activeWritePreview.path"
        :content="activeWritePreview.content"
        :action="activeWritePreview.action"
        :streaming="isArgsStreaming"
        :truncated="Boolean(toolCall.argsTruncated)"
        height="15rem"
      />
      <!-- 参数区（可折叠） -->
      <div v-else-if="displayParams.length > 0" class="mb-3 last:mb-0">
        <button
          class="flex items-center gap-1.5 text-xs font-medium text-gray-500 bg-transparent border-none p-0 cursor-pointer transition-colors duration-200 hover:text-gray-700"
          @click="paramsExpanded = !paramsExpanded"
        >
          <i
            class="fa-solid fa-chevron-right text-[10px] transition-transform duration-200"
            :class="{ 'rotate-90': paramsExpanded }"
          ></i>
          <span>参数</span>
        </button>
        <div v-if="paramsExpanded" class="mt-2">
          <div class="min-w-0 p-3 rounded-lg bg-white border border-black/[0.06]">
            <template v-for="[key, value] in displayParams" :key="key">
              <!-- DSL 标签类型 -->
              <div v-if="isDslTagParam(key) && Array.isArray(value)" class="mb-2 flex flex-col gap-1 sm:flex-row sm:items-start sm:gap-2 last:mb-0">
                <span class="shrink-0 pt-0.5 text-xs text-gray-400 sm:max-w-28 sm:truncate" :title="paramLabel(key)">{{ paramLabel(key) }}</span>
                <div class="min-w-0 flex flex-wrap gap-1">
                  <span
                    v-for="(item, idx) in getDslTagItems(key, value as unknown[])"
                    :key="idx"
                    class="inline-flex items-center px-2 py-0.5 rounded text-xs"
                    :style="{
                      backgroundColor: DSL_TAG_COLORS[key]?.bg,
                      color: DSL_TAG_COLORS[key]?.text
                    }"
                  >
                    {{ item }}
                  </span>
                </div>
              </div>
              <!-- 代码块类型 -->
              <div v-else-if="needsCodeBlock(key, value)" class="mb-3 last:mb-0">
                <div class="mb-1.5 flex items-center gap-2">
                  <div class="max-w-[160px] shrink-0 truncate text-xs text-gray-400" :title="paramLabel(key)">{{ paramLabel(key) }}</div>
                  <button
                    type="button"
                    class="inline-flex items-center gap-1 border-none bg-transparent p-0 text-[11px] text-gray-400 cursor-pointer hover:text-gray-600"
                    :title="key === 'sql' ? '复制 SQL' : '复制 JSON'"
                    @click.stop="handleCopyParam(key, value)"
                  >
                    <i class="fa-regular fa-copy"></i>
                    <span>{{ key === 'sql' ? '复制SQL' : '复制JSON' }}</span>
                  </button>
                </div>
                <pre class="max-h-40 max-w-full overflow-auto px-3.5 py-3 rounded-lg bg-slate-50 border border-slate-200 text-xs font-mono leading-relaxed m-0"><template v-if="key === 'sql'"><div v-for="(lineTokens, lineIdx) in parseSqlTokens(formatParamValue(key, value))" :key="lineIdx" class="min-h-[1.4em]"><template v-for="(token, tokenIdx) in lineTokens" :key="tokenIdx"><span :class="getSqlTokenClass(token.type)">{{ token.value }}</span></template><template v-if="lineTokens.length === 0">&nbsp;</template></div></template><code v-else class="text-emerald-600">{{ formatParamValue(key, value) }}</code></pre>
              </div>
              <!-- 普通类型 -->
              <div v-else class="mb-3 flex flex-col gap-1 sm:flex-row sm:items-start sm:gap-2 last:mb-0">
                <span class="shrink-0 pt-0.5 text-xs text-gray-400 sm:max-w-28 sm:truncate" :title="paramLabel(key)">{{ paramLabel(key) }}</span>
                <span class="min-w-0 max-w-full whitespace-pre-wrap break-words font-mono text-sm text-gray-700">{{ formatParamValue(key, value) }}</span>
              </div>
            </template>
          </div>
        </div>
      </div>

      <!-- 结果区 -->
      <div v-if="toolCall.status === 'running'" class="flex items-center gap-2 text-sm text-[#1f82d9] p-3 bg-[linear-gradient(135deg,rgba(31,130,217,0.08)_0%,rgba(31,130,217,0.02)_100%)] rounded-[10px]">
        <i v-if="showRunningIndicator" class="fa-solid fa-spinner fa-spin text-base"></i>
        <span>执行中...</span>
      </div>
      <div v-else-if="toolCall.status === 'completed' && (toolCall.result || toolCall.renderId)" class="mb-3 last:mb-0">
        <div class="flex items-center gap-2">
          <button
            class="flex items-center gap-1.5 text-xs font-medium text-gray-500 bg-transparent border-none p-0 cursor-pointer transition-colors duration-200 hover:text-gray-700"
            @click="resultsExpanded = !resultsExpanded"
          >
            <i
              class="fa-solid fa-chevron-right text-[10px] transition-transform duration-200"
              :class="{ 'rotate-90': resultsExpanded }"
            ></i>
            <span>结果</span>
          </button>
          <!-- file_diff：独立按钮打开对比查看器，不改动结果的通用展示 -->
          <button
            v-if="isFileDiffTool && fileDiffPayload"
            class="flex items-center gap-1 text-xs font-medium text-[#1f82d9] bg-transparent border-none p-0 cursor-pointer transition-colors duration-200 hover:text-[#1668b3]"
            @click="diffViewerVisible = true"
          >
            <i class="fa-solid fa-table-columns text-[10px]"></i>
            <span>查看 Diff</span>
          </button>
        </div>
        <div v-if="resultsExpanded" class="mt-2">
          <!-- file_diff 结果过大被卸载时的友好提示（此时无法解析 diff） -->
          <div v-if="isFileDiffTool && fileDiffOffloaded" class="mb-2 rounded bg-amber-50 px-2 py-1.5 text-xs text-amber-600">
            对比结果过大已保存到工作区；可让智能体用 file_read 分段查看 diff 明细。
          </div>
          <!-- 文本结果 -->
          <div v-if="toolCall.result && parseResultContent(toolCall.result).length > 0" class="min-w-0 p-3 rounded-lg bg-white border border-black/[0.06] mb-2 last:mb-0">
            <template v-for="(part, idx) in parseResultContent(toolCall.result)" :key="idx">
              <div v-if="part.type === 'sql'" class="mb-2 last:mb-0">
                <div class="mb-1.5 flex items-center justify-start">
                  <button
                    type="button"
                    class="inline-flex items-center gap-1 border-none bg-transparent p-0 text-[11px] text-gray-400 cursor-pointer hover:text-gray-600"
                    title="复制 SQL"
                    @click.stop="handleCopyResultSql(part.content)"
                  >
                    <i class="fa-regular fa-copy"></i>
                    <span>复制SQL</span>
                  </button>
                </div>
                <pre class="max-h-64 max-w-full overflow-auto px-3.5 py-3 rounded-lg bg-slate-50 border border-slate-200 text-xs font-mono leading-relaxed m-0"><div v-for="(lineTokens, lineIdx) in parseSqlTokens(formatSql(part.content))" :key="lineIdx" class="min-h-[1.4em]"><template v-for="(token, tokenIdx) in lineTokens" :key="tokenIdx"><span :class="getSqlTokenClass(token.type)">{{ token.value }}</span></template><template v-if="lineTokens.length === 0">&nbsp;</template></div></pre>
              </div>
              <pre v-else-if="part.type === 'json'" class="max-h-[46vh] max-w-full overflow-auto whitespace-pre-wrap break-words px-3.5 py-3 rounded-lg bg-slate-50 border border-slate-200 text-xs font-mono leading-relaxed text-slate-700 m-0">{{ part.content }}</pre>
              <div v-else class="text-sm text-gray-600 whitespace-pre-wrap mb-2 last:mb-0">{{ part.content }}</div>
            </template>
          </div>
          <!-- 渲染结果（表格/图表） -->
          <div v-if="renderQueryResultPreview && toolCall.renderId && toolCall.renderType === 'queryResult'" class="min-w-0 max-w-full overflow-hidden">
            <QueryResultPanel
              class="max-h-[46vh]"
              :result-data="toolCall.renderId"
              :conversation-id="conversationId"
              :sql="generatedSql"
              :semantic-params="toolCall.semanticParams"
              :query-dsl="toolCall.queryDsl"
              :on-view-analysis="onViewAnalysis"
              :is-analysis-active="isAnalysisActive"
              :on-save="canSaveToPanel ? handleSaveToDashboard : undefined"
            />
          </div>
          <div v-else-if="toolCall.renderId && toolCall.renderType === 'chart'" class="flex items-center gap-2.5 p-5 text-center text-gray-500 text-[13px] bg-[linear-gradient(135deg,#fafbfc_0%,#f5f7fa_100%)] rounded-xl border border-dashed border-black/10">
            <i class="fa-solid fa-chart-column text-lg bg-[linear-gradient(135deg,#1f82d9_0%,#135589_100%)] bg-clip-text text-transparent"></i>
            <span>图表配置已生成</span>
          </div>
          <!-- 无内容时 -->
          <div v-if="!toolCall.result && !toolCall.renderId" class="p-3 rounded-lg bg-white border border-black/[0.06] flex items-center gap-2 text-sm text-emerald-500">
            <i class="fa-solid fa-check"></i>
            <span>已完成</span>
          </div>
        </div>
      </div>
      <div v-else-if="toolCall.status === 'completed' && !toolCall.result && !toolCall.renderId" class="flex items-center gap-2 text-sm text-emerald-500 p-3 bg-[linear-gradient(135deg,rgba(16,185,129,0.08)_0%,rgba(16,185,129,0.02)_100%)] rounded-[10px]">
        <i class="fa-solid fa-check"></i>
        <span>已完成</span>
      </div>
      <div v-else-if="toolCall.status === 'error' && toolCall.result" class="p-3 rounded-lg bg-red-500/5 border border-red-500/20">
        <div class="flex items-center gap-1.5 text-xs font-medium text-red-500 mb-2">
          <i class="fa-solid fa-triangle-exclamation"></i>
          <span>错误</span>
        </div>
        <div class="text-sm text-red-600 whitespace-pre-wrap break-words">{{ visibleError }}</div>
      </div>
      <div v-else-if="isCancelled" class="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-500">
        <i class="fa-solid fa-circle-stop text-xs"></i>
        <span>{{ toolCall.result || '任务已停止，工具未执行完成。' }}</span>
      </div>
    </div>

    <!-- 保存到看板弹窗 -->
    <SaveToPanelModal
      v-if="canSaveToPanel"
      v-model:visible="showSaveModal"
      :sql="saveSql || generatedSql"
      :chart-type="saveChartType"
      :datasource-id="datasourceId"
      :member-datasource-id="saveMemberDatasourceId"
      :member-datasource-ids="saveMemberDatasourceIds"
      :execution-targets="executionTargets"
    />

    <!-- file_diff 对比查看器弹层 -->
    <FileDiffViewer
      v-model:visible="diffViewerVisible"
      :payload="fileDiffPayload"
      :conversation-id="conversationId || ''"
    />
  </div>
</template>

<style scoped>
/* Tailwind's animate-pulse uses a different animation, keep custom pulse for running state */
@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.7; }
}

.animate-pulse {
  animation: pulse 2s ease-in-out infinite;
}

/* 参数预览复用 Markdown 代码块，但收进工具卡的紧凑边框内：去掉内层双边框，长 JSON 自动换行。 */
.tool-args-preview :deep(.conversation-markdown) {
  padding: 8px 10px;
  font-size: 11px;
  line-height: 1.6;
  color: #475569;
}

.tool-args-preview :deep(.conversation-markdown pre) {
  margin: 0;
  padding: 0;
  border: 0;
  background: transparent;
  overflow: visible;
  white-space: pre-wrap;
}

.tool-args-preview :deep(.conversation-markdown pre code) {
  min-width: 0;
  font-size: 11px;
  line-height: 1.6;
  color: #475569;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-all;
}

/* 子智能体任务书预览：按正文 Markdown 渲染，保持标题/列表/代码块可读。 */
.tool-description-preview :deep(.conversation-markdown) {
  padding: 8px 10px;
  font-size: 12px;
  line-height: 1.65;
  color: #334155;
}

.tool-description-preview :deep(.conversation-markdown p) {
  margin-bottom: 6px;
}

.tool-description-preview :deep(.conversation-markdown pre) {
  white-space: pre-wrap;
}

.tool-description-preview :deep(.conversation-markdown pre code) {
  min-width: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
</style>
