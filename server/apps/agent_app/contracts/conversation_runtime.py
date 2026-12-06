"""对话运行期持久化端口。

agent 层的运行准备与历史收口只依赖本契约；会话事件、Run 事件、工作区日期与
上传文件归属等业务实现由组合根注册，避免 agent 层直接 import 业务模块。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Protocol

from langchain_core.messages import BaseMessage, HumanMessage


class ConversationRuntimePort(Protocol):
    """一轮对话运行期所需的业务持久化能力。

    方法按用途分三组：会话历史（事件落库与标题生成）、Run 实时事件（SSE 追加、
    人工应答水位）、运行准备（工作区日期、上传文件归属）。
    """

    # ---- 会话历史 ----
    async def persist_user_message(
        self,
        *,
        conversation_id: str,
        user_id: str,
        operator_name: str,
        message: HumanMessage,
        insert_only: bool = False,
    ) -> None: ...

    async def persist_turn(
        self,
        *,
        conversation_id: str,
        user_id: str,
        operator_name: str,
        turn_id: str,
        messages: Iterable[BaseMessage],
        reasoning_segments: Iterable[dict[str, Any]],
        context_compression_events: Iterable[dict[str, Any]] = (),
        token_usage: dict[str, Any] | None = None,
        persisted_signatures: dict[str, str] | None = None,
    ) -> None: ...

    async def persist_turn_with_checkpoint(
        self,
        *,
        conversation_id: str,
        user_id: str,
        operator_name: str,
        turn_id: str,
        messages: Iterable[BaseMessage],
        reasoning_segments: Iterable[dict[str, Any]],
        context_compression_events: Iterable[dict[str, Any]] = (),
        token_usage: dict[str, Any] | None = None,
        run_id: str,
        stream_id: str | None,
        owner_token: str | None = None,
        persisted_signatures: dict[str, str] | None = None,
    ) -> dict[str, Any] | None: ...

    async def persist_turn_error(
        self,
        *,
        conversation_id: str,
        user_id: str,
        operator_name: str,
        turn_id: str,
        error: str,
        error_type: str | None = None,
        run_id: str | None = None,
        supersteps: int | None = None,
        recursion_limit: int | None = None,
    ) -> None: ...

    def schedule_title_generation(
        self,
        *,
        conversation_id: str,
        user_id: str,
        model_id: str | None,
        on_updated: Callable[[str], Any] | None = None,
    ) -> None: ...

    # ---- Run 实时事件 ----
    async def append_run_event(
        self,
        *,
        run_id: str,
        conversation_id: str,
        user_id: str,
        event_id: str,
        payload: str,
        owner_token: str,
    ) -> str: ...

    async def mark_question_resume_started(
        self,
        run_id: str,
        owner_token: str | None = None,
    ) -> None: ...

    # ---- 运行准备 ----
    async def get_conversation_created_date(
        self,
        conversation_id: str,
        *,
        user_id: str,
    ) -> str | None: ...

    async def get_file_info(
        self,
        file_id: str,
        *,
        user_id: str,
        thread_id: str,
    ) -> dict[str, Any] | None: ...


_provider: ConversationRuntimePort | None = None


def register_conversation_runtime(provider: ConversationRuntimePort) -> None:
    """由组合根注册业务实现；重复注册以最后一次为准。"""
    global _provider
    _provider = provider


def get_conversation_runtime() -> ConversationRuntimePort:
    if _provider is None:
        raise RuntimeError("Agent 对话运行期端口尚未装配")
    return _provider


__all__ = ["ConversationRuntimePort", "get_conversation_runtime", "register_conversation_runtime"]
