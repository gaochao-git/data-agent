"""把子智能体 trail 投影成主对话同构的 history_events。

事件结构沿用主对话：``{sequence_no, turn_id, event_type, payload}``。
过程事件（思考、工具、压缩）与主对话一样随历史窗口一起返回，前端点击
「工作过程」即可展开，不需要再发一次请求。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from apps.agent_app.agent_core.contracts.subagent_task import TERMINAL_TASK_STATUSES
from apps.agent_app.agent_service.run.subagent_task_service import SubagentTaskRecord

_TURN_SEQUENCE_STRIDE = 1_000_000
_STOPPED_TOOL_RESULT = "任务已停止，工具未执行完成。"


def build_subagent_turn_events(task: SubagentTaskRecord) -> list[dict[str, Any]]:
    """返回完整历史事件（与主对话 history_events 同构）。"""
    prefix = task.parent_tool_call_id or task.task_id
    trail = _trail_items(task)
    terminal = task.status in TERMINAL_TASK_STATUSES
    final_index = _final_message_index(trail)
    has_fallback_report = final_index is None and terminal and bool(task.report.strip())
    needs_assistant = bool(trail) or bool(task.error.strip()) or final_index is not None or has_fallback_report

    events: list[dict[str, Any]] = []
    sequence = max(task.turn_index, 1) * _TURN_SEQUENCE_STRIDE

    def add(event_type: str, payload: dict[str, Any]) -> None:
        nonlocal sequence
        sequence += 1
        events.append(
            {
                "sequence_no": sequence,
                "turn_id": task.task_id,
                "event_type": event_type,
                "payload": payload,
            }
        )

    description = task.description.strip()
    if description:
        add(
            "user_message",
            {
                "id": f"{prefix}-task",
                "role": "user",
                "content": description,
                "timestamp": _timestamp(task.started_at or task.created_at),
                "reasoning_turn_id": task.task_id,
            },
        )
    if needs_assistant:
        add(
            "assistant_message",
            {
                "id": f"{prefix}-process",
                "role": "assistant",
                "content": "",
                "timestamp": _timestamp(task.finished_at or task.updated_at),
            },
        )

    for item in trail:
        _append_trail_item(add, item, task.task_id, terminal=terminal)

    if has_fallback_report:
        add(
            "assistant_message",
            {
                "id": f"{prefix}-report",
                "role": "assistant",
                "content": task.report.strip(),
                "timestamp": _timestamp(task.finished_at or task.updated_at),
            },
        )
    error = task.error.strip()
    if error:
        add("turn_error", {"id": f"{prefix}-error", "error": error})
    return events


def _append_trail_item(add: Any, item: dict[str, Any], turn_id: str, *, terminal: bool) -> None:
    kind = str(item.get("kind") or "")
    if kind == "compaction":
        _add_compaction(add, item, turn_id)
    elif kind == "message":
        _add_message(add, item, turn_id)
    elif kind == "tool":
        _add_tool(add, item, terminal=terminal)


def _trail_items(task: SubagentTaskRecord) -> list[dict[str, Any]]:
    raw = task.result_meta.get("subagent_trail")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _final_message_index(trail: list[dict[str, Any]]) -> int | None:
    """最后一轮助手回答：取最后一次压缩之后的最后一条文本消息。"""
    start = 0
    for index, item in enumerate(trail):
        if item.get("kind") == "compaction":
            start = index + 1
    for index in range(len(trail) - 1, start - 1, -1):
        item = trail[index]
        if item.get("kind") == "message" and str(item.get("content") or "").strip():
            return index
    return None


def _add_message(add: Any, item: dict[str, Any], turn_id: str) -> None:
    item_id = str(item.get("id") or "")
    if not item_id:
        return
    thinking = str(item.get("thinking") or "").strip()
    if thinking:
        add(
            "reasoning",
            {
                "id": f"{item_id}-thinking",
                "content": thinking,
                "tool_call_count": 0,
                "reasoning_turn_id": turn_id,
            },
        )
    content = str(item.get("content") or "")
    if content.strip():
        add("assistant_message", {"id": item_id, "role": "assistant", "content": content})


def _add_compaction(add: Any, item: dict[str, Any], turn_id: str) -> None:
    item_id = str(item.get("id") or "")
    if not item_id:
        return
    add(
        "context_compression",
        {
            "id": item_id,
            "turn_id": turn_id,
            "compressing": item.get("compressing") is True,
            "anchor_message_id": item.get("anchor_message_id"),
            "timestamp": item.get("timestamp"),
            "estimated_tokens_before": item.get("estimated_tokens_before"),
            "estimated_tokens_after": item.get("estimated_tokens_after"),
            "estimated_cleared_tokens": item.get("estimated_cleared_tokens"),
            "compressed_messages": item.get("compressed_messages"),
        },
    )


def _add_tool(add: Any, item: dict[str, Any], *, terminal: bool) -> None:
    item_id = str(item.get("id") or "")
    if not item_id:
        return
    tool_name = str(item.get("tool_name") or "tool_call")
    args = _tool_args(item)
    status = _tool_status(str(item.get("status") or ""), terminal)
    result = _tool_result(str(item.get("result") or ""), status, terminal)
    add(
        "assistant_message",
        {
            "id": f"{item_id}-call",
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": item_id,
                    "name": tool_name,
                    "args": args,
                    "display_name": str(item.get("display_name") or ""),
                    "content_lines": _optional_int(item.get("contentLines") or item.get("content_lines")),
                    "removed_lines": _optional_int(item.get("removedLines") or item.get("removed_lines")),
                }
            ],
        },
    )
    payload: dict[str, Any] = {
        "id": item_id,
        "role": "tool",
        "content": result,
        "tool_call_id": item_id,
        "tool_name": tool_name,
        "display_name": str(item.get("display_name") or ""),
        "status": status,
    }
    payload.update(_timing_fields(item))
    add("tool_result", payload)


def _tool_args(item: dict[str, Any]) -> dict[str, Any]:
    args = item.get("args")
    return args if isinstance(args, dict) else {}


def _tool_status(raw_status: str, terminal: bool) -> str:
    if raw_status in {"running", "generating"}:
        return "cancelled" if terminal else "running"
    if raw_status in {"error", "cancelled"}:
        return raw_status
    return "completed"


def _tool_result(result: str, status: str, terminal: bool) -> str:
    if terminal and status == "cancelled" and not result:
        return _STOPPED_TOOL_RESULT
    return result


def _timing_fields(item: dict[str, Any]) -> dict[str, int]:
    fields: dict[str, int] = {}
    started = _optional_int(item.get("started_at_ms"))
    ended = _optional_int(item.get("ended_at_ms"))
    if started is not None:
        fields["started_at_ms"] = started
    if ended is not None:
        fields["ended_at_ms"] = ended
    return fields


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _timestamp(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
