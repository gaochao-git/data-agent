"""Agent 会话记忆运行时访问入口。"""

from __future__ import annotations

from typing import Any

from .contracts.memory_runtime import MemoryRuntimePort

_provider: MemoryRuntimePort | None = None


def register_memory_runtime(provider: MemoryRuntimePort) -> None:
    global _provider
    _provider = provider


def schedule_memory_extraction_now(
    *,
    conversation_id: str,
    workspace_root: str,
    model_id: str | None,
    messages: Any,
) -> None:
    if _provider is None:
        raise RuntimeError("Agent 会话记忆运行时尚未装配")
    _provider.schedule_memory_extraction_now(
        conversation_id=conversation_id,
        workspace_root=workspace_root,
        model_id=model_id,
        messages=messages,
    )


__all__ = ["register_memory_runtime", "schedule_memory_extraction_now"]
