"""会话历史统一服务：游标、trail 事件映射与两个 source 的契约。"""

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent_app.agent_service.run.subagent_task_service import SubagentTaskRecord
from apps.agent_app.agent_service.session_history import (
    SessionHistoryCursorError,
    session_history_service,
)
from apps.agent_app.agent_service.session_history import sources as sources_module
from apps.agent_app.agent_service.session_history.cursor import decode_cursor, encode_cursor
from apps.agent_app.agent_service.session_history.service import SessionHistoryService
from apps.agent_app.agent_service.session_history.sources import (
    SessionHistoryNotFoundError,
    SessionHistoryWindow,
    SubagentSessionHistorySource,
)
from apps.agent_app.agent_service.session_history.subagent_events import build_subagent_turn_events


def _task(**overrides: Any) -> SubagentTaskRecord:
    meta: dict[str, Any] = {
        "agent_session_id": "session-1",
        "parent_tool_call_id": "call-1",
        "turn_index": 1,
        "description": "任务书",
        "subagent_type": "explore",
        "label": "标签",
    }
    meta.update(overrides.pop("meta", {}))
    values: dict[str, Any] = {
        "task_id": "task-1",
        "conversation_id": "conv-1",
        "user_id": "u1",
        "parent_run_id": "run-1",
        "owner_token": None,
        "status": "completed",
        "report": "最终报告",
        "result_meta": {},
        "meta": meta,
        "created_at": datetime(2026, 1, 1, 10, 0, 0),
        "updated_at": datetime(2026, 1, 1, 10, 5, 0),
        "started_at": datetime(2026, 1, 1, 10, 0, 1),
        "finished_at": datetime(2026, 1, 1, 10, 5, 0),
        "notified_at": None,
        "lease_expire_time": None,
    }
    values.update(overrides)
    return SubagentTaskRecord(**values)


def test_cursor_round_trip_and_validation() -> None:
    cursor = encode_cursor(12)
    assert decode_cursor(cursor) == 12
    assert decode_cursor(None) is None
    assert decode_cursor("") is None
    with pytest.raises(SessionHistoryCursorError):
        decode_cursor("not-a-cursor")
    with pytest.raises(SessionHistoryCursorError):
        decode_cursor("-1")


def test_subagent_turn_events_maps_trail_to_main_event_schema() -> None:
    task = _task(
        result_meta={
            "subagent_trail": [
                {"kind": "message", "id": "m1", "content": "", "thinking": "思考一"},
                {
                    "kind": "tool",
                    "id": "t1",
                    "tool_name": "file_read",
                    "args": {"path": "a"},
                    "status": "completed",
                    "result": "ok",
                    "started_at_ms": 1,
                    "ended_at_ms": 2,
                },
                {
                    "kind": "compaction",
                    "id": "c1",
                    "timestamp": "2026-01-01 10:02:00",
                    "estimated_tokens_before": 100,
                    "estimated_tokens_after": 50,
                    "compressed_messages": 3,
                },
                {"kind": "message", "id": "m2", "content": "最终回答"},
            ]
        }
    )

    events = build_subagent_turn_events(task)

    assert [event["event_type"] for event in events] == [
        "user_message",
        "assistant_message",
        "reasoning",
        "assistant_message",
        "tool_result",
        "context_compression",
        "assistant_message",
    ]
    assert events[1]["payload"]["id"] == "call-1-process"
    assert events[-1]["payload"]["content"] == "最终回答"
    tool_result = next(event for event in events if event["event_type"] == "tool_result")
    assert tool_result["payload"]["status"] == "completed"
    assert tool_result["payload"]["started_at_ms"] == 1


def test_subagent_turn_events_finalizes_unfinished_tool_and_falls_back_to_report() -> None:
    task = _task(
        status="cancelled",
        result_meta={
            "subagent_trail": [
                {"kind": "message", "id": "m1", "content": "压缩前文本"},
                {"kind": "compaction", "id": "c1"},
                {
                    "kind": "tool",
                    "id": "t1",
                    "tool_name": "file_read",
                    "args": {},
                    "status": "running",
                    "result": "",
                },
            ]
        },
    )

    events = build_subagent_turn_events(task)

    tool_result = next(event for event in events if event["event_type"] == "tool_result")
    assert tool_result["payload"]["status"] == "cancelled"
    assert tool_result["payload"]["content"] == "任务已停止，工具未执行完成。"
    assert events[-1]["event_type"] == "assistant_message"
    assert events[-1]["payload"]["content"] == "最终报告"


def test_subagent_turn_events_running_task_does_not_use_report_fallback() -> None:
    task = _task(
        status="running",
        report="",
        finished_at=None,
        result_meta={"subagent_trail": [{"kind": "message", "id": "m1", "content": "部分输出"}]},
    )

    events = build_subagent_turn_events(task)

    assert events[-1]["event_type"] == "assistant_message"
    assert events[-1]["payload"]["content"] == "部分输出"
    assert all(event["event_type"] != "turn_error" for event in events)


class _FakeSource:
    def __init__(self, window: SessionHistoryWindow) -> None:
        self.window = window
        self.calls: list[dict[str, Any]] = []

    async def load_window(self, **kwargs: Any) -> SessionHistoryWindow:
        self.calls.append(kwargs)
        return self.window


def _window(*, has_more: bool = True, next_before: int | None = 7) -> SessionHistoryWindow:
    return SessionHistoryWindow(
        session={"session_id": "s1"},
        history_events=[],
        turns=[],
        has_more_turns=has_more,
        next_before=next_before,
        turn_offset=2,
        token_usage={"used": 1},
        active_run=None,
    )


@pytest.mark.asyncio
async def test_service_encodes_cursor_and_delegates_to_kind_source() -> None:
    main_source = _FakeSource(_window())
    subagent_source = _FakeSource(_window())
    service = SessionHistoryService(main_source=main_source, subagent_source=subagent_source)

    first = await service.get_page(
        kind="main",
        conversation_id="conv-1",
        session_id="conv-1",
        user_id="u1",
    )

    assert main_source.calls[0]["before"] is None
    assert first["has_more_turns"] is True
    assert first["turn_offset"] == 2
    assert first["next_cursor"] is not None
    assert decode_cursor(first["next_cursor"]) == 7

    await service.get_page(
        kind="main",
        conversation_id="conv-1",
        session_id="conv-1",
        user_id="u1",
        cursor=first["next_cursor"],
    )
    assert main_source.calls[1]["before"] == 7
    assert subagent_source.calls == []

    result = await service.get_page(
        kind="subagent",
        conversation_id="conv-1",
        session_id="session-1",
        user_id="u1",
    )
    assert subagent_source.calls[0]["session_id"] == "session-1"
    assert result["next_cursor"] is not None


@pytest.mark.asyncio
async def test_main_source_returns_timeline_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_get_detail(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "title": "会话标题",
            "history_events": [
                {"sequence_no": 1, "turn_id": "t1", "event_type": "user_message", "payload": {}},
                {
                    "sequence_no": 2,
                    "turn_id": "t1",
                    "event_type": "assistant_message",
                    "payload": {"tool_calls": [{"id": "tool-1"}]},
                },
            ],
            "has_more_turns": True,
            "earliest_turn_sequence": 1,
            "turn_offset": 3,
            "token_usage": {"used": 1, "total": 10, "breakdown": [{"content": "x" * 100}]},
            "active_run": {"run_id": "run-1"},
        }

    monkeypatch.setattr(sources_module.conversation, "get_detail", fake_get_detail)
    source = sources_module.MainConversationHistorySource()
    window = await source.load_window(
        conversation_id="conv-1",
        session_id="conv-1",
        user_id="u1",
        before=None,
        limit=5,
    )

    assert window.session["title"] == "会话标题"
    assert window.session["readonly"] is False
    assert window.session["turn_count"] is None
    assert window.turns == []
    assert window.has_more_turns is True
    assert window.next_before == 1
    assert window.turn_offset == 3
    assert window.active_run == {"run_id": "run-1"}
    assert window.token_usage == {"used": 1, "total": 10}


@pytest.mark.asyncio
async def test_subagent_source_pages_by_session_and_turn_index(monkeypatch: pytest.MonkeyPatch) -> None:
    tasks = [
        _task(
            task_id=f"task-{index}",
            meta={
                "agent_session_id": "session-1",
                "parent_tool_call_id": f"call-{index}",
                "turn_index": index,
                "description": f"任务{index}",
                "label": "标签",
            },
            report=f"报告{index}",
        )
        for index in range(1, 8)
    ]
    by_id = {task.task_id: task for task in tasks}

    async def fake_list_tasks(*_args: Any, **_kwargs: Any) -> list[SubagentTaskRecord]:
        return tasks

    async def fake_get_task(task_id: str, **_kwargs: Any) -> SubagentTaskRecord | None:
        return by_id.get(task_id)

    async def fake_session_state(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(status="open", closed_at=None)

    monkeypatch.setattr(sources_module.subagent_task_service, "list_tasks", fake_list_tasks)
    monkeypatch.setattr(sources_module.subagent_task_service, "get_task", fake_get_task)
    monkeypatch.setattr(sources_module.subagent_task_service, "get_session_state", fake_session_state)
    source = SubagentSessionHistorySource()

    first = await source.load_window(
        conversation_id="conv-1",
        session_id="session-1",
        user_id="u1",
        before=None,
        limit=5,
    )

    assert [item["task"]["task_id"] for item in first.turns] == [
        "task-3",
        "task-4",
        "task-5",
        "task-6",
        "task-7",
    ]
    assert first.has_more_turns is True
    assert first.next_before == 3
    assert first.turn_offset == 2
    assert first.session["turn_count"] == 7
    assert first.session["latest_task_id"] == "task-7"
    assert first.session["readonly"] is True

    older = await source.load_window(
        conversation_id="conv-1",
        session_id="session-1",
        user_id="u1",
        before=first.next_before,
        limit=5,
    )

    assert [item["task"]["task_id"] for item in older.turns] == ["task-1", "task-2"]
    assert older.has_more_turns is False
    assert older.next_before is None
    assert older.turn_offset == 0


@pytest.mark.asyncio
async def test_subagent_source_rejects_unknown_session(monkeypatch: pytest.MonkeyPatch) -> None:
    async def empty(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    async def no_state(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(sources_module.subagent_task_service, "list_tasks", empty)
    monkeypatch.setattr(sources_module.subagent_task_service, "get_session_state", no_state)
    source = SubagentSessionHistorySource()

    with pytest.raises(SessionHistoryNotFoundError):
        await source.load_window(
            conversation_id="conv-1",
            session_id="missing",
            user_id="u1",
            before=None,
            limit=5,
        )


def test_singleton_uses_one_shared_service() -> None:
    assert isinstance(session_history_service, SessionHistoryService)
    assert session_history_service._sources.keys() == {"main", "subagent"}


_PARITY_FIXTURE = (
    Path(__file__).resolve().parents[5] / "web-vue/src/views/chat-data/utils/__tests__/subagentTrailParity.json"
)
requires_parity_fixture = pytest.mark.skipif(
    not _PARITY_FIXTURE.exists(),
    reason="内网分仓 CI 无前端源码（web-vue/ 不在 checkout 内），跳过前后端 trail 对拍",
)


def _parse_datetime(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _normalize_parity(value: Any, ignored_fields: set[str]) -> Any:
    if isinstance(value, dict):
        return {
            key: _normalize_parity(item, ignored_fields)
            for key, item in value.items()
            if item is not None and key not in ignored_fields
        }
    if isinstance(value, list):
        return [_normalize_parity(item, ignored_fields) for item in value]
    return value


@requires_parity_fixture
def test_subagent_trail_projection_shares_parity_fixture_with_frontend() -> None:
    fixture = json.loads(_PARITY_FIXTURE.read_text(encoding="utf-8"))
    task = fixture["task"]
    record = SubagentTaskRecord(
        task_id=task["task_id"],
        conversation_id=task["conversation_id"],
        user_id=fixture["user_id"],
        parent_run_id=task["parent_run_id"],
        owner_token=None,
        status=task["status"],
        report=task.get("report", ""),
        result_meta={"subagent_trail": fixture["trail"]},
        meta=fixture["meta"],
        created_at=datetime.fromisoformat(task["created_at"]),
        updated_at=_parse_datetime(task["updated_at"]),
        started_at=_parse_datetime(task["started_at"]),
        finished_at=_parse_datetime(task["finished_at"]),
        notified_at=_parse_datetime(task["notified_at"]),
        lease_expire_time=None,
    )

    events = build_subagent_turn_events(record)

    # ignored_payload_fields 覆盖实时流专用字段与 display_name 等已知差异，只比较共享的历史事件契约。
    assert _normalize_parity(events, set(fixture["ignored_payload_fields"])) == fixture["expected_events"]
