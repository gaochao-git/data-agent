# 下一版本变更

本次无数据库结构变更，未删除或重命名既有路由。以下按对智能体接口调用方的适配影响列出。

## 需要确认适配的既有接口

### 1. 子任务过程快照：终态任务也会返回过程

`GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}/trail`

- 运行中且快照可用：响应仍为 `available: true`、`trail`、`compactions`、`cursor`，用 `cursor`
  续传子智能体事件流；快照不可用时返回 `available: false`。
- 终态：任务有持久化过程时，返回 `available: true`、`trail`、`compactions`；没有快照时仍返回
  `available: false`。不再固定返回 `available: false`。
- 终态响应不包含 `cursor`；缺少 `cursor` 表示不需要续传，不是请求失败。只有 `available: true`
  且带 `cursor` 时才是运行中快照。
- 适配：判断过程是否可用只看 `available`，不要用任务终态推断不可用；需要续传时才读取 `cursor`。

### 2. 会话用量明细：工具结果正文不再返回

`GET /api/chatdata/conversations/{conversation_id}/token-usage`

- 响应结构不变；`breakdown` 中 `role` 为 `tool` / `tool_result` 或带 `tool_call_id` 的行不再返回
  `content`（`children` 递归处理）。
- `role` 为 `human` / `user`、`ai`、`system`、`tool_schema` 的正文仍保留。
- 适配：如果调用方依赖工具结果正文，请改为按 `tool_call_id` 从已加载的会话消息还原，或仅使用
  计数和摘要字段。

## 兼容性变更（不传新参数时行为不变）

### 3. 子任务列表可补充最近窗口外的活跃任务

`GET /api/chatdata/conversations/{conversation_id}/subagent-tasks`

- 新增可选参数 `include_active`，默认 `false`。
- `include_active=true` 且未传 `status` 时：先返回最近 `limit` 条任务，再补充最近窗口外最多 100 条
  活跃任务，并按 `task_id` 去重。此时返回条数和 `count` 可能大于 `limit`。
- 适配：需要保留长时间运行但不在最近 `limit` 条内的任务时传 `include_active=true`，并按 `task_id`
  去重；不传该参数时行为不变。

### 4. 子任务详情支持轻量视图

`GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}`

- 新增可选参数 `view`，取值 `full` / `history`，默认 `full`，默认响应不变。
- `view=history` 时：不再返回 `result_meta.subagent_trail`；`subagent_token_usage_detail` 去掉
  `breakdown`、`llm_calls`；`subagent_context_usage` 去掉嵌套的 `token_usage_detail`。同时新增
  `trail_available`、`trail_items`、`trail_tool_count`、`trail_thinking_count` 摘要字段。
- 适配：使用 `view=history` 后，过程改从子会话历史的 `history_events` 获取，完整用量明细改调子任务
  用量接口；需要原有完整结构时继续使用默认的 `view=full`。

## 新增接口

### 5. 主对话历史（游标分页）

`GET /api/chatdata/conversations/{conversation_id}/history?cursor=...`

- 每页固定 5 轮。`cursor` 是不透明字符串，只能原样回传上一页的 `next_cursor`，不要自行解析或拼接。
- `data` 字段：`session`、`history_events`、`turns`（主对话为空数组）、`has_more_turns`、
  `next_cursor`、`turn_offset`（当前窗口之前的轮次数）、`token_usage`（仅摘要，不含 `breakdown` 等
  明细）、`active_run`。
- 游标无效、版本不符或来源不匹配返回 400；会话不存在返回 404。
- 旧 `GET /api/chatdata/conversations/{conversation_id}?view=timeline` 保留且本次未改契约；新接入
  或需要游标分页时使用 `/history`。需要完整用量明细时仍调用 `/token-usage`。

### 6. 子智能体会话历史（与主对话共用游标协议）

`GET /api/chatdata/conversations/{conversation_id}/subagents/{session_id}/history?cursor=...`

- 分页大小、游标和响应字段与主对话一致；`turns` 每项为 `{ turn_id, task }`，`task` 是第 4 节的
  `history` 轻量任务快照。
- 该页的 `history_events` 已包含该子会话各轮的过程事件（思考、工具调用、上下文压缩），不再需要
  按轮次额外请求过程。
- `session` 提供 `session_id`、`parent_session_id`、`title`/`label`、`readonly`、`turn_count`、
  `compaction_count`、`session_status`、`latest_task_id`；当前 `token_usage`、`active_run` 为空。
- 游标错误返回 400；子智能体会话不存在或不属于当前用户返回 404。

### 7. 子任务用量明细

`GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}/token-usage`

- 返回 `subagent_context_usage` 和 `subagent_token_usage_detail` 用量明细。与第 2 节口径一致：
  `breakdown` 中工具类行的正文不返回，其他角色正文保留；`llm_calls` 不返回。
- 适配：从 `view=history` 或历史页拿到摘要后，需要展开用量明细时调用本接口。

## 前端接口封装变化

前端 API 入口为 `web-vue/src/views/chat-data/api/agent.ts`（`api/index.ts` 重导出），相关类型在
`web-vue/src/views/chat-data/types/agent.ts`。如果其他前端模块直接调用以下封装，需要同步适配：

- `getConversationHistory(conversationId, options?)`：`options` 由
  `{ limitTurns?, beforeTurnSequence? }` 改为 `{ cursor? }`，内部改为请求 `/history`；旧的轮次分页参数
  不再支持。
- `listSubagentTasks(conversationId, options?)`：`options` 新增 `includeActive?: boolean`。
- `getSubagentTask(conversationId, taskId, options?)`：新增
  `options.view?: 'full' | 'history'`，默认仍为 `full`。
- 新增 `getSubagentSessionHistory(conversationId, sessionId, { cursor? })`、
  `getSubagentTaskUsageDetail(conversationId, taskId)`。
- 新增类型 `SessionHistoryEvent`、`SubagentSessionTurn`、`SubagentSessionSummary`、
  `SubagentSessionHistoryPage`；`SubagentTaskResultMeta` 新增 `trail_available`、`trail_tool_count`、
  `trail_thinking_count` 等摘要字段。
