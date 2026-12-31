"""主对话与子智能体的历史取数适配器。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from apps.agent_app.agent_core.context.context_budget import summarize_token_usage_for_history
from apps.agent_app.agent_service.conversation import conversation_service as conversation
from apps.agent_app.agent_service.run.subagent_task_service import subagent_task_service

from .subagent_events import build_subagent_turn_events


class SessionHistoryNotFoundError(LookupError):
    """对话或子智能体会话不存在、或不属于当前用户。"""


@dataclass(slots=True)
class SessionHistoryWindow:
    session: dict[str, Any]
    history_events: list[dict[str, Any]]
    turns: list[dict[str, Any]]
    has_more_turns: bool
    next_before: int | None
    turn_offset: int
    token_usage: Any = None
    active_run: Any = None


class SessionHistorySource(Protocol):
    async def load_window(
        self,
        *,
        conversation_id: str,
        session_id: str,
        user_id: str,
        before: int | None,
        limit: int,
    ) -> SessionHistoryWindow: ...


class MainConversationHistorySource:
    """主对话历史：复用现有会话事件查询与轮次窗口。"""

    async def load_window(
        self,
        *,
        conversation_id: str,
        session_id: str,
        user_id: str,
        before: int | None,
        limit: int,
    ) -> SessionHistoryWindow:
        result = await conversation.get_detail(
            conversation_id,
            user_id,
            include_derived_history=False,
            limit_turns=limit,
            before_turn_sequence=before,
        )
        if not result:
            raise SessionHistoryNotFoundError("对话不存在")
        title = str(result.get("title") or "")
        events = [item for item in (result.get("history_events") or []) if isinstance(item, dict)]
        has_more = bool(result.get("has_more_turns"))
        return SessionHistoryWindow(
            session={
                "session_id": session_id,
                "parent_session_id": None,
                "title": title,
                "label": title,
                "readonly": False,
                "turn_count": None,
                "compaction_count": None,
                "session_status": "open",
                "latest_task_id": None,
            },
            history_events=events,
            turns=[],
            has_more_turns=has_more,
            next_before=result.get("earliest_turn_sequence") if has_more else None,
            turn_offset=int(result.get("turn_offset") or 0),
            token_usage=summarize_token_usage_for_history(result.get("token_usage")),
            active_run=result.get("active_run"),
        )


class SubagentSessionHistorySource:
    """子智能体历史：任务账本按 session 过滤后按轮次切页。"""

    async def load_window(
        self,
        *,
        conversation_id: str,
        session_id: str,
        user_id: str,
        before: int | None,
        limit: int,
    ) -> SessionHistoryWindow:
        records = await _session_records(
            conversation_id=conversation_id,
            session_id=session_id,
            user_id=user_id,
        )
        state = await subagent_task_service.get_session_state(
            session_id,
            conversation_id=conversation_id,
            user_id=user_id,
        )
        if not records and state is None:
            raise SessionHistoryNotFoundError("子智能体会话不存在")
        ordered = _ordered_tasks(records)
        candidates = [item for item in ordered if before is None or item.turn_index < before]
        window = candidates[-limit:]
        has_more = len(candidates) > len(window)
        next_before = window[0].turn_index if window and has_more else None
        turn_offset = _turn_offset(ordered, window)
        history_events, turns = await _load_page_events(
            window,
            conversation_id=conversation_id,
            user_id=user_id,
            state_status=state.status if state else "open",
            state_closed_at=state.closed_at if state else None,
        )
        label = _session_label(ordered)
        return SessionHistoryWindow(
            session={
                "session_id": session_id,
                "parent_session_id": conversation_id,
                "title": label,
                "label": label,
                "readonly": True,
                "turn_count": len(ordered),
                "compaction_count": sum(item.compaction_count for item in ordered),
                "session_status": state.status if state else "open",
                "latest_task_id": ordered[-1].task_id if ordered else None,
            },
            history_events=history_events,
            turns=turns,
            has_more_turns=has_more,
            next_before=next_before,
            turn_offset=turn_offset,
        )


async def _session_records(*, conversation_id: str, session_id: str, user_id: str) -> list[Any]:
    records = await subagent_task_service.list_tasks(conversation_id, user_id, limit=None)
    return [item for item in records if item.agent_session_id == session_id]


def _ordered_tasks(records: list[Any]) -> list[Any]:
    return sorted(records, key=lambda item: (item.turn_index, item.created_at, item.task_id))


def _turn_offset(ordered: list[Any], window: list[Any]) -> int:
    if not window:
        return 0
    earliest_turn = window[0].turn_index
    return sum(1 for item in ordered if item.turn_index < earliest_turn)


def _session_label(ordered: list[Any]) -> str:
    if not ordered:
        return "子智能体"
    root = ordered[0]
    return root.label.strip() or root.description.strip() or "子智能体"


async def _load_page_events(
    window: list[Any],
    *,
    conversation_id: str,
    user_id: str,
    state_status: str,
    state_closed_at: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    history_events: list[dict[str, Any]] = []
    turns: list[dict[str, Any]] = []
    for light in window:
        task = await subagent_task_service.get_task(
            light.task_id,
            conversation_id=conversation_id,
            user_id=user_id,
        )
        if task is None:
            continue
        history_events.extend(build_subagent_turn_events(task))
        payload = task.as_dict(history=True)
        payload["session_status"] = state_status
        payload["session_closed_at"] = state_closed_at.isoformat() if state_closed_at else None
        turns.append({"turn_id": task.task_id, "task": payload})
    return history_events, turns
