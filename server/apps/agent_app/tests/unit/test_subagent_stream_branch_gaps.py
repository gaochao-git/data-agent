"""subagent_stream 残余分支：用量口径、参数预览、压缩事件与状态守卫。"""

import json
from types import SimpleNamespace

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage

from apps.agent_app.agent_core.mcp.access import MCPAccessView
from apps.agent_app.agent_core.middleware import subagent_history as sh
from apps.agent_app.agent_core.middleware import subagent_stream as ss
from apps.agent_app.agent_core.middleware.subagent_stream import _SubagentStreamState
from apps.agent_app.agent_core.middleware.tool_result import TOOL_RESULT_OFFLOADED_MARKER


class _Writer:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def __call__(self, payload) -> None:
        self.events.append(payload)


def test_track_superstep_omits_recursion_limit_without_limit():
    state = _SubagentStreamState("call-1")
    state.values_echo_seen = True
    writer = _Writer()

    ss._track_subagent_superstep({"node": {}}, state, writer, "call-1")

    event = writer.events[0]["event"]
    assert event["supersteps"] == 1
    assert "recursion_limit" not in event


def test_tool_started_event_includes_line_counts_for_write_tools():
    message = AIMessage(
        content="",
        id="m1",
        tool_calls=[{"id": "c1", "name": "file_write", "args": {"content": "a\nb\n"}}],
    )

    events = ss._subagent_tool_started_events(message, "call-1")

    assert events[0]["content_lines"] == 2
    assert events[0]["removed_lines"] == 0


def test_usage_totals_returns_none_without_tokens():
    assert ss._usage_totals_from_metadata("not-a-dict") is None
    assert ss._usage_totals_from_metadata({"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}) is None


def test_process_snapshot_keeps_supersteps_without_valid_recursion_limit():
    snapshot = ss._subagent_process_snapshot([], None, supersteps=3, recursion_limit=0)

    assert snapshot["subagent_supersteps"] == 3
    assert "subagent_recursion_limit" not in snapshot


def test_stream_state_tool_args_index_properties():
    state = _SubagentStreamState("call-1")
    state.tool_index.remember("c1", "file_read", 0)

    assert state.tool_args_ids_by_index == {0: "c1"}
    assert state.tool_args_names_by_index == {0: "file_read"}
    assert state.tool_args_active_id == "c1"


def test_tool_args_delta_events_skips_non_dict_and_unresolved_chunks():
    state = _SubagentStreamState("call-1")
    first = AIMessageChunk(
        content="",
        id="m1",
        tool_call_chunks=[{"id": "c1", "name": "file_read", "index": 0, "args": ""}],
    )
    second = AIMessageChunk(content="", id="m1", tool_call_chunks=[{"index": 0, "args": '{"intent":"读取"}'}])

    assert state._tool_args_delta_events(first) == []
    events = state._tool_args_delta_events(second)

    assert events[0]["tool_call_id"] == "c1"
    assert events[0]["intent"] == "读取"
    # 同一 intent 不再重复携带
    again = state._build_tool_args_delta_event("c1", "file_read", "y", False)
    assert "intent" not in again


def test_tool_args_delta_events_ignore_unresolvable_chunk():
    state = _SubagentStreamState("call-1")
    chunk = AIMessageChunk(content="", id="m1", tool_call_chunks=[{"args": "x"}])

    assert state._tool_args_delta_events(chunk) == []


def test_flush_tool_args_previews_skips_empty_flush(monkeypatch):
    state = _SubagentStreamState("call-1")
    state.tool_args_preview = SimpleNamespace(
        pending_tool_call_ids=lambda: ["c1"],
        flush=lambda _tool_call_id: None,
    )

    assert state.flush_tool_args_previews() == []


def test_resolve_tool_args_chunk_returns_none_for_missing_identity():
    state = _SubagentStreamState("call-1")

    assert state._resolve_tool_args_chunk("not-a-dict") is None
    assert state._resolve_tool_args_chunk({"args": "x"}) is None


def test_record_tool_event_ignores_event_without_tool_call_id():
    state = _SubagentStreamState("call-1")
    state.tool_intervals["old"] = (1, 2)
    state.tool_args_buffer["old"] = "x"

    state.record_tool_event({"event_type": ss.SSE_EVENT_TOOL_COMPLETED})

    assert state.tool_intervals == {"old": (1, 2)}
    assert state.tool_args_buffer == {"old": "x"}


def test_compaction_record_rejects_invalid_shapes_and_duplicates():
    seen: set[str] = set()

    assert ss._compaction_record_from_event("bad", seen) is None
    assert ss._compaction_record_from_event({"phase": "started"}, seen) is None
    assert ss._compaction_record_from_event({"phase": "completed", "id": ""}, seen) is None
    assert ss._compaction_record_from_event({"phase": "completed", "id": "x"}, seen) is not None
    assert ss._compaction_record_from_event({"phase": "completed", "id": "x"}, seen) is None


def test_forward_compaction_events_skips_invalid_records():
    state = _SubagentStreamState("call-1")
    writer = _Writer()

    ss._forward_subagent_compaction_events(
        {"node": "not-a-dict", "ok": {"context_compression_events": [{"phase": "started"}]}},
        state,
        writer,
        "call-1",
    )

    assert writer.events == []
    assert state.compression_events == []


def test_forward_compression_started_without_stream_state_still_emits():
    writer = _Writer()

    ss._forward_subagent_compression_started(
        {"type": "context_compression", "event": {"phase": "started", "id": "c1"}},
        writer,
        "call-1",
        None,
    )

    assert writer.events[0]["event"]["event_type"] == ss.SSE_EVENT_SUBAGENT_CONTEXT_COMPRESSION
    assert writer.events[0]["event"]["id"] == "c1"


def test_process_chunk_skips_non_dict_values_payload():
    writer = _Writer()
    state = _SubagentStreamState("call-1")

    assert ss._process_subagent_chunk(("values", "not-a-dict"), state, writer, "call-1") is False
    assert state.supersteps == 0


def test_process_update_emits_flushed_previews_and_skips_empty_anchor(monkeypatch):
    state = _SubagentStreamState("call-1")
    writer = _Writer()
    monkeypatch.setattr(state, "flush_tool_args_previews", lambda: [{"event_type": "tool_args_delta"}])
    monkeypatch.setattr(
        ss,
        "_iter_subagent_stream_events",
        lambda *args, **kwargs: [{"event_type": ss.SSE_EVENT_SUBAGENT_MESSAGE}],
    )

    ss._process_subagent_update({}, state, writer, "call-1")

    assert [event["event"]["event_type"] for event in writer.events] == [
        "tool_args_delta",
        ss.SSE_EVENT_SUBAGENT_MESSAGE,
    ]
    assert state.last_trail_anchor == ""


def test_extract_interrupt_payload_wraps_non_dict_value():
    assert ss._extract_interrupt_payload(None) is None
    assert ss._extract_interrupt_payload([]) == {}
    assert ss._extract_interrupt_payload(42) == {"value": 42}
    assert ss._extract_interrupt_payload(SimpleNamespace(value={"kind": "approval"})) == {"kind": "approval"}


def test_track_tool_event_ignores_empty_tool_call_id():
    state = _SubagentStreamState("call-1")

    ss._track_subagent_tool_event(state, {"event_type": ss.SSE_EVENT_TOOL_STARTED, "tool_call_id": ""})
    assert state.tool_history == {}

    ss._track_subagent_tool_event(state, {"event_type": ss.SSE_EVENT_TOOL_COMPLETED, "tool_call_id": "c1"})
    assert state.tool_history == {}


def test_subagent_usage_total_skips_invalid_numbers():
    assert ss._subagent_usage_total({"total_tokens": "bad", "total": 10}) == 10
    assert ss._subagent_usage_total({"total_tokens": None, "total": None}) == 0


def test_capture_usage_ignores_empty_or_non_dict_payloads():
    captured: dict = {}

    ss._capture_custom_subagent_usage({"type": "token_usage", "usage": {}}, captured)
    assert captured == {}

    ss._capture_update_subagent_usage({"node": "not-a-dict", "other": {"token_usage": {}}}, captured)
    assert captured == {}


def test_build_subagent_state_marks_task_identity():
    runtime = SimpleNamespace(state={"conversation_id": "c1", "user_id": "u1"}, context={})

    state = ss._build_subagent_state(runtime, "任务书", task_id="task-1", owner_token="owner-1")

    assert state["subagent_task_id"] == "task-1"
    assert state["subagent_owner_token"] == "owner-1"
    assert state["messages"][-1].content == "任务书"


def _available_skills_xml(*skill_names):
    entries = "".join(f"<skill><name>{name}</name></skill>" for name in skill_names)
    return f"<available_skills>{entries}</available_skills>"


def _follow_up_spec(*, available_skills_xml="", available_skill_names=None, mcp_access=None):
    return SimpleNamespace(
        tools=[
            SimpleNamespace(name="mcp_crm_lookup", metadata={"origin": "mcp"}),
            SimpleNamespace(name="mcp_tool_load"),
            SimpleNamespace(name="mcp_tool_call"),
        ],
        mcp_load_active=True,
        mcp_access=mcp_access,
        available_skills_xml=available_skills_xml,
        available_skill_names=available_skill_names,
    )


def test_build_subagent_state_restores_loaded_state_for_follow_up():
    history = [
        AIMessage(
            content="",
            tool_calls=[
                {"id": "load-tool", "name": "mcp_tool_load", "args": {"query": "mcp_crm_lookup|mcp_removed"}},
                {"id": "load-skill", "name": "load_skill", "args": {"name": "data-analyzing"}},
                {"id": "load-removed-skill", "name": "load_skill", "args": {"name": "removed-skill"}},
            ],
        ),
        ToolMessage(
            content=json.dumps({"count": 2, "results": [{"name": "mcp_crm_lookup"}, {"name": "mcp_removed"}]}),
            name="mcp_tool_load",
            tool_call_id="load-tool",
        ),
        ToolMessage(content='<skill_content name="data-analyzing">', name="load_skill", tool_call_id="load-skill"),
        ToolMessage(
            content='<skill_content name="removed-skill">',
            name="load_skill",
            tool_call_id="load-removed-skill",
        ),
    ]
    runtime = SimpleNamespace(state={"conversation_id": "c1"}, context={})

    state = ss._build_subagent_state(
        runtime,
        "继续",
        history,
        spec=_follow_up_spec(available_skills_xml=_available_skills_xml("data-analyzing")),
    )

    assert state["loaded_tool_names"] == ["mcp_crm_lookup"]
    assert state["loaded_skills"] == ["data-analyzing"]


def test_build_subagent_state_restores_loaded_tools_from_mcp_access_view():
    history = [
        AIMessage(
            content="",
            tool_calls=[
                {"id": "load-tool", "name": "mcp_tool_load", "args": {"query": "search"}},
            ],
        ),
        ToolMessage(
            content=json.dumps({"count": 1, "results": [{"name": "search"}]}),
            name="mcp_tool_load",
            tool_call_id="load-tool",
        ),
    ]
    runtime = SimpleNamespace(state={"conversation_id": "c1"}, context={})

    state = ss._build_subagent_state(
        runtime,
        "继续",
        history,
        # 视图中的实体名不在 spec.tools 里，确认确实消费了冻结视图而不是现场回退。
        spec=_follow_up_spec(mcp_access=MCPAccessView(frozenset({"search"}))),
    )

    assert state["loaded_tool_names"] == ["search"]


def test_build_subagent_state_restores_offloaded_load_from_history_query():
    history = [
        AIMessage(
            content="",
            tool_calls=[
                {"id": "load-tool", "name": "mcp_tool_load", "args": {"query": "mcp_crm_lookup|mcp_removed"}},
            ],
        ),
        ToolMessage(
            content=f"{TOOL_RESULT_OFFLOADED_MARKER}\nresult_path=/tmp/mcp-load.txt",
            name="mcp_tool_load",
            tool_call_id="load-tool",
        ),
    ]
    runtime = SimpleNamespace(state={"conversation_id": "c1"}, context={})

    state = ss._build_subagent_state(runtime, "继续", history, spec=_follow_up_spec())

    assert state["loaded_tool_names"] == ["mcp_crm_lookup"]


def test_build_subagent_state_uses_structured_skill_names_over_xml():
    history = [
        AIMessage(
            content="",
            tool_calls=[{"id": "load-skill", "name": "load_skill", "args": {"name": "data-analyzing"}}],
        ),
        ToolMessage(content='<skill_content name="data-analyzing">', name="load_skill", tool_call_id="load-skill"),
    ]
    runtime = SimpleNamespace(state={"conversation_id": "c1"}, context={})

    state = ss._build_subagent_state(
        runtime,
        "继续",
        history,
        spec=_follow_up_spec(
            available_skills_xml=_available_skills_xml("removed-skill"),
            available_skill_names=frozenset({"data-analyzing"}),
        ),
    )

    assert state["loaded_skills"] == ["data-analyzing"]


def test_build_subagent_state_does_not_fall_back_to_xml_for_empty_structured_skill_names():
    history = [
        AIMessage(
            content="",
            tool_calls=[{"id": "load-skill", "name": "load_skill", "args": {"name": "data-analyzing"}}],
        ),
        ToolMessage(content='<skill_content name="data-analyzing">', name="load_skill", tool_call_id="load-skill"),
    ]
    runtime = SimpleNamespace(state={"conversation_id": "c1"}, context={})

    state = ss._build_subagent_state(
        runtime,
        "继续",
        history,
        spec=_follow_up_spec(
            available_skills_xml=_available_skills_xml("data-analyzing"),
            available_skill_names=frozenset(),
        ),
    )

    assert state["loaded_skills"] == []


def test_build_subagent_state_skips_failed_loads_in_history():
    history = [
        AIMessage(
            content="",
            tool_calls=[
                {"id": "load-tool", "name": "mcp_tool_load", "args": {"query": "mcp_crm_lookup"}},
                {"id": "load-skill", "name": "load_skill", "args": {"name": "data-analyzing"}},
            ],
        ),
        ToolMessage(
            content=f"{TOOL_RESULT_OFFLOADED_MARKER}\nresult_path=/tmp/failed-load.txt",
            name="mcp_tool_load",
            tool_call_id="load-tool",
            status="error",
        ),
        ToolMessage(content="failed", name="load_skill", tool_call_id="load-skill", status="error"),
    ]
    runtime = SimpleNamespace(state={"conversation_id": "c1"}, context={})

    state = ss._build_subagent_state(
        runtime,
        "继续",
        history,
        spec=_follow_up_spec(available_skills_xml=_available_skills_xml("data-analyzing")),
    )

    assert state["loaded_tool_names"] == []
    assert state["loaded_skills"] == []


def test_capture_loaded_state_from_values_stream():
    captured: dict = {}

    ss._capture_subagent_loaded_state(("updates", {"x": {"loaded_tool_names": ["mcp_crm_lookup"]}}), captured)
    ss._capture_subagent_loaded_state(("values", {"messages": []}), captured)
    assert "loaded_state" not in captured

    ss._capture_subagent_loaded_state(
        ("values", {"loaded_tool_names": ["mcp_crm_lookup"], "loaded_skills": ["data-analyzing"]}),
        captured,
    )
    assert captured["loaded_state"] == {
        "loaded_tool_names": ["mcp_crm_lookup"],
        "loaded_skills": ["data-analyzing"],
    }

    ss._capture_subagent_loaded_state(("values", {"loaded_tool_names": [], "loaded_skills": []}), captured)
    assert "loaded_state" not in captured


def test_build_subagent_state_restores_persisted_state_after_compaction():
    history = sh.SubagentHistory(
        [HumanMessage(content="任务"), AIMessage(content="已完成")],
        loaded_state={
            "loaded_tool_names": ["mcp_crm_lookup", "mcp_removed"],
            "loaded_skills": ["data-analyzing", "removed-skill"],
        },
    )
    runtime = SimpleNamespace(state={"conversation_id": "c1"}, context={})

    state = ss._build_subagent_state(
        runtime,
        "继续",
        history,
        spec=_follow_up_spec(available_skills_xml=_available_skills_xml("data-analyzing")),
    )

    assert state["loaded_tool_names"] == ["mcp_crm_lookup"]
    assert state["loaded_skills"] == ["data-analyzing"]


def test_snapshot_loaded_state_prefers_captured_then_history():
    history = sh.SubagentHistory([], loaded_state={"loaded_skills": ["data-analyzing"]})

    assert sh.snapshot_loaded_state({"loaded_state": {"loaded_tool_names": ["mcp_crm_lookup"]}}, history) == {
        "loaded_tool_names": ["mcp_crm_lookup"]
    }
    assert sh.snapshot_loaded_state({}, history) == {"loaded_skills": ["data-analyzing"]}
    assert sh.snapshot_loaded_state(None, []) is None


def test_tool_result_event_without_timing_uses_preview_truncation():
    message = ToolMessage(
        content="x" * (ss.SUBAGENT_RESULT_PREVIEW_MAX_CHARS + 1),
        tool_call_id="c1",
        name="file_read",
    )

    event = ss._subagent_tool_result_event(message, "call-1")

    assert event["truncated"] is True
    assert event["tool_call_id"] == "c1"
