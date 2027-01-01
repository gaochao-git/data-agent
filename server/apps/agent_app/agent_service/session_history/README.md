# session_history（会话历史）

按「一个会话 + 一个不透明游标」读取历史，不区分前端调用来源：

- 主对话：`/conversations/{cid}/history`
- 子智能体：`/conversations/{cid}/subagents/{session_id}/history`

两条路由共用 `SessionHistoryService`：固定每页 5 轮、游标编解码和响应字段只有一份。
来源由路由决定；游标只编码翻页位置。
差异收敛在 `sources.py` 的两个 source 适配器：

- `MainConversationHistorySource`：读取会话事件表；
- `SubagentSessionHistorySource`：读取子任务账本，并把 trail 投影成主对话事件结构。

主对话和子智能体的过程事件都与 `history_events` 一起按页返回，前端点击「工作过程」
即可展开，不再二次请求。子智能体只是多返回一个 `turns[].task` 任务快照用于标题/用量；
用量明细仍由现有按需接口读取。

依赖方向：本模块 → `conversation`、`run` 两个业务应用层，反向依赖禁止。
