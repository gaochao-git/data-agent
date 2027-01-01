# 下一版本变更

## 接口变更
```aiignore
### 修改的接口
- `GET /api/chatdata/conversations/{conversation_id}`：移除 `view=timeline`，分页历史改用 `/history`。
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks`：新增可选参数 `include_active`。
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}`：新增可选参数 `view=full|history`。
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}/trail`：终态任务补充返回持久化过程。
- `GET /api/chatdata/conversations/{conversation_id}/token-usage`：`breakdown` 中 `role` 为 `tool` / `tool_result` 或带 `tool_call_id` 的行不再返回 `content`（`children` 递归处理）；`human` / `user`、`ai`、`system`、`tool_schema` 的正文保留。前端需按 `tool_call_id` / `message_id` 从已加载的会话消息还原，未加载的较早轮次需先加载更早历史。

### 新增的接口
- `GET /api/chatdata/conversations/{conversation_id}/history`
- `GET /api/chatdata/conversations/{conversation_id}/subagents/{session_id}/history`
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}/token-usage`：`subagent_token_usage_detail.breakdown` 中的 `content` 按上述规则裁剪。
```

## 表结构变更
```sql
xx
```
