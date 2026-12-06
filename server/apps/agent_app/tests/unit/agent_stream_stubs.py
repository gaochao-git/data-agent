"""agent_stream 流式链路测试共享 stub。

_FakeGraph / _FakeMessageChunk / 收集器由 test_agent_stream.py 与
test_quoted_snippets_stream.py 共用（pytest importlib 模式 + pytest.ini
pythonpath=.，经 apps.chat_data_app.tests.unit 命名空间包导入）。
非 test_* 命名，pytest 不会收集本文件。
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")

from contextlib import asynccontextmanager
from types import SimpleNamespace

from langchain_core.messages import AIMessageChunk, HumanMessageChunk, ToolMessageChunk

from apps.agent_app.agent_service.conversation.agent_stream import AgentRunStreamFailedError


def _FakeMessageChunk(
    *,
    content="",
    type_="ai",
    tool_calls=None,
    tool_call_chunks=None,
    tool_call_id="",
    name="",
):
    """测试工厂：返回真实 LangChain 消息 Chunk，不伪造 type 字段。"""
    if type_ == "human":
        return HumanMessageChunk(content=content)
    if type_ == "tool":
        return ToolMessageChunk(content=content, tool_call_id=tool_call_id, name=name or None)
    normalized_tool_calls = [{**tool_call, "args": tool_call.get("args") or {}} for tool_call in tool_calls or []]
    return AIMessageChunk(
        content=content,
        tool_calls=normalized_tool_calls,
        tool_call_chunks=tool_call_chunks or [],
    )


class _FakeGraph:
    def __init__(self, events=None, state=None, raise_on_stream=False):
        self.events = events or []
        self.state = state or SimpleNamespace(tasks=[], values={})
        self.raise_on_stream = raise_on_stream
        self.initial_state = None

    async def aget_state(self, config):
        return self.state

    async def astream(self, initial_state, config=None, stream_mode=None, context=None):
        self.initial_state = initial_state
        if self.raise_on_stream:
            raise RuntimeError("graph failed")
        for event in self.events:
            yield event


@asynccontextmanager
async def _fake_checkpointer():
    yield object()


async def _collect_async_iter(async_iterable):
    return [item async for item in async_iterable]


async def _collect_async_iter_until_failure(async_iterable):
    """收集事件并捕获 AgentRunStreamFailedError，返回 (events, failure)。

    failure 非 None 表示生成器按契约把失败异常抛给了调用方（Runtime）。
    """
    events = []
    failure = None
    try:
        async for item in async_iterable:
            events.append(item)
    except AgentRunStreamFailedError as exc:
        failure = exc
    return events, failure


@pytest.fixture(autouse=True)
def _stub_agent_stream_dependencies(monkeypatch):
    from utils import runtime_settings

    class _RuntimeSettings:
        async def get_runtime_setting(self, key, default=None):
            values = {
                "CHAT_DATA_MAX_IMAGE_SIZE_MB": 10,
                "CHAT_DATA_MAX_SCAN_PDF_PAGES": 10,
                "CHAT_DATA_MAX_UPLOAD_SIZE_MB": 50,
            }
            raw = os.getenv(key)
            if raw is None:
                return values.get(key, default)
            if raw.lower() in {"true", "false"}:
                return raw.lower() == "true"
            try:
                return int(raw)
            except ValueError:
                return raw

        async def get_upload_size_limit(self):
            size_mb = int(await self.get_runtime_setting("CHAT_DATA_MAX_UPLOAD_SIZE_MB", 50))
            return size_mb, size_mb * 1024 * 1024

    monkeypatch.setattr(runtime_settings, "_provider", _RuntimeSettings())

    async def noop_event_write(**_kwargs):
        return None

    monkeypatch.setattr(
        "apps.agent_app.agent_service.run.conversation_event_service.conversation_event_service.persist_user_message",
        noop_event_write,
    )
    monkeypatch.setattr(
        "apps.agent_app.agent_service.run.conversation_event_service.conversation_event_service.persist_turn",
        noop_event_write,
    )

    async def noop_hot_defaults():
        return {
            "explore_subagent_enabled": False,
            "general_subagent_enabled": False,
        }

    monkeypatch.setattr(
        "apps.agent_app.agent_service.conversation.agent_stream.get_subagent_hot_defaults",
        noop_hot_defaults,
    )
