"""subagent_task_event_service 残余分支：游标读取、发布校验与 writer 泵。"""

import asyncio
from types import SimpleNamespace

import pytest

from apps.agent_app.agent_service.run.subagent_task_event_service import (
    SubagentTaskEventService,
    SubagentTaskStreamWriter,
    _resolve_check,
)


class _Bus:
    def __init__(self) -> None:
        self.claimed: list[tuple[str, str]] = []
        self.released: list[tuple[str, str]] = []
        self.published: list[dict] = []
        self.latest_error: BaseException | None = None
        self.read_results: list[object] = []

    async def claim_run_owner(self, task_id, owner_token):
        self.claimed.append((task_id, owner_token))

    async def release_run_owner(self, task_id, owner_token):
        self.released.append((task_id, owner_token))

    async def latest_run_event_id(self, task_id):
        if self.latest_error is not None:
            raise self.latest_error
        return "9-9"

    async def publish(self, **kwargs):
        self.published.append(kwargs)

    async def read_run(self, task_id, cursor, *, block_ms, count):
        result = self.read_results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


@pytest.mark.asyncio
async def test_resolve_check_handles_none_sync_and_awaitable():
    assert await _resolve_check(None) is False
    assert await _resolve_check(lambda: 1) is True

    async def _async_true():
        return True

    assert await _resolve_check(_async_true) is True


@pytest.mark.asyncio
async def test_release_and_latest_event_id_fallbacks():
    bus = _Bus()
    service = SubagentTaskEventService(bus=bus)

    await service.release_stream("t1", "owner")
    assert bus.released == [("t1", "owner")]
    assert await service.latest_event_id("t1") == "9-9"

    bus.latest_error = RuntimeError("redis down")
    assert await service.latest_event_id("t1") is None


@pytest.mark.asyncio
async def test_publish_event_rejects_unknown_type_and_forwards_valid_one():
    bus = _Bus()
    service = SubagentTaskEventService(bus=bus)

    assert (
        await service.publish_event(
            task_id="t1",
            conversation_id="c1",
            user_id="u1",
            owner_token="owner",
            event={"event_type": "not_a_frame"},
        )
        is False
    )
    assert bus.published == []

    assert (
        await service.publish_event(
            task_id="t1",
            conversation_id="c1",
            user_id="u1",
            owner_token="owner",
            event={"event_type": "subagent_message_delta", "delta": "hi"},
        )
        is True
    )
    published = bus.published[0]
    assert published["run_id"] == "t1"
    assert published["conversation_id"] == "c1"
    assert published["user_id"] == "u1"
    assert published["event_type"] == "subagent_message_delta"
    assert published["event_id"].startswith("t1:subagent_message_delta:")
    assert published["payload"].startswith("event: subagent_message_delta")


@pytest.mark.asyncio
async def test_stream_stops_on_disconnect_and_retries_after_read_error(monkeypatch):
    bus = _Bus()
    bus.read_results = [RuntimeError("redis down"), []]
    service = SubagentTaskEventService(bus=bus)
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    async def disconnected():
        return True

    stream = service.stream(task_id="t1", is_disconnected=disconnected, is_terminal=lambda: True)
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
    assert sleeps == []


@pytest.mark.asyncio
async def test_stream_backs_off_when_read_raises_then_finishes_on_terminal(monkeypatch):
    bus = _Bus()
    bus.read_results = [RuntimeError("redis down"), [], []]
    service = SubagentTaskEventService(bus=bus)
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    events = []
    terminal_calls = {"count": 0}

    def terminal() -> bool:
        terminal_calls["count"] += 1
        return terminal_calls["count"] > 2

    async def collect():
        async for event in service.stream(task_id="t1", is_terminal=terminal):
            events.append(event)

    await collect()
    assert events == []
    assert sleeps == [0.5]


class _WriterService:
    def __init__(self, *, release_error: BaseException | None = None, publish_error: BaseException | None = None):
        self.release_error = release_error
        self.publish_error = publish_error
        self.published: list[dict] = []
        self.released: list[tuple[str, str]] = []

    async def claim_stream(self, task_id):
        return "owner-1"

    async def release_stream(self, task_id, owner_token):
        if self.release_error is not None:
            raise self.release_error
        self.released.append((task_id, owner_token))

    async def publish_event(self, **kwargs):
        if self.publish_error is not None:
            raise self.publish_error
        self.published.append(kwargs)


def _writer(service):
    return SubagentTaskStreamWriter(
        service,
        task_id="t1",
        conversation_id="c1",
        user_id="u1",
    )


@pytest.mark.asyncio
async def test_writer_drops_when_queue_full_and_reports_only_once():
    service = _WriterService()
    writer = _writer(service)
    writer._queue = asyncio.Queue(maxsize=1)
    writer._queue.put_nowait({"event_type": "subagent_message_delta"})

    writer({"event_type": "subagent_message_delta", "delta": "a"})
    writer({"event_type": "subagent_message_delta", "delta": "b"})

    assert writer._dropped is True
    assert writer._queue.qsize() == 1


@pytest.mark.asyncio
async def test_writer_aclose_without_claimed_owner_only_drains_pump():
    service = _WriterService()
    writer = _writer(service)
    writer._pump_task = asyncio.create_task(writer._pump())

    await writer.aclose()

    assert writer._pump_task is None
    assert service.released == []


@pytest.mark.asyncio
async def test_writer_aclose_swallows_release_error():
    service = _WriterService(release_error=RuntimeError("redis down"))
    writer = _writer(service)
    await writer.start()

    await writer.aclose()

    assert writer._owner_token is None


@pytest.mark.asyncio
async def test_writer_pump_swallows_publish_error():
    service = _WriterService(publish_error=RuntimeError("redis down"))
    writer = _writer(service)
    await writer.start()
    writer({"event_type": "subagent_message_delta", "delta": "hi"})

    await writer.aclose()

    assert service.published == []
    assert service.released == [("t1", "owner-1")]


def test_extract_event_rejects_non_dict_and_wraps_plain_frames():
    assert SubagentTaskStreamWriter._extract_event("payload") is None
    assert SubagentTaskStreamWriter._extract_event({"type": "subagent_tool", "event": "bad"}) is None
    assert SubagentTaskStreamWriter._extract_event(
        {"type": "subagent_tool", "event": {"event_type": "tool_started"}}
    ) == {"event_type": "tool_started"}
    assert SubagentTaskStreamWriter._extract_event({"event_type": "subagent_message_delta"}) == {
        "event_type": "subagent_message_delta"
    }
    assert SubagentTaskStreamWriter._extract_event({"delta": "no-type"}) is None
    assert SubagentTaskStreamWriter._extract_event(SimpleNamespace()) is None
