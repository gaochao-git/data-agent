"""subagent_task_service 生命周期补测：启动/心跳、插话、收口、取消与租约回收。"""

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from apps.agent_app.agent_core.contracts.subagent_task import (
    SubagentTaskCapacityError,
    SubagentTaskLeaseLostError,
)
from apps.agent_app.agent_service.daos.subagent_session_dao import subagent_session_dao
from apps.agent_app.agent_service.run.agent_inbox_service import AgentRunNotActiveError
from apps.agent_app.agent_service.run.subagent_recovery import MAX_TASK_RECOVERY_ATTEMPTS, recovery_runtime
from apps.agent_app.tests.unit.subagent_test_support import CONV, USER, create_subagent_harness
from utils.models import ChatDataAgentInbox, ChatDataSubagentSession


@pytest.fixture()
def harness(monkeypatch, tmp_path):
    with create_subagent_harness(monkeypatch, tmp_path) as ctx:
        yield ctx


async def _create(harness, **overrides):
    values = {
        "conversation_id": CONV,
        "user_id": USER,
        "parent_run_id": "run-parent",
        "subagent_type": "explore",
        "description": "整理结论",
        "label": "任务标签",
        "parent_tool_call_id": "call-parent",
        "parent_owner_token": "parent-owner",
        "operator_name": "用户一",
    }
    values.update(overrides)
    return await harness.service.create_task(**values)


async def _start(harness, record):
    started = await harness.service.start_task(record.task_id, record.owner_token or "")
    assert started is not None
    return started


async def _expire_lease(harness, task_id):
    async with harness.get_session() as session:
        row = (
            await session.execute(select(ChatDataAgentInbox).where(ChatDataAgentInbox.message_id == task_id))
        ).scalar_one()
        row.lease_expire_time = datetime.now() - timedelta(seconds=5)


async def _patch_meta(harness, task_id, **values):
    async with harness.get_session() as session:
        row = (
            await session.execute(select(ChatDataAgentInbox).where(ChatDataAgentInbox.message_id == task_id))
        ).scalar_one()
        meta = json.loads(row.record_meta or "{}")
        meta.update(values)
        row.record_meta = json.dumps(meta, ensure_ascii=False)


@pytest.mark.asyncio
async def test_configure_execution_and_save_recovery_runtime(harness):
    await harness.create_conversation()
    record = await _create(harness)

    configured = await harness.service.configure_task_execution(
        record.task_id, record.owner_token or "", execution_mode="sync"
    )
    assert configured is not None
    assert configured.execution_mode == "sync"
    assert configured.notify_on_finish is False
    assert await harness.service.configure_task_execution(record.task_id, "wrong", execution_mode="sync") is None

    saved = await harness.service.save_task_recovery_runtime(
        record.task_id,
        record.owner_token or "",
        state={"conversation_id": CONV},
        tool_call_id="call-1",
    )
    assert saved is not None
    assert saved.meta["recovery_runtime"] == {
        "state": {"conversation_id": CONV},
        "tool_call_id": "call-1",
    }
    restored = recovery_runtime(saved)
    assert restored is not None
    assert restored.context == {"user_id": USER, "operator_name": "用户一"}
    assert (
        await harness.service.save_task_recovery_runtime(record.task_id, "wrong", state={}, tool_call_id=None) is None
    )


@pytest.mark.asyncio
async def test_save_recovery_runtime_preserves_project_context(harness):
    await harness.create_conversation()
    record = await _create(harness)

    saved = await harness.service.save_task_recovery_runtime(
        record.task_id,
        record.owner_token or "",
        state={"conversation_id": CONV},
        tool_call_id="call-1",
        context={
            "user_id": USER,
            "operator_name": "用户一",
            "project_id": "project-1",
            "project_name": "项目一",
            "conversation_id": CONV,
        },
    )

    assert saved is not None
    assert saved.meta["recovery_runtime"]["context"] == {
        "user_id": USER,
        "operator_name": "用户一",
        "project_id": "project-1",
        "project_name": "项目一",
    }
    restored = recovery_runtime(saved)
    assert restored is not None
    assert restored.context == {
        "user_id": USER,
        "operator_name": "用户一",
        "project_id": "project-1",
        "project_name": "项目一",
    }


@pytest.mark.asyncio
async def test_start_heartbeat_and_owner_fence(harness):
    await harness.create_conversation()
    record = await _create(harness)
    assert await harness.service.start_task(record.task_id, "wrong") is None
    started = await _start(harness, record)
    assert started.status == "running"

    status = await harness.service.heartbeat_task(record.task_id, record.owner_token or "", {"phase": "running"})
    refreshed = await harness.service.get_task(record.task_id)
    assert status == "running"
    assert refreshed is not None and refreshed.progress["phase"] == "running"
    assert await harness.service.heartbeat_task(record.task_id, "wrong", {}) is None

    await harness.service.assert_task_owner(record.task_id, record.owner_token or "")
    with pytest.raises(SubagentTaskLeaseLostError):
        await harness.service.assert_task_owner(record.task_id, "wrong")

    await harness.service.cancel_task(CONV, USER, record.task_id, "用户一")
    assert await harness.service.heartbeat_task(record.task_id, record.owner_token or "", {}) == "cancelling"

    pending = await _create(harness)
    assert await harness.service.heartbeat_task(pending.task_id, pending.owner_token or "", {}) == "pending"


@pytest.mark.asyncio
async def test_steer_queue_enqueue_and_claim(harness):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)

    assert (
        await harness.service.enqueue_steer_message(
            started.task_id, conversation_id=CONV, user_id=USER, message=" ", operator_name="用户一"
        )
        is None
    )
    queued = await harness.service.enqueue_steer_message(
        started.task_id, conversation_id=CONV, user_id=USER, message="补充说明", operator_name="用户一"
    )
    assert queued is not None and queued.meta["steer_queue"][0]["message"] == "补充说明"
    assert await harness.service.claim_steer_messages(record.task_id, "wrong") == []
    assert await harness.service.claim_steer_messages(record.task_id, started.owner_token or "") == ["补充说明"]
    assert await harness.service.claim_steer_messages(record.task_id, started.owner_token or "") == []

    finished = await harness.service.finish_task(
        record.task_id, started.owner_token or "", status="completed", report="完成"
    )
    assert finished is not None
    assert (
        await harness.service.enqueue_steer_message(
            record.task_id, conversation_id=CONV, user_id=USER, message="再补", operator_name="用户一"
        )
        is None
    )


@pytest.mark.asyncio
async def test_suspend_and_resume_guards(harness):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)

    with pytest.raises(ValueError, match="不支持的挂起状态"):
        await harness.service.suspend_task(started.task_id, started.owner_token or "", status="running")
    assert (
        await harness.service.suspend_task(started.task_id, "wrong", status="waiting_approval", interrupt_payload={})
        is None
    )

    suspended = await harness.service.suspend_task(
        started.task_id,
        started.owner_token or "",
        status="waiting_approval",
        interrupt_payload={"kind": "approval"},
    )
    assert suspended is not None and suspended.status == "waiting_approval"
    assert suspended.meta["pending_interrupt"] == {"kind": "approval"}

    assert (
        await harness.service.resume_task("missing-task", conversation_id=CONV, user_id=USER, resume_value={}) is None
    )
    resumed = await harness.service.resume_task(
        suspended.task_id, conversation_id=CONV, user_id=USER, resume_value={"kind": "approval"}
    )
    assert resumed is not None and resumed[0].status == "running"

    cancelling = await harness.service.cancel_task(CONV, USER, suspended.task_id, "用户一")
    assert cancelling is not None and cancelling.status == "cancelling"
    still_cancelling = await harness.service.suspend_task(
        suspended.task_id,
        resumed[0].owner_token or "",
        status="waiting_approval",
        interrupt_payload={},
    )
    assert still_cancelling is not None and still_cancelling.status == "cancelling"


@pytest.mark.asyncio
async def test_finish_task_guards_sync_mode_and_history_failures(harness):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)

    assert await harness.service.finish_task(record.task_id, "wrong", status="completed", report="x") is None

    first = await harness.service.finish_task(
        record.task_id, started.owner_token or "", status="completed", report="第一次"
    )
    async with harness.get_session() as session:
        row = (
            await session.execute(select(ChatDataAgentInbox).where(ChatDataAgentInbox.message_id == record.task_id))
        ).scalar_one()
        row.owner_token = started.owner_token
    second = await harness.service.finish_task(
        record.task_id, started.owner_token or "", status="completed", report="第二次"
    )
    assert first is not None and second is not None and second.report == "第一次"

    sync = await _create(harness)
    await harness.service.configure_task_execution(sync.task_id, sync.owner_token or "", execution_mode="sync")
    sync_started = await _start(harness, sync)
    finished = await harness.service.finish_task(
        sync.task_id,
        sync_started.owner_token or "",
        status="completed",
        report="同步完成",
        history=[{"type": "human", "content": "问题"}],
    )
    assert finished is not None and finished.notified_at is not None

    async with harness.get_session() as session:
        assert (
            await harness.service._save_session_history(
                session,
                {},
                [{"type": "human", "content": "x"}],
                datetime.now(),
                conversation_id=CONV,
                user_id=USER,
                task_id="task-1",
            )
            is None
        )
        assert (
            await harness.service._save_session_history(
                session,
                {"agent_session_id": "session-1"},
                [object()],
                datetime.now(),
                conversation_id=CONV,
                user_id=USER,
                task_id="task-1",
            )
            is None
        )
        await harness.service._save_session_history(
            session,
            {"agent_session_id": "session-2", "turn_index": "bad"},
            [],
            datetime.now(),
            conversation_id=CONV,
            user_id=USER,
            task_id="task-1",
        )


@pytest.mark.asyncio
async def test_cancel_task_pending_running_and_terminal(harness):
    await harness.create_conversation()
    pending = await _create(harness)
    cancelled = await harness.service.cancel_task(CONV, USER, pending.task_id, "用户一")
    assert cancelled is not None and cancelled.status == "cancelled"
    again = await harness.service.cancel_task(CONV, USER, pending.task_id, "用户一")
    assert again is not None and again.status == "cancelled"
    assert await harness.service.cancel_task(CONV, USER, "missing", "用户一") is None

    running_record = await _create(harness)
    started = await _start(harness, running_record)
    cancelling = await harness.service.cancel_task(CONV, USER, started.task_id, "用户一", origin="agent")
    assert cancelling is not None and cancelling.status == "cancelling"
    user_cancel = await harness.service.cancel_task(CONV, USER, started.task_id, "用户一", origin="user")
    assert user_cancel is not None
    assert user_cancel.meta["cancel_origin"] == "user"


@pytest.mark.asyncio
async def test_session_helpers_handle_missing_and_corrupted_rows(harness):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)

    assert (
        await harness.service.find_active_task_in_session(started.agent_session_id, conversation_id=CONV, user_id=USER)
        is not None
    )

    async def broken_get(*_args, **_kwargs):
        raise RuntimeError("db down")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(subagent_session_dao, "get", broken_get)
        assert (
            await harness.service.get_latest_task_in_session(
                started.agent_session_id, conversation_id=CONV, user_id=USER
            )
            is None
        )
        assert (
            await harness.service.list_session_states([started.agent_session_id], conversation_id=CONV, user_id=USER)
            == {}
        )

    async with harness.get_session() as session:
        session.add(
            ChatDataSubagentSession(
                session_id="corrupted",
                conversation_id=CONV,
                user_id=USER,
                latest_task_id=record.task_id,
                turn_count=1,
                messages_json="{bad",
                session_status="open",
                create_time=datetime.now(),
            )
        )
        session.add(
            ChatDataSubagentSession(
                session_id="not-list",
                conversation_id=CONV,
                user_id=USER,
                latest_task_id=record.task_id,
                turn_count=1,
                messages_json=json.dumps({"a": 1}),
                session_status="open",
                create_time=datetime.now(),
            )
        )

    assert await harness.service.load_session_messages("corrupted", conversation_id=CONV, user_id=USER) == []
    assert await harness.service.load_session_messages("not-list", conversation_id=CONV, user_id=USER) == []
    assert (
        await harness.service.load_session_messages(
            "corrupted", conversation_id=CONV, user_id=USER, expected_turn_index=5
        )
        == []
    )


@pytest.mark.asyncio
async def test_close_session_requires_existing_thread(harness):
    await harness.create_conversation()
    record = await _create(harness)

    with pytest.raises(AgentRunNotActiveError):
        await harness.service.close_session(
            record.task_id, conversation_id="missing-conv", user_id=USER, operator_name="用户一"
        )


@pytest.mark.asyncio
async def test_reap_expired_pending_defers_then_marks_lost(harness):
    await harness.create_conversation()
    record = await _create(harness)
    await _expire_lease(harness, record.task_id)

    assert await harness.service.reap_expired_tasks(limit=10) == 0
    deferred = await harness.service.get_task(record.task_id)
    assert deferred is not None and deferred.meta.get("recovery_wait_started_at")

    await _patch_meta(
        harness,
        record.task_id,
        recovery_wait_started_at=(datetime.now() - timedelta(seconds=3600)).isoformat(),
    )
    assert await harness.service.reap_expired_tasks(limit=10) == 1
    lost = await harness.service.get_task(record.task_id)
    assert lost is not None and lost.status == "lost"


@pytest.mark.asyncio
async def test_reap_expired_running_recovers_with_registered_runner(harness):
    await harness.create_conversation()
    record = await _create(harness)
    saved = await harness.service.save_task_recovery_runtime(
        record.task_id,
        record.owner_token or "",
        state={"conversation_id": CONV},
        tool_call_id="call-1",
        context={
            "user_id": USER,
            "operator_name": "用户一",
            "project_id": "project-1",
            "project_name": "项目一",
        },
    )
    assert saved is not None
    started = await _start(harness, record)
    calls: list[str] = []
    recovered_contexts: list[dict] = []

    async def runner(recovered, runtime):
        calls.append(recovered.task_id)
        recovered_contexts.append(runtime.context)

    harness.service.register_recovery_runner(runner, task_id=started.task_id)
    await _expire_lease(harness, started.task_id)

    assert await harness.service.reap_expired_tasks(limit=10) == 1
    for task in list(harness.service._local_tasks.values()):
        await asyncio.gather(task, return_exceptions=True)
    recovered = await harness.service.get_task(started.task_id)
    assert recovered is not None and recovered.status == "running"
    assert calls == [started.task_id]
    assert recovered_contexts == [
        {
            "user_id": USER,
            "operator_name": "用户一",
            "project_id": "project-1",
            "project_name": "项目一",
        }
    ]


@pytest.mark.asyncio
async def test_reap_expired_terminal_marks_lost_and_notifies(harness):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)
    await _patch_meta(harness, started.task_id, recovery_count=MAX_TASK_RECOVERY_ATTEMPTS)
    await _expire_lease(harness, started.task_id)

    assert await harness.service.reap_expired_tasks(limit=10) == 1
    lost = await harness.service.get_task(started.task_id)
    assert lost is not None and lost.status == "lost"
    assert lost.meta.get("finished_at")


@pytest.mark.asyncio
async def test_reap_pending_start_without_runtime_finishes_lost(harness):
    await harness.create_conversation()
    record = await _create(harness)
    calls: list[str] = []

    async def runner(recovered, runtime):
        calls.append(recovered.task_id)

    harness.service.register_recovery_runner(runner, task_id=record.task_id)
    await _expire_lease(harness, record.task_id)

    assert await harness.service.reap_expired_tasks(limit=10) == 1
    lost = await harness.service.get_task(record.task_id)
    assert lost is not None and lost.status == "lost"
    assert calls == []


@pytest.mark.asyncio
async def test_load_session_messages_missing_row_returns_empty(harness):
    await harness.create_conversation()

    assert await harness.service.load_session_messages("missing-session", conversation_id=CONV, user_id=USER) == []


@pytest.mark.asyncio
async def test_claim_steer_for_pending_task_returns_empty(harness):
    await harness.create_conversation()
    pending = await _create(harness)

    assert await harness.service.claim_steer_messages(pending.task_id, pending.owner_token or "") == []


@pytest.mark.asyncio
async def test_check_capacity_reraises_non_schema_errors(harness, monkeypatch):
    async def broken_count(*_args, **_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(harness.service._dao, "count_subagents", broken_count)
    async with harness.get_session() as session:
        with pytest.raises(RuntimeError, match="db down"):
            await harness.service._check_capacity(
                session,
                conversation_id=CONV,
                user_id=USER,
                max_active=5,
                max_subagents_per_conversation=1,
                continuing=False,
            )


@pytest.mark.asyncio
async def test_reap_skips_vanished_terminal_record(harness, monkeypatch):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)
    await _patch_meta(harness, started.task_id, recovery_count=MAX_TASK_RECOVERY_ATTEMPTS)
    await _expire_lease(harness, started.task_id)

    async def vanished(*_args, **_kwargs):
        return None

    monkeypatch.setattr(harness.service, "get_task", vanished)
    assert await harness.service.reap_expired_tasks(limit=10) == 1


@pytest.mark.asyncio
async def test_reap_notify_failure_is_swallowed(harness, monkeypatch):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)
    await _patch_meta(harness, started.task_id, recovery_count=MAX_TASK_RECOVERY_ATTEMPTS)
    await _expire_lease(harness, started.task_id)

    async def failing_emit(*_args, **_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(harness.service, "_emit_event_in_session", failing_emit)
    assert await harness.service.reap_expired_tasks(limit=10) == 1


@pytest.mark.asyncio
async def test_create_task_requires_existing_conversation(harness):
    await harness.create_conversation()
    with pytest.raises(AgentRunNotActiveError):
        await _create(harness, conversation_id="missing-conv")


@pytest.mark.asyncio
async def test_create_event_writer_builds_task_stream_writer(harness):
    writer = harness.service.create_event_writer(SimpleNamespace(task_id="task-1", conversation_id=CONV, user_id=USER))

    assert writer is not None


@pytest.mark.asyncio
async def test_shutdown_without_local_tasks_is_noop(harness):
    await harness.service.shutdown_local_tasks()
    assert harness.service._local_tasks == {}


@pytest.mark.asyncio
async def test_list_tasks_returns_task_views(harness):
    await harness.create_conversation()
    record = await _create(harness)

    listed = await harness.service.list_tasks(CONV, USER, limit=10, statuses={"pending"})

    assert [item.task_id for item in listed] == [record.task_id]


@pytest.mark.asyncio
async def test_list_tasks_without_limit_returns_all_visible_rows(harness):
    await harness.create_conversation()
    first = await _create(harness)
    second = await _create(harness, parent_tool_call_id="call-second")

    limited = await harness.service.list_tasks(CONV, USER, limit=1)
    unlimited = await harness.service.list_tasks(CONV, USER, limit=None)

    assert len(limited) == 1
    assert {item.task_id for item in unlimited} == {first.task_id, second.task_id}


@pytest.mark.asyncio
async def test_session_read_helpers_degrade_on_db_errors(harness):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)

    with pytest.MonkeyPatch.context() as patch:

        async def broken_get(*_args, **_kwargs):
            raise RuntimeError("db down")

        async def broken_list(*_args, **_kwargs):
            raise RuntimeError("db down")

        patch.setattr(subagent_session_dao, "get", broken_get)
        patch.setattr(subagent_session_dao, "list_by_session_ids", broken_list)

        assert (
            await harness.service.load_session_messages(started.agent_session_id, conversation_id=CONV, user_id=USER)
            == []
        )
        assert (
            await harness.service.get_session_state(started.agent_session_id, conversation_id=CONV, user_id=USER)
            is None
        )
        assert (
            await harness.service.list_session_states([started.agent_session_id], conversation_id=CONV, user_id=USER)
            == {}
        )

    assert await harness.service.get_session_state("missing-session", conversation_id=CONV, user_id=USER) is None
    assert (
        await harness.service.get_latest_task_in_session("missing-session", conversation_id=CONV, user_id=USER) is None
    )
    assert (
        await harness.service.find_active_task_in_session("other-session", conversation_id=CONV, user_id=USER) is None
    )


@pytest.mark.asyncio
async def test_claim_steer_after_finish_returns_empty(harness):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)
    finished = await harness.service.finish_task(
        record.task_id, started.owner_token or "", status="completed", report="完成"
    )

    assert finished is not None
    assert await harness.service.claim_steer_messages(record.task_id, started.owner_token or "") == []


@pytest.mark.asyncio
async def test_mark_viewed_guards_and_legacy_notification_cleanup(harness):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)

    await harness.service.mark_viewed(record)
    await harness.service.mark_viewed(
        SimpleNamespace(task_id="missing", is_terminal=True, conversation_id=CONV, user_id=USER)
    )

    async with harness.get_session() as session:
        session.add(
            ChatDataAgentInbox(
                conversation_id=CONV,
                user_id=USER,
                run_id="run-parent",
                message_id=f"ntf-{record.task_id}",
                record_type="message",
                record_status="pending",
                record_content="旧通知",
                create_time=datetime.now(),
            )
        )

    finished = await harness.service.finish_task(
        record.task_id, started.owner_token or "", status="completed", report="完成"
    )
    assert finished is not None
    await harness.service.mark_viewed(finished)
    await harness.service.mark_viewed(finished)

    async with harness.get_session() as session:
        legacy = (
            await session.execute(
                select(ChatDataAgentInbox).where(ChatDataAgentInbox.message_id == f"ntf-{record.task_id}")
            )
        ).scalar_one()
    assert legacy.record_status == "cancelled"
    assert legacy.delete_flag == 1


@pytest.mark.asyncio
async def test_reap_without_expired_rows_returns_zero(harness):
    await harness.create_conversation()
    await _create(harness)

    assert await harness.service.reap_expired_tasks(limit=10) == 0


@pytest.mark.asyncio
async def test_reap_skips_vanished_recovered_and_terminal_records(harness, monkeypatch):
    await harness.create_conversation()
    pending = await _create(harness)
    await _expire_lease(harness, pending.task_id)
    harness.service.register_recovery_runner(lambda record, runtime: None, task_id=pending.task_id)

    async def vanished(*_args, **_kwargs):
        return None

    monkeypatch.setattr(harness.service, "get_task", vanished)
    assert await harness.service.reap_expired_tasks(limit=10) == 1


@pytest.mark.asyncio
async def test_reap_record_update_conflicts_return_zero(harness, monkeypatch):
    await harness.create_conversation()
    record = await _create(harness)
    task = await harness.service.get_task(record.task_id)
    assert task is not None

    async def not_updated(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(harness.service._dao, "update_expired", not_updated)
    async with harness.get_session() as session:
        now = datetime.now()
        assert await harness.service._claim_expired_for_recovery(session, task, now, 30) == 0
        assert await harness.service._mark_expired_terminal(session, task, now) == 0


@pytest.mark.asyncio
async def test_launch_recovered_task_without_runner_and_done_callbacks(harness):
    await harness.create_conversation()
    record = await _create(harness)
    task = await harness.service.get_task(record.task_id)
    assert task is not None

    await harness.service._launch_recovered_task(task)
    assert task.task_id not in harness.service._local_tasks

    async def failing(record_arg, runtime):
        raise RuntimeError("boom")

    harness.service.register_recovery_runner(failing, task_id=task.task_id)
    await harness.service._launch_recovered_task(task)
    launched = harness.service._local_tasks[task.task_id]
    await asyncio.gather(launched, return_exceptions=True)

    async def hanging(record_arg, runtime):
        await asyncio.sleep(10)

    harness.service.register_recovery_runner(hanging, task_id=task.task_id)
    await harness.service._launch_recovered_task(task)
    harness.service._local_tasks[task.task_id].cancel()
    await asyncio.gather(*harness.service._local_tasks.values(), return_exceptions=True)


@pytest.mark.asyncio
async def test_notify_reaped_terminal_skips_sync_task(harness):
    await harness.create_conversation()
    record = await _create(harness)
    await harness.service.configure_task_execution(record.task_id, record.owner_token or "", execution_mode="sync")
    task = await harness.service.get_task(record.task_id)
    assert task is not None

    await harness.service._notify_reaped_terminal(task)


@pytest.mark.asyncio
async def test_finish_history_upsert_failure_keeps_task_terminal(harness):
    await harness.create_conversation()
    record = await _create(harness)
    started = await _start(harness, record)

    async def broken_upsert(*_args, **_kwargs):
        raise RuntimeError("db down")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(subagent_session_dao, "upsert", broken_upsert)
        finished = await harness.service.finish_task(
            record.task_id,
            started.owner_token or "",
            status="completed",
            report="完成",
            history=[{"type": "human", "content": "问题"}],
        )

    assert finished is not None and finished.status == "completed"


@pytest.mark.asyncio
async def test_lineage_guards_active_follow_up_and_missing_parent(harness):
    await harness.create_conversation()
    first = await _create(harness)
    first_started = await _start(harness, first)

    with pytest.raises(SubagentTaskCapacityError, match="进行中的追问任务"):
        await _create(
            harness,
            parent_task_id=first_started.task_id,
            agent_session_id=first_started.agent_session_id,
        )

    await harness.service.finish_task(first.task_id, first_started.owner_token or "", status="completed", report="完成")
    follow = await _create(
        harness,
        parent_task_id="missing-parent",
        agent_session_id=first.agent_session_id,
    )
    assert follow.turn_index == 2


@pytest.mark.asyncio
async def test_check_capacity_falls_back_when_session_schema_missing(harness, monkeypatch):
    async def broken_count(*_args, **_kwargs):
        raise OperationalError(
            "SELECT ...",
            {},
            Exception(1146, "Table 'chat_data_subagent_session' doesn't exist"),
        )

    async def no_sessions(*_args, **_kwargs):
        return []

    monkeypatch.setattr(harness.service._dao, "count_subagents", broken_count)
    monkeypatch.setattr(harness.service._dao, "list_subagent_session_ids", no_sessions)
    async with harness.get_session() as session:
        await harness.service._check_capacity(
            session,
            conversation_id=CONV,
            user_id=USER,
            max_active=5,
            max_subagents_per_conversation=1,
            continuing=False,
        )
