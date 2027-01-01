"""子图 messages 通道 DeltaChannel：schema 对齐、消息 id 稳定与旧 checkpoint 迁移。"""

from __future__ import annotations

from typing import get_args, get_type_hints

import pytest
from langchain.agents import AgentState
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.channels import DeltaChannel
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from apps.agent_app.agent_core.agent_state import (
    ChatDataAgentState,
    ChatDataSharedState,
    delta_messages_reducer,
)
from apps.agent_app.agent_core.middleware.subagents import ChatDataSubAgentState


class _LegacySubAgentState(AgentState, ChatDataSharedState, total=False):
    """切换 DeltaChannel 之前的子图状态：messages 使用 AgentState 默认 reducer。"""

    subagent_task_id: str | None
    subagent_owner_token: str | None


async def _reply_once(state):
    return {"messages": [AIMessage(content=f"reply-{len(state['messages'])}")]}


def _build_graph(state_schema, checkpointer):
    builder = StateGraph(state_schema)
    builder.add_node("reply", _reply_once)
    builder.add_edge(START, "reply")
    builder.add_edge("reply", END)
    return builder.compile(checkpointer=checkpointer)


def _messages_delta_channel(state_schema) -> DeltaChannel:
    annotation = get_type_hints(state_schema, include_extras=True)["messages"]
    inner = get_args(annotation)[0] if get_args(annotation) else annotation
    channels = [item for item in get_args(inner)[1:] if isinstance(item, DeltaChannel)]
    assert len(channels) == 1
    return channels[0]


def test_subagent_messages_channel_matches_main_delta_config():
    subagent_channel = _messages_delta_channel(ChatDataSubAgentState)
    main_channel = _messages_delta_channel(ChatDataAgentState)

    assert subagent_channel.snapshot_frequency == 25
    assert subagent_channel.reducer is delta_messages_reducer
    assert subagent_channel == main_channel


@pytest.mark.asyncio
async def test_legacy_full_message_checkpoint_resumes_with_delta_state():
    """旧子图全量 checkpoint 可被新 DeltaChannel schema 读取，已有消息 id 保持不变。"""
    checkpointer = InMemorySaver()
    config = {
        "configurable": {
            "thread_id": "chatdata-agent-session-legacy",
        }
    }
    legacy_graph = _build_graph(_LegacySubAgentState, checkpointer)
    await legacy_graph.ainvoke({"messages": [HumanMessage(content="旧消息")]}, config)
    legacy_snapshot = await legacy_graph.aget_state(config)
    legacy_ids = [message.id for message in legacy_snapshot.values["messages"]]
    assert len(legacy_ids) == 2
    assert all(legacy_ids)

    delta_graph = _build_graph(ChatDataSubAgentState, checkpointer)
    result = await delta_graph.ainvoke({"messages": [HumanMessage(content="继续")]}, config)
    messages = result["messages"]

    assert [message.id for message in messages[:2]] == legacy_ids
    assert messages[0].content == "旧消息"
    assert messages[1].content == "reply-1"
    assert messages[2].content == "继续"
    assert len({message.id for message in messages}) == len(messages)
