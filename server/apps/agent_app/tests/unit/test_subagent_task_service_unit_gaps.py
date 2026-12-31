"""subagent_task_service 纯逻辑与推送分支：记录视图、取消来源、本地任务与事件降级。"""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from apps.agent_app.agent_core.contracts.subagent_task import CANCEL_ORIGIN_AGENT, CANCEL_ORIGIN_USER
from apps.agent_app.agent_service.run import subagent_task_service as service_module
from apps.agent_app.agent_service.run.agent_inbox_service import AgentRunLeaseLostError
from apps.agent_app.agent_service.run.subagent_task_service import (
    SubagentTaskRecord,
    SubagentTaskService,
    _decode_task_content,
    _encode_task_content,
    _expired_status_and_report,
    _is_session_schema_missing,
    _parse_datetime,
    _resolve_cancel_origin,
    _session_state,
    notification_message_id,
)


def _row(**overrides):
    now = datetime.now()
    values = {
        "message_id": "task-1",
        "conversation_id": "conv-1",
        "user_id": "u1",
        "run_id": "run-1",
        "owner_token": "owner-1",
        "record_status": "completed",
        "record_content": "正文",
        "record_meta": "{}",
        "create_time": now,
        "update_time": now,
        "claimed_time": now,
        "consumed_time": None,
        "lease_expire_time": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _record(**overrides):
    values = {
        "task_id": "task-1",
        "conversation_id": "conv-1",
        "user_id": "u1",
        "parent_run_id": "run-1",
        "owner_token": "owner-1",
        "status": "completed",
        "report": "正文",
        "result_meta": {},
        "meta": {},
        "created_at": datetime.now(),
        "updated_at": None,
        "started_at": None,
        "finished_at": None,
        "notified_at": None,
        "lease_expire_time": None,
    }
    values.update(overrides)
    return SubagentTaskRecord(**values)


def _service(**overrides):
    service = SubagentTaskService(dao=overrides.pop("dao", None) or SimpleNamespace())
    service.__dict__.update(overrides)
    return service


def test_record_view_properties_and_legacy_result_meta():
    row = _row(record_meta=json.dumps({"result_meta": {"trail_items": 2}, "timeout_seconds": "bad", "depth": "bad"}))
    record = SubagentTaskRecord.from_row(row)

    assert record.result_meta == {"trail_items": 2}
    assert record.timeout_seconds == 1
    assert record.depth == 1
    assert record.label == ""
    assert record.error == ""
    assert record.subagent_type == ""
    assert record.parent_task_id == ""
    assert record.root_task_id == record.task_id


def test_record_from_row_reads_envelope_result_meta():
    content = _encode_task_content("正文", {"trail_items": 3})
    record = SubagentTaskRecord.from_row(_row(record_content=content))

    assert record.report == "正文"
    assert record.result_meta == {"trail_items": 3}


def test_record_from_row_without_content_skips_report_and_keeps_meta_result():
    row = _row(record_content="ignored", record_meta=json.dumps({"result_meta": {"ok": True}}))
    record = SubagentTaskRecord.from_row(row, include_content=False)

    assert record.report == ""
    assert record.result_meta == {"ok": True}


def test_progress_normalizes_terminal_and_non_dict_shapes():
    terminal = _record(
        status="completed",
        meta={"progress": {"phase": "running", "running_tools": 2, "compressing": True}},
    )
    non_dict = _record(meta={"progress": "bad"})

    assert terminal.progress == {"phase": "completed", "running_tools": 0}
    assert non_dict.progress == {}


def test_as_dict_includes_report_only_when_requested():
    record = _record(meta={"pending_interrupt": {"kind": "approval"}}, result_meta={"report_path": "/tmp/r.md"})

    compact = record.as_dict(include_report=False)
    full = record.as_dict()

    assert "report" not in compact
    assert full["report"] == "正文"
    assert full["report_path"] == "/tmp/r.md"
    assert full["pending_interrupt"] == {"kind": "approval"}
    assert full["status_label"] == "已完成"


def test_as_dict_history_view_strips_process_and_usage_diagnostics():
    trail = [
        {"kind": "message", "id": "m1", "content": "过程", "thinking": "分析"},
        {"kind": "tool", "id": "t1", "tool_name": "file_read", "args": {}, "status": "completed"},
    ]
    record = _record(
        result_meta={
            "subagent_trail": trail,
            "subagent_context_usage": {
                "used_tokens": 10,
                "token_usage_detail": {"used": 10, "breakdown": [{"tokens": 10}]},
            },
            "subagent_token_usage_detail": {
                "used": 10,
                "context_window": 100,
                "breakdown": [{"tokens": 10}],
                "llm_calls": [{"model": "m"}],
            },
            "subagent_token_usage": {"input_tokens": 3},
        }
    )

    full = record.as_dict()
    history = record.as_dict(history=True)
    meta = history["result_meta"]

    assert full["result_meta"]["subagent_trail"] == trail
    assert "subagent_trail" not in meta
    assert meta["trail_available"] is True
    assert meta["trail_items"] == 2
    assert meta["trail_tool_count"] == 1
    assert meta["trail_thinking_count"] == 1
    assert meta["subagent_context_usage"] == {"used_tokens": 10}
    assert meta["subagent_token_usage_detail"] == {"used": 10, "context_window": 100}
    assert meta["subagent_token_usage"] == {"input_tokens": 3}

    empty = _record(result_meta={"tool_status": "success"}).as_dict(history=True)["result_meta"]
    assert empty["trail_available"] is False
    assert empty["trail_items"] == 0
    assert empty["trail_tool_count"] == 0
    assert empty["trail_thinking_count"] == 0

    legacy = _record(
        result_meta={
            "subagent_context_usage": {
                "used_tokens": 20,
                "token_usage_detail": {"used": 20, "breakdown": [{"tokens": 20}]},
            },
        }
    ).as_dict(history=True)["result_meta"]
    assert legacy["subagent_context_usage"] == {"used_tokens": 20}
    assert legacy["subagent_token_usage_detail"] == {"used": 20}


def test_usage_detail_keeps_breakdown_and_drops_duplicate_legacy_copy():
    record = _record(
        result_meta={
            "subagent_context_usage": {
                "used_tokens": 10,
                "token_usage_detail": {"used": 10, "breakdown": [{"tokens": 1}]},
            },
            "subagent_token_usage_detail": {
                "used": 10,
                "breakdown": [{"tokens": 10}],
                "llm_calls": [{"model": "m"}],
            },
        }
    )

    assert record.usage_detail() == {
        "subagent_context_usage": {"used_tokens": 10},
        "subagent_token_usage_detail": {"used": 10, "breakdown": [{"tokens": 10}]},
    }

    legacy = _record(
        result_meta={
            "subagent_context_usage": {
                "used_tokens": 20,
                "token_usage_detail": {"used": 20, "breakdown": []},
            },
        }
    )
    assert legacy.usage_detail()["subagent_token_usage_detail"] == {"used": 20, "breakdown": []}
    assert _record(result_meta={}).usage_detail() == {
        "subagent_context_usage": {},
        "subagent_token_usage_detail": {},
    }


def test_trail_payload_returns_persisted_snapshot_only_when_present():
    trail = [{"kind": "message", "id": "m1", "content": "历史过程"}]
    record = _record(
        result_meta={
            "subagent_trail": trail,
            "subagent_compactions": [{"id": "c1"}],
        }
    )
    empty = _record(result_meta={"subagent_trail": []})

    assert record.trail_payload() == {
        "available": True,
        "trail": trail,
        "compactions": [{"id": "c1"}],
    }
    assert empty.trail_payload() == {"available": False}
    assert _record(result_meta={"subagent_trail": "bad"}).trail_payload() == {"available": False}


def test_datetime_parse_and_session_state():
    assert _parse_datetime(None) is None
    assert _parse_datetime("bad") is None
    assert _parse_datetime("2026-01-01T00:00:00") == datetime(2026, 1, 1)

    state = _session_state(SimpleNamespace(session_id="s1", session_status="", closed_time=None))
    assert state.session_id == "s1"
    assert state.status == "open"


def test_encode_decode_task_content_roundtrip_and_fallbacks():
    assert _encode_task_content("正文", None) == "正文"
    assert _decode_task_content("not-json") == ("not-json", {})
    assert _decode_task_content("{bad") == ("{bad", {})
    assert _decode_task_content('{"other": 1}') == ('{"other": 1}', {})

    encoded = _encode_task_content("正文", {"a": 1})
    assert _decode_task_content(encoded) == ("正文", {"a": 1})


def test_resolve_cancel_origin_keeps_user_priority():
    assert _resolve_cancel_origin({}, CANCEL_ORIGIN_USER) == CANCEL_ORIGIN_USER
    assert _resolve_cancel_origin({"cancel_origin": CANCEL_ORIGIN_USER}, CANCEL_ORIGIN_AGENT) == CANCEL_ORIGIN_USER
    assert _resolve_cancel_origin({}, CANCEL_ORIGIN_AGENT) == CANCEL_ORIGIN_AGENT
    assert _resolve_cancel_origin({"cancel_origin": "agent"}, CANCEL_ORIGIN_USER) == CANCEL_ORIGIN_USER
    assert _resolve_cancel_origin({"cancel_origin": "auto"}, "manual") == "auto"


def test_session_schema_missing_detects_mysql_codes_and_messages():
    coded = RuntimeError("boom")
    coded.orig = SimpleNamespace(args=(1054,))
    assert _is_session_schema_missing(coded) is True

    assert _is_session_schema_missing(RuntimeError("no such table: session")) is True
    assert _is_session_schema_missing(RuntimeError("connection reset")) is False


def test_notification_message_id_is_stable():
    assert notification_message_id("task-1") == notification_message_id("task-1")
    assert notification_message_id("task-1") != notification_message_id("task-2")


def test_expired_status_and_report_covers_all_statuses():
    assert _expired_status_and_report("cancelling")[0] == "cancelled"
    assert _expired_status_and_report("pending")[0] == "lost"
    lost, report = _expired_status_and_report("running")
    assert lost == "lost"
    assert "租约过期" in report


def test_recovery_runner_registration_and_lookup():
    service = _service()
    default = object()
    per_task = object()

    service.register_recovery_runner(default)
    service.register_recovery_runner(per_task, task_id="task-1")
    assert service._recovery_runner_for("task-1") is per_task
    assert service._recovery_runner_for("task-2") is default

    service.register_recovery_runner(None, task_id="task-1")
    assert service._recovery_runner_for("task-1") is default

    service.register_recovery_runner(None)
    assert service._recovery_runner is None
    assert service._task_recovery_runners == {}


@pytest.mark.asyncio
async def test_local_task_registry_tracks_completion_and_cancellation():
    service = _service()

    async def run():
        return None

    task = asyncio.create_task(run())
    service.register_local_task("task-1", task)
    assert service.has_local_task("task-1") is True
    assert service.cancel_local_task("task-1") is True
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)
    assert service.has_local_task("task-1") is False

    stuck = asyncio.create_task(run())
    service.register_local_task("task-2", stuck)
    await service.shutdown_local_tasks()
    assert service._local_tasks == {}
    assert service.cancel_local_task("missing") is False
    assert service.has_local_task("missing") is False


@pytest.mark.asyncio
async def test_local_task_callback_keeps_newer_task_for_same_id():
    service = _service()
    release = asyncio.Event()

    async def quick():
        return None

    async def slow():
        await release.wait()

    first = asyncio.create_task(quick())
    service.register_local_task("task-1", first)
    second = asyncio.create_task(slow())
    service.register_local_task("task-1", second)

    await asyncio.gather(first, return_exceptions=True)
    await asyncio.sleep(0)
    assert service._local_tasks["task-1"] is second
    release.set()
    await asyncio.gather(second, return_exceptions=True)


def test_snapshot_runtime_copies_state_and_context():
    service = _service()
    runtime = SimpleNamespace(state={"conversation_id": "c1"}, context={"user_id": "u1"}, tool_call_id="call")

    snapshot = service.snapshot_runtime(runtime)

    assert snapshot.state == {"conversation_id": "c1"}
    assert snapshot.context == {"user_id": "u1"}
    assert snapshot.tool_call_id == "call"
    assert service.snapshot_runtime(SimpleNamespace()).state == {}


class _Events:
    def __init__(self, *, error: BaseException | None = None):
        self.error = error
        self.calls: list[dict] = []

    async def append(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error


@pytest.mark.asyncio
async def test_append_task_event_maps_outcomes():
    ok = _service(_event_service=_Events())
    task = _record()
    assert await ok._append_task_event(task, "run-1", "owner-1") == "ok"

    lost = _service(_event_service=_Events(error=AgentRunLeaseLostError("lost")))
    assert await lost._append_task_event(task, "run-1", "owner-1") == "lease_lost"

    failed = _service(_event_service=_Events(error=RuntimeError("redis down")))
    assert await failed._append_task_event(task, "run-1", "owner-1") == "failed"


@pytest.mark.asyncio
async def test_publish_task_update_short_circuits_during_degrade_window():
    events = _Events()
    service = _service(_event_service=events)
    task = _record()
    service._push_degraded_until[task.task_id] = float("inf")

    await service.publish_task_update(task)

    assert events.calls == []


@pytest.mark.asyncio
async def test_publish_task_update_parent_ok_clears_degrade():
    events = _Events()
    service = _service(_event_service=events)
    task = _record(meta={"parent_owner_token": "parent-owner"})
    service._push_degraded_until[task.task_id] = 0.0

    await service.publish_task_update(task)

    assert len(events.calls) == 1
    assert task.task_id not in service._push_degraded_until


@pytest.mark.asyncio
async def test_publish_task_update_parent_lease_lost_marks_stale_then_degrades(monkeypatch):
    events = _Events(error=AgentRunLeaseLostError("lost"))
    service = _service(_event_service=events)
    task = _record(meta={"parent_owner_token": "parent-owner"})

    async def no_active(_task):
        return None

    monkeypatch.setattr(service, "_load_active_run_target", no_active)
    await service.publish_task_update(task)

    assert service._stale_parent_push_tokens[task.task_id] == "parent-owner"
    assert task.task_id in service._push_degraded_until


@pytest.mark.asyncio
async def test_publish_task_update_degrades_when_active_matches_parent(monkeypatch):
    events = _Events()
    service = _service(_event_service=events)
    task = _record(meta={"parent_owner_token": "owner-1"})
    service._stale_parent_push_tokens[task.task_id] = "owner-1"

    async def same_active(_task):
        return task.parent_run_id, "owner-1"

    monkeypatch.setattr(service, "_load_active_run_target", same_active)
    await service.publish_task_update(task)

    assert events.calls == []
    assert task.task_id in service._push_degraded_until


@pytest.mark.asyncio
async def test_publish_task_update_uses_other_active_run_and_handles_failure(monkeypatch):
    events = _Events()
    service = _service(_event_service=events)
    task = _record(meta={"parent_owner_token": ""})

    async def other_active(_task):
        return "run-2", "owner-2"

    monkeypatch.setattr(service, "_load_active_run_target", other_active)
    await service.publish_task_update(task)
    assert len(events.calls) == 1
    assert task.task_id not in service._push_degraded_until

    failing = _service(_event_service=_Events(error=RuntimeError("redis down")))
    failing._load_active_run_target = other_active
    await failing.publish_task_update(task)
    assert task.task_id in failing._push_degraded_until


@pytest.mark.asyncio
async def test_publish_task_update_parent_lease_lost_then_other_run_succeeds(monkeypatch):
    class _LeaseLostExceptOther(_Events):
        async def append(self, **kwargs):
            if kwargs["owner_token"] == "parent-owner":
                raise AgentRunLeaseLostError("lost")
            self.calls.append(kwargs)

    events = _LeaseLostExceptOther()
    service = _service(_event_service=events)
    task = _record(meta={"parent_owner_token": "parent-owner"})

    async def other_active(_task):
        return "run-2", "owner-2"

    monkeypatch.setattr(service, "_load_active_run_target", other_active)
    await service.publish_task_update(task)

    assert events.calls[0]["owner_token"] == "owner-2"
    assert task.task_id not in service._push_degraded_until


@pytest.mark.asyncio
async def test_publish_task_update_parent_failed_then_other_run_succeeds(monkeypatch):
    class _FailsParent(_Events):
        async def append(self, **kwargs):
            if kwargs["owner_token"] == "parent-owner":
                raise RuntimeError("redis down")
            self.calls.append(kwargs)

    events = _FailsParent()
    service = _service(_event_service=events)
    task = _record(meta={"parent_owner_token": "parent-owner"})

    async def other_active(_task):
        return "run-2", "owner-2"

    monkeypatch.setattr(service, "_load_active_run_target", other_active)
    await service.publish_task_update(task)

    assert events.calls[0]["owner_token"] == "owner-2"
    assert task.task_id not in service._push_degraded_until


@pytest.mark.asyncio
async def test_load_active_run_target_handles_errors_and_missing_tokens(monkeypatch):
    service = _service()

    @asynccontextmanager
    async def fake_session():
        yield object()

    monkeypatch.setattr(service_module, "get_session", fake_session)

    async def raising(*_args, **_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(service_module.agent_inbox_dao, "get_active_run_snapshot", raising)
    assert await service._load_active_run_target(_record()) is None

    async def empty(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service_module.agent_inbox_dao, "get_active_run_snapshot", empty)
    assert await service._load_active_run_target(_record()) is None

    async def tokenless(*_args, **_kwargs):
        return SimpleNamespace(run_id="run-1", owner_token="")

    monkeypatch.setattr(service_module.agent_inbox_dao, "get_active_run_snapshot", tokenless)
    assert await service._load_active_run_target(_record()) is None

    async def active(*_args, **_kwargs):
        return SimpleNamespace(run_id="run-1", owner_token="owner-1")

    monkeypatch.setattr(service_module.agent_inbox_dao, "get_active_run_snapshot", active)
    assert await service._load_active_run_target(_record()) == ("run-1", "owner-1")


@pytest.mark.asyncio
async def test_dispatch_best_effort_ignores_missing_event_and_errors():
    service = _service(_notification_service=SimpleNamespace())
    await service._dispatch_event_best_effort(None)

    class _Failing:
        async def dispatch_event(self, _event_id):
            raise RuntimeError("redis down")

    failing = _service(_notification_service=_Failing())
    await failing._dispatch_event_best_effort("event-1")


@pytest.mark.asyncio
async def test_notify_user_message_skips_empty_content():
    service = _service()
    assert await service.notify_user_message(_record(), "  ") is None


def test_event_meta_and_operator_name_fallbacks():
    service = _service()
    task = _record(meta={"operator_name": "", "cancel_origin": "user"})

    meta = service._event_meta(task)

    assert meta["cancel_origin"] == "user"
    assert service._operator_name(task) == "u1"
    assert service._operator_name(_record(user_id="")) == "系统"


def test_lease_timing_helpers_are_monotonic():
    started = datetime.now()
    task = _record(finished_at=started)
    assert task.finished_at == started
    assert task.lease_expire_time is None
    assert _row(lease_expire_time=started + timedelta(seconds=1)).lease_expire_time == started + timedelta(seconds=1)
