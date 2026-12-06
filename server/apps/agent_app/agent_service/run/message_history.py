"""纯消息与轮次历史助手（无业务依赖）。

由业务层 agent_run_support 复用；本模块只依赖 langchain 消息类型与展示层
时间戳工具，禁止反向依赖 app 业务包。
"""

from __future__ import annotations

import time
from typing import Any, cast

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from apps.agent_app.agent_core.streaming.agent_stream_events import _get_timestamp


def _build_agent_context_state(
    *,
    conversation_id: str,
    **extra_state: Any,
) -> dict[str, Any]:
    """构造单一 Agent 的状态字段。"""
    state = {"conversation_id": conversation_id}
    state.update(extra_state)
    return state


def _latest_ai_message_in_state(state: Any | None) -> Any | None:
    """取 checkpoint 状态里最后一条 AIMessage；没有则 None。"""
    values = getattr(state, "values", None) if state is not None else None
    messages = values.get("messages") if isinstance(values, dict) else []
    for message in reversed(messages or []):
        if isinstance(message, AIMessage):
            return message
    return None


def _stamp_ai_message(
    patched: Any,
    additional_kwargs: dict[str, Any],
    *,
    has_timestamp: bool,
    completed_at_ms: int | None,
    generation_stats: dict[str, Any] | None,
) -> None:
    patched.additional_kwargs = dict(additional_kwargs)
    if not has_timestamp or completed_at_ms is not None:
        if completed_at_ms is not None:
            patched.additional_kwargs["timestamp"] = time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(completed_at_ms / 1000)
            )
        else:
            patched.additional_kwargs["timestamp"] = _get_timestamp()
    if generation_stats:
        patched.additional_kwargs["generation_stats"] = generation_stats


def _replace_ai_message(messages: list[Any], latest: Any, patched: Any) -> list[Any] | None:
    for index, message in enumerate(messages):
        if message is latest:
            replaced = list(messages)
            replaced[index] = patched
            return replaced
    return None


def _patch_ai_message_in_state(state: Any | None, latest: Any, patched: Any) -> Any | None:
    if state is None:
        return state
    values = getattr(state, "values", None)
    messages = values.get("messages") if isinstance(values, dict) else None
    if not isinstance(messages, list):
        return state
    patched_messages = _replace_ai_message(messages, latest, patched)
    if patched_messages is None or not hasattr(state, "_replace"):
        return state
    typed_values: dict[str, Any] = dict(cast(dict[str, Any], values))
    typed_values["messages"] = patched_messages
    return state._replace(values=typed_values)


def _resolve_history_turn_ids(messages: list[Any], turn_id: str) -> list[str]:
    turn_ids = [
        message_id
        for message in messages
        if isinstance(message, HumanMessage) and (message_id := _stream_message_id(message))
    ]
    if turn_id and turn_id not in turn_ids:
        turn_ids.insert(0, turn_id)
    return turn_ids


def _merge_generation_stats_into_latest_ai(
    messages: list[BaseMessage],
    generation_stats: dict[str, Any] | None,
) -> list[BaseMessage]:
    """把失败轮次的统计补到最后一条 AI 消息，供部分历史回放展示。"""
    if not generation_stats:
        return messages
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if not isinstance(message, AIMessage):
            continue
        additional_kwargs = dict(getattr(message, "additional_kwargs", None) or {})
        existing = additional_kwargs.get("generation_stats")
        additional_kwargs["generation_stats"] = {
            **(existing if isinstance(existing, dict) else {}),
            **generation_stats,
        }
        patched = message.model_copy(update={"additional_kwargs": additional_kwargs})
        return [*messages[:index], patched, *messages[index + 1 :]]
    return messages


def _failure_generation_stats(stream_adapter: Any | None) -> dict[str, Any]:
    """失败轮次可观测统计：仅取已经完成推进的图步数，不补造未完成步骤。"""
    supersteps = getattr(stream_adapter, "supersteps", 0)
    if not isinstance(supersteps, int) or supersteps <= 0:
        return {}
    stats = {"supersteps": supersteps}
    config = getattr(stream_adapter, "config", None)
    recursion_limit = config.get("recursion_limit") if isinstance(config, dict) else None
    if isinstance(recursion_limit, int) and recursion_limit > 0:
        stats["recursion_limit"] = recursion_limit
    return stats


def _merge_archived_turn_messages(
    archived_messages: list[BaseMessage],
    state_messages: list[BaseMessage],
    *,
    turn_id: str,
) -> list[BaseMessage]:
    """Merge pre-compression snapshots with the final checkpoint turn."""
    current_state_turn = _messages_from_turn(state_messages, turn_id)
    if not archived_messages:
        return current_state_turn or state_messages
    return _merge_message_snapshots(archived_messages, current_state_turn)


def _messages_from_turn(messages: list[BaseMessage], turn_id: str) -> list[BaseMessage]:
    for index, message in enumerate(messages):
        if isinstance(message, HumanMessage) and _stream_message_id(message) == turn_id:
            return list(messages[index:])
    return []


def _merge_message_snapshots(
    existing: list[BaseMessage],
    incoming: list[BaseMessage],
) -> list[BaseMessage]:
    """Merge monotonic turn snapshots while retaining original full payloads."""
    merged = list(existing)
    seen = {key for index, message in enumerate(merged) if (key := _stream_message_key(message, index)) is not None}
    for index, message in enumerate(incoming):
        key = _stream_message_key(message, index)
        if key is not None and key in seen:
            continue
        merged.append(message)
        if key is not None:
            seen.add(key)
    return merged


def _tool_call_ids_of(message: AIMessage) -> tuple[str, ...]:
    tool_call_ids = tuple(
        str((tool_call or {}).get("id") or "").strip()
        for tool_call in getattr(message, "tool_calls", None) or []
        if str((tool_call or {}).get("id") or "").strip()
    )
    return tool_call_ids


def _tool_message_key(message: ToolMessage) -> tuple[Any, ...] | None:
    tool_call_id = str(getattr(message, "tool_call_id", "") or "").strip()
    return ("tool", tool_call_id) if tool_call_id else None


def _stream_message_key(message: BaseMessage, index: int) -> tuple[Any, ...] | None:
    message_id = _stream_message_id(message)
    if message_id:
        return ("id", message_id)
    if isinstance(message, ToolMessage):
        return _tool_message_key(message)
    if isinstance(message, AIMessage):
        tool_call_ids = _tool_call_ids_of(message)
        if tool_call_ids:
            return ("ai_tools", *tool_call_ids)
        return ("ai", str(message.content or ""))
    if isinstance(message, HumanMessage):
        return ("human", str(message.content or ""))
    return (message.__class__.__name__, str(getattr(message, "content", "") or ""), index)


def _stream_message_id(message: BaseMessage) -> str:
    return str(getattr(message, "id", "") or "").strip()


def _resolve_agent_turn_id(
    resume_turn_id: str | None,
    turn_id: str | None,
    user_message: HumanMessage | None,
    adopted_messages: list[HumanMessage] | None,
) -> str:
    """当前轮次 ID：恢复轮 > 请求轮 > 用户消息 ID > 首条接管消息 ID。"""
    return (
        resume_turn_id
        or turn_id
        or str(user_message.id if user_message else (adopted_messages[0].id if adopted_messages else ""))
        or ""
    )
