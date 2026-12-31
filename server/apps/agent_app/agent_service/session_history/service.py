"""会话历史统一入口：固定分页、游标编解码与响应组装。"""

from __future__ import annotations

from typing import Any, Literal

from .cursor import SessionHistoryCursorError, decode_cursor, encode_cursor
from .sources import (
    MainConversationHistorySource,
    SessionHistoryNotFoundError,
    SessionHistorySource,
    SessionHistoryWindow,
    SubagentSessionHistorySource,
)

SESSION_HISTORY_PAGE_SIZE = 5
SessionHistoryKind = Literal["main", "subagent"]


class SessionHistoryService:
    """两条路由共用的一套分页实现；差异只在取数 source。"""

    def __init__(
        self,
        *,
        main_source: SessionHistorySource | None = None,
        subagent_source: SessionHistorySource | None = None,
    ) -> None:
        self._sources: dict[str, Any] = {
            "main": main_source or MainConversationHistorySource(),
            "subagent": subagent_source or SubagentSessionHistorySource(),
        }

    async def get_page(
        self,
        *,
        kind: SessionHistoryKind,
        conversation_id: str,
        session_id: str,
        user_id: str,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        before = decode_cursor(cursor, kind=kind)
        source = self._sources[kind]
        window: SessionHistoryWindow = await source.load_window(
            conversation_id=conversation_id,
            session_id=session_id,
            user_id=user_id,
            before=before,
            limit=SESSION_HISTORY_PAGE_SIZE,
        )
        next_cursor = None
        if window.has_more_turns and window.next_before is not None:
            next_cursor = encode_cursor(kind, window.next_before)
        return {
            "session": window.session,
            "history_events": window.history_events,
            "turns": window.turns,
            "has_more_turns": window.has_more_turns,
            "next_cursor": next_cursor,
            "turn_offset": window.turn_offset,
            "token_usage": window.token_usage,
            "active_run": window.active_run,
        }


session_history_service = SessionHistoryService()

__all__ = [
    "SESSION_HISTORY_PAGE_SIZE",
    "SessionHistoryCursorError",
    "SessionHistoryNotFoundError",
    "SessionHistoryService",
    "session_history_service",
]
