"""Agent 会话记忆调度端口。"""

from __future__ import annotations

from typing import Any, Protocol


class MemoryRuntimePort(Protocol):
    def schedule_memory_extraction_now(
        self,
        *,
        conversation_id: str,
        workspace_root: str,
        model_id: str | None,
        messages: Any,
    ) -> None: ...


__all__ = ["MemoryRuntimePort"]
