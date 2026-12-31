# 下一版本变更

## 接口变更
```aiignore
### 修改的接口
- `GET /api/chatdata/conversations/{conversation_id}`：移除 `view=timeline`，分页历史改用 `/history`。
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks`：新增可选参数 `include_active`。
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}`：新增可选参数 `view=full|history`。
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}/trail`：终态任务补充返回持久化过程。
- `GET /api/chatdata/conversations/{conversation_id}/token-usage`：`breakdown` 中工具类行不再返回 `content`

### 新增的接口
- `GET /api/chatdata/conversations/{conversation_id}/history`
- `GET /api/chatdata/conversations/{conversation_id}/subagents/{session_id}/history`
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}/token-usage`
```

## 表结构变更
```sql
xx
```
