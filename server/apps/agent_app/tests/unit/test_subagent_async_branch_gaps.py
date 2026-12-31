"""subagent_async 残余分支：任务格式化、后台登记、追问与 manage 动作。"""

import asyncio
from types import SimpleNamespace

import pytest

from apps.agent_app.agent_core.contracts.subagent_task import (
    TERMINAL_TASK_STATUSES,
    SubagentSessionClosedError,
    SubagentTaskCapacityError,
)
from apps.agent_app.agent_core.middleware import subagent_async as sa


def _record(**overrides):
    values = {
        "task_id": "task-1",
        "conversation_id": "conv-1",
        "user_id": "u1",
        "owner_token": "owner-1",
        "status": "completed",
        "subagent_type": "explore",
        "label": "整理结论",
        "description": "整理结论",
        "report": "结论正文",
        "report_path": "",
        "error": "",
        "agent_id": "agent-1",
        "agent_session_id": "session-1",
        "parent_task_id": "",
        "turn_index": 1,
        "timeout_seconds": 60,
        "execution_mode": "background",
        "meta": {},
        "progress": {},
    }
    values.update(overrides)
    values["is_terminal"] = values["status"] in TERMINAL_TASK_STATUSES
    return SimpleNamespace(**values)


def _runtime(**overrides):
    values = {
        "state": {"conversation_id": "conv-1", "run_id": "run-1"},
        "context": {"user_id": "u1", "operator_name": "用户一"},
        "tool_call_id": "call-1",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class _Service:
    def __init__(self, **overrides):
        self.created: list[dict] = []
        self.finished: list[dict] = []
        self.saved: list[dict] = []
        self.registered_runners: list[tuple[str | None, object]] = []
        self.local_tasks: dict[str, asyncio.Task] = {}
        self.viewed: list[object] = []
        self.cancelled: list[tuple] = []
        self.create_record = _record()
        self.create_error: BaseException | None = None
        self.save_error: BaseException | None = None
        self.finish_record = _record(status="cancelled")
        self.finish_error: BaseException | None = None
        self.configure_result = _record(status="pending")
        self.start_result = _record(status="running")
        self.configure_error: BaseException | None = None
        self.tasks: dict[str, object] = {}
        self.session_state = SimpleNamespace(status="open")
        self.active: object | None = None
        self.latest: object | None = None
        self.list_records: list = []
        self.states: dict[str, object] = {}
        self.cancel_record = _record(status="cancelling")
        self.heartbeat_results: list = []
        self.heartbeat_calls = 0
        self.__dict__.update(overrides)

    async def create_task(self, **kwargs):
        self.created.append(kwargs)
        if self.create_error is not None:
            raise self.create_error
        return self.create_record

    async def save_task_recovery_runtime(self, task_id, owner_token, *, state, tool_call_id, context=None):
        self.saved.append(
            {
                "task_id": task_id,
                "state": state,
                "tool_call_id": tool_call_id,
                "context": context,
            }
        )
        if self.save_error is not None:
            raise self.save_error
        return self.create_record

    def register_recovery_runner(self, runner, *, task_id=None):
        self.registered_runners.append((task_id, runner))

    def snapshot_runtime(self, runtime):
        return SimpleNamespace(state=dict(runtime.state), tool_call_id=runtime.tool_call_id, context={})

    def register_local_task(self, task_id, task):
        self.local_tasks[task_id] = task

    async def finish_task(self, task_id, owner_token, **kwargs):
        self.finished.append({"task_id": task_id, **kwargs})
        if self.finish_error is not None:
            raise self.finish_error
        return self.finish_record

    async def mark_viewed(self, record):
        self.viewed.append(record)

    async def get_task(self, task_id, *, conversation_id=None, user_id=None):
        return self.tasks.get(task_id)

    async def get_session_state(self, session_id, *, conversation_id=None, user_id=None):
        return self.session_state

    async def find_active_task_in_session(self, session_id, *, conversation_id=None, user_id=None):
        return self.active

    async def get_latest_task_in_session(self, session_id, *, conversation_id=None, user_id=None):
        return self.latest

    async def configure_task_execution(self, task_id, owner_token, *, execution_mode):
        if self.configure_error is not None:
            raise self.configure_error
        return self.configure_result

    async def start_task(self, task_id, owner_token):
        return self.start_result

    async def cancel_task(self, conversation_id, user_id, task_id, operator_name, *, origin):
        self.cancelled.append((task_id, origin))
        return self.cancel_record

    async def list_tasks(self, conversation_id, user_id, *, statuses=None, limit=20):
        return self.list_records

    async def list_session_states(self, session_ids, *, conversation_id=None, user_id=None):
        return self.states

    async def heartbeat_task(self, task_id, owner_token, progress):
        self.heartbeat_calls += 1
        result = self.heartbeat_results.pop(0) if self.heartbeat_results else "running"
        return result


async def _noop_runner(record, snapshot):
    return None


def _install(monkeypatch, service):
    monkeypatch.setattr(sa, "_task_service", lambda: service)
    return service


def test_progress_text_renders_known_fields_and_default():
    record = _record(
        progress={
            "phase": "running",
            "tool_calls": 2,
            "running_tools": 1,
            "message_count": 4,
            "last_tool": "sql_query",
            "updated_at": "2026-01-01T00:00:00",
        }
    )

    text = sa._task_progress_text(record)

    assert "阶段=running" in text
    assert "工具调用=2" in text
    assert "执行中工具=1" in text
    assert "过程消息=4" in text
    assert "最近工具=sql_query" in text
    assert "更新于=" in text
    assert sa._task_progress_text(_record()) == "暂无进度明细"


def test_format_task_status_terminal_skips_progress():
    terminal = _record(status="completed", turn_index=2)
    running = _record(status="running", turn_index=1)

    assert "轮次=2" in sa._format_task_status(terminal)
    assert "暂无进度明细" not in sa._format_task_status(terminal)
    assert "暂无进度明细" in sa._format_task_status(running)


def test_list_format_handles_empty_and_closed_sessions():
    assert sa.format_subagent_task_list_summary([]) == "当前会话没有匹配的子智能体任务。"
    assert sa.format_subagent_agent_tasks("agent-1", []) == "没有找到子智能体 agent-1 的任务。"

    record = _record(status="completed")
    closed = {"session-1": "closed"}
    agent_list = sa.format_subagent_agent_list([record], session_statuses=closed)
    task_list = sa.format_subagent_agent_tasks("agent-1", [record], session_statuses=closed)

    assert "会话状态：已关闭（不可再追问）" in agent_list
    assert "会话状态：已关闭（不可再追问）" in task_list


def test_task_report_prefers_report_path_and_handles_closed_session():
    with_path = _record(report="正文" * 2000, report_path="/tmp/report.md")
    open_report = sa._format_task_report(_record(status="completed"))
    closed_report = sa._format_task_report(_record(status="completed"), session_status="closed")
    path_report = sa._format_task_report(with_path)

    assert "result_path=/tmp/report.md" in path_report
    assert "预览：" in path_report
    assert "继续追问" in open_report
    assert "会话已关闭" in closed_report


def test_read_conversation_context_generates_fallbacks():
    runtime = SimpleNamespace(state={}, context={}, tool_call_id="call-1")

    conversation_id, user_id, operator_name, parent_run_id = sa._read_conversation_context(runtime)

    assert conversation_id.startswith("unknown-")
    assert user_id is None
    assert operator_name == "系统"
    assert parent_run_id.startswith("standalone-")


@pytest.mark.asyncio
async def test_spawn_background_task_rejects_missing_identity_and_service(monkeypatch):
    _install(monkeypatch, _Service())
    with pytest.raises(ValueError, match="缺少用户身份"):
        await sa._spawn_background_task(
            subagent_type="explore",
            description="任务",
            label=None,
            runtime=_runtime(context={}),
            run_controls=None,
            runner_factory=_noop_runner,
        )

    _install(monkeypatch, None)
    with pytest.raises(ValueError, match="任务账本服务未初始化"):
        await sa._spawn_background_task(
            subagent_type="explore",
            description="任务",
            label=None,
            runtime=_runtime(),
            run_controls=None,
            runner_factory=_noop_runner,
        )


@pytest.mark.asyncio
async def test_spawn_background_task_maps_capacity_and_generic_errors(monkeypatch):
    service = _Service(create_error=SubagentTaskCapacityError("额度已满"))
    _install(monkeypatch, service)
    with pytest.raises(ValueError, match="额度已满"):
        await sa._spawn_background_task(
            subagent_type="explore",
            description="任务",
            label=None,
            runtime=_runtime(),
            run_controls=None,
            runner_factory=_noop_runner,
        )

    _install(monkeypatch, _Service(create_error=RuntimeError("db down")))
    with pytest.raises(ValueError, match="任务登记未成功"):
        await sa._spawn_background_task(
            subagent_type="explore",
            description="任务",
            label=None,
            runtime=_runtime(),
            run_controls=None,
            runner_factory=_noop_runner,
        )


@pytest.mark.asyncio
async def test_spawn_background_task_registers_runner_and_returns_message(monkeypatch):
    service = _install(monkeypatch, _Service())
    message = await sa._spawn_background_task(
        subagent_type="explore",
        description="任务",
        label="标签",
        runtime=_runtime(context={"user_id": "u1", "project_id": "project-1", "project_name": "项目一"}),
        run_controls=SimpleNamespace(owner_token="owner-1", run_id="run-1"),
        runner_factory=_noop_runner,
    )

    assert "已在后台启动" in message
    assert service.created[0]["conversation_id"] == "conv-1"
    assert service.created[0]["parent_owner_token"] == "owner-1"
    assert service.registered_runners[0][0] == "task-1"
    assert service.saved[0]["context"] == {
        "user_id": "u1",
        "project_id": "project-1",
        "project_name": "项目一",
    }
    await asyncio.gather(*service.local_tasks.values(), return_exceptions=True)


@pytest.mark.asyncio
async def test_launch_runner_recovery_failure_closes_task(monkeypatch):
    service = _Service(save_error=RuntimeError("db down"))
    _install(monkeypatch, service)

    with pytest.raises(ValueError, match="恢复上下文未能保存"):
        await sa._launch_task_runner_with_recovery(service, _record(), _runtime(), _noop_runner)

    assert service.finished[0]["status"] == "failed"
    assert "恢复上下文" in service.finished[0]["report"]


@pytest.mark.asyncio
async def test_launch_task_runner_logs_failure_and_cancelled_done_callbacks():
    service = _Service()

    async def failing(record, snapshot):
        raise RuntimeError("boom")

    sa._launch_task_runner(service, _record(), _runtime(), failing)
    await asyncio.gather(*service.local_tasks.values(), return_exceptions=True)

    async def hanging(record, snapshot):
        await asyncio.sleep(10)

    sa._launch_task_runner(service, _record(task_id="task-2"), _runtime(), hanging)
    service.local_tasks["task-2"].cancel()
    await asyncio.gather(*service.local_tasks.values(), return_exceptions=True)


@pytest.mark.asyncio
async def test_resolve_follow_up_target_returns_guard_errors(monkeypatch):
    _install(monkeypatch, _Service())

    no_user = await sa._resolve_follow_up_target(
        task_id="task-1",
        available_types={"explore"},
        runtime=_runtime(context={}),
        run_controls=None,
    )
    assert "缺少用户身份" in no_user

    _install(monkeypatch, None)
    no_service = await sa._resolve_follow_up_target(
        task_id="task-1",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
    )
    assert "任务账本服务未初始化" in no_service

    _install(monkeypatch, _Service())
    missing = await sa._resolve_follow_up_target(
        task_id="task-1",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
    )
    assert "不存在" in missing


@pytest.mark.asyncio
async def test_resolve_follow_up_target_checks_session_and_capabilities(monkeypatch):
    target = _record(status="completed")
    service = _install(monkeypatch, _Service(tasks={"task-1": target}))
    service.session_state = SimpleNamespace(status="closed")
    closed = await sa._resolve_follow_up_target(
        task_id="task-1", available_types={"explore"}, runtime=_runtime(), run_controls=None
    )
    assert "已关闭" in closed

    service.session_state = SimpleNamespace(status="open")
    running = _record(status="running")
    service.tasks["task-1"] = running
    busy = await sa._resolve_follow_up_target(
        task_id="task-1", available_types={"explore"}, runtime=_runtime(), run_controls=None
    )
    assert "仍在执行" in busy

    service.tasks["task-1"] = target
    disabled = await sa._resolve_follow_up_target(
        task_id="task-1", available_types={"general"}, runtime=_runtime(), run_controls=None
    )
    assert "未启用" in disabled

    service.active = _record(task_id="task-active", status="running")
    active = await sa._resolve_follow_up_target(
        task_id="task-1", available_types={"explore"}, runtime=_runtime(), run_controls=None
    )
    assert "进行中的追问任务" in active


@pytest.mark.asyncio
async def test_resolve_follow_up_target_falls_back_to_target_when_latest_is_older(monkeypatch):
    target = _record(status="completed", turn_index=2)
    service = _install(monkeypatch, _Service(tasks={"task-1": target}))
    service.latest = _record(task_id="task-old", turn_index=1)

    resolved = await sa._resolve_follow_up_target(
        task_id="task-1", available_types={"explore"}, runtime=_runtime(), run_controls=None
    )

    assert isinstance(resolved, sa._FollowUpTarget)
    assert resolved.base is target
    assert resolved.operator_name == "用户一"


@pytest.mark.asyncio
async def test_close_aborted_sync_task_marks_viewed_and_swallows_errors():
    service = _Service(finish_record=_record(status="cancelled"))
    await sa._close_aborted_sync_task(service, _record())
    assert service.viewed

    failing = _Service(finish_error=RuntimeError("db down"))
    await sa._close_aborted_sync_task(failing, _record())


@pytest.mark.asyncio
async def test_start_registered_sync_follow_up_handles_failures():
    failing = _Service(configure_error=RuntimeError("db down"))
    assert await sa._start_registered_sync_follow_up(failing, _record()) is None
    assert failing.finished[0]["status"] == "cancelled"

    missing_configure = _Service(configure_result=None)
    assert await sa._start_registered_sync_follow_up(missing_configure, _record()) is None

    missing_start = _Service(start_result=None)
    assert await sa._start_registered_sync_follow_up(missing_start, _record()) is None

    started = _record(status="running")
    ok = _Service(start_result=started)
    assert await sa._start_registered_sync_follow_up(ok, _record()) is started


@pytest.mark.asyncio
async def test_run_sync_follow_up_reports_state_change(monkeypatch):
    service = _Service(start_result=None)
    result = await sa._run_sync_follow_up(service, _record(), lambda record: None)
    assert "状态已变化" in result

    started = _record(status="running")

    async def runner(record):
        return f"done:{record.task_id}"

    assert await sa._run_sync_follow_up(_Service(start_result=started), _record(), runner) == "done:task-1"


@pytest.mark.asyncio
async def test_spawn_follow_up_task_validates_inputs(monkeypatch):
    _install(monkeypatch, _Service())
    assert "需要提供 task_id" in await sa._spawn_follow_up_task(
        task_id=" ",
        message="追问",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
        background=True,
        runner_factory=_noop_runner,
    )
    assert "需要提供 message" in await sa._spawn_follow_up_task(
        task_id="task-1",
        message="",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
        background=True,
        runner_factory=_noop_runner,
    )
    assert "同步执行器未初始化" in await sa._spawn_follow_up_task(
        task_id="task-1",
        message="追问",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
        background=False,
        runner_factory=_noop_runner,
    )


@pytest.mark.asyncio
async def test_spawn_follow_up_task_returns_resolver_and_create_errors(monkeypatch):
    service = _install(monkeypatch, _Service())
    assert "不存在" in await sa._spawn_follow_up_task(
        task_id="missing",
        message="追问",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
        background=True,
        runner_factory=_noop_runner,
    )

    target = _record(status="completed")
    service.tasks["task-1"] = target
    service.create_error = SubagentTaskCapacityError("额度已满")
    assert "额度已满" in await sa._spawn_follow_up_task(
        task_id="task-1",
        message="追问",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
        background=True,
        runner_factory=_noop_runner,
    )

    service.create_error = SubagentSessionClosedError("会话已关闭")
    assert "会话已关闭" in await sa._spawn_follow_up_task(
        task_id="task-1",
        message="追问",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
        background=True,
        runner_factory=_noop_runner,
    )

    service.create_error = RuntimeError("db down")
    assert "任务登记未成功" in await sa._spawn_follow_up_task(
        task_id="task-1",
        message="追问",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
        background=True,
        runner_factory=_noop_runner,
    )


@pytest.mark.asyncio
async def test_spawn_follow_up_task_supports_sync_and_background(monkeypatch):
    target = _record(status="completed", turn_index=1)
    follow = _record(task_id="task-2", turn_index=2)
    service = _install(monkeypatch, _Service(tasks={"task-1": target}, create_record=follow))

    async def sync_runner(svc, record):
        return f"sync:{record.task_id}"

    assert (
        await sa._spawn_follow_up_task(
            task_id="task-1",
            message="追问",
            available_types={"explore"},
            runtime=_runtime(),
            run_controls=SimpleNamespace(owner_token="owner-1"),
            background=False,
            runner_factory=_noop_runner,
            sync_runner=sync_runner,
        )
        == "sync:task-2"
    )

    message = await sa._spawn_follow_up_task(
        task_id="task-1",
        message="追问",
        available_types={"explore"},
        runtime=_runtime(),
        run_controls=None,
        background=True,
        runner_factory=_noop_runner,
    )
    assert "第 2 轮追问" in message
    await asyncio.gather(*service.local_tasks.values(), return_exceptions=True)


@pytest.mark.asyncio
async def test_check_async_task_all_branches(monkeypatch):
    service = _Service()
    assert "需要提供 task_id" in await sa._check_async_task(service, conversation_id="conv-1", user_id="u1", task_id="")
    assert "缺少用户身份" in await sa._check_async_task(
        service, conversation_id="conv-1", user_id=None, task_id="task-1"
    )
    assert "不存在" in await sa._check_async_task(service, conversation_id="conv-1", user_id="u1", task_id="task-1")

    terminal = _record(status="completed")
    service.tasks["task-1"] = terminal
    report = await sa._check_async_task(service, conversation_id="conv-1", user_id="u1", task_id="task-1")
    assert "结论正文" in report
    assert service.viewed == [terminal]

    service.tasks["task-2"] = _record(task_id="task-2", status="running")
    status = await sa._check_async_task(service, conversation_id="conv-1", user_id="u1", task_id="task-2")
    assert "[执行中]" in status


@pytest.mark.asyncio
async def test_cancel_async_task_all_branches():
    service = _Service()
    assert "需要提供 task_id" in await sa._cancel_async_task(
        service, conversation_id="conv-1", user_id="u1", operator_name="用户一", task_id=None
    )
    assert "缺少用户身份" in await sa._cancel_async_task(
        service, conversation_id="conv-1", user_id=None, operator_name="用户一", task_id="task-1"
    )

    service.cancel_record = None
    assert "不存在" in await sa._cancel_async_task(
        service, conversation_id="conv-1", user_id="u1", operator_name="用户一", task_id="task-1"
    )

    service.cancel_record = _record(status="completed")
    assert "无需取消" in await sa._cancel_async_task(
        service, conversation_id="conv-1", user_id="u1", operator_name="用户一", task_id="task-1"
    )

    service.cancel_record = _record(status="cancelling")
    assert "已提交取消请求" in await sa._cancel_async_task(
        service, conversation_id="conv-1", user_id="u1", operator_name="用户一", task_id="task-1"
    )


@pytest.mark.asyncio
async def test_list_async_tasks_all_branches():
    service = _Service()
    assert "缺少用户身份" in await sa._list_async_tasks(
        service, conversation_id="conv-1", user_id=None, agent_id=None, status=None, limit=20
    )
    assert "没有匹配" in await sa._list_async_tasks(
        service, conversation_id="conv-1", user_id="u1", agent_id=None, status=None, limit=20
    )

    service.list_records = [
        _record(task_id="task-1", agent_id="agent-1"),
        _record(task_id="task-2", agent_id="agent-2"),
    ]
    service.states = {"session-1": SimpleNamespace(status="closed")}
    matched = await sa._list_async_tasks(
        service, conversation_id="conv-1", user_id="u1", agent_id="agent-1", status=None, limit=2
    )
    assert "task_id=task-1" in matched
    assert "仅扫描最近 2 条任务" in matched

    unmatched = await sa._list_async_tasks(
        service, conversation_id="conv-1", user_id="u1", agent_id="agent-x", status=None, limit=20
    )
    assert "没有找到子智能体 agent-x 的任务" in unmatched

    overview = await sa._list_async_tasks(
        service, conversation_id="conv-1", user_id="u1", agent_id=None, status="completed", limit=20
    )
    assert "最近匹配 task_id" in overview


@pytest.mark.asyncio
async def test_wait_async_tasks_validates_inputs_and_returns_reports():
    service = _Service()
    assert "缺少用户身份" in await sa._wait_async_tasks(
        service, conversation_id="conv-1", user_id=None, task_ids=["task-1"], timeout_seconds=1
    )
    assert "需要提供 task_ids" in await sa._wait_async_tasks(
        service, conversation_id="conv-1", user_id="u1", task_ids=["", " "], timeout_seconds=1
    )

    service.tasks["task-1"] = _record(status="completed")
    report = await sa._wait_async_tasks(
        service, conversation_id="conv-1", user_id="u1", task_ids=["task-1"], timeout_seconds=1
    )
    assert "结论正文" in report
    assert service.viewed


@pytest.mark.asyncio
async def test_manage_async_task_dispatches_actions(monkeypatch):
    _install(monkeypatch, None)
    assert "任务服务未初始化" in await sa.manage_async_task("list", runtime=_runtime())

    service = _install(monkeypatch, _Service())
    service.tasks["task-1"] = _record(status="completed")
    assert "需要提供 task_id" in await sa.manage_async_task("check", runtime=_runtime())
    assert "结论正文" in await sa.manage_async_task("check", runtime=_runtime(), task_id="task-1")
    assert "需要提供 task_ids" in await sa.manage_async_task("wait", runtime=_runtime())
    assert "需要提供 task_id" in await sa.manage_async_task("cancel", runtime=_runtime())
    assert "没有匹配" in await sa.manage_async_task("list", runtime=_runtime())
    assert "不支持的操作" in await sa.manage_async_task("unknown", runtime=_runtime())


@pytest.mark.asyncio
async def test_wait_for_task_views_missing_timeout_and_terminal(monkeypatch):
    service = _Service()
    monkeypatch.setattr(sa, "WAIT_POLL_SECONDS", 0)

    missing = await sa._wait_for_task_views(
        service, ["task-1"], conversation_id="conv-1", user_id="u1", timeout_seconds=0
    )
    assert "不存在" in missing

    service.tasks["task-1"] = _record(status="running", progress={"phase": "running"})
    timeout = await sa._wait_for_task_views(
        service, ["task-1"], conversation_id="conv-1", user_id="u1", timeout_seconds=0
    )
    assert "等待超时" in timeout

    service.tasks["task-1"] = _record(status="completed")
    service.states = {"session-1": SimpleNamespace(status="open")}
    report = await sa._wait_for_task_views(
        service, ["task-1"], conversation_id="conv-1", user_id="u1", timeout_seconds=1
    )
    assert "结论正文" in report


@pytest.mark.asyncio
async def test_load_task_views_returns_missing_id():
    service = _Service()
    service.tasks["task-1"] = _record()

    records, missing = await sa._load_task_views(service, ["task-1", "task-2"], conversation_id="conv-1", user_id="u1")

    assert records == []
    assert missing == "task-2"


def test_stream_writer_and_small_helpers(monkeypatch):
    assert sa._get_subagent_stream_writer(False, lambda: object()) is None
    assert sa._get_subagent_stream_writer(True, lambda: "writer") == "writer"
    assert sa._get_subagent_stream_writer(True, lambda: 1 / 0) is None
    assert sa._append_partial_report("正文", "") == "正文"
    assert "中断前已产出的内容" in sa._append_partial_report("正文", "片段")
    sa._cancel_running_task(None, "reason")


def test_task_service_helper_reads_contract_factory(monkeypatch):
    monkeypatch.setattr(sa, "get_subagent_task_service", lambda: None)
    assert sa._task_service() is None

    sentinel = object()
    monkeypatch.setattr(sa, "get_subagent_task_service", lambda: sentinel)
    assert sa._task_service() is sentinel


def test_task_report_without_terminal_or_closed_session_has_no_hint():
    report = sa._format_task_report(_record(status="running"))

    assert "继续追问" not in report
    assert "会话已关闭" not in report


@pytest.mark.asyncio
async def test_resolve_follow_up_target_keeps_newer_latest_base(monkeypatch):
    target = _record(status="completed", turn_index=2)
    latest = _record(task_id="task-latest", turn_index=3)
    service = _install(monkeypatch, _Service(tasks={"task-1": target}))
    service.latest = latest

    resolved = await sa._resolve_follow_up_target(
        task_id="task-1", available_types={"explore"}, runtime=_runtime(), run_controls=None
    )

    assert resolved.base is latest


@pytest.mark.asyncio
async def test_close_aborted_sync_task_skips_non_terminal_finish():
    service = _Service(finish_record=_record(status="running"))
    await sa._close_aborted_sync_task(service, _record())
    assert service.viewed == []


@pytest.mark.asyncio
async def test_wait_for_task_views_polls_before_deadline(monkeypatch):
    service = _Service()
    service.tasks["task-1"] = _record(status="running", progress={"phase": "running"})
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(sa, "WAIT_POLL_SECONDS", 0.0)
    monkeypatch.setattr(sa.asyncio, "sleep", fake_sleep)

    result = await sa._wait_for_task_views(
        service, ["task-1"], conversation_id="conv-1", user_id="u1", timeout_seconds=0.001
    )

    assert "等待超时" in result
    assert sleeps


@pytest.mark.asyncio
async def test_watch_background_task_continues_after_successful_running_heartbeat(monkeypatch):
    monkeypatch.setattr(sa, "TASK_HEARTBEAT_SECONDS", 0.01)
    reasons: list[str] = []

    async def run():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError as exc:
            reasons.append(str(exc.args[0]) if exc.args else "")
            raise

    running = asyncio.create_task(run())
    heartbeat_results = [True, False]

    async def heartbeat_once(_task_id, _owner_token, _progress, _service, *, timeout):
        ok = heartbeat_results.pop(0) if heartbeat_results else False
        return ok, "running" if ok else None

    monkeypatch.setattr(sa, "_heartbeat_once", heartbeat_once)
    watcher = asyncio.create_task(
        sa._watch_background_task(
            "task-1",
            "owner-1",
            {},
            running,
            _Service(),
            lease_seconds=0.05,
            lease_started_at=asyncio.get_running_loop().time(),
        )
    )

    done, _pending = await asyncio.wait({running}, timeout=1.0)
    assert done == {running}
    assert reasons == ["subagent_lease_lost"]
    watcher.cancel()
    await asyncio.gather(watcher, return_exceptions=True)
