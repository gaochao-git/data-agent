"""智能体流式运行的纯状态视图与事件解析。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any


class _AgentRunPreparationError(Exception):
    """Agent 流准备阶段致命失败；message 即下发前端的 error 文案。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class StreamStateView:
    """从 astream(values) 捕获的最终状态视图，避免收尾再读完整 checkpoint。"""

    values: dict[str, Any]
    interrupts: tuple[Any, ...] = ()

    def _replace(self, **kwargs: Any) -> StreamStateView:
        return StreamStateView(**{**self.__dict__, **kwargs})


def finish_use_stream_state_enabled() -> bool:
    raw = str(os.getenv("CHAT_DATA_FINISH_USE_STREAM_STATE") or "1").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def parse_agent_stream_event(event: Any) -> tuple[str, Any]:
    """解析 create_agent 的 stream_mode 二元组。"""
    if isinstance(event, tuple) and len(event) == 2:
        stream_mode, payload = event
        if isinstance(stream_mode, str) and stream_mode in {"custom", "messages", "values"}:
            return stream_mode, payload
        message_chunk, metadata = event
        return "messages", (message_chunk, metadata)
    return "unknown", event


__all__ = [
    "StreamStateView",
    "_AgentRunPreparationError",
    "finish_use_stream_state_enabled",
    "parse_agent_stream_event",
]
