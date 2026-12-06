"""agent_run_support 收口辅助函数的分支覆盖（早退路径 / resume 水位条件）。"""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

from apps.agent_app.agent_service.conversation import agent_run_support, conversation_service
from apps.agent_app.agent_service.run.agent_inbox_service import agent_inbox_service
from apps.agent_app.agent_service.run.agent_run_event_service import agent_run_event_service
from apps.agent_app.agent_service.run.conversation_event_service import conversation_event_service

# 方法所在权威服务：用例按原端口方法名打桩，实际落到对应服务属性。
_SERVICE_BY_METHOD = {
    "persist_user_message": (conversation_event_service, "persist_user_message"),
    "persist_turn": (conversation_event_service, "persist_turn"),
    "persist_turn_with_checkpoint": (conversation_event_service, "persist_turn_with_checkpoint"),
    "persist_turn_error": (conversation_event_service, "persist_turn_error"),
    "schedule_title_generation": (conversation_service, "schedule_title_generation"),
    "append_run_event": (agent_run_event_service, "append"),
    "mark_question_resume_started": (agent_inbox_service, "mark_question_resume_started"),
}


@pytest.fixture()
def install_runtime(monkeypatch):
    def _install(**methods):
        for name, impl in methods.items():
            target, attribute = _SERVICE_BY_METHOD[name]
            monkeypatch.setattr(target, attribute, impl)

    return _install


@pytest.mark.asyncio
async def test_write_agent_model_snapshot_without_adapter_returns_early():
    callbacks = SimpleNamespace(stream_adapter=None)
    await agent_run_support._write_agent_model_snapshot(callbacks, {"k": "v"})  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_persist_agent_model_snapshot_without_writer_skips_submit():
    submitted: list = []

    class _Writer:
        def submit(self, snapshot):
            submitted.append(snapshot)

    callbacks = SimpleNamespace(
        stream_event_id_provider=lambda: "1-2",
        model_snapshot_writer=None,
    )
    await agent_run_support._persist_agent_model_snapshot(callbacks, {"k": "v"})  # type: ignore[arg-type]
    assert submitted == []

    writer = _Writer()
    callbacks = SimpleNamespace(
        stream_event_id_provider=None,
        model_snapshot_writer=writer,
    )
    await agent_run_support._persist_agent_model_snapshot(callbacks, {"k": "v"})  # type: ignore[arg-type]
    assert submitted == [{"k": "v", "__history_stream_id": None}]


@pytest.mark.asyncio
async def test_flush_agent_model_snapshots_without_writer_is_noop():
    callbacks = SimpleNamespace(model_snapshot_writer=None)
    await agent_run_support._flush_agent_model_snapshots(callbacks)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_persist_agent_user_message_without_message_is_noop():
    callbacks = SimpleNamespace(user_message=None)
    await agent_run_support._persist_agent_user_message(callbacks)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_persist_agent_user_message_schedules_title_after_persistence(install_runtime):
    calls: list[tuple] = []
    phases: list[str] = []

    async def fake_persist(**kwargs):
        calls.append(("persist", kwargs))

    def fake_schedule(**kwargs):
        calls.append(("title", kwargs))

    install_runtime(persist_user_message=fake_persist, schedule_title_generation=fake_schedule)
    callbacks = SimpleNamespace(
        user_message=HumanMessage(content="分析销售额", id="turn-1"),
        thread_id="conv-1",
        user_id="user-1",
        username="用户一",
        run_id="run-1",
        owner_token="owner-1",
        model_id="model-1",
        log_phase=phases.append,
    )

    await agent_run_support._persist_agent_user_message(callbacks)  # type: ignore[arg-type]

    assert calls[0][0] == "persist"
    assert calls[0][1]["conversation_id"] == "conv-1"
    assert calls[0][1]["operator_name"] == "用户一"
    assert calls[1][0] == "title"
    schedule_kwargs = calls[1][1]
    assert schedule_kwargs["conversation_id"] == "conv-1"
    assert schedule_kwargs["user_id"] == "user-1"
    assert schedule_kwargs["model_id"] == "model-1"
    assert callable(schedule_kwargs["on_updated"])
    assert phases == ["persist_user_message"]


@pytest.mark.asyncio
async def test_persist_agent_user_message_does_not_put_user_id_in_operator_name(install_runtime):
    captured: dict = {}

    async def fake_persist(**kwargs):
        captured.update(kwargs)

    install_runtime(persist_user_message=fake_persist, schedule_title_generation=lambda **_kwargs: None)
    callbacks = SimpleNamespace(
        user_message=HumanMessage(content="分析销售额", id="turn-1"),
        thread_id="conv-1",
        user_id="u1",
        username=None,
        run_id="run-1",
        owner_token="owner-1",
        model_id="model-1",
        log_phase=lambda _phase: None,
    )

    await agent_run_support._persist_agent_user_message(callbacks)  # type: ignore[arg-type]

    assert captured["user_id"] == "u1"
    assert captured["operator_name"] == ""


@pytest.mark.asyncio
async def test_publish_agent_title_updated_appends_title_sse(install_runtime):
    captured: dict = {}

    async def fake_append(**kwargs):
        captured.update(kwargs)

    install_runtime(append_run_event=fake_append)
    callbacks = SimpleNamespace(
        thread_id="conv-1",
        user_id="user-1",
        run_id="run-1",
        owner_token="owner-1",
    )

    await agent_run_support._publish_agent_title_updated(callbacks, "销售额分析")  # type: ignore[arg-type]

    assert captured["run_id"] == "run-1"
    assert captured["conversation_id"] == "conv-1"
    assert captured["user_id"] == "user-1"
    assert captured["owner_token"] == "owner-1"
    assert captured["event_id"].startswith("run-1:title:")
    assert "event: conversation_title_updated" in captured["payload"]
    assert '"title": "销售额分析"' in captured["payload"]


@pytest.mark.asyncio
async def test_persist_agent_partial_history_marks_question_resume_started(monkeypatch, install_runtime):
    """异常收口时若 resume 答案已写入且图已推进，必须把旧问题标记为已恢复。"""
    marked: list[tuple] = []

    async def fake_partial_history(*_args, **_kwargs):
        return None

    async def fake_mark(run_id, owner_token):
        marked.append((run_id, owner_token))

    monkeypatch.setattr(agent_run_support, "_persist_partial_agent_turn_history", fake_partial_history)
    install_runtime(mark_question_resume_started=fake_mark)

    callbacks = SimpleNamespace(
        model_snapshot_writer=None,
        stream_adapter=SimpleNamespace(
            graph_started=True,
            state={"messages": []},
            pending_interrupt=lambda: False,
        ),
        thread_id="conv-1",
        user_id="user-1",
        username=None,
        turn_id="turn-1",
        run_id="run-1",
        owner_token="owner-1",
        resume_answer={"cancelled": True},
        effective_turn_id="turn-1",
        stream_event_id_provider=None,
    )
    await agent_run_support._persist_agent_partial_history(callbacks)  # type: ignore[arg-type]
    assert marked == [("run-1", "owner-1")]


@pytest.mark.asyncio
async def test_persist_agent_partial_history_skips_mark_when_interrupt_pending(monkeypatch, install_runtime):
    """仍在等待用户回答（pending interrupt）时不能标记恢复。"""
    marked: list[tuple] = []

    async def fake_partial_history(*_args, **_kwargs):
        return None

    async def fake_mark(run_id, owner_token):
        marked.append((run_id, owner_token))

    monkeypatch.setattr(agent_run_support, "_persist_partial_agent_turn_history", fake_partial_history)
    install_runtime(mark_question_resume_started=fake_mark)

    callbacks = SimpleNamespace(
        model_snapshot_writer=None,
        stream_adapter=SimpleNamespace(
            graph_started=True,
            state={"messages": []},
            pending_interrupt=lambda: True,
        ),
        thread_id="conv-1",
        user_id="user-1",
        username=None,
        turn_id="turn-1",
        run_id="run-1",
        owner_token="owner-1",
        resume_answer={"cancelled": True},
        effective_turn_id="turn-1",
        stream_event_id_provider=None,
    )
    await agent_run_support._persist_agent_partial_history(callbacks)  # type: ignore[arg-type]
    assert marked == []


@pytest.mark.asyncio
async def test_persist_agent_failure_forwards_stats_and_returns_error_sse(install_runtime):
    captured: dict = {}

    async def fake_persist(**kwargs):
        captured.update(kwargs)

    install_runtime(persist_turn_error=fake_persist)
    adapter = SimpleNamespace(supersteps=7, config={"recursion_limit": 7})
    req = SimpleNamespace(
        thread_id="conv-1", user_id="user-1", username=None, turn_id="turn-1", resume_turn_id=None, run_id="run-1"
    )
    callbacks = SimpleNamespace(effective_turn_id="turn-1", stream_adapter=adapter)

    event = await agent_run_support._persist_agent_failure(
        req,
        callbacks,
        RuntimeError("graph failed"),
        "本轮执行已达到 7 步上限，任务被中止。",
    )

    assert captured["conversation_id"] == "conv-1"
    assert captured["operator_name"] == ""
    assert captured["turn_id"] == "turn-1"
    assert captured["run_id"] == "run-1"
    assert captured["error"] == "本轮执行已达到 7 步上限，任务被中止。"
    assert captured["error_type"] == "RuntimeError"
    assert captured["supersteps"] == 7
    assert captured["recursion_limit"] == 7
    assert "event: error" in event
    assert "本轮执行已达到 7 步上限" in event


@pytest.mark.asyncio
async def test_persist_agent_turn_history_snapshot_without_adapter_is_noop():
    callbacks = SimpleNamespace(model_snapshot_writer=None, stream_adapter=None)
    await agent_run_support._persist_agent_turn_history_snapshot(callbacks)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_mark_agent_resume_checkpointed_invoked(install_runtime):
    """恢复段把答案写入检查点后，旧问题要标记为已恢复，避免下个 worker 复活。"""
    marked: list[tuple] = []

    async def fake_mark(run_id, owner_token):
        marked.append((run_id, owner_token))

    install_runtime(mark_question_resume_started=fake_mark)

    callbacks = SimpleNamespace(
        resume_answer={"cancelled": True},
        run_id="run-1",
        owner_token="owner-1",
        stream_adapter=SimpleNamespace(graph_started=True, pending_interrupt=lambda: False),
    )
    await agent_run_support._mark_agent_resume_checkpointed(callbacks)  # type: ignore[arg-type]
    assert marked == [("run-1", "owner-1")]


@pytest.mark.asyncio
async def test_mark_agent_resume_checkpointed_skips_when_interrupt_pending(install_runtime):
    marked: list[tuple] = []

    async def fake_mark(run_id, owner_token):
        marked.append((run_id, owner_token))

    install_runtime(mark_question_resume_started=fake_mark)

    callbacks = SimpleNamespace(
        resume_answer={"cancelled": True},
        run_id="run-1",
        owner_token="owner-1",
        stream_adapter=SimpleNamespace(graph_started=True, pending_interrupt=lambda: True),
    )
    await agent_run_support._mark_agent_resume_checkpointed(callbacks)  # type: ignore[arg-type]
    assert marked == []
