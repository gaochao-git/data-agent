"""ChatData 对话运行期端口实现。

把智能体层 `ConversationRuntimePort` 的调用转发到 ChatData 现有权威服务，
保持事件落库、Run 事件、工作区日期与上传文件归属口径不变。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage

from apps.agent_app.contracts.conversation_runtime import ConversationRuntimePort

from .. import conversation_service
from .agent_inbox_service import agent_inbox_service
from .agent_run_event_service import agent_run_event_service
from .conversation_event_service import conversation_event_service
from .conversation_workspace import get_conversation_created_date
from .uploaded_file_service import get_file_info


class ChatDataConversationRuntime(ConversationRuntimePort):
    """ChatData 对智能体对话运行期端口的实现。"""

    async def persist_user_message(
        self,
        *,
        conversation_id: str,
        user_id: str,
        operator_name: str,
        message: HumanMessage,
        insert_only: bool = False,
    ) -> None:
        await conversation_event_service.persist_user_message(
            conversation_id=conversation_id,
            user_id=user_id,
            operator_name=operator_name,
            message=message,
            insert_only=insert_only,
        )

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
    ) -> None:
        await conversation_event_service.persist_turn(
            conversation_id=conversation_id,
            user_id=user_id,
            operator_name=operator_name,
            turn_id=turn_id,
            messages=messages,
            reasoning_segments=reasoning_segments,
            context_compression_events=context_compression_events,
            token_usage=token_usage,
            persisted_signatures=persisted_signatures,
        )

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
    ) -> dict[str, Any] | None:
        return await conversation_event_service.persist_turn_with_checkpoint(
            conversation_id=conversation_id,
            user_id=user_id,
            operator_name=operator_name,
            turn_id=turn_id,
            messages=messages,
            reasoning_segments=reasoning_segments,
            context_compression_events=context_compression_events,
            token_usage=token_usage,
            run_id=run_id,
            stream_id=stream_id,
            owner_token=owner_token,
            persisted_signatures=persisted_signatures,
        )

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
    ) -> None:
        await conversation_event_service.persist_turn_error(
            conversation_id=conversation_id,
            user_id=user_id,
            operator_name=operator_name,
            turn_id=turn_id,
            error=error,
            error_type=error_type,
            run_id=run_id,
            supersteps=supersteps,
            recursion_limit=recursion_limit,
        )

    def schedule_title_generation(
        self,
        *,
        conversation_id: str,
        user_id: str,
        model_id: str | None,
        on_updated: Callable[[str], Any] | None = None,
    ) -> None:
        conversation_service.schedule_title_generation(
            conversation_id=conversation_id,
            user_id=user_id,
            model_id=model_id,
            on_updated=on_updated,
        )

    async def append_run_event(
        self,
        *,
        run_id: str,
        conversation_id: str,
        user_id: str,
        event_id: str,
        payload: str,
        owner_token: str,
    ) -> str:
        return await agent_run_event_service.append(
            run_id=run_id,
            conversation_id=conversation_id,
            user_id=user_id,
            event_id=event_id,
            payload=payload,
            owner_token=owner_token,
        )

    async def mark_question_resume_started(
        self,
        run_id: str,
        owner_token: str | None = None,
    ) -> None:
        await agent_inbox_service.mark_question_resume_started(run_id, owner_token)

    async def get_conversation_created_date(
        self,
        conversation_id: str,
        *,
        user_id: str,
    ) -> str | None:
        return await get_conversation_created_date(conversation_id, user_id=user_id)

    async def get_file_info(
        self,
        file_id: str,
        *,
        user_id: str,
        thread_id: str,
    ) -> dict[str, Any] | None:
        return await get_file_info(file_id, user_id=user_id, thread_id=thread_id)


__all__ = ["ChatDataConversationRuntime"]
