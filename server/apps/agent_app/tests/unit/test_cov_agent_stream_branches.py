"""agent_stream 残余分支补测：消息构造、统计口径、SSE 事件与收口辅助函数。"""

import asyncio
import time
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from apps.agent_app.agent_core.contracts.project_context import ProjectRuntimeContext
from apps.agent_app.agent_core.runtime_options import AgentRuntimeOptions
from apps.agent_app.agent_core.streaming.generation_speed import breakdown_tool_duration_ms, iter_breakdown_rows
from apps.agent_app.agent_service.conversation import agent_stream
from apps.agent_app.agent_service.conversation.agent_stream import (
    TurnResumeContext,
    TurnRuntimeContext,
    TurnUserInput,
    _admit_agent_inbox_messages,
    _AgentSseStreamAdapter,
    _build_user_message,
    _latest_assistant_timestamp,
    _mark_agent_waiting_for_user,
    _model_first_token_from_messages,
    _resolve_agent_turn_inputs,
    _usage_aux_stats,
)
from apps.agent_app.agent_service.run.agent_inbox_service import agent_inbox_service
from apps.agent_app.agent_service.run.agent_stream_request import AgentStreamRequest
from apps.agent_app.agent_service.run.conversation_event_service import conversation_event_service


def _adapter(*, agent=None, **attrs):
    adapter = _AgentSseStreamAdapter(
        agent=agent or SimpleNamespace(),
        initial_state={},
        config={},
    )
    for key, value in attrs.items():
        setattr(adapter, key, value)
    return adapter


@pytest.mark.asyncio
async def test_prepare_chat_data_run_starts_independent_lookups_concurrently(monkeypatch):
    """项目上下文、子智能体热值、创建日期与附件必须同时发起，而非串行叠加 DB 往返。"""
    started: list[str] = []
    all_started = asyncio.Event()
    started_lock = asyncio.Lock()

    def concurrent_stub(name: str, value):
        async def stub(*_args, **_kwargs):
            async with started_lock:
                started.append(name)
                if len(started) == 4:
                    all_started.set()
            await asyncio.wait_for(all_started.wait(), timeout=1)
            return value

        return stub

    project_context = ProjectRuntimeContext(
        project_id="p1",
        project_name="电商项目",
        owner_user_id="u1",
    )
    runtime_options = AgentRuntimeOptions()
    workspace_runtime = SimpleNamespace()
    captured: dict[str, object] = {}

    async def fake_workspace(**kwargs):
        captured.update(kwargs)
        return {"root": "/tmp/workspace"}, workspace_runtime

    monkeypatch.setattr(
        agent_stream,
        "_resolve_project_runtime_context",
        concurrent_stub("project", project_context),
    )
    monkeypatch.setattr(
        agent_stream,
        "get_subagent_hot_defaults",
        concurrent_stub("hot_defaults", {"explore_subagent_enabled": False, "general_subagent_enabled": False}),
    )
    monkeypatch.setattr(
        agent_stream,
        "_resolve_workspace_created_date",
        concurrent_stub("created_date", "2026-01-01"),
    )
    monkeypatch.setattr(
        agent_stream,
        "_resolve_file_attachments",
        concurrent_stub("attachments", [{"file_id": "f1"}]),
    )
    monkeypatch.setattr(agent_stream, "resolve_agent_runtime_options", lambda **_kwargs: runtime_options)
    monkeypatch.setattr(agent_stream, "_prepare_agent_workspace_runtime", fake_workspace)

    phases: list[str] = []
    prepared = await agent_stream._prepare_chat_data_run(
        AgentStreamRequest(
            thread_id="conv-1",
            user_query="查询订单",
            user_id="u1",
            username="用户一",
            model_id="m1",
            file_ids=["f1"],
        ),
        phases.append,
    )

    assert sorted(started) == ["attachments", "created_date", "hot_defaults", "project"]
    assert phases == ["prepare_inputs", "workspace_runtime"]
    assert prepared.project_context is project_context
    assert prepared.model_id == "m1"
    assert prepared.runtime_options is runtime_options
    assert prepared.file_attachments == [{"file_id": "f1"}]
    assert prepared.workspace_runtime is workspace_runtime
    assert captured["project_context"] is project_context
    assert captured["created_date"] == "2026-01-01"
    assert captured["runtime_options"] is runtime_options


def test_project_context_extra_reaches_exported_system_prompt_builder():
    project_context = ProjectRuntimeContext(
        project_id="p1",
        project_name="电商项目",
        owner_user_id="u1",
    )

    context_extra = agent_stream._project_context_extra(project_context)
    prompt = agent_stream.build_unified_system_prompt(
        AgentRuntimeOptions(),
        context_extra=context_extra,
    )

    assert "### 当前项目" in prompt
    assert "- 名称：电商项目" in prompt
    assert "- 根目录：/mnt/user-data/workspace/.system/电商项目" in prompt

    original_directory_context = ProjectRuntimeContext(
        project_id="p1",
        project_name="电商项目",
        owner_user_id="u1",
        project_directory_name="电商资料",
    )
    original_context_extra = agent_stream._project_context_extra(original_directory_context)
    original_prompt = agent_stream.build_unified_system_prompt(
        AgentRuntimeOptions(),
        context_extra=original_context_extra,
    )

    assert "- 根目录：/mnt/user-data/workspace/.system/电商资料" in original_prompt


class _EmptyAgent:
    async def astream(self, _state, config=None, stream_mode=None, context=None):
        for _ in ():
            yield _


class _ExplodingAgent:
    async def astream(self, _state, config=None, stream_mode=None, context=None):
        raise RuntimeError("boom")
        yield  # pragma: no cover - 保持异步生成器形态


def test_build_user_message_keeps_non_string_content_untouched():
    message = _build_user_message(["第一段", "第二段"])

    assert message.content == ["第一段", "第二段"]
    assert "引用文件" not in str(message.content)


def test_latest_assistant_timestamp_skips_non_ai_tail_message():
    state = SimpleNamespace(
        values={
            "messages": [
                AIMessage(content="回答", additional_kwargs={"timestamp": "2026-01-01 00:00:00"}),
                HumanMessage(content="追问"),
            ]
        }
    )

    assert _latest_assistant_timestamp(state) == "2026-01-01 00:00:00"


def test_tool_duration_in_window_skips_invalid_and_out_of_window_rows():
    breakdown = [
        None,
        {"role": "tool", "started_at_ms": "bad", "ended_at_ms": 5},
        {"role": "tool", "started_at_ms": 10, "ended_at_ms": 5},
        {"role": "user", "started_at_ms": 10, "ended_at_ms": 20},
        {"role": "tool", "started_at_ms": 10, "ended_at_ms": 20},
        {"role": "tool", "started_at_ms": 100, "ended_at_ms": 200},
    ]

    assert breakdown_tool_duration_ms(breakdown, 0, 150) == 10


def test_iter_breakdown_rows_skips_non_dict_nodes():
    rows = list(iter_breakdown_rows([None, {"key": "a", "children": [{"key": "b"}, 3]}]))

    assert [row["key"] for row in rows] == ["a", "b"]


def test_model_first_token_rejects_missing_wall_clock():
    assert _model_first_token_from_messages([], None) is None


def test_model_first_token_skips_summary_and_finds_covering_window():
    messages = [
        AIMessage(content="摘要", additional_kwargs={"context_summary": True, "started_at_ms": 0, "ended_at_ms": 1000}),
        AIMessage(content="回答", additional_kwargs={"started_at_ms": 100, "ended_at_ms": 200}),
    ]

    assert _model_first_token_from_messages(messages, 150) == 50


def test_model_first_token_continues_when_window_does_not_cover():
    messages = [
        AIMessage(content="更早", additional_kwargs={"started_at_ms": 500, "ended_at_ms": 600}),
        AIMessage(content="命中", additional_kwargs={"started_at_ms": 100, "ended_at_ms": 200}),
    ]

    assert _model_first_token_from_messages(messages, 150) == 50


def test_usage_aux_stats_rejects_non_mapping_usage():
    assert _usage_aux_stats("not-a-dict") == {}


def test_usage_aux_stats_omits_cache_hit_rate_without_reported_rate():
    aux = _usage_aux_stats({"input_tokens": 20, "cumulative_cached_input_tokens": 10})

    assert aux["cached_input_tokens"] == 10
    assert "cache_hit_rate" not in aux


@pytest.mark.asyncio
async def test_stream_events_keeps_preconfigured_stream_started_anchor():
    adapter = _adapter(agent=_EmptyAgent(), _stream_started_wall_ms=12345)

    events = [event async for event in adapter.stream_events()]

    assert events == []
    assert adapter._stream_started_wall_ms == 12345
    # 逐次调用统计的轮次边界用服务端钟，不复用可能被前端点击时刻覆盖的 stream 锚点
    assert adapter._turn_window_started_ms is not None
    assert adapter._turn_window_started_ms != 12345
    assert adapter._stream_ended_wall_ms is not None


@pytest.mark.asyncio
async def test_stream_events_skips_timeout_emit_when_payload_already_seen(monkeypatch):
    emitted = []
    monkeypatch.setattr(agent_stream, "emit_llm_connection_alarm_if_needed", lambda *a, **k: emitted.append("conn"))
    monkeypatch.setattr(agent_stream, "emit_llm_first_token_timeout_alarm", lambda *a, **k: emitted.append("ttft"))
    adapter = _adapter(agent=_ExplodingAgent())
    adapter._first_visible_payload_seen = True

    with pytest.raises(RuntimeError, match="boom"):
        [event async for event in adapter.stream_events()]

    assert emitted == ["conn"]


@pytest.mark.asyncio
async def test_finalize_interrupt_durations_without_callback_is_noop():
    adapter = _adapter()
    adapter.state = SimpleNamespace(interrupts=[SimpleNamespace(value={"question": "q"})])
    adapter._stream_started_wall_ms = 1000
    adapter._stream_ended_wall_ms = 1200
    adapter._on_interrupt_finalize = None

    assert await adapter._resolve_task_durations() == {"total_duration_ms": 200}


@pytest.mark.asyncio
async def test_resolve_task_durations_skips_negative_segment():
    adapter = _adapter()
    adapter._stream_started_wall_ms = 2000
    adapter._stream_ended_wall_ms = 1000

    assert await adapter._resolve_task_durations() == {}


def test_token_usage_payload_without_usage_yields_no_event():
    adapter = _adapter()

    assert adapter._handle_token_usage_payload({}) == []


def test_context_compression_payload_requires_event_mapping():
    adapter = _adapter()

    assert adapter._handle_context_compression_payload({"event": "not-a-dict"}) == []


def test_inbox_admitted_payload_requires_message_id_list():
    adapter = _adapter()

    assert adapter._handle_inbox_admitted_payload({"message_ids": "not-a-list"}) == []


def test_subagent_delta_payload_without_delta_is_dropped():
    adapter = _adapter()

    result = adapter._handle_subagent_tool_payload(
        {"event": {"event_type": agent_stream.SSE_EVENT_SUBAGENT_MESSAGE_DELTA, "delta": ""}}
    )

    assert result == []


def test_subagent_tool_args_delta_payload_is_forwarded():
    """子图参数增量既要过入站白名单，也必须原样转发给前端。"""
    adapter = _adapter()

    result = adapter._handle_subagent_tool_payload(
        {
            "event": {
                "event_type": agent_stream.SSE_EVENT_TOOL_ARGS_DELTA,
                "tool_call_id": "tool-1",
                "tool_name": "file_read",
                "status": "generating",
                "delta": '{"file_path":',
                "parent_tool_call_id": "parent-1",
            }
        }
    )

    assert len(result) == 1
    assert "event: tool_args_delta" in result[0]
    assert '"parent_tool_call_id": "parent-1"' in result[0]


def test_subagent_generation_speed_payload_is_forwarded():
    """子图实时生成速率必须过入站白名单并转发给前端。"""
    adapter = _adapter()

    result = adapter._handle_subagent_tool_payload(
        {
            "event": {
                "event_type": agent_stream.SSE_EVENT_SUBAGENT_GENERATION_SPEED,
                "parent_tool_call_id": "parent-1",
                "tokens_per_second": 36.6,
            }
        }
    )

    assert len(result) == 1
    assert "event: subagent_generation_speed" in result[0]
    assert '"tokens_per_second": 36.6' in result[0]


def test_record_first_visible_payload_falls_back_to_perf_clock(monkeypatch):
    monkeypatch.setattr(agent_stream, "emit_llm_first_token_timeout_alarm", lambda *a, **k: None)
    adapter = _adapter()
    adapter._stream_started_wall_ms = None

    adapter._record_first_visible_payload(0.0)

    assert isinstance(adapter.first_token_ms, int)
    assert adapter.first_token_ms >= 0


@pytest.mark.asyncio
async def test_message_chunk_with_empty_tool_call_chunks_still_emits_message():
    class _TruthyEmptyList(list):
        """truthy 但不含元素：覆盖 for 语句零迭代分支。"""

        def __bool__(self):
            return True

    adapter = _adapter()
    chunk = AIMessageChunk.model_construct(content="", tool_call_chunks=_TruthyEmptyList())

    events = [event async for event in adapter._handle_message_chunk(chunk, {})]

    assert len(events) == 1
    assert "message" in events[0]


@pytest.mark.asyncio
async def test_message_chunk_with_tool_call_chunk_yields_tool_events():
    adapter = _adapter()
    chunk = AIMessageChunk.model_construct(
        content="",
        tool_call_chunks=[{"id": "call-c1", "name": "calculator_tool", "args": "", "index": 0}],
    )

    events = [event async for event in adapter._handle_message_chunk(chunk, {})]

    assert any("tool_started" in event for event in events)


@pytest.mark.asyncio
async def test_message_chunk_with_block_content_skips_generation_speed_sampling():
    adapter = _adapter()
    chunk = AIMessageChunk.model_construct(content=[{"type": "text", "text": "hi"}], tool_call_chunks=[])

    events = [event async for event in adapter._handle_message_chunk(chunk, {})]

    assert len(events) == 1
    assert len(adapter._speed_samples) == 0


@pytest.mark.asyncio
async def test_admit_inbox_messages_with_empty_list_only_persists_empty(monkeypatch):
    persisted = []

    async def fake_persist(callbacks, messages):
        persisted.append(list(messages))

    monkeypatch.setattr(agent_stream, "_persist_admitted_inbox_messages", fake_persist)

    await _admit_agent_inbox_messages(SimpleNamespace(workspace_root="/tmp/ws", user_id="u1", thread_id="c1"), [])

    assert persisted == [[]]


@pytest.mark.asyncio
async def test_admit_inbox_messages_replaces_and_persists_each_message(monkeypatch):
    resolved = HumanMessage(content="解析后", id="m1")
    persisted = []

    async def fake_resolve(message, **_kwargs):
        assert message.id == "m1"
        return resolved

    async def fake_persist(callbacks, messages):
        persisted.append(list(messages))

    monkeypatch.setattr(agent_stream, "_resolve_inbox_message_references", fake_resolve)
    monkeypatch.setattr(agent_stream, "_persist_admitted_inbox_messages", fake_persist)
    messages = [HumanMessage(content="原始", id="m1")]

    await _admit_agent_inbox_messages(SimpleNamespace(workspace_root="/tmp/ws", user_id="u1", thread_id="c1"), messages)

    assert messages == [resolved]
    assert persisted == [[resolved]]


@pytest.mark.asyncio
async def test_persist_admitted_inbox_messages_does_not_put_user_id_in_operator_name(monkeypatch):
    captured: dict = {}

    async def fake_persist(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(conversation_event_service, "persist_user_message", fake_persist)
    callbacks = SimpleNamespace(thread_id="conv-1", user_id="u1", username=None)
    message = HumanMessage(content="排队消息", id="m1")

    await agent_stream._persist_admitted_inbox_messages(callbacks, [message])

    assert captured["user_id"] == "u1"
    assert captured["operator_name"] == ""


@pytest.mark.asyncio
async def test_mark_waiting_for_user_skips_without_run_id(monkeypatch):
    calls = []

    async def fake_mark(*args):
        calls.append(args)

    monkeypatch.setattr(agent_inbox_service, "mark_waiting_for_user", fake_mark)
    callbacks = SimpleNamespace(
        run_id="",
        effective_turn_id="turn-1",
        user_id="u1",
        username=None,
        owner_token="token",
    )
    question = {"question": "继续吗"}

    await _mark_agent_waiting_for_user(callbacks, question)

    assert calls == []
    assert question == {"question": "继续吗"}


@pytest.mark.asyncio
async def test_mark_waiting_for_user_sets_turn_and_calls_service(monkeypatch):
    calls = []

    async def fake_mark(*args):
        calls.append(args)

    monkeypatch.setattr(agent_inbox_service, "mark_waiting_for_user", fake_mark)
    callbacks = SimpleNamespace(
        run_id="run-1",
        effective_turn_id="turn-2",
        user_id="u1",
        username="张三",
        owner_token="token",
    )
    question = {"question": "继续吗"}

    await _mark_agent_waiting_for_user(callbacks, question)

    assert question["turn_id"] == "turn-2"
    assert calls == [("run-1", question, "u1", "张三", "token")]


@pytest.mark.asyncio
async def test_mark_waiting_for_user_does_not_put_user_id_in_operator_name(monkeypatch):
    calls = []

    async def fake_mark(*args):
        calls.append(args)

    monkeypatch.setattr(agent_inbox_service, "mark_waiting_for_user", fake_mark)
    callbacks = SimpleNamespace(
        run_id="run-1",
        effective_turn_id="turn-2",
        user_id="u1",
        username=None,
        owner_token="token",
    )
    question = {"question": "继续吗"}

    await _mark_agent_waiting_for_user(callbacks, question)

    assert calls == [("run-1", question, "u1", "", "token")]


@pytest.mark.asyncio
async def test_restore_question_answer_does_not_put_user_id_in_operator_name(monkeypatch):
    calls = []

    class _DisconnectedRequest:
        async def is_disconnected(self):
            return True

    async def fake_restore(*args):
        calls.append(args)

    monkeypatch.setattr(agent_inbox_service, "restore_question_answer", fake_restore)
    callbacks = SimpleNamespace(
        request=_DisconnectedRequest(),
        resume_answer={"answers": []},
        run_id="run-1",
        user_id="u1",
        username=None,
        owner_token="token",
        thread_id="conv-1",
    )

    assert await agent_stream._before_agent_stream(callbacks) is False
    assert calls == [("run-1", "u1", "", "token")]


@pytest.mark.asyncio
async def test_resolve_agent_turn_inputs_without_receipt_timestamp(monkeypatch):
    monkeypatch.setattr(agent_stream, "build_unified_system_prompt", lambda *a, **k: "系统提示词")
    user_input = TurnUserInput(
        user_query="销售额",
        message_content="销售额",
        file_selections=[],
        vision_attachments=[],
        skill_names=[],
        quoted_snippets=[],
    )
    resume = TurnResumeContext(resume_answer=None, turn_id="turn-1")
    runtime = TurnRuntimeContext(
        user_id="u1",
        username="张三",
        thread_id="c1",
        runtime_options=SimpleNamespace(workspace_backend="local"),
        workspace_root="/tmp/ws",
        context_extra="",
        available_skills_xml="",
        memory_block="",
    )

    user_message, initial_state, system_prompt, adopted = await _resolve_agent_turn_inputs(
        user_input=user_input,
        resume=resume,
        runtime=runtime,
        receipt_timestamp_ms=None,
    )

    assert user_message is not None
    assert user_message.id == "turn-1"
    assert "timestamp" in user_message.additional_kwargs
    assert initial_state["messages"][-1] is user_message
    assert system_prompt == "系统提示词"
    assert adopted is None


@pytest.mark.asyncio
async def test_resolve_agent_turn_inputs_uses_receipt_timestamp(monkeypatch):
    monkeypatch.setattr(agent_stream, "build_unified_system_prompt", lambda *a, **k: "系统提示词")
    user_input = TurnUserInput(
        user_query="销售额",
        message_content="销售额",
        file_selections=[],
        vision_attachments=[],
        skill_names=[],
        quoted_snippets=[],
    )
    resume = TurnResumeContext(resume_answer=None, turn_id="turn-2")
    runtime = TurnRuntimeContext(
        user_id="u1",
        username="张三",
        thread_id="c1",
        runtime_options=SimpleNamespace(workspace_backend="local"),
        workspace_root="/tmp/ws",
        context_extra="",
        available_skills_xml="",
        memory_block="",
    )

    user_message, _initial_state, _system_prompt, _adopted = await _resolve_agent_turn_inputs(
        user_input=user_input,
        resume=resume,
        runtime=runtime,
        receipt_timestamp_ms=1_700_000_000_000,
    )

    assert user_message is not None
    assert user_message.additional_kwargs["timestamp"] == time.strftime(
        "%Y-%m-%d %H:%M:%S", time.localtime(1_700_000_000)
    )
