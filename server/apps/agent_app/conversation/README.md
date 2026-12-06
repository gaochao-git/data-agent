# conversation（对话应用层）

一轮对话的应用层编排，从 `chat_data_app` 上移到智能体层：

- `agent_run_support.py`：运行准备（会话工作区、技能快照、附件解析、超长输入转文件、
  checkpoint 恢复对齐）与历史收口（轮次历史落盘、模型快照串行写入器、失败/部分历史补写）。
  业务持久化统一走 `apps.agent_app.contracts.conversation_runtime.ConversationRuntimePort`。

依赖方向：`conversation → {contracts, context, middleware, skills, streaming, workspace}`，
禁止 `conversation` 直接 import `apps.chat_data_app`，也禁止反向依赖。
