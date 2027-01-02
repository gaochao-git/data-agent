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

- `PUT /api/chatdata/admin/meta/ontology/relation-types/{relation_type_name}`：新增可选入参 `relation_kind`（`foreign_key`/`backing_object`，默认 `foreign_key`）；`multiplicity` 新增 `many_to_many`；当 `relation_kind=backing_object` 时须传 `backing_object_type_name`、`left_to_backing_link_type_name`、`backing_to_right_link_type_name`（均指向本体内对象类型名/关系名），`from_columns`/`to_columns` 留空；返回与列表/详情额外携带 `relation_kind` 及 3 个 `backing_*` / 前置关系名称字段。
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
-- Backing object 关系类型支持（存量库执行；新库建表已含以下列，无需重复执行）
-- 注意：本表二级索引总数须 ≤5，除以下 idx_relation_backing_object 外不再新增其它 backing 索引。
ALTER TABLE `chat_data_onto_relation_type`
  ADD COLUMN `relation_kind` varchar(16) NOT NULL DEFAULT 'foreign_key' COMMENT '关系实现方式: foreign_key/backing_object' AFTER `to_object_type_id`,
  ADD COLUMN `backing_object_type_id` bigint(20) DEFAULT NULL COMMENT '对象支撑对象类型ID（chat_data_onto_object_type.id），仅 backing_object' AFTER `relation_kind`,
  ADD COLUMN `left_to_backing_link_type_id` bigint(20) DEFAULT NULL COMMENT '左对象与对象支撑间前置关系ID（chat_data_onto_relation_type.id），仅 backing_object' AFTER `backing_object_type_id`,
  ADD COLUMN `backing_to_right_link_type_id` bigint(20) DEFAULT NULL COMMENT '对象支撑与右对象间前置关系ID（chat_data_onto_relation_type.id），仅 backing_object' AFTER `left_to_backing_link_type_id`,
  ADD KEY `idx_relation_backing_object` (`backing_object_type_id`, `delete_flag`);

-- 可选清理：若测试库此前手工预建过以下两个冗余二级索引（索引名超长且超出每表索引上限），
-- 应用代码不依赖它们，可由具备 DDL 权限的 DBA 执行清理（普通执行账号无 INDEX 权限会报 1142）：
-- ALTER TABLE `chat_data_onto_relation_type` DROP INDEX `idx_relation_left_to_backing_link`, DROP INDEX `idx_relation_backing_to_right_link`;
```
