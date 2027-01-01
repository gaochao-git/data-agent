"""LangChain 1.9+ 默认消息 id 在子图流式与追问历史中的稳定性回归。"""

from __future__ import annotations

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import (
    FakeMessagesListChatModel,
    GenericFakeChatModel,
)
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from apps.agent_app.agent_core.middleware.subagent_history import (
    deserialize_subagent_messages,
    serialize_subagent_messages,
)
from apps.agent_app.agent_core.middleware.subagents import ChatDataSubAgentState


class _StreamingFakeChatModel(GenericFakeChatModel):
    def bind_tools(self, _tools, **_kwargs):
        return self


def _compile_agent(model, checkpointer):
    return create_agent(
        model=model,
        tools=[],
        system_prompt="test",
        state_schema=ChatDataSubAgentState,
        checkpointer=checkpointer,
    )


@pytest.mark.asyncio
async def test_default_stream_chunk_ids_match_final_ai_message():
    """未显式传 id 时，流式 chunk 与最终消息必须共享同一个稳定 id。"""
    model = _StreamingFakeChatModel(messages=iter([AIMessage(content="你好 世界")]))
    graph = _compile_agent(model, InMemorySaver())
    config = {"configurable": {"thread_id": "chatdata-agent-session-default-id-stream"}}
    chunk_ids: list[str] = []
    async for event in graph.astream(
        {"messages": [HumanMessage(content="hi")]},
        config,
        stream_mode=["messages", "values"],
    ):
        if not (isinstance(event, tuple) and len(event) == 2):
            continue
        mode, payload = event
        if mode != "messages":
            continue
        chunk, _metadata = payload
        message_id = getattr(chunk, "id", None)
        if message_id:
            chunk_ids.append(str(message_id))

    snapshot = await graph.aget_state(config)
    ai_messages = [message for message in (snapshot.values or {}).get("messages", []) if isinstance(message, AIMessage)]

    assert ai_messages
    assert chunk_ids
    assert set(chunk_ids) == {ai_messages[-1].id}
    assert ai_messages[-1].content == "你好 世界"


@pytest.mark.asyncio
async def test_followup_history_does_not_duplicate_messages_by_default_id():
    """追问把上一轮历史重新送入同一 thread 时，按默认 id 覆盖收敛而不是重复追加。"""
    model = FakeMessagesListChatModel(responses=[AIMessage(content="第一轮回答"), AIMessage(content="第二轮回答")])
    graph = _compile_agent(model, InMemorySaver())
    config = {"configurable": {"thread_id": "chatdata-agent-session-default-id-followup"}}

    first = await graph.ainvoke({"messages": [HumanMessage(content="第一轮问题")]}, config)
    first_ids = [message.id for message in first["messages"]]
    assert all(first_ids)
    assert len(first_ids) == 2

    history = deserialize_subagent_messages(serialize_subagent_messages(first["messages"]))
    assert [message.id for message in history] == first_ids

    second = await graph.ainvoke(
        {"messages": [*history, HumanMessage(content="第二轮问题")]},
        config,
    )
    second_messages = second["messages"]
    second_ids = [message.id for message in second_messages]

    assert [message.content for message in second_messages] == [
        "第一轮问题",
        "第一轮回答",
        "第二轮问题",
        "第二轮回答",
    ]
    assert second_ids[:2] == first_ids
    assert len(second_ids) == len(set(second_ids)) == 4
    assert all(second_ids)
