"""subagents 后台/同步执行、恢复与工具路由的残余分支补测。"""

import asyncio
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.types import Command
from pydantic import ValidationError

from apps.agent_app.agent_core.contracts.subagent_task import (
    SubagentTaskCapacityError,
)
from apps.agent_app.agent_core.mcp.access import MCPAccessView
from apps.agent_app.agent_core.middleware import subagents as sm
from apps.agent_app.agent_core.middleware.subagent_stream import SubagentSuspended
from apps.agent_app.agent_core.middleware.subagents import (
    SubagentRecoveryRejected,
    SubagentSpec,
    _BackgroundRunnableCache,
    _TaskExecution,
)


def _spec(name="explore", **overrides):
    values = {
        "name": name,
        "description": "分析子智能体",
        "system_prompt": "你是分析子智能体",
        "tools": [],
        "model": object(),
    }
    values.update(overrides)
    return SubagentSpec(**values)


def _record(**overrides):
    values = {
        "task_id": "task-1",
        "conversation_id": "conv-1",
        "user_id": "u1",
        "owner_token": "owner-1",
        "status": "running",
        "subagent_type": "explore",
        "description": "整理结论",
        "label": "结论",
        "agent_session_id": "session-1",
        "parent_task_id": "",
        "turn_index": 1,
        "timeout_seconds": 5,
        "execution_mode": "background",
        "meta": {},
        "progress": {},
        "error": "",
        "report": "",
        "result_meta": {},
        "notify_on_finish": True,
    }
    values.update(overrides)
    values["is_terminal"] = values["status"] in {"completed", "failed", "cancelled", "timeout", "lost", "interrupted"}
    return SimpleNamespace(**values)


def _runtime(**overrides):
    values = {
        "state": {"conversation_id": "conv-1", "user_id": "u1"},
        "context": {"user_id": "u1"},
        "tool_call_id": "call-1",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class _EventWriter:
    def __init__(self) -> None:
        self.started = 0
        self.closed = 0

    async def start(self) -> None:
        self.started += 1

    async def aclose(self) -> None:
        self.closed += 1

    def __call__(self, _payload) -> None:
        return None


class _Service:
    def __init__(self, **overrides):
        self.finished: list[dict] = []
        self.suspended: list[dict] = []
        self.started_calls = 0
        self.start_result = _record(status="running")
        self.finish_result = _record(status="completed")
        self.suspend_result = _record(status="waiting_approval")
        self.writer = _EventWriter()
        self.registered: list[tuple[str | None, object]] = []
        self.local_tasks: dict[str, asyncio.Task] = {}
        self.history: list = []
        self.parent_record = None
        self.configure_result = _record(status="pending")
        self.start_call_result = _record(status="running")
        self.create_record = _record(status="pending")
        self.enqueue_result = _record(status="running")
        self.resume_result = None
        self.create_error: BaseException | None = None
        self.configure_error: BaseException | None = None
        self.start_error: BaseException | None = None
        self.__dict__.update(overrides)

    async def start_task(self, task_id, owner_token):
        self.started_calls += 1
        return self.start_result

    async def finish_task(self, task_id, owner_token, **kwargs):
        self.finished.append({"task_id": task_id, **kwargs})
        return self.finish_result

    async def mark_viewed(self, record):
        return None

    async def suspend_task(self, task_id, owner_token, **kwargs):
        self.suspended.append({"task_id": task_id, **kwargs})
        return self.suspend_result

    def register_recovery_runner(self, runner, *, task_id=None):
        self.registered.append((task_id, runner))

    def create_event_writer(self, task):
        return self.writer

    def snapshot_runtime(self, runtime):
        return runtime

    def register_local_task(self, task_id, task):
        self.local_tasks[task_id] = task

    async def load_session_messages(self, session_id, **kwargs):
        return self.history

    async def get_task(self, task_id, **kwargs):
        return self.parent_record

    async def dispatch_pending_notifications(self, *, limit=1):
        return 0

    async def enqueue_steer_message(self, task_id, **kwargs):
        return self.enqueue_result

    async def create_task(self, **kwargs):
        if self.create_error is not None:
            raise self.create_error
        return self.create_record

    async def configure_task_execution(self, task_id, owner_token, *, execution_mode):
        if self.configure_error is not None:
            raise self.configure_error
        return self.configure_result

    async def resume_task(self, task_id, **kwargs):
        return self.resume_result

    def get(self, task_id, **kwargs):
        return self.history


_UNSET = object()


def _install(monkeypatch, service=_UNSET):
    if service is _UNSET:
        service = _Service()
    monkeypatch.setattr(sm, "get_subagent_task_service", lambda: service)
    return service


def test_build_task_tool_impl_rejects_unknown_type():
    with pytest.raises(ValueError, match="类型不存在"):
        asyncio.run(sm._build_task_tool_impl([], {}, "explore", "任务", _runtime()))


@pytest.mark.asyncio
async def test_build_task_tool_impl_sets_state_sink_and_offloads_report(monkeypatch):
    messages = [AIMessage(content="分析完成", id="m1")]

    async def fake_invoke(*_args, **kwargs):
        kwargs["captured"]["context_usage"] = {"used_tokens": 1, "token_usage_detail": {"x": 1}}
        return messages, "长报告", "success"

    async def fake_offload(report, runtime):
        return "预览", {"result_path": "/tmp/report.md", "result_size_chars": 3}

    monkeypatch.setattr(sm, "_invoke_task_subagent", fake_invoke)
    monkeypatch.setattr(sm, "_offload_subagent_report", fake_offload)
    state_sink: dict = {}

    command = await sm._build_task_tool_impl(
        [_spec()], {"explore": object()}, "explore", "任务", _runtime(), state_sink=state_sink
    )

    assert state_sink["report"] == "长报告"
    assert state_sink["report_path"] == "/tmp/report.md"
    assert state_sink["report_size_chars"] == 3
    message = command.update["messages"][0]
    assert message.content == "预览"
    assert message.status == "success"
    assert "token_usage_detail" not in command.update["messages"][0].additional_kwargs["subagent_context_usage"]


@pytest.mark.asyncio
async def test_invoke_task_subagent_records_model_and_wraps_failure(monkeypatch):
    spec = _spec(model_id="model-1")
    captured: dict = {}

    async def fake_run(*_args, **kwargs):
        captured.update(kwargs)
        raise RuntimeError("boom")

    monkeypatch.setattr(sm, "_run_subagent_with_events", fake_run)
    monkeypatch.setattr(sm, "build_subagent_invocation_config", lambda *a, **k: {})
    monkeypatch.setattr(sm, "get_runtime_setting", _async_return(60))

    collected, report, status = await sm._invoke_task_subagent(
        object(),
        spec,
        "任务",
        _runtime(),
        writer=None,
        collected=[],
        captured=captured,
        progress_callback=None,
    )

    assert captured["model"] == "model-1"
    assert status == "error"
    assert "子智能体执行失败" in report


@pytest.mark.asyncio
async def test_invoke_task_subagent_reraises_suspension(monkeypatch):
    async def fake_run(*_args, **_kwargs):
        raise SubagentSuspended({"kind": "approval"}, [])

    monkeypatch.setattr(sm, "_run_subagent_with_events", fake_run)
    monkeypatch.setattr(sm, "build_subagent_invocation_config", lambda *a, **k: {})
    monkeypatch.setattr(sm, "get_runtime_setting", _async_return(60))

    with pytest.raises(SubagentSuspended):
        await sm._invoke_task_subagent(
            object(), _spec(), "任务", _runtime(), writer=None, collected=[], captured={}, progress_callback=None
        )


def _async_return(value):
    async def _inner(*_args, **_kwargs):
        return value

    return _inner


@pytest.mark.asyncio
async def test_prepare_crash_recovery_input_success_and_rejections():
    class _Runnable:
        def __init__(self, snapshot=None, error=None):
            self.snapshot = snapshot
            self.error = error

        async def aget_state(self, _config):
            if self.error is not None:
                raise self.error
            return self.snapshot

    runtime = _runtime()
    snap = SimpleNamespace(values={"messages": [AIMessage(content="历史", id="m1")]}, next=("model",), tasks=())
    command, messages = await sm._prepare_crash_recovery_input(
        _Runnable(snap), {}, runtime, task_id="task-1", owner_token="owner-1", subagent_type="explore"
    )
    assert command.update["subagent_task_id"] == "task-1"
    assert runtime.state["subagent_owner_token"] == "owner-1"
    assert len(messages) == 1

    with pytest.raises(SubagentRecoveryRejected, match="检查点读取失败"):
        await sm._prepare_crash_recovery_input(
            _Runnable(error=RuntimeError("db")),
            {},
            runtime,
            task_id="task-1",
            owner_token="owner-1",
            subagent_type="explore",
        )

    with pytest.raises(SubagentRecoveryRejected, match="检查点缺失"):
        await sm._prepare_crash_recovery_input(
            _Runnable(SimpleNamespace(values={}, next=(), tasks=())),
            {},
            runtime,
            task_id="task-1",
            owner_token="owner-1",
            subagent_type="explore",
        )


def test_checkpoint_uncertain_tool_side_effect_rules():
    assert sm._checkpoint_has_uncertain_tool_side_effect(SimpleNamespace(next=("tools",)), "explore") is False

    write_snapshot = SimpleNamespace(next=("tools",), tasks=(SimpleNamespace(interrupts=()),))
    assert sm._checkpoint_has_uncertain_tool_side_effect(write_snapshot, "general") is True

    approved = SimpleNamespace(next=("tools",), tasks=(SimpleNamespace(interrupts=({"kind": "approval"},)),))
    assert sm._checkpoint_has_uncertain_tool_side_effect(approved, "general") is False


@pytest.mark.asyncio
async def test_approval_resume_input_reads_snapshot_and_degrades():
    class _Runnable:
        def __init__(self, error=None):
            self.error = error

        async def aget_state(self, _config):
            if self.error is not None:
                raise self.error
            return SimpleNamespace(values={"messages": [AIMessage(content="历史", id="m1")]})

    execution = _TaskExecution(
        background_task_id="task-1", background_owner_token="owner-1", resume_value={"answers": []}
    )
    command, messages = await sm._approval_resume_input(_Runnable(), {}, execution)
    assert command.resume == {"answers": []}
    assert len(messages) == 1

    command, messages = await sm._approval_resume_input(_Runnable(error=RuntimeError("db")), {}, execution)
    assert command.update["subagent_task_id"] == "task-1"
    assert messages == []


@pytest.mark.asyncio
async def test_read_task_lease_seconds_defaults_on_failure(monkeypatch):
    async def failing(_key):
        raise RuntimeError("setting down")

    monkeypatch.setattr(sm, "get_runtime_setting", failing)
    assert await sm._read_task_lease_seconds() is None

    monkeypatch.setattr(sm, "get_runtime_setting", _async_return(0.2))
    assert await sm._read_task_lease_seconds() == 1.0


@pytest.mark.asyncio
async def test_background_history_and_session_payload(monkeypatch):
    service = _Service()
    record = _record(parent_task_id="")
    assert await sm._load_background_history(service, record) == []

    follow = _record(parent_task_id="task-parent", turn_index=2)
    service.history = [{"type": "human", "content": "上一轮"}]
    monkeypatch.setattr(sm, "deserialize_subagent_messages", lambda payloads: list(payloads))
    assert await sm._load_background_history(service, follow) == service.history

    service.history = []
    service.parent_record = _record(task_id="task-parent")
    monkeypatch.setattr(sm, "_legacy_session_history", lambda parent: [{"type": "ai", "content": parent.task_id}])
    assert await sm._load_background_history(service, follow) == [{"type": "ai", "content": "task-parent"}]

    serialized_kwargs: list[dict] = []

    def _fake_serialize(messages, **kwargs):
        serialized_kwargs.append(kwargs)
        return [{"count": len(messages)}]

    monkeypatch.setattr(sm, "serialize_subagent_messages", _fake_serialize)
    assert sm._session_history_payload(_record(), None, {}) is None
    assert sm._session_history_payload(_record(), [AIMessage(content="x")], {}) == [{"count": 2}]
    assert sm._session_history_payload(
        _record(),
        None,
        {
            "captured": {
                "final_messages": [AIMessage(content="x", id="m1")],
                "loaded_state": {"loaded_skills": ["data-analyzing"]},
            }
        },
    ) == [{"count": 1}]
    assert serialized_kwargs[-1]["loaded_state"] == {"loaded_skills": ["data-analyzing"]}


@pytest.mark.asyncio
async def test_execute_background_attempt_normal_and_suspended(monkeypatch):
    writer = _EventWriter()

    async def fake_checkpointer(*_args, **_kwargs):
        return None

    monkeypatch.setattr(sm, "_open_subgraph_checkpointer", fake_checkpointer)

    async def fake_run(*_args, **kwargs):
        return ("completed", "报告", "", {})

    monkeypatch.setattr(sm, "_run_background_attempt", fake_run)
    outcome, suspended = await sm._execute_background_attempt(
        _record(), _runtime(), [], {}, {}, {}, writer, None, resume=False, resume_value=None
    )
    assert suspended is None
    assert outcome == ("completed", "报告", "", {})
    assert writer.closed == 1

    async def suspended_run(*_args, **_kwargs):
        raise SubagentSuspended({"kind": "approval"}, [])

    monkeypatch.setattr(sm, "_run_background_attempt", suspended_run)
    outcome, suspended = await sm._execute_background_attempt(
        _record(), _runtime(), [], {}, {}, {}, _EventWriter(), None, resume=False, resume_value=None
    )
    assert outcome is None
    assert isinstance(suspended, SubagentSuspended)


@pytest.mark.asyncio
async def test_open_subgraph_checkpointer_degrades(monkeypatch):
    monkeypatch.setattr(sm, "get_checkpointer", lambda: _BrokenCtx())

    async with sm.AsyncExitStack() as stack:
        assert await sm._open_subgraph_checkpointer(stack, "task-1") is None


class _BrokenCtx:
    def __aenter__(self):
        raise RuntimeError("db down")

    async def __aexit__(self, *_args):
        return False


@pytest.mark.asyncio
async def test_finish_background_task_swallows_dispatch_errors():
    service = _Service()

    async def failing_dispatch(**_kwargs):
        raise RuntimeError("redis down")

    service.dispatch_pending_notifications = failing_dispatch
    await sm._finish_background_task(service, _record(), None, {}, ("completed", "报告", "", {}))

    assert service.finished[0]["status"] == "completed"


@pytest.mark.asyncio
async def test_run_background_attempt_outcomes(monkeypatch):
    def drop(awaitable):
        if hasattr(awaitable, "close"):
            awaitable.close()

    async def timeout_wait(awaitable, **_kwargs):
        drop(awaitable)
        raise TimeoutError

    monkeypatch.setattr(sm.asyncio, "wait_for", timeout_wait)
    outcome = await sm._run_background_attempt(
        _record(), _runtime(), [], {}, {}, {"messages": [AIMessage(content="部分", id="m1")]}
    )
    assert outcome[0] == "timeout"
    assert "超时" in outcome[1]

    async def rejected(awaitable, **_kwargs):
        drop(awaitable)
        raise SubagentRecoveryRejected("检查点不安全")

    monkeypatch.setattr(sm.asyncio, "wait_for", rejected)
    outcome = await sm._run_background_attempt(_record(), _runtime(), [], {}, {}, {})
    assert outcome[0] == "lost"

    async def broken(awaitable, **_kwargs):
        drop(awaitable)
        raise RuntimeError("boom")

    monkeypatch.setattr(sm.asyncio, "wait_for", broken)
    outcome = await sm._run_background_attempt(_record(), _runtime(), [], {}, {}, {})
    assert outcome[0] == "failed"

    async def suspended(awaitable, **_kwargs):
        drop(awaitable)
        raise SubagentSuspended({"kind": "approval"}, [])

    monkeypatch.setattr(sm.asyncio, "wait_for", suspended)
    with pytest.raises(SubagentSuspended):
        await sm._run_background_attempt(_record(), _runtime(), [], {}, {}, {})


@pytest.mark.asyncio
async def test_run_background_attempt_completed_offloads_report(monkeypatch):
    async def fake_impl(*_args, **_kwargs):
        message = ToolMessage(content="完整报告", tool_call_id="call-1", status="success")
        return Command(update={"messages": [message]})

    async def fake_offload(report, runtime):
        return report, {"result_path": "/tmp/report.md", "result_size_chars": len(report)}

    async def immediate(awaitable, **_kwargs):
        return await awaitable

    monkeypatch.setattr(sm, "_build_task_tool_impl", fake_impl)
    monkeypatch.setattr(sm, "_offload_subagent_report", fake_offload)
    monkeypatch.setattr(sm.asyncio, "wait_for", immediate)

    status, report, error, result_meta = await sm._run_background_attempt(_record(), _runtime(), [], {}, {}, {})

    assert status == "completed"
    assert result_meta["report_path"] == "/tmp/report.md"


def test_extract_background_result_variants():
    assert sm._extract_background_result(object()) == (
        "completed",
        "",
        "",
        {"tool_status": "success", "trail_items": 0},
    )

    message = ToolMessage(
        content="失败原因",
        tool_call_id="call-1",
        status="error",
        additional_kwargs={"subagent_trail": [{"id": "t1"}], "subagent_supersteps": 2},
    )
    status, report, error, meta = sm._extract_background_result(Command(update={"messages": [message]}))
    assert status == "failed"
    assert error == "失败原因"
    assert meta["trail_items"] == 1
    assert meta["subagent_supersteps"] == 2


def test_timeout_and_failed_outcomes_capture_partial_report():
    partial = {"messages": [AIMessage(content="部分结论", id="m1")]}
    status, report, error, meta = sm._timeout_background_outcome(_record(), partial)
    assert status == "timeout"
    assert "部分结论" in report
    assert meta["tool_status"] == "error"

    status, report, error, meta = sm._failed_background_outcome(_record(), RuntimeError("boom"), partial)
    assert status == "failed"
    assert "boom" in error
    assert "部分结论" in report


@pytest.mark.asyncio
async def test_run_background_task_skips_without_service_or_start(monkeypatch):
    monkeypatch.setattr(sm, "get_subagent_task_service", lambda: None)
    await sm._run_background_task(_record(), _runtime(), [], {})

    service = _install(monkeypatch)
    service.start_result = None
    await sm._run_background_task(_record(), _runtime(), [], {})

    assert service.started_calls == 1
    assert service.registered[-1] == ("task-1", None)


@pytest.mark.asyncio
async def test_run_background_task_suspends_and_finishes(monkeypatch):
    service = _install(monkeypatch)

    async def no_watch(*_args, **_kwargs):
        return None

    async def no_history(*_args, **_kwargs):
        return []

    async def fake_attempt(*_args, **_kwargs):
        await _args[6].aclose()
        return (None, SubagentSuspended({"kind": "approval"}, []))

    monkeypatch.setattr(sm, "_watch_background_task", no_watch)
    monkeypatch.setattr(sm, "_read_task_lease_seconds", _async_return(30))
    monkeypatch.setattr(sm, "_load_background_history", no_history)
    monkeypatch.setattr(sm, "_execute_background_attempt", fake_attempt)

    await sm._run_background_task(_record(), _runtime(), [], {})

    assert service.suspended[0]["status"] == "waiting_approval"
    assert service.writer.started == 1
    assert service.writer.closed == 1


@pytest.mark.asyncio
async def test_run_background_task_finishes_outcome(monkeypatch):
    _install(monkeypatch)
    finished: list = []

    async def no_watch(*_args, **_kwargs):
        return None

    async def fake_attempt(*_args, **_kwargs):
        return (("completed", "报告", "", {}), None)

    async def capture_finish(*args, **_kwargs):
        finished.append(args)

    monkeypatch.setattr(sm, "_watch_background_task", no_watch)
    monkeypatch.setattr(sm, "_read_task_lease_seconds", _async_return(30))
    monkeypatch.setattr(sm, "_load_background_history", _async_return([]))
    monkeypatch.setattr(sm, "_execute_background_attempt", fake_attempt)
    monkeypatch.setattr(sm, "_finish_background_task", capture_finish)

    await sm._run_background_task(_record(), _runtime(), [], {})

    assert finished


@pytest.mark.asyncio
async def test_finish_cancelled_background_task_reports_origin(monkeypatch):
    service = _Service()

    async def failing_dispatch(**_kwargs):
        raise RuntimeError("redis down")

    service.dispatch_pending_notifications = failing_dispatch
    service.get_task = _async_value(_record(status="cancelling", meta={"cancel_origin": "user"}))
    await sm._finish_cancelled_background_task(service, _record(), {})
    assert "用户主动停止" in service.finished[-1]["report"]

    service.get_task = _async_value(_record(status="cancelling", meta={"cancel_origin": "agent"}))
    await sm._finish_cancelled_background_task(service, _record(), {})
    assert "主智能体取消" in service.finished[-1]["report"]

    service.get_task = _async_value(None)
    await sm._finish_cancelled_background_task(service, _record(), {})
    assert service.finished[-1]["status"] == "interrupted"


def _async_value(value):
    async def _inner(*_args, **_kwargs):
        return value

    return _inner


@pytest.mark.asyncio
async def test_finish_cancelled_background_execution_closes_writer(monkeypatch):
    service = _Service()
    writer = _EventWriter()

    async def no_watch(*_args, **_kwargs):
        return None

    monkeypatch.setattr(sm, "_stop_watcher", no_watch)
    result = await sm._finish_cancelled_background_execution(
        service, _record(), {}, history=None, watcher=None, event_writer=writer, attempt_started=False
    )
    assert result is None
    assert writer.closed == 1


def test_background_runnable_cache_compiles_once(monkeypatch):
    calls: list[str] = []

    def fake_compile(spec, control_enabled=False):
        calls.append(spec.name)
        return {"name": spec.name}

    monkeypatch.setattr(sm, "_compile_subagent", fake_compile)
    cache = _BackgroundRunnableCache([_spec("explore"), _spec("general")])

    first = cache.get()
    second = cache.get()

    assert first is second
    assert calls == ["explore", "general"]


def test_tee_stream_writers_fans_out_and_isolates_failures():
    received: list[str] = []

    def bad(_payload):
        raise RuntimeError("boom")

    def good(payload):
        received.append(payload["value"])

    writer = sm._tee_stream_writers(bad, good, None)
    writer({"value": "x"})

    assert received == ["x"]
    assert sm._tee_stream_writers(None, "not-callable") is None


def test_sync_outcomes_and_cancellation_detection():
    command = Command(update={"messages": [ToolMessage(content="预览", tool_call_id="c1", status="success")]})
    status, report, error, meta = sm._sync_task_outcome(
        command, {"report": "完整原文", "report_path": "/tmp/r.md", "report_size_chars": 8}
    )
    assert status == "completed"
    assert report == "完整原文"
    assert meta["report_path"] == "/tmp/r.md"

    status, report, error, _meta = sm._sync_task_failure_outcome(asyncio.CancelledError("subagent_lease_lost"), {})
    assert status == "lost"
    assert "租约" in report

    status, report, _error, _meta = sm._sync_task_failure_outcome(asyncio.CancelledError("other"), {})
    assert status == "cancelled"
    assert "已取消" in report

    status, _report, error, _meta = sm._sync_task_failure_outcome(RuntimeError("boom"), {})
    assert status == "failed"
    assert error == "boom"

    assert sm._is_sync_task_cancellation(asyncio.CancelledError("subagent_task_closed")) is True
    assert sm._is_sync_task_cancellation(asyncio.CancelledError("parent_cancelled")) is False
    assert sm._is_sync_task_cancellation(RuntimeError("x")) is False


@pytest.mark.asyncio
async def test_register_sync_task_paths(monkeypatch):
    _install(monkeypatch, None)
    assert (
        await sm._register_sync_task(
            description="任务", subagent_type="explore", label=None, runtime=_runtime(), run_controls=None
        )
        is None
    )

    service = _install(monkeypatch)
    runtime = _runtime(state={}, context={})
    assert (
        await sm._register_sync_task(
            description="任务", subagent_type="explore", label=None, runtime=runtime, run_controls=None
        )
        is None
    )

    service = _install(monkeypatch)
    service.create_error = SubagentTaskCapacityError("额度已满")
    with pytest.raises(ValueError, match="额度已满"):
        await sm._register_sync_task(
            description="任务", subagent_type="explore", label=None, runtime=_runtime(), run_controls=None
        )

    service = _install(monkeypatch)
    service.create_error = RuntimeError("db down")
    assert (
        await sm._register_sync_task(
            description="任务", subagent_type="explore", label=None, runtime=_runtime(), run_controls=None
        )
        is None
    )

    service = _install(monkeypatch)
    service.configure_error = RuntimeError("db down")
    assert (
        await sm._register_sync_task(
            description="任务", subagent_type="explore", label=None, runtime=_runtime(), run_controls=None
        )
        is None
    )
    assert service.finished[-1]["status"] == "cancelled"

    service = _install(monkeypatch)
    service.configure_result = None
    with pytest.raises(ValueError, match="启动失败"):
        await sm._register_sync_task(
            description="任务", subagent_type="explore", label=None, runtime=_runtime(), run_controls=None
        )

    service = _install(monkeypatch)
    service.start_result = None
    with pytest.raises(ValueError, match="启动失败"):
        await sm._register_sync_task(
            description="任务", subagent_type="explore", label=None, runtime=_runtime(), run_controls=None
        )

    service = _install(monkeypatch)
    registered = await sm._register_sync_task(
        description="任务", subagent_type="explore", label=None, runtime=_runtime(), run_controls=None
    )
    assert registered is not None and registered[1] is service.start_result


@pytest.mark.asyncio
async def test_run_registered_sync_task_success_and_failure(monkeypatch):
    service = _Service()
    command = Command(update={"messages": [ToolMessage(content="完成", tool_call_id="call-1", status="success")]})

    async def no_watch(*_args, **_kwargs):
        return None

    async def fake_impl(*_args, **_kwargs):
        return command

    monkeypatch.setattr(sm, "_get_subagent_stream_writer", lambda *_args: None)
    monkeypatch.setattr(sm, "_watch_background_task", no_watch)
    monkeypatch.setattr(sm, "_read_task_lease_seconds", _async_return(30))
    monkeypatch.setattr(sm, "_build_task_tool_impl", fake_impl)

    result = await sm._run_registered_sync_task(service, _record(), [], {}, "explore", "任务", _runtime())
    assert result is command
    assert service.finished[-1]["status"] == "completed"

    async def broken_impl(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(sm, "_build_task_tool_impl", broken_impl)

    async def failing_finish(*_args, **_kwargs):
        raise RuntimeError("finish down")

    service.finish_task = failing_finish
    with pytest.raises(RuntimeError, match="boom"):
        await sm._run_registered_sync_task(service, _record(), [], {}, "explore", "任务", _runtime())


@pytest.mark.asyncio
async def test_run_registered_sync_task_returns_cancel_command(monkeypatch):
    service = _Service()

    async def no_watch(*_args, **_kwargs):
        return None

    async def cancelled_impl(*_args, **_kwargs):
        raise asyncio.CancelledError("subagent_task_cancelled")

    monkeypatch.setattr(sm, "_get_subagent_stream_writer", lambda *_args: None)
    monkeypatch.setattr(sm, "_watch_background_task", no_watch)
    monkeypatch.setattr(sm, "_read_task_lease_seconds", _async_return(30))
    monkeypatch.setattr(sm, "_build_task_tool_impl", cancelled_impl)

    result = await sm._run_registered_sync_task(service, _record(), [], {}, "explore", "任务", _runtime())

    assert isinstance(result, Command)
    assert result.update["messages"][0].status == "error"


@pytest.mark.asyncio
async def test_run_sync_task_fallback_and_registered(monkeypatch):
    async def fake_impl(*_args, **_kwargs):
        return "fallback"

    monkeypatch.setattr(sm, "_build_task_tool_impl", fake_impl)
    monkeypatch.setattr(sm, "_register_sync_task", _async_value(None))
    assert (
        await sm._run_sync_task(
            description="任务",
            subagent_type="explore",
            label=None,
            runtime=_runtime(),
            run_controls=None,
            specs=[],
            compiled={},
        )
        == "fallback"
    )

    monkeypatch.setattr(sm, "_register_sync_task", _async_value((_Service(), _record())))
    monkeypatch.setattr(sm, "_run_registered_sync_task", _async_value("registered"))
    assert (
        await sm._run_sync_task(
            description="任务",
            subagent_type="explore",
            label=None,
            runtime=_runtime(),
            run_controls=None,
            specs=[],
            compiled={},
        )
        == "registered"
    )


@pytest.mark.asyncio
async def test_start_task_action_validates_and_routes(monkeypatch):
    cache = SimpleNamespace(get=lambda: {})

    with pytest.raises(ValueError, match="description"):
        await sm._start_task_action(
            description=" ",
            subagent_type="explore",
            background=True,
            label=None,
            runtime=_runtime(),
            run_controls=None,
            specs=[],
            compiled={},
            background_cache=cache,
        )
    with pytest.raises(ValueError, match="subagent_type"):
        await sm._start_task_action(
            description="任务",
            subagent_type=None,
            background=True,
            label=None,
            runtime=_runtime(),
            run_controls=None,
            specs=[],
            compiled={},
            background_cache=cache,
        )
    with pytest.raises(ValueError, match="类型不存在"):
        await sm._start_task_action(
            description="任务",
            subagent_type="explore",
            background=True,
            label=None,
            runtime=_runtime(),
            run_controls=None,
            specs=[],
            compiled={},
            background_cache=cache,
        )

    monkeypatch.setattr(sm, "_run_sync_task", _async_value("sync-result"))
    assert (
        await sm._start_task_action(
            description="任务",
            subagent_type="explore",
            background=False,
            label=None,
            runtime=_runtime(),
            run_controls=None,
            specs=[],
            compiled={"explore": object()},
            background_cache=cache,
        )
        == "sync-result"
    )

    monkeypatch.setattr(sm, "_spawn_background_task", _async_value("background-result"))
    assert (
        await sm._start_task_action(
            description="任务",
            subagent_type="explore",
            background=True,
            label=None,
            runtime=_runtime(),
            run_controls=None,
            specs=[],
            compiled={"explore": object()},
            background_cache=cache,
        )
        == "background-result"
    )


def test_build_approval_resume_value_shapes():
    items = [{"call_id": "c1"}, {"call_id": "c2"}]
    assert sm._build_approval_resume_value({"approval_items": items}, "allow") == {
        "answers": [{"id": "c1", "selected": ["允许"]}, {"id": "c2", "selected": ["允许"]}]
    }
    assert sm._build_approval_resume_value({"approval_items": [{"id": "x"}]}, "deny") is None
    assert sm._build_approval_resume_value({"kind": "approval"}, "deny") == {
        "answers": [{"id": "approval", "selected": ["拒绝"]}]
    }
    assert sm._build_approval_resume_value({"kind": "other"}, "allow") is None
    assert sm._build_approval_resume_value("not-dict", "allow") is None


def test_prepare_resume_validates_state_and_payload():
    assert sm._prepare_resume("send", "waiting_approval", {}, "allow")[2]
    assert sm._prepare_resume("approve", "running", {}, "allow")[2].startswith("任务当前为")
    assert sm._prepare_resume("approve", "waiting_approval", {}, "allow")[2].startswith("待审批载荷缺失")

    resume_value, verdict, error = sm._prepare_resume("approve", "waiting_approval", {"kind": "approval"}, "deny")
    assert error == ""
    assert verdict == "已批准"
    assert resume_value == {"answers": [{"id": "approval", "selected": ["允许"]}]}

    _value, verdict, _error = sm._prepare_resume("reject", "waiting_approval", {"kind": "approval"}, "allow")
    assert verdict == "已拒绝"


@pytest.mark.asyncio
async def test_control_task_action_guards_and_dispatch(monkeypatch):
    _install(monkeypatch, None)
    assert "任务账本服务未初始化" in await sm._control_task_action(
        action="steer",
        task_id="task-1",
        message=None,
        decision="allow",
        runtime=_runtime(),
        run_controls=None,
        specs=[],
        background_runnables={},
    )

    service = _install(monkeypatch)
    assert "需要提供 task_id" in await sm._control_task_action(
        action="steer",
        task_id="",
        message=None,
        decision="allow",
        runtime=_runtime(),
        run_controls=None,
        specs=[],
        background_runnables={},
    )
    assert "缺少用户身份" in await sm._control_task_action(
        action="steer",
        task_id="task-1",
        message=None,
        decision="allow",
        runtime=_runtime(context={}),
        run_controls=None,
        specs=[],
        background_runnables={},
    )

    service.get = None
    service.history = None
    monkeypatch.setattr(service, "get_task", _async_value(None))
    assert "不存在" in await sm._control_task_action(
        action="steer",
        task_id="task-1",
        message=None,
        decision="allow",
        runtime=_runtime(),
        run_controls=None,
        specs=[],
        background_runnables={},
    )

    monkeypatch.setattr(service, "get_task", _async_value(_record()))
    monkeypatch.setattr(sm, "_control_steer", _async_value("steered"))
    assert (
        await sm._control_task_action(
            action="steer",
            task_id="task-1",
            message="补充",
            decision="allow",
            runtime=_runtime(),
            run_controls=None,
            specs=[],
            background_runnables={},
        )
        == "steered"
    )

    monkeypatch.setattr(sm, "_control_resume", _async_value("resumed"))
    assert (
        await sm._control_task_action(
            action="approve",
            task_id="task-1",
            message=None,
            decision="allow",
            runtime=_runtime(),
            run_controls=None,
            specs=[],
            background_runnables={},
        )
        == "resumed"
    )


@pytest.mark.asyncio
async def test_control_steer_branches(monkeypatch):
    terminal = _record(status="completed")
    assert "不能再插话" in await sm._control_steer(
        _Service(),
        terminal,
        "task-1",
        conversation_id="conv-1",
        user_id="u1",
        message="x",
        operator_name="用户一",
    )

    waiting = _record(status="waiting_approval")
    assert "不能插话" in await sm._control_steer(
        _Service(),
        waiting,
        "task-1",
        conversation_id="conv-1",
        user_id="u1",
        message="x",
        operator_name="用户一",
    )

    running = _record(status="running")
    assert "需要提供 message" in await sm._control_steer(
        _Service(),
        running,
        "task-1",
        conversation_id="conv-1",
        user_id="u1",
        message=" ",
        operator_name="用户一",
    )

    service = _Service()
    service.enqueue_result = None
    assert "插话未送达" in await sm._control_steer(
        service,
        running,
        "task-1",
        conversation_id="conv-1",
        user_id="u1",
        message="补充",
        operator_name="用户一",
    )

    service.enqueue_result = _record(status="waiting_approval")
    assert "审批完成" in await sm._control_steer(
        service,
        running,
        "task-1",
        conversation_id="conv-1",
        user_id="u1",
        message="补充",
        operator_name="用户一",
    )

    service.enqueue_result = _record(status="running")
    assert "下一次模型调用前注入" in await sm._control_steer(
        service,
        running,
        "task-1",
        conversation_id="conv-1",
        user_id="u1",
        message="补充",
        operator_name="用户一",
    )


@pytest.mark.asyncio
async def test_control_resume_paths(monkeypatch):
    service = _Service()
    target = _record(status="waiting_approval", meta={"pending_interrupt": {"kind": "approval"}})

    assert "不支持的控制动作" in await sm._control_resume(
        "send",
        service,
        target,
        "task-1",
        decision="allow",
        conversation_id="conv-1",
        user_id="u1",
        runtime=_runtime(),
        specs=[],
        background_runnables={},
    )

    service.resume_result = None
    assert "恢复失败" in await sm._control_resume(
        "approve",
        service,
        target,
        "task-1",
        decision="allow",
        conversation_id="conv-1",
        user_id="u1",
        runtime=_runtime(),
        specs=[],
        background_runnables={},
    )

    launched: list = []
    service.resume_result = (_record(status="running"), {"answers": []})
    monkeypatch.setattr(sm, "_launch_task_runner", lambda *args: launched.append(args))
    result = await sm._control_resume(
        "approve",
        service,
        target,
        "task-1",
        decision="allow",
        conversation_id="conv-1",
        user_id="u1",
        runtime=_runtime(),
        specs=[],
        background_runnables={},
    )
    assert "已在后台继续执行" in result
    assert launched
    assert service.registered


def test_append_system_prompt_paths():
    class _Request:
        def __init__(self, system_message):
            self.system_message = system_message

        def override(self, **kwargs):
            return SimpleNamespace(**kwargs)

    empty = sm._append_system_prompt(_Request(None), "补充")
    assert isinstance(empty.system_message, SystemMessage)
    assert empty.system_message.content == "补充"

    merged = sm._append_system_prompt(_Request(SystemMessage(content="基础")), "补充")
    assert merged.system_message.content == "基础\n\n补充"


@pytest.mark.asyncio
async def test_tool_send_routes_by_status(monkeypatch):
    service = _install(monkeypatch)
    ctx = SimpleNamespace(specs=[], compiled={}, background_cache=SimpleNamespace(get=lambda: {}), run_controls=None)

    def args(**overrides):
        values = {"task_id": "task-1", "message": "x", "background": None}
        values.update(overrides)
        return SimpleNamespace(**values)

    monkeypatch.setattr(sm, "get_subagent_task_service", lambda: None)
    assert "任务账本服务未初始化" in await sm._tool_send(ctx, _runtime(), args())

    service = _install(monkeypatch)
    assert "缺少用户身份" in await sm._tool_send(ctx, _runtime(context={}, state={}), args())

    monkeypatch.setattr(service, "get_task", _async_value(None))
    assert "不存在" in await sm._tool_send(ctx, _runtime(), args())

    monkeypatch.setattr(service, "get_task", _async_value(_record(status="waiting_approval")))
    with pytest.raises(ValueError, match="不支持审批操作"):
        await sm._tool_send(ctx, _runtime(), args())

    monkeypatch.setattr(sm, "_follow_up_task_action", _async_value("followed"))
    monkeypatch.setattr(service, "get_task", _async_value(_record(status="completed")))
    assert await sm._tool_send(ctx, _runtime(), args()) == "followed"

    monkeypatch.setattr(service, "get_task", _async_value(_record(status="running")))
    with pytest.raises(ValueError, match="不能传 background"):
        await sm._tool_send(ctx, _runtime(), args(background=True))

    monkeypatch.setattr(sm, "_control_task_action", _async_value("steered"))
    assert await sm._tool_send(ctx, _runtime(), args()) == "steered"

    monkeypatch.setattr(service, "get_task", _async_value(_record(status="queued")))
    with pytest.raises(ValueError, match="不支持发送消息"):
        await sm._tool_send(ctx, _runtime(), args())


@pytest.mark.asyncio
async def test_tool_manage_and_route_guards(monkeypatch):
    ctx = SimpleNamespace(specs=[], compiled={}, background_cache=SimpleNamespace(get=lambda: {}), run_controls=None)

    def args(**overrides):
        values = {
            "action": "list",
            "task_id": None,
            "task_ids": None,
            "agent_id": None,
            "status": None,
            "wait_seconds": None,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    assert "agent_id 仅用于" in await sm._tool_manage(ctx, _runtime(), args(agent_id="agent-1", action="check"))

    monkeypatch.setattr(sm, "manage_async_task", _async_value("managed"))
    assert await sm._tool_manage(ctx, _runtime(), args()) == "managed"

    with pytest.raises(ValueError, match="必须落到"):
        await sm._route_subagent_tool(ctx, _runtime())

    monkeypatch.setattr(sm, "_tool_dispatch", _async_value("dispatched"))
    assert await sm._route_subagent_tool(ctx, _runtime(), dispatch=object()) == "dispatched"


def test_validate_subagent_specs_rejects_empty_blank_and_duplicate():
    with pytest.raises(ValueError, match="至少需要定义一个"):
        sm.validate_subagent_specs([])
    with pytest.raises(ValueError, match="名称不能为空"):
        sm.validate_subagent_specs([_spec(name=" ")])
    with pytest.raises(ValueError, match="名称重复"):
        sm.validate_subagent_specs([_spec(name="explore"), _spec(name="explore")])


def test_subagent_system_prompt_appends_skills_and_memory():
    spec = _spec(available_skills_xml="<skill>a</skill>", memory_block="偏好：中文")

    prompt = sm._subagent_system_prompt(spec)

    assert "## 可用技能" in prompt
    assert "## 会话记忆（只读）" in prompt
    assert "偏好：中文" in prompt


@pytest.mark.asyncio
async def test_prepare_crash_recovery_rejects_uncertain_writes():
    snapshot = SimpleNamespace(
        values={"messages": [AIMessage(content="历史", id="m1")]},
        next=("tools",),
        tasks=(SimpleNamespace(interrupts=()),),
    )

    class _Runnable:
        async def aget_state(self, _config):
            return snapshot

    with pytest.raises(SubagentRecoveryRejected, match="工具副作用"):
        await sm._prepare_crash_recovery_input(
            _Runnable(), {}, _runtime(), task_id="task-1", owner_token="owner-1", subagent_type="general"
        )


@pytest.mark.asyncio
async def test_resolve_task_graph_input_routes_recover_and_resume(monkeypatch):
    async def fake_recover(*_args, **_kwargs):
        return "recover", []

    async def fake_resume(*_args, **_kwargs):
        return "resume", []

    monkeypatch.setattr(sm, "_prepare_crash_recovery_input", fake_recover)
    monkeypatch.setattr(sm, "_approval_resume_input", fake_resume)

    recover = _TaskExecution(background_task_id="task-1", background_owner_token="owner-1", recover=True)
    assert await sm._resolve_task_graph_input(object(), _spec(), "任务", _runtime(), recover, {}) == ("recover", [])

    resume = _TaskExecution(background_task_id="task-1", background_owner_token="owner-1", resume=True)
    assert await sm._resolve_task_graph_input(object(), _spec(), "任务", _runtime(), resume, {}) == ("resume", [])


@pytest.mark.asyncio
async def test_build_task_tool_impl_without_offload_keeps_full_report(monkeypatch):
    async def fake_invoke(*_args, **_kwargs):
        return [AIMessage(content="结论", id="m1")], "完整报告", "success"

    async def forbidden_offload(*_args, **_kwargs):
        raise AssertionError("offload should be skipped")

    monkeypatch.setattr(sm, "_invoke_task_subagent", fake_invoke)
    monkeypatch.setattr(sm, "_offload_subagent_report", forbidden_offload)

    command = await sm._build_task_tool_impl(
        [_spec()], {"explore": object()}, "explore", "任务", _runtime(), offload_report=False
    )

    assert command.update["messages"][0].content == "完整报告"


@pytest.mark.asyncio
async def test_invoke_task_subagent_falls_back_when_report_empty(monkeypatch):
    async def fake_run(*_args, **_kwargs):
        return [AIMessage(content="", id="m1")], None

    monkeypatch.setattr(sm, "_run_subagent_with_events", fake_run)
    monkeypatch.setattr(sm, "build_subagent_invocation_config", lambda *a, **k: {})
    monkeypatch.setattr(sm, "get_runtime_setting", _async_return(60))
    monkeypatch.setattr(sm, "_extract_final_report", lambda _messages: "")

    _messages, report, status = await sm._invoke_task_subagent(
        object(), _spec(), "任务", _runtime(), writer=None, collected=[], captured={}, progress_callback=None
    )

    assert status == "success"
    assert "未产出有效结论" in report


@pytest.mark.asyncio
async def test_stop_watcher_variants(monkeypatch):
    await sm._stop_watcher(None)

    done = asyncio.create_task(asyncio.sleep(0))
    await done
    await sm._stop_watcher(done)

    monkeypatch.setattr(sm, "TASK_WATCHER_SHUTDOWN_TIMEOUT_SECONDS", 0.01)
    blocker = asyncio.Event()

    async def stubborn():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            await blocker.wait()

    watcher = asyncio.create_task(stubborn())
    await asyncio.sleep(0)
    await sm._stop_watcher(watcher)
    blocker.set()
    await asyncio.gather(watcher, return_exceptions=True)


@pytest.mark.asyncio
async def test_close_event_writer_guards_and_swallows_errors():
    await sm._close_subagent_event_writer(None, "task-1", scope="后台")

    class _Broken:
        async def aclose(self):
            raise RuntimeError("closed")

    await sm._close_subagent_event_writer(_Broken(), "task-1", scope="后台")


@pytest.mark.asyncio
async def test_finish_cancelled_execution_keeps_started_writer(monkeypatch):
    service = _Service()
    writer = _EventWriter()

    async def no_watch(*_args, **_kwargs):
        return None

    async def capture_finish(*_args, **_kwargs):
        return None

    monkeypatch.setattr(sm, "_stop_watcher", no_watch)
    monkeypatch.setattr(sm, "_finish_cancelled_background_task", capture_finish)

    returned = await sm._finish_cancelled_background_execution(
        service, _record(), {}, history=None, watcher=None, event_writer=writer, attempt_started=True
    )

    assert returned is writer
    assert writer.closed == 0


@pytest.mark.asyncio
async def test_run_background_task_checkpoint_recovery_skips_start_and_history(monkeypatch):
    service = _install(monkeypatch)
    captured: dict = {}

    async def no_watch(*_args, **_kwargs):
        return None

    async def fake_attempt(*_args, **kwargs):
        captured["recover"] = kwargs.get("recover")
        captured["history"] = kwargs.get("history")
        return (("completed", "报告", "", {}), None)

    async def capture_finish(*_args, **_kwargs):
        return None

    monkeypatch.setattr(sm, "_watch_background_task", no_watch)
    monkeypatch.setattr(sm, "_read_task_lease_seconds", _async_return(30))
    monkeypatch.setattr(sm, "_execute_background_attempt", fake_attempt)
    monkeypatch.setattr(sm, "_finish_background_task", capture_finish)

    record = _record(meta={"recovery_count": 1, "recovery_kind": "checkpoint"})
    await sm._run_background_task(record, _runtime(), [], {})

    assert service.started_calls == 0
    assert captured == {"recover": True, "history": None}


@pytest.mark.asyncio
async def test_load_background_history_skips_fallback_without_parent_record(monkeypatch):
    service = _Service(parent_record=None)
    follow = _record(parent_task_id="task-parent", turn_index=2)
    monkeypatch.setattr(sm, "deserialize_subagent_messages", lambda payloads: list(payloads))

    assert await sm._load_background_history(service, follow) == []


def test_capture_partial_result_ignores_non_dict_captured():
    report, meta = sm._capture_partial_background_result({"messages": [], "captured": "bad"})
    assert report == ""
    assert meta["tool_status"] == "error"

    report, meta = sm._capture_partial_background_result({"messages": [], "captured": {"model": "m"}})
    assert report == ""
    assert meta["tool_status"] == "error"


@pytest.mark.asyncio
async def test_run_background_task_cancellation_before_attempt_closes_writer(monkeypatch):
    _install(monkeypatch)

    async def no_watch(*_args, **_kwargs):
        return None

    async def cancel_history(*_args, **_kwargs):
        raise asyncio.CancelledError("subagent_task_cancelled")

    finished: list = []

    async def capture_finish(*args, **_kwargs):
        finished.append(args)

    monkeypatch.setattr(sm, "_watch_background_task", no_watch)
    monkeypatch.setattr(sm, "_read_task_lease_seconds", _async_return(30))
    monkeypatch.setattr(sm, "_load_background_history", cancel_history)
    monkeypatch.setattr(sm, "_finish_cancelled_background_task", capture_finish)

    with pytest.raises(asyncio.CancelledError):
        await sm._run_background_task(_record(), _runtime(), [], {})

    assert finished


@pytest.mark.asyncio
async def test_run_background_attempt_completed_without_offload_recovery(monkeypatch):
    async def fake_impl(*_args, **_kwargs):
        return Command(update={"messages": [ToolMessage(content="报告", tool_call_id="c1", status="success")]})

    async def no_recovery(report, runtime):
        return report, None

    async def immediate(awaitable, **_kwargs):
        return await awaitable

    monkeypatch.setattr(sm, "_build_task_tool_impl", fake_impl)
    monkeypatch.setattr(sm, "_offload_subagent_report", no_recovery)
    monkeypatch.setattr(sm.asyncio, "wait_for", immediate)

    status, _report, error, meta = await sm._run_background_attempt(_record(), _runtime(), [], {}, {}, {})

    assert status == "completed"
    assert error == ""
    assert "report_path" not in meta


@pytest.mark.asyncio
async def test_follow_up_sync_runner_uses_registered_sync_task(monkeypatch):
    captured: dict = {}

    async def fake_spawn(**kwargs):
        captured.update(kwargs)
        return "spawned"

    async def fake_run_sync(service, record, run):
        return await run(record)

    async def fake_registered(*_args, **_kwargs):
        return "ran-sync"

    monkeypatch.setattr(sm, "_spawn_follow_up_task", fake_spawn)
    monkeypatch.setattr(sm, "_run_sync_follow_up", fake_run_sync)
    monkeypatch.setattr(sm, "_run_registered_sync_task", fake_registered)

    await sm._follow_up_task_action(
        task_id="task-1",
        message="追问",
        runtime=_runtime(),
        run_controls=None,
        specs=[_spec()],
        background=False,
        compiled={},
        background_runnables={},
    )
    result = await captured["sync_runner"](_Service(), _record(subagent_type="explore"))

    assert result == "ran-sync"


def test_subagent_middleware_static_prompt_without_placeholder(monkeypatch):
    monkeypatch.setattr(sm, "build_task_tool", lambda *_args, **_kwargs: object())

    middleware = sm.SubagentMiddleware([_spec()], system_prompt="固定提示词")

    assert middleware.system_prompt == "固定提示词"


@pytest.mark.asyncio
async def test_run_background_attempt_skips_offload_for_error_status(monkeypatch):
    async def fake_impl(*_args, **_kwargs):
        return Command(update={"messages": [ToolMessage(content="失败", tool_call_id="c1", status="error")]})

    async def forbidden_offload(*_args, **_kwargs):
        raise AssertionError("offload should be skipped")

    async def immediate(awaitable, **_kwargs):
        return await awaitable

    monkeypatch.setattr(sm, "_build_task_tool_impl", fake_impl)
    monkeypatch.setattr(sm, "_offload_subagent_report", forbidden_offload)
    monkeypatch.setattr(sm.asyncio, "wait_for", immediate)

    status, _report, error, _meta = await sm._run_background_attempt(_record(), _runtime(), [], {}, {}, {})

    assert status == "failed"
    assert error == "失败"


@pytest.mark.asyncio
async def test_follow_up_task_action_passes_sync_runner(monkeypatch):
    captured: dict = {}

    async def fake_spawn(**kwargs):
        captured.update(kwargs)
        return "spawned"

    monkeypatch.setattr(sm, "_spawn_follow_up_task", fake_spawn)

    result = await sm._follow_up_task_action(
        task_id="task-1",
        message="追问",
        runtime=_runtime(),
        run_controls=None,
        specs=[_spec()],
        background=True,
        compiled={},
        background_runnables={},
    )

    assert result == "spawned"
    assert captured["task_id"] == "task-1"
    assert callable(captured["runner_factory"])
    assert callable(captured["sync_runner"])


def test_sync_task_outcome_keeps_report_path_for_failed_status():
    command = Command(update={"messages": [ToolMessage(content="失败", tool_call_id="c1", status="error")]})
    status, _report, _error, meta = sm._sync_task_outcome(
        command, {"report_path": "/tmp/fail.md", "report_size_chars": 4}
    )

    assert status == "failed"
    assert meta["report_path"] == "/tmp/fail.md"


@pytest.mark.asyncio
async def test_run_registered_sync_task_loads_history(monkeypatch):
    service = _Service()
    captured: dict = {}

    async def no_watch(*_args, **_kwargs):
        return None

    async def fake_impl(*_args, **kwargs):
        captured["history"] = kwargs["execution"].history
        return Command(update={"messages": [ToolMessage(content="完成", tool_call_id="call-1", status="success")]})

    async def history_loader():
        return [AIMessage(content="历史", id="m1")]

    monkeypatch.setattr(sm, "_get_subagent_stream_writer", lambda *_args: None)
    monkeypatch.setattr(sm, "_watch_background_task", no_watch)
    monkeypatch.setattr(sm, "_read_task_lease_seconds", _async_return(30))
    monkeypatch.setattr(sm, "_build_task_tool_impl", fake_impl)

    await sm._run_registered_sync_task(
        service, _record(), [], {}, "explore", "任务", _runtime(), history_loader=history_loader
    )

    assert captured["history"][0].content == "历史"


@pytest.mark.asyncio
async def test_control_resume_returns_prepare_error():
    result = await sm._control_resume(
        "approve",
        _Service(),
        _record(status="running"),
        "task-1",
        decision="allow",
        conversation_id="conv-1",
        user_id="u1",
        runtime=_runtime(),
        specs=[],
        background_runnables={},
    )

    assert "没有待审批操作" in result


@pytest.mark.asyncio
async def test_route_subagent_tool_manage_and_built_tool_paths(monkeypatch):
    ctx = SimpleNamespace(specs=[], compiled={}, background_cache=SimpleNamespace(get=lambda: {}), run_controls=None)
    monkeypatch.setattr(sm, "manage_async_task", _async_value("managed"))
    manage_args = SimpleNamespace(
        action="list", task_id=None, task_ids=None, agent_id=None, status=None, wait_seconds=None
    )
    assert await sm._route_subagent_tool(ctx, _runtime(), manage=manage_args) == "managed"

    monkeypatch.setattr(sm, "_compile_subagent", lambda spec, run_controls=None: {"name": spec.name})
    monkeypatch.setattr(sm, "_route_subagent_tool", _async_value("routed"))
    tool = sm.build_task_tool([_spec()])
    result = await tool.coroutine(_runtime(), action="list")
    assert result == "routed"

    with pytest.raises(ValidationError):
        tool._parse_input("raw", None)
    parsed = tool._parse_input({"runtime": _runtime(), "action": "list"}, None)
    assert "runtime" in parsed


def test_subagent_middleware_prompt_and_wrap(monkeypatch):
    monkeypatch.setattr(sm, "build_task_tool", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(sm, "_default_system_prompt", lambda: "默认提示")

    middleware = sm.SubagentMiddleware([_spec()], system_prompt="请使用 {available_agents}")
    assert "explore" in middleware.system_prompt
    assert middleware.subagent_names == frozenset({"explore"})

    request = SimpleNamespace(system_message=None, override=lambda **kwargs: kwargs)

    def handler(value):
        return value

    wrapped = middleware.wrap_model_call(request, handler)
    assert wrapped["system_message"].content == "请使用 - explore: 分析子智能体"

    async def async_handler(value):
        return value

    awrapped = asyncio.run(middleware.awrap_model_call(request, async_handler))
    assert awrapped["system_message"].content


def test_compile_subagent_enables_approval_middleware(monkeypatch):
    captured: dict = {}

    monkeypatch.setattr(sm, "_subagent_system_prompt", lambda spec: "系统提示词")
    monkeypatch.setattr(sm, "create_context_usage_middleware", lambda **kwargs: "usage")
    monkeypatch.setattr(sm, "create_context_compression_middleware", lambda **kwargs: "compression")
    monkeypatch.setattr(sm, "create_subagent_control_middleware", lambda: "control")
    monkeypatch.setattr(sm, "resolve_approval_policies", lambda tools: {"policy": tools})
    monkeypatch.setattr(sm, "ask_tool_names", lambda policies: {"ask_tool"})
    monkeypatch.setattr(sm, "create_tool_approval_middleware", lambda tools, approval_policies: "approval")
    monkeypatch.setattr(sm, "create_subagent_execution_fence_middleware", lambda: "fence")
    monkeypatch.setattr(
        sm, "assemble_subagent_middleware", lambda *args, **kwargs: captured.setdefault("assemble", kwargs)
    )
    monkeypatch.setattr(sm, "create_agent", lambda model, **kwargs: captured.setdefault("agent", kwargs))

    spec = _spec(tools=[object()])
    sm._compile_subagent(spec, control_enabled=True)

    assert captured["assemble"]["control_middleware"] == "control"
    assert captured["assemble"]["approval_middleware"] == "approval"
    assert captured["assemble"]["execution_fence_middleware"] == "fence"


def test_compile_subagent_attaches_mcp_load_middleware(monkeypatch):
    captured: dict = {}

    monkeypatch.setattr(sm, "_subagent_system_prompt", lambda spec: "系统提示词")
    monkeypatch.setattr(sm, "create_context_usage_middleware", lambda **kwargs: "usage")
    monkeypatch.setattr(sm, "create_context_compression_middleware", lambda **kwargs: "compression")

    def _capture_load(**kwargs):
        captured["load"] = kwargs
        return "load"

    monkeypatch.setattr(sm, "MCPToolLoadMiddleware", _capture_load)
    monkeypatch.setattr(
        sm,
        "assemble_subagent_middleware",
        lambda *args, **kwargs: captured.setdefault("assemble", kwargs),
    )
    monkeypatch.setattr(sm, "create_agent", lambda model, **kwargs: captured.setdefault("agent", kwargs))

    tools = [
        SimpleNamespace(name="mcp_crm_lookup", metadata={"origin": "mcp"}),
        SimpleNamespace(name="mcp_tool_load"),
        SimpleNamespace(name="mcp_tool_call"),
    ]
    spec = _spec(tools=tools, mcp_load_active=True)
    sm._compile_subagent(spec)

    assert captured["load"]["load_active"] is True
    assert captured["load"]["allowed_names"] == frozenset({"mcp_crm_lookup"})
    assert captured["load"]["access_view"] == MCPAccessView(frozenset({"mcp_crm_lookup"}))
    assert captured["assemble"]["mcp_tool_load_middleware"] == "load"
    assert "loaded_tool_names" in sm.ChatDataSubAgentState.__annotations__


def test_compile_subagent_attaches_image_injection_middleware(monkeypatch):
    captured: dict = {}

    monkeypatch.setattr(sm, "_subagent_system_prompt", lambda spec: "系统提示词")
    monkeypatch.setattr(sm, "create_context_usage_middleware", lambda **kwargs: "usage")
    monkeypatch.setattr(sm, "create_context_compression_middleware", lambda **kwargs: "compression")

    def fake_image_injection(model_id, **kwargs):
        captured["image"] = {"model_id": model_id, **kwargs}
        return "image"

    monkeypatch.setattr(sm, "create_image_injection_middleware", fake_image_injection)
    monkeypatch.setattr(
        sm,
        "ContextRuntime",
        SimpleNamespace(create=lambda **kwargs: SimpleNamespace(request_budget="budget")),
    )
    monkeypatch.setattr(
        sm,
        "assemble_subagent_middleware",
        lambda *args, **kwargs: captured.setdefault("assemble", kwargs),
    )
    monkeypatch.setattr(sm, "create_agent", lambda model, **kwargs: captured.setdefault("agent", kwargs))

    sm._compile_subagent(_spec(model_id="m-1"))

    assert captured["image"] == {
        "model_id": "m-1",
        "state_schema": sm.ChatDataSubAgentState,
    }
    assert captured["assemble"]["image_injection_middleware"] == "image"


def test_compile_subagent_context_budget_uses_visible_tools(monkeypatch):
    captured: dict = {}
    tools = [
        SimpleNamespace(name="file_read"),
        SimpleNamespace(name="mcp_crm_lookup", metadata={"origin": "mcp"}),
        SimpleNamespace(name="mcp_tool_load"),
        SimpleNamespace(name="mcp_tool_call"),
    ]

    def fake_count_tools_tokens(tool_list):
        captured["counted"] = [tool.name for tool in tool_list]
        return 11

    monkeypatch.setattr(sm, "_subagent_system_prompt", lambda spec: "系统提示词")
    monkeypatch.setattr(sm, "count_tools_tokens", fake_count_tools_tokens)
    monkeypatch.setattr(
        sm,
        "create_context_usage_middleware",
        lambda **kwargs: captured.setdefault("usage", kwargs),
    )
    monkeypatch.setattr(
        sm,
        "create_context_compression_middleware",
        lambda **kwargs: captured.setdefault("compression", kwargs),
    )
    monkeypatch.setattr(
        sm,
        "assemble_subagent_middleware",
        lambda *args, **kwargs: captured.setdefault("assemble", kwargs),
    )
    monkeypatch.setattr(sm, "create_agent", lambda model, **kwargs: captured.setdefault("agent", kwargs))

    spec = _spec(tools=tools, mcp_load_active=True)
    sm._compile_subagent(spec)

    visible_names = ["file_read", "mcp_tool_load", "mcp_tool_call"]
    assert captured["counted"] == visible_names
    assert [tool.name for tool in captured["usage"]["tools"]] == visible_names
    assert [tool.name for tool in captured["compression"]["tools"]] == visible_names
    assert [tool.name for tool in captured["agent"]["tools"]] == [
        "file_read",
        "mcp_crm_lookup",
        "mcp_tool_load",
        "mcp_tool_call",
    ]


def test_subagent_budget_meta_excludes_hidden_mcp_tools(monkeypatch):
    monkeypatch.setattr(
        sm,
        "get_model_context_budget",
        lambda model_id: SimpleNamespace(
            compression_trigger_tokens=51_200,
            context_window=128_000,
        ),
    )
    counted: list[list[str]] = []

    def fake_count_tools_tokens(tools):
        counted.append([tool.name for tool in tools])
        return 3

    monkeypatch.setattr(sm, "count_tools_tokens", fake_count_tools_tokens)
    tools = [
        SimpleNamespace(name="file_read"),
        SimpleNamespace(name="mcp_crm_lookup", metadata={"origin": "mcp"}),
        SimpleNamespace(name="mcp_tool_load"),
        SimpleNamespace(name="mcp_tool_call"),
    ]

    sm._subagent_budget_meta(_spec(tools=tools, mcp_load_active=True), tools)

    assert counted == [["file_read", "mcp_tool_load", "mcp_tool_call"]]
