"""运行中子智能体检查点快照：详情页秒开的数据来源。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from apps.agent_app.agent_core.middleware import subagent_trail_snapshot as snapshot_module
from apps.agent_app.agent_core.middleware.subagents import ChatDataSubAgentState


class _FakeCheckpointer:
    def __init__(self, snapshot: object | None) -> None:
        self._snapshot = snapshot
        self.config: dict | None = None

    async def aget_tuple(self, config: dict) -> object | None:
        self.config = config
        return self._snapshot


class _DeltaCheckpointer(_FakeCheckpointer):
    def __init__(self, snapshot: object | None, history: object) -> None:
        super().__init__(snapshot)
        self._history = history
        self.history_config: dict | None = None
        self.history_channels: list[str] | None = None

    async def aget_delta_channel_history(self, *, config: dict, channels: list[str]) -> object:
        self.history_config = config
        self.history_channels = list(channels)
        return self._history


class _FakeContext:
    def __init__(self, checkpointer: object) -> None:
        self._checkpointer = checkpointer

    async def __aenter__(self) -> object:
        return self._checkpointer

    async def __aexit__(self, *_exc: object) -> bool:
        return False


def _patch_checkpointer(monkeypatch: pytest.MonkeyPatch, checkpointer: object) -> None:
    monkeypatch.setattr(snapshot_module, "get_checkpointer", lambda: _FakeContext(checkpointer))


@pytest.mark.asyncio
async def test_load_live_trail_snapshot_builds_running_trail(monkeypatch: pytest.MonkeyPatch):
    messages = [
        HumanMessage("分析订单模型", id="user-1"),
        AIMessage(
            "先读取两个模型文件",
            id="ai-1",
            tool_calls=[
                {"id": "call-read", "name": "file_read", "args": {"path": "a.yaml"}},
                {"id": "call-running", "name": "file_read", "args": {"path": "b.yaml"}},
            ],
        ),
        ToolMessage("a.yaml 内容", tool_call_id="call-read", name="file_read"),
    ]
    checkpointer = _FakeCheckpointer(
        SimpleNamespace(checkpoint={"channel_values": {"messages": messages, "context_compression_events": []}})
    )
    _patch_checkpointer(monkeypatch, checkpointer)

    result = await snapshot_module.load_live_trail_snapshot(task_id="task-1", agent_session_id="session-1")

    assert result is not None
    trail = result["trail"]
    assert [item["kind"] for item in trail] == ["message", "tool", "tool"]
    assert trail[1]["status"] == "completed"
    # 还没有 ToolMessage 的工具按运行中展示，避免详情页把在跑的工具标成已完成。
    assert trail[2]["status"] == "running"
    assert checkpointer.config == {
        "configurable": {
            "thread_id": "chatdata-agent-session-session-1",
            "checkpoint_ns": "",
        }
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "channel_values",
    [
        {"context_compression_events": []},
        {"messages": SimpleNamespace(value=[]), "context_compression_events": []},
    ],
)
async def test_load_live_trail_snapshot_replays_delta_channel_messages(
    monkeypatch: pytest.MonkeyPatch,
    channel_values: dict,
):
    seed_messages = [
        HumanMessage("分析订单模型", id="user-1"),
        AIMessage(
            "先读取两个模型文件",
            id="ai-1",
            tool_calls=[
                {"id": "call-read", "name": "file_read", "args": {"path": "a.yaml"}},
                {"id": "call-running", "name": "file_read", "args": {"path": "b.yaml"}},
            ],
        ),
    ]
    history = {
        "messages": {
            "seed": SimpleNamespace(value=seed_messages),
            "writes": [
                ("task-1", "messages", [ToolMessage("a.yaml 内容", tool_call_id="call-read", name="file_read")])
            ],
        }
    }
    checkpointer = _DeltaCheckpointer(
        SimpleNamespace(checkpoint={"channel_values": channel_values}),
        history,
    )
    _patch_checkpointer(monkeypatch, checkpointer)

    result = await snapshot_module.load_live_trail_snapshot(task_id="task-1", agent_session_id="session-1")

    assert result is not None
    trail = result["trail"]
    assert [item["kind"] for item in trail] == ["message", "tool", "tool"]
    assert trail[1]["status"] == "completed"
    assert trail[2]["status"] == "running"
    assert checkpointer.config == {
        "configurable": {
            "thread_id": "chatdata-agent-session-session-1",
            "checkpoint_ns": "",
        }
    }
    assert checkpointer.history_config == checkpointer.config
    assert checkpointer.history_channels == ["messages"]


@pytest.mark.asyncio
async def test_load_live_trail_snapshot_reads_real_delta_channel_saver(monkeypatch: pytest.MonkeyPatch):
    saver = InMemorySaver()

    async def noop(_state):
        return {}

    builder = StateGraph(ChatDataSubAgentState)
    builder.add_node("noop", noop)
    builder.add_edge(START, "noop")
    builder.add_edge("noop", END)
    graph = builder.compile(checkpointer=saver)
    config: RunnableConfig = {"configurable": {"thread_id": "chatdata-agent-session-session-real"}}
    messages = [
        HumanMessage("分析订单模型", id="user-1"),
        AIMessage(
            "先读取两个模型文件",
            id="ai-1",
            tool_calls=[
                {"id": "call-read", "name": "file_read", "args": {"path": "a.yaml"}},
                {"id": "call-running", "name": "file_read", "args": {"path": "b.yaml"}},
            ],
        ),
        ToolMessage("a.yaml 内容", tool_call_id="call-read", name="file_read"),
    ]
    await graph.ainvoke(cast(ChatDataSubAgentState, {"messages": messages}), config)
    checkpoint_tuple = await saver.aget_tuple(config)
    assert checkpoint_tuple is not None
    # 确认该测试确实经过 DeltaChannel 路径，而不是旧版 channel_values 全量列表。
    assert not isinstance((checkpoint_tuple.checkpoint.get("channel_values") or {}).get("messages"), list)
    _patch_checkpointer(monkeypatch, saver)

    result = await snapshot_module.load_live_trail_snapshot(task_id="task-real", agent_session_id="session-real")

    assert result is not None
    assert [item["kind"] for item in result["trail"]] == ["message", "tool", "tool"]
    assert result["trail"][1]["status"] == "completed"
    assert result["trail"][2]["status"] == "running"


@pytest.mark.asyncio
async def test_load_live_trail_snapshot_returns_none_without_messages(monkeypatch: pytest.MonkeyPatch):
    _patch_checkpointer(monkeypatch, _FakeCheckpointer(None))
    assert await snapshot_module.load_live_trail_snapshot(task_id="task-1", agent_session_id="s") is None

    _patch_checkpointer(
        monkeypatch,
        _FakeCheckpointer(SimpleNamespace(checkpoint={"channel_values": {"messages": []}})),
    )
    assert await snapshot_module.load_live_trail_snapshot(task_id="task-1", agent_session_id="s") is None

    # 检查点结构不符合预期时按不可用处理，不能把异常抛给详情接口。
    _patch_checkpointer(monkeypatch, _FakeCheckpointer(SimpleNamespace(checkpoint=[])))
    assert await snapshot_module.load_live_trail_snapshot(task_id="task-1", agent_session_id="s") is None

    _patch_checkpointer(monkeypatch, _FakeCheckpointer(SimpleNamespace(checkpoint={"channel_values": []})))
    assert await snapshot_module.load_live_trail_snapshot(task_id="task-1", agent_session_id="s") is None


@pytest.mark.asyncio
async def test_load_live_trail_snapshot_swallows_checkpointer_errors(monkeypatch: pytest.MonkeyPatch):
    class _BrokenContext:
        async def __aenter__(self) -> object:
            raise RuntimeError("checkpointer down")

        async def __aexit__(self, *_exc: object) -> bool:
            return False

    monkeypatch.setattr(snapshot_module, "get_checkpointer", lambda: _BrokenContext())
    assert await snapshot_module.load_live_trail_snapshot(task_id="task-1", agent_session_id="s") is None
