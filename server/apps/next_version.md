# 下一版本变更

## 接口变更
```aiignore
### 修改的接口
- `GET /api/chatdata/conversations/{conversation_id}`：移除 `view=timeline`，分页历史改用 `/history`。
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks`：新增可选参数 `include_active`。
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}`：新增可选参数 `view=full|history`。
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}/trail`：终态任务补充返回持久化过程。
- `GET /api/chatdata/conversations/{conversation_id}/token-usage`：`breakdown` 中 `role` 为 `tool` / `tool_result` 或带 `tool_call_id` 的行不再返回 `content`（`children` 递归处理）；`human` / `user`、`ai`、`system`、`tool_schema` 的正文保留。前端需按 `tool_call_id` / `message_id` 从已加载的会话消息还原，未加载的较早轮次需先加载更早历史。
- 会话工作区只读目录抽离为一级平级目录（字段结构不变，返回内容与物理落盘位置变更，**不兼容未迁移的旧磁盘布局**）：
  - 原 `workspace/.system/<项目名>/...` 改为一级 `project/...`（`directory="project"`、`source="project"`，人侧可预览/下载/`@` 引用，不可改删/打包）；固定宿主符号链接 `<user-data>/project`，沙箱直挂项目真实源目录到 `/mnt/user-data/project`（只读）。
  - 原 `workspace/.system/tool-result/<id>.json|txt` 改为一级 `tool-results/<id>.json|txt`（`directory="tool-results"`，人侧可预览/下载，不可删改/打包、不可 `@` 引用）；模型侧只读，后端专用内部通道写入。
  - 历史消息中的旧路径字符串（`/mnt/user-data/workspace/.system/tool-result/...`、`.../workspace/.system/<项目名>/...`）由 `WORKSPACE_PATH_POLICY.parse` 纯字符串映射归一化到 `tool-results/...` 与 `project/...`（在 `..` 安全校验后执行），无需刷库即可回读已迁移文件。
  - 宿主前端需同步拷贝 `web-vue/src/views/chat-data/`（`consoleFileTree.ts` 顶层目录白名单与只读拦截前缀已同步扩展）；若后端先上而宿主仍用旧前端，`project` / `tool-results` 文件会被旧 `PRODUCED_FILE_DIRECTORIES` 过滤不展示（单文件 `file_read` 与查询结果回放不受影响）。

### 新增的接口
- `GET /api/chatdata/conversations/{conversation_id}/history`
- `GET /api/chatdata/conversations/{conversation_id}/subagents/{session_id}/history`
- `GET /api/chatdata/conversations/{conversation_id}/subagent-tasks/{task_id}/token-usage`：`subagent_token_usage_detail.breakdown` 中的 `content` 按上述规则裁剪。
```

## 发版迁移步骤（会话工作区目录抽离，必做）

1. **停服或确认无旧版本进程写入后**执行迁移（脚本默认 dry-run，确认统计后加 `--apply`；幂等可重复执行）：
   ```bash
   cd server
   python scripts/migrate_workspace_readonly_roots.py --chat-data-home <CHAT_DATA_HOME>            # 预览
   python scripts/migrate_workspace_readonly_roots.py --chat-data-home <CHAT_DATA_HOME> --apply --prune-empty-system
   ```
   迁移内容：`workspace/.system/tool-result/*` 普通文件移动至 `<user-data>/tool-results/`（同名冲突不覆盖并记入 `conflicts`）；旧 `.system/<项目名>` 符号链接重建为固定 `<user-data>/project` 链接并清理旧链接；`--prune-empty-system` 清理空壳目录。报告可加 `--report <file.json>` 落盘。
2. 启动新版本后端，并同步发布已拷贝新版 `chat-data` 前端模块的宿主前端。
3. **回滚旧版本代码前**，必须先执行回迁把磁盘数据搬回原位置（回迁同样幂等）：
   ```bash
   cd server
   python scripts/migrate_workspace_readonly_roots.py --chat-data-home <CHAT_DATA_HOME> --direction rollback --apply
   ```

## 表结构变更
```sql
xx
```
