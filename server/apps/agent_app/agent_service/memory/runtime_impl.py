"""Agent 会话记忆运行时端口的默认实现。"""

from __future__ import annotations

from typing import Any

from apps.agent_app.agent_core.contracts.memory_runtime import MemoryRuntimePort
from apps.agent_app.agent_service.memory import conversation_memory_service


class AgentMemoryRuntime(MemoryRuntimePort):
    def schedule_memory_extraction_now(
        self,
        *,
        conversation_id: str,
        workspace_root: str,
        model_id: str | None,
        messages: Any,
    ) -> None:
        conversation_memory_service.schedule_memory_extraction_now(
            conversation_id=conversation_id,
            workspace_root=workspace_root,
            model_id=model_id,
            messages=messages,
        )


__all__ = ["AgentMemoryRuntime"]
