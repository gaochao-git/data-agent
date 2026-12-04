# agent_app/streaming

Agent 流式协议与工具流处理的共享实现。

- `sse_protocol.py`：SSE 帧名词汇表和唯一序列化器。
- `tool_stream_progress.py`：工具写入行数与进度事件。
- `tool_args_preview.py`：工具参数流式预览。
- `tool_call_chunks.py`：工具调用 chunk 的身份索引。
- `generation_speed.py`：生成速率滑窗采样。

本包只包含纯协议、纯函数和内存状态，不依赖 ChatData 业务服务或 DAO。
