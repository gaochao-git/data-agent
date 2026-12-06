"""conversation_event_service.py 覆盖率补充测试。

覆盖模型 ID 归一、turn 快照签名去重、失败事件可选字段、重试空循环、
token 用量/模型读取、隐藏消息锚点、未知消息类型、工具调用标记清理
与 subagent 产物序列化等分支。不访问真实 MySQL。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from apps.agent_app.agent_service.run import conversation_event_service as module
from apps.agent_app.agent_service.run.conversation_event_service import ConversationEventService


class _SessionCtx:
    async def __aenter__(self):
        return "session"

    async def __aexit__(self, *_exc):
        return False


class _AppendDao:
    session_context = _SessionCtx

    def __init__(self):
        self.calls: list[dict] = []

    async def append_events(self, **kwargs):
        self.calls.append(kwargs)


class _SnapshotDao(_AppendDao):
    def __init__(self, *, token_payload=None, assistant_payload=None):
        super().__init__()
        self.token_payload = token_payload
        self.assistant_payload = assistant_payload

    async def get_latest_token_usage_payload_in_session(self, _session, **_kwargs):
        return self.token_payload

    async def get_latest_assistant_payload_in_session(self, _session, **_kwargs):
        return self.assistant_payload


class _InboxDao:
    def __init__(self, active_run=None):
        self.active_run = active_run

    async def get_active_run_snapshot(self, _session, _conversation_id, _user_id):
        return self.active_run


def _service(dao=None, inbox_dao=None) -> ConversationEventService:
    return ConversationEventService(
        dao=cast(Any, dao or _AppendDao()),
        inbox_dao=cast(Any, inbox_dao or _InboxDao()),
    )


def test_resolve_registered_model_id_branches(monkeypatch):
    monkeypatch.setattr(module, "get_default_model", lambda: "default-model")
    monkeypatch.setattr(module, "get_model_config", lambda raw: {"id": f"reg-{raw}"})

    assert module._resolve_registered_model_id("") == "default-model"
    assert module._resolve_registered_model_id(None) == "default-model"
    assert module._resolve_registered_model_id("m1") == "reg-m1"

    monkeypatch.setattr(module, "get_model_config", lambda _raw: {})
    assert module._resolve_registered_model_id("m2") == "m2"

    def boom(_raw):
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr(module, "get_model_config", boom)
    assert module._resolve_registered_model_id("m3") == "m3"


@pytest.mark.asyncio
async def test_persist_turn_records_signatures_and_skips_unchanged():
    dao = _AppendDao()
    service = _service(dao)
    signatures: dict[str, str] = {}
    kwargs = {
        "conversation_id": "conv-1",
        "user_id": "user-1",
        "operator_name": "用户一",
        "turn_id": "turn-1",
        "messages": [HumanMessage(content="你好", id="turn-1")],
        "reasoning_segments": [],
        "persisted_signatures": signatures,
    }

    await service.persist_turn(**kwargs)
    assert len(dao.calls) == 1
    assert signatures

    await service.persist_turn(**kwargs)
    assert len(dao.calls) == 1


@pytest.mark.asyncio
async def test_persist_turn_error_skips_blank_and_carries_optional_fields():
    dao = _AppendDao()
    service = _service(dao)

    await service.persist_turn_error(
        conversation_id="conv-1",
        user_id="user-1",
        operator_name="用户一",
        turn_id="",
        error="boom",
    )
    await service.persist_turn_error(
        conversation_id="conv-1",
        user_id="user-1",
        operator_name="用户一",
        turn_id="turn-1",
        error="",
    )
    assert dao.calls == []

    await service.persist_turn_error(
        conversation_id="conv-1",
        user_id="user-1",
        operator_name="用户一",
        turn_id="turn-1",
        error="失败",
        error_type="timeout",
        run_id="run-9",
        supersteps=3,
        recursion_limit=40,
    )
    event = dao.calls[0]["events"][0]
    payload = json.loads(event["payload"])
    assert event["event_key"] == "turn_error:turn-1:run-9"
    assert payload["error_type"] == "timeout"
    assert payload["supersteps"] == 3
    assert payload["recursion_limit"] == 40

    await service.persist_turn_error(
        conversation_id="conv-1",
        user_id="user-1",
        operator_name="用户一",
        turn_id="turn-1",
        error="失败",
        error_type="",
        supersteps=0,
        recursion_limit=0,
    )
    plain_event = dao.calls[1]["events"][0]
    plain_payload = json.loads(plain_event["payload"])
    assert plain_event["event_key"] == "turn_error:turn-1:run"
    assert "error_type" not in plain_payload
    assert "supersteps" not in plain_payload
    assert "recursion_limit" not in plain_payload


@pytest.mark.asyncio
async def test_retry_helpers_return_none_when_no_attempts(monkeypatch):
    monkeypatch.setattr(module, "EVENT_APPEND_MAX_ATTEMPTS", 0)
    service = _service()

    assert (
        await service._persist_checkpoint_with_retry(
            conversation_id="conv-1",
            user_id="user-1",
            operator_name="用户一",
            turn_id="turn-1",
            events=[],
            run_id="run-1",
            owner_token=None,
            stream_id=None,
        )
        is None
    )
    assert (
        await service._append_events(
            conversation_id="conv-1",
            user_id="user-1",
            operator_name="用户一",
            events=[],
        )
        is None
    )


@pytest.mark.asyncio
async def test_latest_token_usage_detail_and_model_resolution(monkeypatch):
    monkeypatch.setattr(module, "get_default_model", lambda: "default-model")
    monkeypatch.setattr(module, "get_model_config", lambda raw: {"id": f"reg-{raw}"})

    dao = _SnapshotDao(token_payload='{"total": 5}')
    service = _service(dao)
    assert await service.get_latest_token_usage_detail(conversation_id="c", user_id="u") == {"total": 5}

    dao.token_payload = None
    assert await service.get_latest_token_usage_detail(conversation_id="c", user_id="u") is None

    active_run = SimpleNamespace(
        record_content=json.dumps({"runtime_context": {"model_id": "m1"}}),
    )
    assert (
        await _service(_SnapshotDao(), _InboxDao(active_run)).get_latest_model_id(conversation_id="c", user_id="u")
        == "reg-m1"
    )

    active_run.record_content = json.dumps({"runtime_context": "not-a-dict"})
    assert (
        await _service(_SnapshotDao(), _InboxDao(active_run)).get_latest_model_id(conversation_id="c", user_id="u")
        == "default-model"
    )

    dao = _SnapshotDao(assistant_payload=json.dumps({"generation_stats": {"model": "m2"}}))
    assert await _service(dao).get_latest_model_id(conversation_id="c", user_id="u") == "reg-m2"

    dao.assistant_payload = json.dumps({"generation_stats": "bad"})
    assert await _service(dao).get_latest_model_id(conversation_id="c", user_id="u") == "default-model"

    dao.assistant_payload = None
    assert await _service(dao).get_latest_model_id(conversation_id="c", user_id="u") == "default-model"


def test_build_turn_events_hidden_message_keeps_compression_anchors():
    hidden = HumanMessage(
        content="后台通知",
        id="turn-1",
        additional_kwargs={"hide_from_ui": True},
    )
    events = module._build_turn_events(
        turn_id="turn-1",
        messages=[hidden],
        reasoning_segments=[],
        context_compression_events=[
            {"id": "anchor-1", "turn_id": "turn-1", "anchor_message_id": "turn-1"},
            {"id": "loose-1", "turn_id": "turn-1"},
        ],
    )

    event_keys = [event["event_key"] for event in events]
    assert "user:turn-1" not in event_keys
    assert "context_compression:anchor-1" in event_keys
    assert "context_compression:loose-1" in event_keys

    anchored_only = module._build_turn_events(
        turn_id="turn-1",
        messages=[hidden],
        reasoning_segments=[],
        context_compression_events=[{"id": "anchor-1", "turn_id": "turn-1", "anchor_message_id": "turn-1"}],
    )
    assert [event["event_key"] for event in anchored_only] == ["context_compression:anchor-1"]


def test_build_turn_events_ignores_unknown_message_types():
    events = module._build_turn_events(
        turn_id="turn-1",
        messages=[
            HumanMessage(content="问题", id="turn-1"),
            SystemMessage(content="系统提示"),
            AIMessage(content="回答", id="assistant-1"),
        ],
        reasoning_segments=[],
    )
    assert [event["event_key"] for event in events] == ["user:turn-1", "assistant:assistant-1"]


def test_serialize_ai_message_strips_bare_tool_call_markup():
    message = AIMessage(content="<tool_call>{}</tool_call>", id="assistant-1")
    payload = module._serialize_ai_message(message)
    assert payload["id"] == "assistant-1"
    assert "tool_call" not in payload["content"]


def test_serialize_tool_message_carries_all_subagent_artifacts():
    message = ToolMessage(
        content="ok",
        tool_call_id="call-1",
        name="subagent",
        additional_kwargs={
            "subagent_compactions": [{"id": 1}],
            "subagent_token_usage": {"total": 1},
            "subagent_token_usage_detail": {"detail": 2},
            "subagent_supersteps": 3,
            "subagent_recursion_limit": 40,
        },
    )
    payload = module._serialize_tool_message(message)

    assert payload["subagent_compactions"] == [{"id": 1}]
    assert payload["subagent_token_usage"] == {"total": 1}
    assert payload["subagent_token_usage_detail"] == {"detail": 2}
    assert payload["subagent_supersteps"] == 3
    assert payload["subagent_recursion_limit"] == 40


def test_history_tool_line_counts_ignores_non_dict_tool_calls():
    payload = {"tool_calls": [1, {"name": "file_read", "args": {}}]}
    assert module._with_history_tool_line_counts(payload) is payload
