"""agent_stream.py 分支缺口补测。

聚焦 `_generate_chat_data_stream` 闭包之外（无需驱动整条 SSE 流）就能触达的分支：
- 纯归一化函数（思考档位、工具事件格式化）
- 可注入 fake agent / fake DAO 的小协程（AI 消息时间戳回填、快照 writer、心跳续约）
- `_ToolStreamState` 的状态机边角（非 dict 元素、缺 name、index 映射）

闭包内的分支（`write_model_snapshot` 空 adapter、`mark_resume_checkpointed` 等）
需要驱动完整流，成本高出数倍，不在本文件范围内。
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage, ToolMessageChunk

from apps.agent_app.agent_service.conversation import agent_run_support, agent_stream, conversation_service
from apps.agent_app.agent_service.run.agent_inbox_service import AgentRunLeaseLostError, agent_inbox_service
from apps.agent_app.agent_service.run.agent_run_event_service import agent_run_event_service
from apps.agent_app.agent_service.run.agent_run_runtime import agent_run_runtime
from apps.agent_app.agent_service.run.completion_options import normalize_thinking_effort
from apps.agent_app.agent_service.run.conversation_event_service import conversation_event_service


def _install_conversation_runtime(monkeypatch, **methods):
    for name, impl in methods.items():
        monkeypatch.setattr(conversation_event_service, name, impl)


# --------------------------------------------------------------------------- #
# _normalize_thinking_effort（291-296）
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("HIGH", "high"),  # 大小写与空白都要归一化
        ("  Medium  ", "medium"),
        ("", None),  # 空串归一后仍是空 → None
        ("   ", None),
        (None, None),  # 非 str 直接 None
        (3, None),
        (["high"], None),
    ],
)
def test_normalize_thinking_effort(raw, expected):
    assert normalize_thinking_effort(raw) == expected


# --------------------------------------------------------------------------- #
# _persist_latest_ai_message_timestamp（299-321）
# --------------------------------------------------------------------------- #


class _FakeTimestampAgent:
    """最小 agent 替身：只提供 aupdate_state / aget_state，可注入异常。"""

    def __init__(self, *, aupdate_error: Exception | None = None, with_aget_state: bool = True):
        self.aupdate_calls: list[dict] = []
        self._aupdate_error = aupdate_error
        if with_aget_state:

            async def aget_state(config):
                return SimpleNamespace(values={"messages": [], "source": "aget_state"})

            self.aget_state = aget_state

    async def aupdate_state(self, config, values, as_node=None):
        self.aupdate_calls.append({"config": config, "values": values, "as_node": as_node})
        if self._aupdate_error is not None:
            raise self._aupdate_error


def _state_with(messages) -> SimpleNamespace:
    return SimpleNamespace(values={"messages": messages})


@pytest.mark.asyncio
async def test_persist_timestamp_returns_state_when_no_ai_message():
    """消息里没有 AIMessage 时直接原样返回，不触碰 agent（305->304、308->309）。"""
    agent = _FakeTimestampAgent()
    state = _state_with([HumanMessage(content="用户问题"), ToolMessage(content="工具结果", tool_call_id="c1")])

    result = await agent_stream._persist_latest_ai_message_timestamp(agent, {"configurable": {}}, state)

    assert result is state
    assert agent.aupdate_calls == []  # docstring 声称「不触碰 agent」，由调用记录证明


@pytest.mark.asyncio
async def test_persist_timestamp_handles_none_state_and_empty_messages():
    state = None
    assert await agent_stream._persist_latest_ai_message_timestamp(_FakeTimestampAgent(), {}, state) is None

    empty = _state_with([])
    assert await agent_stream._persist_latest_ai_message_timestamp(_FakeTimestampAgent(), {}, empty) is empty

    non_dict = SimpleNamespace(values=None)
    assert await agent_stream._persist_latest_ai_message_timestamp(_FakeTimestampAgent(), {}, non_dict) is non_dict


@pytest.mark.asyncio
async def test_persist_timestamp_skips_when_timestamp_already_present():
    """latest AI 消息已带 timestamp 且无统计要写时不重复回填（311->312）。"""
    agent = _FakeTimestampAgent()
    state = _state_with(
        [
            HumanMessage(content="问题"),
            AIMessage(content="答案", additional_kwargs={"timestamp": "2026-08-30 00:00:00"}),
        ]
    )

    result = await agent_stream._persist_latest_ai_message_timestamp(agent, {"configurable": {}}, state)

    assert result is state
    assert agent.aupdate_calls == []


@pytest.mark.asyncio
async def test_persist_generation_stats_writes_even_when_timestamp_present():
    """回归：ResponseTimestampMiddleware 已给消息盖 timestamp，generation_stats 仍必须写入。

    旧实现把「时间戳已存在」当整体短路条件，导致 chat_data 主链路（middleware 盖戳）上
    生成统计永远落不了 checkpoint，历史回放读不到。
    """
    agent = _FakeTimestampAgent()
    state = _state_with(
        [
            HumanMessage(content="问题"),
            AIMessage(content="答案", additional_kwargs={"timestamp": "2026-10-13 10:00:00"}),
        ]
    )
    stats = {"first_token_ms": 1800, "duration_ms": 2400, "output_tokens": 6, "tokens_per_second": 2}

    result = await agent_stream._persist_latest_ai_message_timestamp(
        agent, {"configurable": {}}, state, generation_stats=stats
    )

    assert result is not state
    assert len(agent.aupdate_calls) == 1
    patched = agent.aupdate_calls[0]["values"]["messages"][0]
    assert patched.additional_kwargs["generation_stats"] == stats
    # 时间戳已由 middleware 盖章，不得被本函数覆盖
    assert patched.additional_kwargs["timestamp"] == "2026-10-13 10:00:00"


@pytest.mark.asyncio
async def test_persist_timestamp_skips_when_agent_cannot_update_state(monkeypatch):
    """agent 没有 aupdate_state 时直接短路放弃，不抛错也不触发写入失败兜底（311->312）。"""
    warnings: list[str] = []
    monkeypatch.setattr(agent_run_support.logger, "warning", lambda *args, **kwargs: warnings.append(str(args[0])))
    message = AIMessage(content="答案")
    state = _state_with([message])

    result = await agent_stream._persist_latest_ai_message_timestamp(object(), {"configurable": {}}, state)

    assert result is state
    assert warnings == []  # 走的是短路，不是 aupdate_state 抛错后的吞错告警
    assert "timestamp" not in message.additional_kwargs


@pytest.mark.asyncio
async def test_persist_timestamp_writes_timestamp_and_returns_fresh_state():
    """正常回填：写入 timestamp 并把 aget_state 的最新状态返回（304->305）。"""
    agent = _FakeTimestampAgent()
    state = _state_with([HumanMessage(content="问题"), AIMessage(content="答案")])

    result = await agent_stream._persist_latest_ai_message_timestamp(agent, {"configurable": {}}, state)

    assert result is not state
    assert result.values["source"] == "aget_state"
    assert len(agent.aupdate_calls) == 1
    call = agent.aupdate_calls[0]
    assert call["as_node"] == "model"
    patched = call["values"]["messages"][0]
    assert patched.additional_kwargs["timestamp"]
    # 原消息不应被就地修改
    assert "timestamp" not in state.values["messages"][1].additional_kwargs


@pytest.mark.asyncio
async def test_persist_timestamp_falls_back_to_state_when_agent_has_no_aget_state():
    agent = _FakeTimestampAgent(with_aget_state=False)
    state = _state_with([AIMessage(content="答案")])

    result = await agent_stream._persist_latest_ai_message_timestamp(agent, {"configurable": {}}, state)

    assert result is state
    assert len(agent.aupdate_calls) == 1


@pytest.mark.asyncio
async def test_persist_timestamp_swallows_agent_update_failure():
    """aupdate_state 抛错只告警，不向上冒泡（319-321）。"""
    agent = _FakeTimestampAgent(aupdate_error=RuntimeError("checkpointer unavailable"))
    message = AIMessage(content="答案")
    state = _state_with([message])

    result = await agent_stream._persist_latest_ai_message_timestamp(agent, {"configurable": {}}, state)

    assert result is state
    assert len(agent.aupdate_calls) == 1  # 确实尝试过写入，不是提前短路
    assert "timestamp" not in message.additional_kwargs  # 失败后原消息未被就地盖章


# --------------------------------------------------------------------------- #
# _persist_agent_turn_history（324-386）：state_override 直传分支
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_persist_agent_turn_history_uses_state_override_without_touching_adapter():
    """传入 state_override 时不再回落到 adapter.state（339->341）。"""

    class _ExplodingAdapter:
        @property
        def state(self):
            raise AssertionError("不应读取 adapter.state")

    await agent_run_support._persist_agent_turn_history(
        _ExplodingAdapter(),
        conversation_id="conv-1",
        user_id="u1",
        username=None,
        turn_id="turn-1",
        state_override={"messages": "不是列表"},
    )


@pytest.mark.asyncio
async def test_persist_partial_agent_turn_history_noop_without_adapter(monkeypatch):
    """adapter 为 None 时直接返回，不触碰历史补写链路（543->544）。"""
    calls: list[dict] = []

    async def fake_persist(adapter, **kwargs):
        calls.append({"adapter": adapter, **kwargs})

    monkeypatch.setattr(agent_run_support, "_persist_agent_turn_history", fake_persist)

    result = await agent_run_support._persist_partial_agent_turn_history(
        None, conversation_id="conv-1", user_id="u1", username=None, turn_id="turn-1"
    )

    assert result is None
    assert calls == []


# --------------------------------------------------------------------------- #
# _LatestModelSnapshotWriter（389-427）
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_snapshot_writer_submit_copies_only_list_fields():
    """messages / context_compression_events 做浅拷贝，其余字段保持引用（405->407、407->408）。"""
    writes: list[dict] = []

    async def write(snapshot):
        writes.append(snapshot)

    writer = agent_stream._LatestModelSnapshotWriter(write, task_name="t")
    marker = object()
    state = {
        "messages": [HumanMessage(content="a")],
        "context_compression_events": [{"kind": "x"}],
        "scalar": marker,
    }

    writer.submit(state)

    pending = writer._pending
    assert pending["messages"] is not state["messages"]
    assert pending["messages"] == state["messages"]
    assert pending["context_compression_events"] is not state["context_compression_events"]
    assert pending["scalar"] is marker

    await writer.flush()
    assert len(writes) == 1


@pytest.mark.asyncio
async def test_snapshot_writer_submit_tolerates_none_and_non_list_fields():
    writes: list[dict] = []

    async def write(snapshot):
        writes.append(snapshot)

    writer = agent_stream._LatestModelSnapshotWriter(write, task_name="t")
    writer.submit(None)
    await writer.flush()
    assert writes == [{}]

    writer.submit({"messages": None, "context_compression_events": "oops"})
    await writer.flush()
    assert writes[-1] == {"messages": None, "context_compression_events": "oops"}


@pytest.mark.asyncio
async def test_snapshot_writer_swallows_write_failure():
    """后台写入抛错只告警，不影响 flush 返回（426-427）。"""

    async def write(_snapshot):
        raise RuntimeError("db down")

    writer = agent_stream._LatestModelSnapshotWriter(write, task_name="t")
    writer.submit({"n": 1})
    await writer.flush()
    assert writer._pending is None


@pytest.mark.asyncio
async def test_snapshot_writer_flush_rechecks_when_newer_task_appears():
    """flush 期间若又有快照被提交并起了新任务，必须继续等新任务排空（417->414）。

    构造方式：让第一个 runner 阻塞在 gate 上，flush 挂在 `await runner` 处；
    gate.set() 后 runner 先结束并把自己的完成回调排入队列，随后才轮到同样等在
    gate 上的 helper —— helper 这时看到的 `writer._task` 已完成，于是 submit 会
    新建第二个任务。flush 恢复时发现 `_task` 已经换人，需要再等一轮。
    """
    writes: list[dict] = []
    gate = asyncio.Event()

    async def write(snapshot):
        writes.append(snapshot)
        if snapshot.get("n") == 1:
            await gate.wait()

    writer = agent_stream._LatestModelSnapshotWriter(write, task_name="t")
    writer.submit({"n": 1})
    await asyncio.sleep(0)  # runner 取走 pending，阻塞在 gate

    flush_task = asyncio.create_task(writer.flush())
    await asyncio.sleep(0)  # flush 挂起在 await runner

    async def submit_after_runner_finishes():
        await gate.wait()
        writer.submit({"n": 2})

    helper = asyncio.create_task(submit_after_runner_finishes())
    await asyncio.sleep(0)  # helper 注册为 gate 的第二个等待者

    gate.set()
    await flush_task
    await helper

    assert [item["n"] for item in writes] == [1, 2]
    assert writer._pending is None


# --------------------------------------------------------------------------- #
# _merge_message_snapshots（450-468）
# --------------------------------------------------------------------------- #


def test_merge_message_snapshots_keeps_messages_without_dedup_key():
    """`_stream_message_key` 返回 None 的消息不去重，全部追加且不加进 seen（466->461）。"""
    existing = [HumanMessage(content="已有")]
    no_key_a = ToolMessage(content="结果A", tool_call_id="", id=None)
    no_key_b = ToolMessage(content="结果B", tool_call_id="", id=None)

    merged = agent_stream._merge_message_snapshots(existing, [no_key_a, no_key_b])

    assert merged == [existing[0], no_key_a, no_key_b]


def test_merge_message_snapshots_dedups_by_key():
    # 历史消息可能没有 id：此时按 tool_call_id 去重
    tool_a = ToolMessage(content="结果A", tool_call_id="call-1", id=None)
    tool_a_dup = ToolMessage(content="结果A(重复)", tool_call_id="call-1", id=None)

    merged = agent_stream._merge_message_snapshots([tool_a], [tool_a_dup])

    assert merged == [tool_a]


# --------------------------------------------------------------------------- #
# _format_tool_event（562-597）
# --------------------------------------------------------------------------- #


def test_format_tool_event_includes_args_and_message():
    """args / message 非空时挂到事件体上（590->592、595->596）。"""
    event = agent_stream._format_tool_event(
        "file_read",
        "call-1",
        "completed",
        args={"path": "/mnt/a"},
        result="文件内容",
        message="读取成功",
        timestamp="2026-08-30 00:00:00",
    )

    assert '"args"' in event and "/mnt/a" in event
    assert "读取成功" in event
    assert '"timestamp": "2026-08-30 00:00:00"' in event


def test_format_tool_event_omits_optional_fields():
    event = agent_stream._format_tool_event("file_read", None, "running")

    assert '"args"' not in event
    assert '"message"' not in event
    assert '"result"' not in event


# --------------------------------------------------------------------------- #
# _ToolStreamState（695-801）
# --------------------------------------------------------------------------- #


def test_handle_tool_calls_skips_non_dict_entries():
    """非 dict 元素直接跳过（713->714）。"""
    state = agent_stream._ToolStreamState()

    events = state.handle_tool_calls(["not-a-dict", None, 42])

    assert events == []
    assert state.tool_names == {}
    assert state.active_tool_call_id is None


def test_handle_tool_calls_records_index_and_args_fallback():
    """带 index 的调用登记到下标记映射，dict args 存入兜底表（722->723）。"""
    state = agent_stream._ToolStreamState()

    state.handle_tool_calls(
        [
            {"id": "call-1", "name": "file_read", "index": 0, "args": {"path": "/a"}},
            {"id": "call-2", "name": "file_write", "index": "not-an-int", "args": {"path": "/b"}},
            {"id": "call-3", "name": "glob", "index": 1, "args": "raw-string"},
            {"id": "", "name": "missing-id"},
            {"id": "call-4", "name": ""},
        ]
    )

    assert state.index_map == {0: "call-1", 1: "call-3"}
    assert state.args_fallback == {"call-1": {"path": "/a"}, "call-2": {"path": "/b"}}
    assert "call-3" not in state.args_fallback
    assert state.tool_names == {"call-1": "file_read", "call-2": "file_write", "call-3": "glob"}


def test_handle_tool_calls_accepts_json_string_args():
    """内网 Qwen3.6 经 vLLM 返回的 args 是 JSON 字符串（非 dict），直播侧不得丢弃。"""
    state = agent_stream._ToolStreamState()

    events = state.handle_tool_calls(
        [
            {"id": "call-1", "name": "calculator_tool", "args": '{"calculations": [{"expression": "1 + 1"}]}'},
        ]
    )

    assert state.args_fallback["call-1"] == {"calculations": [{"expression": "1 + 1"}]}
    assert state.args_buffer["call-1"] == '{"calculations": [{"expression": "1 + 1"}]}'
    # running 事件（tool_started + tool 两条）应携带解析后的结构化参数
    assert len(events) == 2
    assert all('"calculations"' in event for event in events)


def test_handle_tool_calls_accepts_double_encoded_json_args():
    """双层编码字符串也应剥出 dict 兜底，原始文本进 buffer 由完成时统一解析。"""
    state = agent_stream._ToolStreamState()
    double_encoded = json.dumps(json.dumps({"a": 1}))

    state.handle_tool_calls([{"id": "call-1", "name": "file_read", "args": double_encoded}])

    assert state.args_fallback["call-1"] == {"a": 1}
    assert state.args_buffer["call-1"] == double_encoded


def test_build_completion_event_carries_args_for_frontend():
    """tool_completed/tool_failed 生命周期事件须带 args 字段（前端 onToolLifecycle 只读 args）。"""
    state = agent_stream._ToolStreamState()
    payload = state.build_tool_message_payload(
        ToolMessageChunk(content="2", tool_call_id="call-1", name="calculator_tool")
    )

    event = state.build_completion_event(payload)

    assert "tool_completed" in event
    assert json.loads(event.split("data:", 1)[1])["args"] == payload["accumulated_args"]


def test_build_completion_event_fills_missing_tool_timing():
    """完成事件缺计时（被外层中间件提前拒绝）时，用 tool_started 时刻兜底补齐。"""
    state = agent_stream._ToolStreamState()
    state.handle_tool_calls([{"id": "call-1", "name": "mcp_chatdata_query_execute", "args": {}}])
    started_at_ms = state.tool_started_at["call-1"]

    payload = state.build_tool_message_payload(
        ToolMessageChunk(
            content='{"status": "error"}',
            tool_call_id="call-1",
            name="mcp_chatdata_query_execute",
            status="error",
        )
    )
    # 模拟被技能前置/审批等外层中间件拒绝：ToolMessage 没有 ToolTimingMiddleware 盖章
    payload["started_at_ms"] = None
    payload["ended_at_ms"] = None

    event = state.build_completion_event(payload)
    data = json.loads(event.split("data:", 1)[1])
    assert "tool_failed" in event
    assert data["started_at_ms"] == started_at_ms
    assert data["ended_at_ms"] >= started_at_ms
    assert "call-1" not in state.tool_started_at


def test_handle_tool_call_chunks_skips_non_dict_entries():
    """非 dict 分片跳过（733->734）。"""
    state = agent_stream._ToolStreamState()

    assert state.handle_tool_call_chunks([None, "junk", 7]) == []
    assert state.tool_names == {}


def test_handle_tool_call_chunks_without_name_keeps_id_only():
    """有 id 没 name 时不写入工具名、不发 running；首片参数仍按新语义立即预览。"""
    state = agent_stream._ToolStreamState()

    events = state.handle_tool_call_chunks([{"id": "call-9", "args": "{}"}])

    assert len(events) == 1
    assert "event: tool_args_delta" in events[0]
    assert "running" not in events[0]
    assert state.active_tool_call_id == "call-9"
    assert "call-9" not in state.tool_names


def test_handle_tool_call_chunks_records_index_and_emits_running():
    """带 index 且能解析出工具名时登记下标并补发 running（743->744）。"""
    state = agent_stream._ToolStreamState()

    events = state.handle_tool_call_chunks(
        [
            {"id": "call-x", "name": "file_read", "index": 3, "args": '{"pa'},
        ]
    )

    assert state.index_map == {3: "call-x"}
    assert state.tool_names["call-x"] == "file_read"
    assert state.args_buffer["call-x"] == '{"pa'
    # _running_event 一次补发「工具开始」+「工具执行中」两条事件
    running_events = [event for event in events if "running" in event]
    assert len(running_events) == 2
    assert all("file_read" in event for event in running_events)
    # 首片参数立即预览，不再等 32 字符阈值
    assert len([event for event in events if "event: tool_args_delta" in event]) == 1


def test_handle_tool_call_chunks_resolves_id_from_index_map():
    """分片只有 index 没有 id 时从下标记映射反查（覆盖 750-753 的三段兜底）。"""
    state = agent_stream._ToolStreamState()
    state.index_map[5] = "call-known"

    state.handle_tool_call_chunks([{"index": 5, "args": "th"}])

    assert state.args_buffer["call-known"] == "th"


def test_build_tool_message_payload_attaches_accumulated_args():
    """tool_call_id 非空时把累积参数挂上并清理缓冲（770->777）。"""
    state = agent_stream._ToolStreamState()
    state.args_buffer["call-1"] = '{"path": "/a"}'
    state.args_fallback["call-1"] = {"path": "/fallback"}
    state.tool_names["call-1"] = "file_read"

    payload = state.build_tool_message_payload(ToolMessageChunk(content="文件内容", tool_call_id="call-1"))

    assert payload["type"] == "tool"
    assert payload["tool_name"] == "file_read"
    assert payload["status"] == "completed"
    assert payload["accumulated_args"] == {"path": "/a"}
    assert state.args_buffer == {}
    assert state.args_fallback == {}


def test_build_tool_message_payload_marks_error_and_timing():
    state = agent_stream._ToolStreamState()

    # 成败只认显式协议位：ToolMessage 原生 status="error" 才判失败
    chunk = ToolMessageChunk(
        content="Error: 工具执行失败",
        tool_call_id="call-2",
        status="error",
        additional_kwargs={"started_at_ms": 100, "ended_at_ms": 250},
    )
    payload = state.build_tool_message_payload(chunk)

    assert payload["status"] == "error"
    assert payload["started_at_ms"] == 100
    assert payload["ended_at_ms"] == 250
    assert payload["accumulated_args"] == {}


def test_build_tool_message_payload_skips_args_without_tool_call_id():
    """没有 tool_call_id 时不挂累积参数，工具名回落到消息自带的 name（770->777）。"""
    state = agent_stream._ToolStreamState()
    state.args_buffer[""] = "ignored"

    payload = state.build_tool_message_payload(ToolMessageChunk(content="结果", tool_call_id=""))

    assert "accumulated_args" not in payload
    assert payload["tool_name"] == ""
    assert state.args_buffer == {"": "ignored"}


def test_reconcile_state_messages_cancels_announced_but_unexecuted_tool_calls():
    """流式播报过、但最终 AIMessage 不包含的工具调用要收口为「未执行」，不能一直转。"""
    state = agent_stream._ToolStreamState()
    state.handle_tool_call_chunks(
        [
            {"id": "ghost-1", "name": "officecli_run", "index": 0, "args": '{"intent":"验证 OfficeCLI 可用"}'},
        ]
    )
    final_ai = AIMessage(
        content="",
        tool_calls=[{"id": "real-1", "name": "file_read", "args": {"path": "/a"}}],
    )

    events = state.reconcile_state_messages([final_ai])

    assert len(events) == 1
    assert "tool_failed" in events[0]
    data = json.loads(events[0].split("data:", 1)[1])
    assert data["tool_call_id"] == "ghost-1"
    assert "未执行" in data["content"]
    assert "ghost-1" not in state.running_tool_ids
    # 同一快照重复到达不重复下发
    assert state.reconcile_state_messages([final_ai]) == []


def test_reconcile_state_messages_backfills_tool_message_missing_from_stream():
    """after_model 等中间件生成的 ToolMessage 只出现在 values 时，补发完成事件。"""
    state = agent_stream._ToolStreamState()
    state.handle_tool_calls([{"id": "todos-1", "name": "write_todos", "args": {"todos": []}}])
    ai = AIMessage(
        content="",
        tool_calls=[{"id": "todos-1", "name": "write_todos", "args": {"todos": []}}],
    )
    rejected = ToolMessage(
        content="Error: write_todos should never be called multiple times",
        tool_call_id="todos-1",
        name="write_todos",
        status="error",
    )

    events = state.reconcile_state_messages([ai, rejected])

    assert len(events) == 2
    assert "tool_failed" in events[0]
    data = json.loads(events[0].split("data:", 1)[1])
    assert data["tool_call_id"] == "todos-1"
    assert "multiple times" in data["content"]
    assert "todos-1" not in state.running_tool_ids
    assert state.reconcile_state_messages([ai, rejected]) == []


def test_reconcile_state_messages_publishes_authoritative_args_from_ai_message():
    """最终 AIMessage 参数是权威口径：补发完整快照，替换流式中间版本。"""
    state = agent_stream._ToolStreamState()
    state.handle_tool_call_chunks(
        [
            {
                "id": "sub-1",
                "name": "subagent",
                "index": 0,
                "args": '{"subagent_type":"general","label":"统计脚本","background":false,"timeout_seconds":60}',
            }
        ]
    )
    # 流式阶段已经下发过一版参数（含最终调用没有的 background、且 timeout 是旧值）
    state.args_fallback["sub-1"] = {
        "subagent_type": "general",
        "label": "统计脚本",
        "background": False,
        "timeout_seconds": 60,
    }
    ai = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "sub-1",
                "name": "subagent",
                "args": {
                    "action": "start",
                    "subagent_type": "general",
                    "label": "统计脚本",
                    "timeout_seconds": 120,
                },
            }
        ],
    )

    events = state.reconcile_state_messages([ai])

    assert len(events) == 1
    assert "tool_progress" in events[0]
    data = json.loads(events[0].split("data:", 1)[1])
    assert data["tool_call_id"] == "sub-1"
    assert data["args"]["timeout_seconds"] == 120
    assert "background" not in data["args"]
    assert data.get("replace_args") is True
    assert state.args_fallback["sub-1"]["timeout_seconds"] == 120
    # 同一快照重复到达不重复补发
    assert state.reconcile_state_messages([ai]) == []


def test_tool_completion_keeps_authoritative_args_missing_from_stream():
    """完成事件整体使用最终参数，不能把流式旧值或多余字段带回来。"""
    state = agent_stream._ToolStreamState()
    state.handle_tool_call_chunks(
        [
            {
                "id": "sub-2",
                "name": "subagent",
                "index": 0,
                "args": '{"subagent_type":"general","label":"统计脚本","background":false,"timeout_seconds":60}',
            }
        ]
    )
    ai = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "sub-2",
                "name": "subagent",
                "args": {
                    "subagent_type": "general",
                    "label": "统计脚本",
                    "timeout_seconds": 120,
                },
            }
        ],
    )
    state.reconcile_state_messages([ai])

    payload = state.build_tool_message_payload(ToolMessageChunk(content="结果", tool_call_id="sub-2"))

    assert payload["accumulated_args"]["timeout_seconds"] == 120
    assert payload["accumulated_args"]["label"] == "统计脚本"
    assert "background" not in payload["accumulated_args"]


def test_reconcile_publishes_authoritative_args_after_tool_completed():
    """ToolMessage 比最终 AIMessage 先到：完成后再用最终参数纠正一次，且不重复。"""
    state = agent_stream._ToolStreamState()
    state.handle_tool_call_chunks(
        [
            {
                "id": "sub-3",
                "name": "subagent",
                "index": 0,
                "args": '{"subagent_type":"general","label":"统计脚本","background":false,"timeout_seconds":60}',
            }
        ]
    )
    payload = state.build_tool_message_payload(ToolMessageChunk(content="结果", tool_call_id="sub-3"))
    assert payload["accumulated_args"]["timeout_seconds"] == 60

    ai = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "sub-3",
                "name": "subagent",
                "args": {
                    "action": "start",
                    "subagent_type": "general",
                    "label": "统计脚本",
                    "timeout_seconds": 120,
                },
            }
        ],
    )

    events = state.reconcile_state_messages([ai])

    assert len(events) == 1
    data = json.loads(events[0].split("data:", 1)[1])
    assert data["args"]["timeout_seconds"] == 120
    assert "background" not in data["args"]
    assert data.get("replace_args") is True
    assert state.reconcile_state_messages([ai]) == []


# --------------------------------------------------------------------------- #
# _resolve_end_usage / _parse_stream_event
# --------------------------------------------------------------------------- #


def _adapter_with(**kwargs) -> agent_stream._AgentSseStreamAdapter:
    adapter = agent_stream._AgentSseStreamAdapter(agent=SimpleNamespace(), initial_state={}, config={})
    for key, value in kwargs.items():
        setattr(adapter, key, value)
    return adapter


@pytest.mark.asyncio
async def test_values_stream_event_reconciles_ghost_tool_cards():
    """values 快照到达时要把未执行的 running 占位转成 tool_failed 下发。"""
    adapter = _adapter_with()
    adapter.tool_stream_state.handle_tool_call_chunks(
        [
            {"id": "ghost-1", "name": "write_todos", "index": 0, "args": '{"todos":[]}'},
        ]
    )
    final_ai = AIMessage(
        content="",
        tool_calls=[{"id": "real-1", "name": "file_read", "args": {"path": "/a"}}],
    )

    events = [
        event
        async for event in adapter._process_stream_event(
            ("values", {"messages": [final_ai]}),
            0.0,
        )
    ]

    assert adapter.state_values["messages"] == [final_ai]
    assert len(events) == 1
    assert "tool_failed" in events[0]
    assert "ghost-1" in events[0]


def test_resolve_end_usage_prefers_latest_in_memory_payload():
    """显式要求最新用量时返回内存里的完整 payload（1052->1053）。"""
    adapter = _adapter_with(
        state=SimpleNamespace(values={"token_usage": {"llm_calls": 1}}),
        latest_token_usage={"total_tokens": 999},
    )

    assert adapter._resolve_end_usage(True) == {"total_tokens": 999}


def test_resolve_end_usage_treats_legacy_checkpoint_as_authoritative():
    """新版 checkpoint 只存计数器，命中断言集合时才以 state 为准（1056->1057）。"""
    adapter = _adapter_with(
        state=SimpleNamespace(values={"token_usage": {"llm_calls": 3, "breakdown": []}}),
        latest_token_usage={"total_tokens": 999},
    )

    assert adapter._resolve_end_usage(False) == {"llm_calls": 3, "breakdown": []}


def test_resolve_end_usage_keeps_legacy_checkpoint_with_breakdown_only():
    adapter = _adapter_with(
        state=SimpleNamespace(values={"token_usage": {"breakdown": [{"role": "human"}]}}),
        latest_token_usage={"total_tokens": 999},
    )

    assert adapter._resolve_end_usage(False) == {"breakdown": [{"role": "human"}]}


def test_resolve_end_usage_falls_back_when_state_has_no_usage():
    adapter = _adapter_with(state=None, latest_token_usage={"total_tokens": 7})

    assert adapter._resolve_end_usage(False) == {"total_tokens": 7}


def test_parse_stream_event_marks_unknown_shape():
    """既不是二元组也不是已知 stream_mode 时归为 unknown（1062->1070）。"""
    sentinel = object()

    assert agent_run_support.parse_agent_stream_event(sentinel) == ("unknown", sentinel)
    assert agent_run_support.parse_agent_stream_event(("a", "b", "c")) == (
        "unknown",
        ("a", "b", "c"),
    )


# --------------------------------------------------------------------------- #
# _heartbeat_agent_run（1194-1225）
# --------------------------------------------------------------------------- #


@pytest.fixture
def _fast_heartbeat(monkeypatch):
    """把心跳里的 1 秒 sleep 换成一次事件循环让出，避免用例真的等 1 秒。"""
    real_sleep = asyncio.sleep

    async def fast_sleep(_delay):
        await real_sleep(0)

    monkeypatch.setattr(agent_stream.asyncio, "sleep", fast_sleep)


async def _pending_forever():
    await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_heartbeat_lease_lost_without_owner_task_returns_quietly(_fast_heartbeat, monkeypatch):
    """租约丢失但没有可取消的宿主任务时立即返回，不续约、不重试（1207->1209）。"""
    heartbeat_calls: list[tuple] = []
    cancel_calls: list[tuple] = []
    renew_calls: list[tuple] = []

    async def heartbeat_run(run_id, owner_token):
        heartbeat_calls.append((run_id, owner_token))
        raise AgentRunLeaseLostError("taken over")

    async def fake_renew(run_id, owner_token):
        renew_calls.append((run_id, owner_token))

    monkeypatch.setattr(agent_inbox_service, "heartbeat_run", heartbeat_run)
    monkeypatch.setattr(agent_run_event_service, "renew_owner", fake_renew)
    monkeypatch.setattr(
        agent_stream, "_cancel_agent_owner_task", lambda task, reason: cancel_calls.append((task, reason))
    )

    # 加超时：实现若回归成「无限重试」会失败而不是把用例挂死
    result = await asyncio.wait_for(agent_stream._heartbeat_agent_run("run-1", None, "tok"), timeout=2)

    assert result is None
    assert heartbeat_calls == [("run-1", "tok")]
    assert cancel_calls == [(None, "agent_run_lease_lost")]
    assert renew_calls == []


@pytest.mark.asyncio
async def test_heartbeat_lease_lost_cancels_owner_task(_fast_heartbeat, monkeypatch):
    """租约丢失且宿主任务仍在跑时协作取消（1207->1208）。"""

    async def heartbeat_run(run_id, owner_token):
        raise AgentRunLeaseLostError("taken over")

    monkeypatch.setattr(agent_inbox_service, "heartbeat_run", heartbeat_run)

    owner = asyncio.create_task(_pending_forever())
    await agent_stream._heartbeat_agent_run("run-1", owner, "tok")

    assert owner.cancelling()
    with pytest.raises(asyncio.CancelledError):
        await owner


@pytest.mark.asyncio
async def test_heartbeat_cancelling_status_without_owner_task_returns(_fast_heartbeat, monkeypatch):
    """状态变为 cancelling 但没有宿主任务时立即返回，不续约、不重试（1214->1216）。"""
    heartbeat_calls: list[tuple] = []
    cancel_calls: list[tuple] = []
    renew_calls: list[tuple] = []

    async def heartbeat_run(run_id, owner_token):
        heartbeat_calls.append((run_id, owner_token))
        return "cancelling"

    async def fake_renew(run_id, owner_token):
        renew_calls.append((run_id, owner_token))

    monkeypatch.setattr(agent_inbox_service, "heartbeat_run", heartbeat_run)
    monkeypatch.setattr(agent_run_event_service, "renew_owner", fake_renew)
    monkeypatch.setattr(
        agent_stream, "_cancel_agent_owner_task", lambda task, reason: cancel_calls.append((task, reason))
    )

    result = await asyncio.wait_for(agent_stream._heartbeat_agent_run("run-1", None, "tok"), timeout=2)

    assert result is None
    assert heartbeat_calls == [("run-1", "tok")]
    assert cancel_calls == [(None, "agent_run_cancelled")]
    assert renew_calls == []


@pytest.mark.asyncio
async def test_heartbeat_cancelling_status_cancels_owner_task(_fast_heartbeat, monkeypatch):
    """状态变为 cancelling 时取消本地执行（1214->1215）。"""

    async def heartbeat_run(run_id, owner_token):
        return "cancelling"

    monkeypatch.setattr(agent_inbox_service, "heartbeat_run", heartbeat_run)

    owner = asyncio.create_task(_pending_forever())
    await agent_stream._heartbeat_agent_run("run-1", owner, "tok")

    assert owner.cancelling()
    with pytest.raises(asyncio.CancelledError):
        await owner


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal_status", ["failed", "cancelled", "interrupted"])
async def test_heartbeat_terminal_status_cancels_owner_task(_fast_heartbeat, monkeypatch, terminal_status):
    """Run 已被外部收口时，旧执行 task 必须停止，不能只停续约。"""

    async def heartbeat_run(run_id, owner_token):
        return terminal_status

    monkeypatch.setattr(agent_inbox_service, "heartbeat_run", heartbeat_run)

    owner = asyncio.create_task(_pending_forever())
    await agent_stream._heartbeat_agent_run("run-1", owner, "tok")

    assert owner.cancelling()
    with pytest.raises(asyncio.CancelledError):
        await owner


@pytest.mark.asyncio
async def test_heartbeat_renews_owner_lease_while_active(_fast_heartbeat, monkeypatch):
    """active 且持有 owner_token 时续约事件流租约（1204->1205）。"""
    renewed: list[tuple] = []
    calls = {"n": 0}

    async def heartbeat_run(run_id, owner_token):
        calls["n"] += 1
        return "active"

    async def renew_owner(run_id, owner_token):
        renewed.append((run_id, owner_token))

    monkeypatch.setattr(agent_inbox_service, "heartbeat_run", heartbeat_run)
    monkeypatch.setattr(agent_run_event_service, "renew_owner", renew_owner)

    owner = asyncio.create_task(_pending_forever())
    task = asyncio.create_task(agent_stream._heartbeat_agent_run("run-1", owner, "tok"))
    for _ in range(5):
        await asyncio.sleep(0)
    task.cancel()

    assert renewed and renewed[0] == ("run-1", "tok")
    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner


# --------------------------------------------------------------------------- #
# _persist_agent_turn_history：带 Run 的 checkpoint 写入分支（374->375）
# --------------------------------------------------------------------------- #


def _turn_history_adapter() -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(values={"messages": []}),
        archived_turn_messages=[],
        reasoning_segments=[],
        latest_token_usage=None,
    )


@pytest.mark.asyncio
async def test_persist_turn_history_uses_checkpoint_writer_when_run_id_present(monkeypatch):
    """带 run_id 且给了游标提供者时走 checkpoint 写入，游标由 provider 现场取（374->375）。"""
    captured: dict = {}

    async def persist_turn_with_checkpoint(**kwargs):
        captured.update(kwargs)

    _install_conversation_runtime(monkeypatch, persist_turn_with_checkpoint=persist_turn_with_checkpoint)

    await agent_run_support._persist_agent_turn_history(
        _turn_history_adapter(),
        conversation_id="conv-1",
        user_id="u1",
        username=None,
        turn_id="turn-1",
        state_override={"messages": []},
        run_id="run-1",
        owner_token="tok",
        stream_event_id_provider=lambda: "stream-9",
    )

    assert captured["run_id"] == "run-1"
    assert captured["owner_token"] == "tok"
    assert captured["stream_id"] == "stream-9"
    assert captured["turn_id"] == "turn-1"
    assert captured["operator_name"] == ""


@pytest.mark.asyncio
async def test_persist_turn_history_prefers_snapshot_stream_id(monkeypatch):
    """显式给了快照游标时不再调用 provider（379-383 的三元短路）。"""
    captured: dict = {}

    async def persist_turn_with_checkpoint(**kwargs):
        captured.update(kwargs)

    _install_conversation_runtime(monkeypatch, persist_turn_with_checkpoint=persist_turn_with_checkpoint)

    await agent_run_support._persist_agent_turn_history(
        _turn_history_adapter(),
        conversation_id="conv-1",
        user_id="u1",
        username="测试用户",
        turn_id="turn-1",
        state_override={"messages": []},
        run_id="run-1",
        owner_token="tok",
        stream_event_id_provider=lambda: "stream-from-provider",
        snapshot_stream_id="stream-from-snapshot",
    )

    assert captured["stream_id"] == "stream-from-snapshot"
    assert captured["operator_name"] == "测试用户"


# --------------------------------------------------------------------------- #
# _AgentSseStreamAdapter.stream_events / finish
# --------------------------------------------------------------------------- #


class _ScriptedAgent:
    """按脚本产出 astream 事件；可选在末尾抛错。"""

    def __init__(self, events, *, raise_exc: Exception | None = None):
        self._events = events
        self._raise_exc = raise_exc

    async def astream(self, *_args, **_kwargs):
        for event in self._events:
            yield event
        if self._raise_exc is not None:
            raise self._raise_exc


class _DisconnectedRequest:
    async def is_disconnected(self) -> bool:
        return True


@pytest.mark.asyncio
async def test_stream_events_invokes_on_stream_started_once():
    """首个事件到达时回调一次 on_stream_started 并标记 graph 已启动（869->870）。"""
    calls: list[int] = []

    async def on_started():
        calls.append(1)

    usage_event = ("custom", {"type": "token_usage", "usage": {"total_tokens": 1}})
    adapter = agent_stream._AgentSseStreamAdapter(
        agent=_ScriptedAgent([usage_event, usage_event]),
        initial_state={},
        config={},
        on_stream_started=on_started,
    )

    events = [event async for event in adapter.stream_events()]

    assert calls == [1]
    assert adapter.graph_started is True
    assert len(events) == 2


@pytest.mark.asyncio
async def test_stream_events_stops_immediately_when_client_disconnected():
    """客户端断开后收到首个事件就收流，标记 disconnected（871->872）。"""
    adapter = agent_stream._AgentSseStreamAdapter(
        agent=_ScriptedAgent([("custom", {"type": "tool_progress", "tool_call_id": "c1"})]),
        initial_state={},
        config={},
        request=_DisconnectedRequest(),
    )

    events = [event async for event in adapter.stream_events()]

    assert events == []
    assert adapter.disconnected is True


def test_handle_custom_payload_translates_subagent_tool_events():
    """subagent_tool custom 事件翻译成带 parent_tool_call_id 的生命周期 SSE。"""
    adapter = agent_stream._AgentSseStreamAdapter(
        agent=_ScriptedAgent([]),
        initial_state={},
        config={},
    )

    started = adapter._handle_custom_payload(
        {
            "type": "subagent_tool",
            "event": {
                "event_type": "tool_started",
                "tool_call_id": "inner-1",
                "tool_name": "calculator_tool",
                "args": {"expression": "1 + 1"},
                "parent_tool_call_id": "call-parent",
            },
        }
    )
    completed = adapter._handle_custom_payload(
        {
            "type": "subagent_tool",
            "event": {
                "event_type": "tool_completed",
                "tool_call_id": "inner-1",
                "tool_name": "calculator_tool",
                "content": "2",
                "truncated": False,
                "parent_tool_call_id": "call-parent",
            },
        }
    )
    unknown = adapter._handle_custom_payload(
        {
            "type": "subagent_tool",
            "event": {
                "event_type": "bogus",
            },
        }
    )
    malformed = adapter._handle_custom_payload({"type": "subagent_tool", "event": "not-dict"})

    assert len(started) == 1 and started[0].startswith("event: tool_started")
    assert "parent_tool_call_id" in started[0]
    assert '"tool_call_id": "inner-1"' in started[0].replace(" ", " ") or "inner-1" in started[0]
    assert len(completed) == 1 and completed[0].startswith("event: tool_completed")
    assert unknown == []
    assert malformed == []


def test_handle_custom_payload_translates_subagent_message_events():
    """subagent_message 走独立 SSE 事件；空白文本不产生帧。"""
    adapter = agent_stream._AgentSseStreamAdapter(
        agent=_ScriptedAgent([]),
        initial_state={},
        config={},
    )

    emitted = adapter._handle_custom_payload(
        {
            "type": "subagent_tool",
            "event": {
                "event_type": "subagent_message",
                "message_id": "msg-1",
                "content": "先算一下 1+1",
                "truncated": False,
                "parent_tool_call_id": "call-parent",
            },
        }
    )
    blank = adapter._handle_custom_payload(
        {
            "type": "subagent_tool",
            "event": {
                "event_type": "subagent_message",
                "message_id": "msg-2",
                "content": "   ",
                "parent_tool_call_id": "call-parent",
            },
        }
    )

    assert len(emitted) == 1
    assert emitted[0].startswith("event: subagent_message")
    assert "先算一下 1+1" in emitted[0]
    assert "call-parent" in emitted[0]
    assert blank == []


@pytest.mark.asyncio
async def test_stream_events_skips_unknown_event_kind():
    """既不是 custom 也不是 messages 的事件直接跳过（879->880）。"""
    adapter = agent_stream._AgentSseStreamAdapter(
        agent=_ScriptedAgent(["不是二元组", ("updates", {"node": "model"})]),
        initial_state={},
        config={},
    )

    events = [event async for event in adapter.stream_events()]

    # ("updates", {...}) 会被 _parse_stream_event 兜底成 messages 事件并继续处理
    assert events == []


@pytest.mark.asyncio
async def test_stream_events_emits_alarm_and_reraises_on_stream_failure(monkeypatch):
    """流抛错且还没见到任何可见内容时发告警，再把异常原样抛给 Runtime（891->893）。"""
    alarms: list[dict] = []
    monkeypatch.setattr(
        agent_stream,
        "emit_llm_connection_alarm_if_needed",
        lambda exc, **kwargs: alarms.append({"exc": exc, **kwargs}),
    )

    adapter = agent_stream._AgentSseStreamAdapter(
        agent=_ScriptedAgent([], raise_exc=RuntimeError("model unavailable")),
        initial_state={},
        config={},
    )

    with pytest.raises(RuntimeError, match="model unavailable"):
        [event async for event in adapter.stream_events()]

    assert alarms and isinstance(alarms[0]["exc"], RuntimeError)
    assert alarms[0]["ext2"]["error_type"] == "RuntimeError"


@pytest.mark.asyncio
async def test_stream_events_yields_events_from_tool_call_chunks():
    """工具调用分片产生的 running 事件要透传给前端（1037->1038）。"""
    chunk = AIMessageChunk(
        content="",
        tool_call_chunks=[{"id": "call-1", "name": "file_read", "index": 0, "args": '{"pa'}],
    )
    adapter = agent_stream._AgentSseStreamAdapter(
        agent=_ScriptedAgent([("messages", (chunk, {"langgraph_node": "model"}))]),
        initial_state={},
        config={},
    )

    events = [event async for event in adapter.stream_events()]

    assert events
    assert any("file_read" in event for event in events)


@pytest.mark.asyncio
async def test_finish_persists_latest_ai_message_timestamp_when_requested():
    """finish(persist_latest_ai_timestamp=True) 会把回填后的最新状态返回（907->908）。"""
    agent = _FakeTimestampAgent()
    agent.initial_state = {}
    adapter = agent_stream._AgentSseStreamAdapter(agent=agent, initial_state={}, config={})

    payload = await adapter.finish(persist_latest_ai_timestamp=True)

    assert agent.aupdate_calls == []
    assert payload is not None


@pytest.mark.asyncio
async def test_finish_without_timestamp_persist_keeps_agent_state():
    agent = _FakeTimestampAgent()
    adapter = agent_stream._AgentSseStreamAdapter(agent=agent, initial_state={}, config={})

    await adapter.finish()

    assert adapter.state is not None
    assert adapter.state.values["source"] == "aget_state"


# --------------------------------------------------------------------------- #
# start_chat_data_run：skill_names 归一化（1702-1707）
# --------------------------------------------------------------------------- #


@pytest.fixture
def _stub_completion_runtime(monkeypatch):
    captured: dict = {}

    async def fake_get_or_create(*_args, **_kwargs):
        return {}

    async def fake_start_run(conversation_id, user_id, username, runtime_context, **_kwargs):
        captured["runtime_context"] = runtime_context
        return "run-test", []

    def fake_submit(**_kwargs):
        return None

    async def fake_event_stream(**_kwargs):
        if False:  # pragma: no cover - 保持生成器语义
            yield {}

    monkeypatch.setattr(conversation_service, "get_or_create_conversation", fake_get_or_create)
    monkeypatch.setattr(agent_inbox_service, "start_run", fake_start_run)
    monkeypatch.setattr(agent_run_runtime, "submit", fake_submit)
    monkeypatch.setattr(agent_run_event_service, "stream", fake_event_stream)
    return captured


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("单个技能", ["单个技能"]),  # str → 单元素列表（1702->1703）
        ([" 技能A ", "技能B", "", None], ["技能A", "技能B"]),  # list → 去空白去空
        ("非法类型", ["非法类型"]),
        (123, []),  # 既不是 str 也不是 list（1704->1707）
        ({"name": "x"}, []),
        (None, []),
    ],
)
async def test_start_chat_data_run_normalizes_skill_names(_stub_completion_runtime, raw, expected):
    await agent_stream.start_chat_data_run(
        conversation_id="conv-1",
        query="查订单",
        options={"datasource_id": "ds_a", "skill_names": raw},
        user_id="u1",
        username="测试用户",
    )

    assert _stub_completion_runtime["runtime_context"]["skill_names"] == expected


# --------------------------------------------------------------------------- #
# 实时生成速率（generation_speed）：token 粗估 + 滑窗节流推送
# --------------------------------------------------------------------------- #


def test_estimate_stream_tokens_matches_frontend_formula():
    """CJK 1 token/字，其余非空白 4 字符/token，空白不计。"""
    assert agent_stream._estimate_stream_tokens("") == 0
    assert agent_stream._estimate_stream_tokens("   \n\t") == 0
    assert agent_stream._estimate_stream_tokens("你好世界") == 4
    assert agent_stream._estimate_stream_tokens("abcdefgh") == 2
    assert agent_stream._estimate_stream_tokens("ab中cdefg") == 3  # 4 字符 ASCII → 1 + 中文 2
    assert agent_stream._estimate_stream_tokens("a中") == 2


def test_generation_speed_throttled_by_emit_interval(monkeypatch):
    """500ms 节流：间隔内重复采样不重复推送。"""
    now_ms = 1_000_000
    adapter = _adapter_with()
    monkeypatch.setattr(agent_stream.time, "time", lambda: now_ms / 1000)

    adapter._last_speed_emit_ms = now_ms  # 刚推送过，处于节流间隔内
    adapter._sample_generation_speed("abcdefgh")  # 2 tokens
    assert adapter._maybe_emit_generation_speed() is None  # 间隔内不重复推送
    adapter._last_speed_emit_ms = now_ms - agent_stream._SPEED_EMIT_INTERVAL_MS - 1
    event = adapter._maybe_emit_generation_speed()
    assert event is not None
    assert event.startswith("event: generation_speed\n")


def test_generation_speed_window_silent_returns_none(monkeypatch):
    """窗口内无样本（工具执行/调用间隙）不推送，前端保持上次值。"""
    now_ms = 2_000_000
    adapter = _adapter_with()
    monkeypatch.setattr(agent_stream.time, "time", lambda: now_ms / 1000)
    adapter._last_speed_emit_ms = now_ms - agent_stream._SPEED_EMIT_INTERVAL_MS - 1

    assert adapter._maybe_emit_generation_speed() is None


def test_generation_speed_window_prunes_stale_samples(monkeypatch):
    """滑窗只保留最近 _SPEED_WINDOW_MS 内的样本，旧样本丢弃不参与计算。"""
    now_ms = 3_000_000
    adapter = _adapter_with()
    monkeypatch.setattr(agent_stream.time, "time", lambda: now_ms / 1000)
    adapter._speed_samples.extend(
        [
            (now_ms - agent_stream._SPEED_WINDOW_MS - 500, 999),  # 窗口外，丢弃
            (now_ms - 1000, 4),  # 窗口内
            (now_ms - 400, 8),  # 窗口内
        ]
    )
    adapter._last_speed_emit_ms = now_ms - agent_stream._SPEED_EMIT_INTERVAL_MS - 1

    event = adapter._maybe_emit_generation_speed()
    assert event is not None
    payload = json.loads(event.split("\ndata: ", 1)[1].split("\n\n", 1)[0])
    # span = now - 最早窗口内样本(1000ms) = 1000ms，4+8=12 tokens → 12 tok/s
    assert payload["tokens_per_second"] == 12.0
    assert payload["window_ms"] == agent_stream._SPEED_WINDOW_MS
    assert [tokens for _, tokens in adapter._speed_samples] == [4, 8]


def test_generation_speed_min_span_clamps_single_chunk_spike(monkeypatch):
    """单 chunk 首推时活跃跨度用 _SPEED_MIN_SPAN_MS 兜底，防止单包爆数。"""
    now_ms = 4_000_000
    adapter = _adapter_with()
    monkeypatch.setattr(agent_stream.time, "time", lambda: now_ms / 1000)
    adapter._speed_samples.append((now_ms - 10, 20))
    adapter._last_speed_emit_ms = now_ms - agent_stream._SPEED_EMIT_INTERVAL_MS - 1

    event = adapter._maybe_emit_generation_speed()
    assert event is not None
    payload = json.loads(event.split("\ndata: ", 1)[1].split("\n\n", 1)[0])
    assert payload["tokens_per_second"] == round(20 / (agent_stream._SPEED_MIN_SPAN_MS / 1000), 1)
