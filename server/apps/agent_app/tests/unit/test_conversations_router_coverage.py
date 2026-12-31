"""conversations 路由剩余错误分支与 SSE 重订阅的覆盖率补充测试。"""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from apps.agent_app.agent_core.contracts.subagent_task import ACTIVE_TASK_STATUSES, SubagentSessionActiveError
from apps.agent_app.routers.runtime import conversations as conversation_router
from auth import AuthenticationError
from utils.error_codes import ErrorCode

AGENT_ID = "chat_data"


def payload(response):
    return json.loads(response.body.decode("utf-8"))


class FakeRequest:
    def __init__(self, path="/api/chatdata/conversations", headers=None, disconnected=False):
        self.url = SimpleNamespace(path=path)
        self.headers = headers or {}
        self.is_disconnected = disconnected


@pytest.fixture()
def router_state(monkeypatch):
    original_configs = dict(conversation_router._agent_configs)
    original_completion = dict(conversation_router._completion_handlers)

    from apps.agent_app.agent_service import registry

    user = SimpleNamespace(user_id="u1", username="用户一")
    monkeypatch.setattr(conversation_router, "get_forwarded_user", lambda _request: user)
    monkeypatch.setattr(registry, "_default_agent_id", AGENT_ID)
    conversation_router._agent_configs.clear()
    conversation_router._completion_handlers.clear()
    conversation_router._agent_configs.update(
        {
            AGENT_ID: {
                "get_graph": lambda _checkpointer: None,
                "get_checkpointer": lambda: None,
            },
        }
    )

    async def fake_run_view(conversation_id, user_id, run_id):
        return {"id": run_id, "conversation_id": conversation_id, "status": "pending"}

    async def empty_binding(*_args, **_kwargs):
        return ""

    monkeypatch.setattr(conversation_router.conversation, "get_datasource_id", empty_binding)
    monkeypatch.setattr(conversation_router.agent_inbox_service, "get_run_view", fake_run_view)

    async def fake_latest_event_id(_run_id):
        return "7-0"

    monkeypatch.setattr(conversation_router.agent_run_event_service, "latest_event_id", fake_latest_event_id)
    yield user

    conversation_router._agent_configs.clear()
    conversation_router._agent_configs.update(original_configs)
    conversation_router._completion_handlers.clear()
    conversation_router._completion_handlers.update(original_completion)


def identity_sync(request_obj=None):
    """同步替身，保持与真实 _get_current_user_identity 签名一致。"""
    return "u1", "用户一"


@pytest.mark.asyncio
async def test_create_conversation_snapshot_failure_is_non_blocking(router_state, monkeypatch):
    created = []

    async def fake_create(agent_id, user_id, datasource_id=None, *, project_id=""):
        assert project_id == ""
        created.append((agent_id, user_id))
        return {"id": "conv_1"}

    async def snapshot_boom(user_id, conversation_id):
        raise RuntimeError("snapshot boom")

    monkeypatch.setattr(conversation_router.conversation, "create", fake_create)
    monkeypatch.setattr(conversation_router, "build_runtime_skill_snapshot_async", snapshot_boom)

    response = await conversation_router.create_conversation(
        conversation_router.CreateConversationRequest(agent_id=AGENT_ID),
        FakeRequest(),
    )
    assert payload(response)["data"]["id"] == "conv_1"
    assert created == [(AGENT_ID, "u1")]

    async def create_boom(*_args, **_kwargs):
        raise RuntimeError("db boom")

    monkeypatch.setattr(conversation_router.conversation, "create", create_boom)
    response = await conversation_router.create_conversation(
        conversation_router.CreateConversationRequest(agent_id=AGENT_ID),
        FakeRequest(),
    )
    assert payload(response)["code"] == ErrorCode.CHATDATA_CONVERSATION_CREATE_FAILED

    response = await conversation_router.create_conversation(
        conversation_router.CreateConversationRequest(agent_id="ghost_agent"),
        FakeRequest(),
    )
    assert payload(response)["code"] == ErrorCode.CHATDATA_UNKNOWN_AGENT


@pytest.mark.asyncio
async def test_list_conversations_grouped_and_unknown_agent_branches(router_state, monkeypatch):
    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)

    response = await conversation_router.list_conversations(
        FakeRequest(),
        agent_id="ghost_agent",
        agent_ids=None,
        page=1,
        page_size=20,
        view="grouped",
        group_key=None,
        cursor=None,
    )
    assert payload(response)["code"] == ErrorCode.CHATDATA_UNKNOWN_AGENT

    response = await conversation_router.list_conversations(
        FakeRequest(),
        agent_id=None,
        agent_ids="a,b",
        page=1,
        page_size=20,
        view="grouped",
        group_key=None,
        cursor=None,
    )
    assert payload(response)["code"] == ErrorCode.CHATDATA_BAD_REQUEST

    async def grouped_raises(*_args, **_kwargs):
        raise ValueError("非法分组")

    monkeypatch.setattr(conversation_router.conversation, "list_grouped", grouped_raises)
    response = await conversation_router.list_conversations(
        FakeRequest(),
        agent_id=AGENT_ID,
        agent_ids=None,
        page=1,
        page_size=20,
        view="grouped",
        group_key=None,
        cursor=None,
    )
    assert payload(response)["code"] == ErrorCode.CHATDATA_BAD_REQUEST

    # 平铺列表传入未注册的合并 agent_ids → UNKNOWN_AGENT
    response = await conversation_router.list_conversations(
        FakeRequest(),
        agent_id=None,
        agent_ids="ghost_agent",
        page=1,
        page_size=20,
        view="flat",
        group_key=None,
        cursor=None,
    )
    body = payload(response)
    assert body["code"] == ErrorCode.CHATDATA_UNKNOWN_AGENT
    assert "ghost_agent" in body["msg"]


@pytest.mark.asyncio
async def test_token_usage_detail_route(router_state, monkeypatch):
    async def config_found(conversation_id, user_id=None):
        return {"get_checkpointer": None}

    async def detail_ok(*_args, **_kwargs):
        return {"used": 10, "breakdown": [{"content": "full"}]}

    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", config_found)
    monkeypatch.setattr(conversation_router.conversation_event_service, "get_latest_token_usage_detail", detail_ok)
    response = await conversation_router.get_conversation_token_usage("conv_1", FakeRequest())
    assert payload(response)["data"] == {"used": 10, "breakdown": [{"content": "full"}]}

    async def config_missing(conversation_id, user_id=None):
        return None

    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", config_missing)
    response = await conversation_router.get_conversation_token_usage("conv_x", FakeRequest())
    assert payload(response)["msg"] == "对话不存在"


@pytest.mark.asyncio
async def test_detail_title_favorite_error_paths(router_state, monkeypatch):
    async def config_found(conversation_id, user_id=None):
        return {"get_checkpointer": None}

    async def detail_ok(*_args, **_kwargs):
        return {
            "id": "conv_1",
            "messages": ["m"],
            "reasoning_segments": ["r"],
            "extra": True,
            "token_usage": {"used": 10, "breakdown": [{"content": "large"}]},
        }

    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", config_found)
    monkeypatch.setattr(conversation_router.conversation, "get_detail", detail_ok)
    response = await conversation_router.get_conversation_detail("conv_1", FakeRequest())
    data = payload(response)["data"]
    assert data["messages"] == ["m"]
    assert data["reasoning_segments"] == ["r"]
    assert data["extra"] is True
    assert data["token_usage"]["breakdown"][0]["content"] == "large"

    async def detail_missing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(conversation_router.conversation, "get_detail", detail_missing)
    response = await conversation_router.get_conversation_detail("conv_x", FakeRequest(), view="full")
    assert payload(response)["msg"] == "对话不存在"

    async def config_missing(conversation_id, user_id=None):
        return None

    async def title_ok(conversation_id, title, user_id):
        return True

    async def title_fail(conversation_id, title, user_id):
        return False

    monkeypatch.setattr(conversation_router, "_get_user_id", lambda request_obj: "u1")
    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", config_found)
    monkeypatch.setattr(conversation_router.conversation, "update_title", title_fail)
    response = await conversation_router.update_conversation_title(
        "conv_1",
        conversation_router.UpdateTitleRequest(title="新标题"),
        FakeRequest(),
    )
    assert payload(response)["msg"] == "对话不存在"

    monkeypatch.setattr(conversation_router.conversation, "update_title", title_ok)
    response = await conversation_router.update_conversation_title(
        "conv_1",
        conversation_router.UpdateTitleRequest(title="新标题"),
        FakeRequest(),
    )
    assert payload(response)["data"]["title"] == "新标题"

    async def update_boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(conversation_router.conversation, "update_title", update_boom)
    response = await conversation_router.update_conversation_title(
        "conv_1",
        conversation_router.UpdateTitleRequest(title="新标题"),
        FakeRequest(),
    )
    assert payload(response)["code"] == ErrorCode.CHATDATA_CONVERSATION_TITLE_UPDATE_FAILED

    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", config_missing)
    response = await conversation_router.generate_conversation_title("conv_x", FakeRequest())
    assert payload(response)["msg"] == "对话不存在"

    async def gen_title_empty(*_args, **_kwargs):
        return ""

    async def gen_title_ok(*_args, **_kwargs):
        return "自动标题"

    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", config_found)
    monkeypatch.setattr(conversation_router.conversation, "generate_title", gen_title_ok)
    response = await conversation_router.generate_conversation_title("conv_1", FakeRequest())
    assert payload(response)["data"]["title"] == "自动标题"

    monkeypatch.setattr(conversation_router.conversation, "generate_title", gen_title_empty)
    response = await conversation_router.generate_conversation_title("conv_1", FakeRequest())
    assert payload(response)["msg"] == "无法生成标题，对话不存在或无消息"


@pytest.mark.asyncio
async def test_toggle_favorite_all_branches(router_state, monkeypatch):
    monkeypatch.setattr(conversation_router, "_get_user_id", lambda request_obj: "u1")

    async def config_found(conversation_id, user_id=None):
        return {"get_checkpointer": None}

    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", config_found)

    values = iter([None, True, False])

    async def toggle(conversation_id, user_id):
        return next(values)

    monkeypatch.setattr(conversation_router.conversation, "toggle_favorite", toggle)

    response = await conversation_router.toggle_conversation_favorite("conv_1", FakeRequest())
    assert payload(response)["msg"] == "对话不存在"

    response = await conversation_router.toggle_conversation_favorite("conv_1", FakeRequest())
    assert payload(response)["msg"] == "收藏成功"

    response = await conversation_router.toggle_conversation_favorite("conv_1", FakeRequest())
    assert payload(response)["msg"] == "取消收藏成功"

    async def toggle_boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(conversation_router.conversation, "toggle_favorite", toggle_boom)
    response = await conversation_router.toggle_conversation_favorite("conv_1", FakeRequest())
    assert payload(response)["code"] == ErrorCode.CHATDATA_CONVERSATION_FAVORITE_FAILED

    async def missing_config(conversation_id, user_id=None):
        return None

    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", missing_config)
    response = await conversation_router.toggle_conversation_favorite("", FakeRequest())
    assert payload(response)["code"] == ErrorCode.CHATDATA_BAD_REQUEST


@pytest.mark.asyncio
async def test_run_input_and_cancel_error_paths(router_state, monkeypatch):
    request = conversation_router.RunInputCreateRequest(query="继续")

    async def no_context_binding(*_args, **_kwargs):
        return ""

    async def existing_ok(conversation_id, agent_id, user_id):
        return AGENT_ID

    async def enqueue_ok(*_args, **_kwargs):
        return "message-1"

    async def enqueue_not_active(*_args, **_kwargs):
        raise conversation_router.AgentRunNotActiveError("会话不在运行中")

    async def enqueue_boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    async def input_view(conversation_id, user_id, run_id, input_id):
        return {"id": input_id, "run_id": run_id}

    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)
    monkeypatch.setattr(conversation_router, "_get_existing_agent_for_completion", existing_ok)
    monkeypatch.setattr(conversation_router.conversation, "get_datasource_id", no_context_binding)
    monkeypatch.setattr(conversation_router.agent_inbox_service, "enqueue_message", enqueue_ok)
    monkeypatch.setattr(conversation_router.agent_inbox_service, "get_run_input", input_view)
    response = await conversation_router.create_run_input("conv_1", "run_1", request, FakeRequest())
    assert payload(response)["data"]["id"] == "message-1"

    monkeypatch.setattr(conversation_router.agent_inbox_service, "enqueue_message", enqueue_not_active)
    response = await conversation_router.create_run_input("conv_1", "run_1", request, FakeRequest())
    assert payload(response)["code"] == ErrorCode.CHATDATA_AGENT_RUN_NOT_ACTIVE

    monkeypatch.setattr(conversation_router.agent_inbox_service, "enqueue_message", enqueue_boom)
    response = await conversation_router.create_run_input("conv_1", "run_1", request, FakeRequest())
    assert payload(response)["code"] == ErrorCode.CHATDATA_STEER_ENQUEUE_FAILED

    async def cancel_ok(**_kwargs):
        return True

    async def cancel_boom(**_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(conversation_router.agent_run_runtime, "cancel_run", cancel_ok)
    response = await conversation_router.cancel_run("conv_1", "run_1", FakeRequest())
    assert payload(response)["data"]["id"] == "run_1"

    monkeypatch.setattr(conversation_router.agent_run_runtime, "cancel_run", cancel_boom)
    response = await conversation_router.cancel_run("conv_1", "run_1", FakeRequest())
    assert payload(response)["code"] == ErrorCode.CHATDATA_AGENT_RUN_CANCEL_FAILED

    async def existing_bad(conversation_id, agent_id, user_id):
        return ""

    monkeypatch.setattr(conversation_router, "_get_existing_agent_for_completion", existing_bad)
    body = payload(await conversation_router.create_run_input("conv_1", "run_1", request, FakeRequest()))
    assert body["msg"] == "对话不存在"
    body = payload(await conversation_router.cancel_run("conv_1", "run_1", FakeRequest()))
    assert body["msg"] == "对话不存在"


@pytest.mark.asyncio
async def test_submit_question_answer_full_flow_and_errors(router_state, monkeypatch):
    calls = {}

    async def existing_ok(conversation_id, agent_id, user_id):
        return AGENT_ID

    async def pending_ok(conversation_id, user_id):
        return {"turn_id": "turn_1", "run_id": "run_1"}

    async def pending_none(conversation_id, user_id):
        return None

    async def wait_done(run_id):
        calls["wait_for_done"] = run_id
        return True

    async def wait_not_done(run_id):
        return False

    async def claim(*args, **kwargs):
        calls["claim"] = (args, kwargs)
        return "run_1", {"resume": True}

    async def run_view(conversation_id, user_id, run_id):
        calls["run_view"] = (conversation_id, user_id, run_id)
        return {"id": run_id, "conversation_id": conversation_id, "status": "pending"}

    def submit(**kwargs):
        calls["submit"] = kwargs

    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)
    monkeypatch.setattr(conversation_router, "_get_existing_agent_for_completion", existing_ok)
    monkeypatch.setattr(conversation_router.agent_inbox_service, "get_pending_question", pending_ok)
    monkeypatch.setattr(conversation_router.agent_inbox_service, "claim_question_answer", claim)
    monkeypatch.setattr(conversation_router.agent_inbox_service, "get_run_view", run_view)
    monkeypatch.setattr(conversation_router.agent_run_runtime, "submit", submit)
    monkeypatch.setattr(conversation_router.agent_run_event_service, "wait_for_done", wait_done)

    response = await conversation_router._submit_question_answer(
        "conv_1", "run_1", "q_1", {"answers": []}, FakeRequest()
    )
    assert response.status_code == 200
    assert response.headers["X-ChatData-Resume-Event-Id"] == "7-0"
    assert calls["wait_for_done"] == "run_1"
    assert calls["claim"][0][:4] == ("conv_1", "u1", "用户一", "q_1")
    assert calls["claim"][1] == {"expected_run_id": "run_1"}
    assert calls["submit"] == {
        "run_id": "run_1",
        "conversation_id": "conv_1",
        "user_id": "u1",
        "operator_name": "用户一",
    }

    async def existing_bad(conversation_id, agent_id, user_id):
        return ""

    monkeypatch.setattr(conversation_router, "_get_existing_agent_for_completion", existing_bad)
    with pytest.raises(conversation_router.AgentQuestionNotFoundError):
        await conversation_router._submit_question_answer("conv_1", "run_1", "q_1", {}, FakeRequest())

    monkeypatch.setattr(conversation_router, "_get_existing_agent_for_completion", existing_ok)
    monkeypatch.setattr(conversation_router.agent_inbox_service, "get_pending_question", pending_none)
    with pytest.raises(conversation_router.AgentQuestionNotFoundError):
        await conversation_router._submit_question_answer("conv_1", "run_1", "q_1", {}, FakeRequest())

    monkeypatch.setattr(conversation_router.agent_inbox_service, "get_pending_question", pending_ok)
    with pytest.raises(conversation_router.AgentQuestionNotFoundError):
        await conversation_router._submit_question_answer("conv_1", "run_other", "q_1", {}, FakeRequest())

    monkeypatch.setattr(conversation_router.agent_run_event_service, "wait_for_done", wait_not_done)
    with pytest.raises(conversation_router.AgentQuestionNotWaitingError):
        await conversation_router._submit_question_answer("conv_1", "run_1", "q_1", {}, FakeRequest())


@pytest.mark.asyncio
async def test_answer_and_cancel_question_routes(router_state, monkeypatch):
    answer_request = conversation_router.QuestionAnswerRequest(
        answers=[conversation_router.QuestionAnswerItem(id="opt_1", selected=["a"])],
    )

    async def submit_ok(conversation_id, run_id, question_id, answer, req):
        assert answer["answers"][0]["id"] == "opt_1"
        assert (conversation_id, run_id, question_id) == ("conv_1", "run_1", "q_1")
        return SimpleNamespace(status_code=200)

    async def submit_value_error(*_args, **_kwargs):
        raise ValueError("bad input")

    async def submit_not_found(*_args, **_kwargs):
        raise conversation_router.AgentQuestionNotFoundError("不存在")

    async def submit_not_waiting(*_args, **_kwargs):
        raise conversation_router.AgentQuestionNotWaitingError("收口中")

    def submit_auth_error(*_args, **_kwargs):
        raise AuthenticationError(401, "unauthorized")

    async def submit_boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_ok)
    response = await conversation_router.answer_question("conv_1", "run_1", "q_1", answer_request, FakeRequest())
    assert response.status_code == 200

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_value_error)
    body = payload(await conversation_router.answer_question("conv_1", "run_1", "q_1", answer_request, FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_BAD_REQUEST

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_not_found)
    body = payload(await conversation_router.answer_question("conv_1", "run_1", "q_1", answer_request, FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_QUESTION_NOT_FOUND

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_not_waiting)
    body = payload(await conversation_router.answer_question("conv_1", "run_1", "q_1", answer_request, FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_QUESTION_NOT_WAITING

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_auth_error)
    with pytest.raises(HTTPException):
        await conversation_router.answer_question("conv_1", "run_1", "q_1", answer_request, FakeRequest())

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_boom)
    body = payload(await conversation_router.answer_question("conv_1", "run_1", "q_1", answer_request, FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_QUESTION_ANSWER_FAILED

    async def submit_cancel(conversation_id, run_id, question_id, answer, req):
        assert answer["cancelled"] is True
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_cancel)
    response = await conversation_router.cancel_question("conv_1", "run_1", "q_1", FakeRequest())
    assert response.status_code == 200

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_not_found)
    body = payload(await conversation_router.cancel_question("conv_1", "run_1", "q_1", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_QUESTION_NOT_FOUND

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_not_waiting)
    body = payload(await conversation_router.cancel_question("conv_1", "run_1", "q_1", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_QUESTION_NOT_WAITING

    monkeypatch.setattr(conversation_router, "_submit_question_answer", submit_boom)
    body = payload(await conversation_router.cancel_question("conv_1", "run_1", "q_1", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_QUESTION_ANSWER_FAILED


@pytest.mark.asyncio
async def test_runs_list_and_stream_events(router_state, monkeypatch):
    async def list_ok(conversation_id, user_id, *, limit=10):
        return [{"id": "run_1", "status": "active"}]

    async def list_boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    async def get_agent_ok(conversation_id, user_id=None):
        return AGENT_ID

    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)
    monkeypatch.setattr(conversation_router.conversation, "get_agent_id", get_agent_ok)
    monkeypatch.setattr(conversation_router.agent_inbox_service, "list_runs", list_ok)
    response = await conversation_router.list_runs("conv_1", FakeRequest(), limit=5)
    assert payload(response)["data"]["runs"][0]["id"] == "run_1"

    monkeypatch.setattr(conversation_router.agent_inbox_service, "list_runs", list_boom)
    body = payload(await conversation_router.list_runs("conv_1", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_STEER_LIST_FAILED

    async def no_agent(conversation_id, user_id=None):
        return None

    monkeypatch.setattr(conversation_router.conversation, "get_agent_id", no_agent)
    body = payload(await conversation_router.list_runs("conv_1", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_NOT_FOUND

    async def inputs_ok(conversation_id, user_id, run_id):
        return [{"id": "m1"}]

    monkeypatch.setattr(conversation_router.agent_inbox_service, "list_run_inputs", inputs_ok)
    response = await conversation_router.list_run_inputs("conv_1", "run_1", FakeRequest())
    assert payload(response)["data"]["inputs"][0]["id"] == "m1"

    async def inputs_missing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(conversation_router.agent_inbox_service, "list_run_inputs", inputs_missing)
    body = payload(await conversation_router.list_run_inputs("conv_1", "run_1", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_NOT_FOUND

    async def snapshot_none(conversation_id, user_id, run_id):
        return None

    async def snapshot_ok(conversation_id, user_id, run_id):
        return {"run_id": run_id}

    async def stream_events(*_args, **_kwargs):
        yield {"stream_id": "1-0", "payload": "data: x"}

    async def snapshot_boom(conversation_id, user_id, run_id):
        raise RuntimeError("boom")

    monkeypatch.setattr(conversation_router.agent_inbox_service, "get_run_snapshot", snapshot_none)
    response = await conversation_router.stream_run_events("conv_1", "run_x", FakeRequest())
    assert payload(response)["msg"] == "运行不存在"

    monkeypatch.setattr(conversation_router.agent_inbox_service, "get_run_snapshot", snapshot_ok)
    monkeypatch.setattr(conversation_router.agent_run_event_service, "stream", stream_events)
    response = await conversation_router.stream_run_events(
        "conv_1",
        "run_1",
        FakeRequest(headers={"Last-Event-ID": "3-0"}),
    )
    assert response.media_type == "text/event-stream"
    assert "x-chatdata-run-id" not in response.headers
    chunks = [chunk async for chunk in response.body_iterator]
    assert any("id: 1-0" in chunk for chunk in chunks)

    monkeypatch.setattr(conversation_router.agent_inbox_service, "get_run_snapshot", snapshot_boom)
    body = payload(await conversation_router.stream_run_events("conv_1", "run_1", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_STEER_LIST_FAILED

    monkeypatch.setattr(
        conversation_router,
        "_get_current_user_identity",
        lambda *_a: (_ for _ in ()).throw(AuthenticationError(401, "unauthorized")),
    )
    with pytest.raises(HTTPException):
        await conversation_router.list_runs("conv_1", FakeRequest())


@pytest.mark.asyncio
async def test_update_delete_run_input_error_matrix(router_state, monkeypatch):
    update_request = conversation_router.RunInputUpdateRequest(query="改后的消息")

    errors = {}
    inbox = conversation_router.agent_inbox_service

    async def input_ok(conversation_id, user_id, run_id, input_id):
        return {"id": input_id, "run_id": run_id}

    async def update_err(
        conversation_id,
        user_id,
        operator_name,
        message_id,
        *,
        content=None,
        queue_type=None,
        run_id=None,
    ):
        err = errors.get("update")
        if err:
            raise err
        return {"message_id": message_id}

    async def cancel_err(conversation_id, user_id, operator_name, message_id, *, run_id=None):
        err = errors.get("cancel")
        if err:
            raise err
        return None

    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)
    monkeypatch.setattr(inbox, "update_pending_message", update_err)
    monkeypatch.setattr(inbox, "cancel_pending_message", cancel_err)
    monkeypatch.setattr(inbox, "get_run_input", input_ok)

    error_codes = [
        (conversation_router.SteerMessageNotFoundError("missing"), ErrorCode.CHATDATA_STEER_MESSAGE_NOT_FOUND),
        (conversation_router.SteerMessageNotPendingError("not pending"), ErrorCode.CHATDATA_STEER_MESSAGE_NOT_PENDING),
        (conversation_router.AgentRunNotActiveError("inactive"), ErrorCode.CHATDATA_AGENT_RUN_NOT_ACTIVE),
    ]

    for exc, expected_code in error_codes:
        errors["update"] = exc
        body = payload(
            await conversation_router.update_run_input("conv_1", "run_1", "m_1", update_request, FakeRequest())
        )
        assert body["code"] == expected_code

        errors["cancel"] = exc
        body = payload(await conversation_router.delete_run_input("conv_1", "run_1", "m_1", FakeRequest()))
        assert body["code"] == expected_code

    errors["update"] = RuntimeError("boom")
    body = payload(await conversation_router.update_run_input("conv_1", "run_1", "m_1", update_request, FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_STEER_UPDATE_FAILED

    errors["update"] = AuthenticationError(401, "unauthorized")
    with pytest.raises(HTTPException):
        await conversation_router.update_run_input("conv_1", "run_1", "m_1", update_request, FakeRequest())

    errors["cancel"] = RuntimeError("boom")
    body = payload(await conversation_router.delete_run_input("conv_1", "run_1", "m_1", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_STEER_CANCEL_FAILED

    errors.clear()
    response = await conversation_router.update_run_input("conv_1", "run_1", "m_1", update_request, FakeRequest())
    assert payload(response)["data"]["id"] == "m_1"

    empty_update = conversation_router.RunInputUpdateRequest()
    body = payload(await conversation_router.update_run_input("conv_1", "run_1", "m_1", empty_update, FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_REQUIRED_FIELD

    blank_update = conversation_router.RunInputUpdateRequest(query="   ")
    body = payload(await conversation_router.update_run_input("conv_1", "run_1", "m_1", blank_update, FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_REQUIRED_FIELD


@pytest.mark.asyncio
async def test_get_conversation_context_branches(router_state, monkeypatch):
    monkeypatch.setattr(conversation_router, "_get_current_user_identity", lambda request_obj: ("u1", "用户一"))

    body = payload(await conversation_router.get_conversation_context("", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_BAD_REQUEST

    async def config_missing(conversation_id, user_id=None):
        return None

    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", config_missing)
    body = payload(await conversation_router.get_conversation_context("conv_1", FakeRequest()))
    assert body["msg"] == "对话不存在"

    async def config_ok(conversation_id, user_id=None):
        return {"get_checkpointer": None}

    async def project_binding_ok(conversation_id, user_id):
        return "ds_a"

    async def project_binding_boom(conversation_id, user_id):
        raise RuntimeError("boom")

    async def project_not_found(*_args, **_kwargs):
        raise conversation_router.project_service.ProjectNotFoundError("not project")

    monkeypatch.setattr(conversation_router, "get_agent_config_by_conversation", config_ok)
    monkeypatch.setattr(conversation_router.conversation, "get_project_binding", project_binding_ok)
    monkeypatch.setattr(conversation_router.project_service, "get_runtime_context", project_not_found)
    body = payload(await conversation_router.get_conversation_context("conv_1", FakeRequest()))
    assert body["data"]["datasource_id"] == "ds_a"
    assert body["data"]["project_id"] is None

    monkeypatch.setattr(conversation_router.conversation, "get_project_binding", project_binding_boom)
    body = payload(await conversation_router.get_conversation_context("conv_1", FakeRequest()))
    assert body["code"] == ErrorCode.CHATDATA_CONVERSATION_DETAIL_FAILED

    from fastapi.responses import JSONResponse  # noqa: F401  占位确保 fastapi 可用

    monkeypatch.setattr(conversation_router, "_get_user_id", None)
    monkeypatch.setattr(
        conversation_router,
        "_get_current_user_identity",
        lambda *_a: (_ for _ in ()).throw(AuthenticationError(401, "unauthorized")),
    )
    with pytest.raises(HTTPException):
        await conversation_router.get_conversation_context("conv_1", FakeRequest())


def _subagent_task_record(status="completed", report="完整报告", task_id="t1"):
    def as_dict(include_report=True, history=False):
        data = {
            "task_id": task_id,
            "conversation_id": "conv_1",
            "status": status,
            "status_label": "已完成" if status == "completed" else status,
        }
        if include_report:
            data["report"] = report
            data["result_meta"] = {"history_view": True} if history else {"subagent_trail": []}
        return data

    return SimpleNamespace(
        task_id=task_id,
        status=status,
        as_dict=as_dict,
        usage_detail=lambda: {
            "subagent_context_usage": {"used_tokens": 10},
            "subagent_token_usage_detail": {"used": 10, "breakdown": []},
        },
    )


@pytest.mark.asyncio
async def test_subagent_task_routes_list_detail_and_cancel(router_state, monkeypatch):
    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)
    calls = []

    async def list_tasks(conversation_id, user_id, *, statuses=None, limit=50):
        calls.append((conversation_id, user_id, statuses, limit))
        return [_subagent_task_record()]

    monkeypatch.setattr(conversation_router.subagent_task_service, "list_tasks", list_tasks)
    body = payload(
        await conversation_router.list_subagent_tasks(
            "conv_1",
            FakeRequest(),
            status_filter="active",
            limit=5,
        )
    )
    assert calls == [("conv_1", "u1", set(ACTIVE_TASK_STATUSES), 5)]
    assert body["data"]["count"] == 1
    assert body["data"]["tasks"][0]["task_id"] == "t1"
    assert "report" not in body["data"]["tasks"][0]

    async def get_task(task_id, *, conversation_id=None, user_id=None):
        if task_id == "missing":
            return None
        return _subagent_task_record()

    monkeypatch.setattr(conversation_router.subagent_task_service, "get_task", get_task)
    body = payload(await conversation_router.get_subagent_task("conv_1", "t1", FakeRequest()))
    assert body["data"]["report"] == "完整报告"
    assert body["data"]["result_meta"] == {"subagent_trail": []}

    history = payload(await conversation_router.get_subagent_task("conv_1", "t1", FakeRequest(), view="history"))
    assert history["data"]["result_meta"] == {"history_view": True}

    missing = await conversation_router.get_subagent_task("conv_1", "missing", FakeRequest())
    assert missing.status_code == 404
    assert payload(missing)["msg"] == "后台任务不存在"

    async def cancel_task(conversation_id, user_id, task_id, operator_name, *, origin):
        assert origin == "user"
        return _subagent_task_record(status="cancelling", report="")

    monkeypatch.setattr(conversation_router.subagent_task_service, "cancel_task", cancel_task)
    body = payload(await conversation_router.cancel_subagent_task("conv_1", "t1", FakeRequest()))
    assert body["msg"] == "已提交取消请求"
    assert body["data"]["status"] == "cancelling"


@pytest.mark.asyncio
async def test_subagent_task_list_include_active_merges_beyond_recent_window(router_state, monkeypatch):
    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)
    calls = []
    recent = _subagent_task_record(task_id="recent")
    active_old = _subagent_task_record(task_id="active-old", status="running")

    async def list_tasks(conversation_id, user_id, *, statuses=None, limit=50):
        calls.append((statuses, limit))
        if statuses is None:
            return [recent]
        if statuses == set(ACTIVE_TASK_STATUSES):
            return [recent, active_old]
        return []

    async def empty_states(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(conversation_router.subagent_task_service, "list_tasks", list_tasks)
    monkeypatch.setattr(conversation_router.subagent_task_service, "list_session_states", empty_states)

    body = payload(
        await conversation_router.list_subagent_tasks(
            "conv_1",
            FakeRequest(),
            status_filter=None,
            limit=50,
            include_active=True,
        )
    )

    assert [task["task_id"] for task in body["data"]["tasks"]] == ["recent", "active-old"]
    assert calls == [
        (None, 50),
        (set(ACTIVE_TASK_STATUSES), 100),
    ]


@pytest.mark.asyncio
async def test_close_subagent_session_route_releases_quota_and_rejects_active(router_state, monkeypatch):
    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)
    calls = []

    async def close_session(task_id, *, conversation_id, user_id, operator_name):
        calls.append((task_id, conversation_id, user_id, operator_name))
        if task_id == "active":
            raise SubagentSessionActiveError("该子智能体仍有进行中的任务")
        if task_id == "missing":
            return None
        return SimpleNamespace(session_id="agent-1", status="closed", closed_at=None)

    monkeypatch.setattr(conversation_router.subagent_task_service, "close_session", close_session)

    body = payload(await conversation_router.close_subagent_session("conv_1", "t1", FakeRequest()))
    assert calls == [("t1", "conv_1", "u1", "用户一")]
    assert body["data"] == {
        "task_id": "t1",
        "session_id": "agent-1",
        "session_status": "closed",
        "session_closed_at": None,
    }
    assert body["msg"] == "子智能体会话已关闭，额度已释放"

    missing = await conversation_router.close_subagent_session("conv_1", "missing", FakeRequest())
    assert missing.status_code == 404
    active = await conversation_router.close_subagent_session("conv_1", "active", FakeRequest())
    assert active.status_code == 409
    assert payload(active)["msg"] == "该子智能体仍有进行中的任务"


@pytest.mark.asyncio
async def test_subagent_task_event_stream_route(router_state, monkeypatch):
    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)

    async def get_task(task_id, *, conversation_id=None, user_id=None):
        return None if task_id == "missing" else _subagent_task_record(status="running")

    async def stream_events(**_kwargs):
        yield {
            "stream_id": "1-0",
            "payload": 'event: subagent_message_delta\ndata: {"delta":"hi"}\n\n',
        }

    monkeypatch.setattr(conversation_router.subagent_task_service, "get_task", get_task)
    monkeypatch.setattr(conversation_router.subagent_task_event_service, "stream", stream_events)

    response = await conversation_router.stream_subagent_task_events(
        "conv_1",
        "t1",
        FakeRequest(headers={"Last-Event-ID": "0-0"}),
    )
    assert response.media_type == "text/event-stream"
    assert response.headers["x-chatdata-subagent-task-id"] == "t1"
    chunks = [chunk async for chunk in response.body_iterator]
    assert any("id: 1-0" in chunk and "subagent_message_delta" in chunk for chunk in chunks)

    missing = await conversation_router.stream_subagent_task_events("conv_1", "missing", FakeRequest())
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_subagent_task_trail_snapshot_route(router_state, monkeypatch):
    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)

    def live_record(status="running"):
        return SimpleNamespace(
            task_id="t1",
            status=status,
            is_terminal=status in {"completed", "failed", "cancelled", "timeout", "interrupted", "lost"},
            agent_session_id="sess-1",
            result_meta={},
            trail_payload=lambda: {"available": False},
        )

    async def get_task(task_id, *, conversation_id=None, user_id=None):
        return None if task_id == "missing" else live_record()

    call_order: list[str] = []

    async def load_snapshot(*, task_id, agent_session_id):
        call_order.append("snapshot")
        assert task_id == "t1"
        assert agent_session_id == "sess-1"
        return {
            "trail": [{"kind": "message", "id": "ai-1", "content": "已完成步骤"}],
            "compactions": [],
        }

    async def latest_event_id(task_id):
        call_order.append("cursor")
        return "12-0"

    monkeypatch.setattr(conversation_router.subagent_task_service, "get_task", get_task)
    monkeypatch.setattr(conversation_router, "load_live_trail_snapshot", load_snapshot)
    monkeypatch.setattr(conversation_router.subagent_task_event_service, "latest_event_id", latest_event_id)

    body = payload(await conversation_router.get_subagent_task_trail("conv_1", "t1", FakeRequest()))
    assert body["data"] == {
        "available": True,
        "trail": [{"kind": "message", "id": "ai-1", "content": "已完成步骤"}],
        "compactions": [],
        "cursor": "12-0",
    }
    # 游标必须先于快照读取：否则两步之间写入的完成帧会被续传跳过，卡片停在 running。
    assert call_order == ["cursor", "snapshot"]

    async def no_snapshot(*, task_id, agent_session_id):
        return None

    monkeypatch.setattr(conversation_router, "load_live_trail_snapshot", no_snapshot)
    body = payload(await conversation_router.get_subagent_task_trail("conv_1", "t1", FakeRequest()))
    assert body["data"] == {"available": False}

    async def no_cursor(task_id):
        return None

    monkeypatch.setattr(conversation_router, "load_live_trail_snapshot", load_snapshot)
    monkeypatch.setattr(conversation_router.subagent_task_event_service, "latest_event_id", no_cursor)
    body = payload(await conversation_router.get_subagent_task_trail("conv_1", "t1", FakeRequest()))
    assert body["data"] == {"available": False}

    monkeypatch.setattr(conversation_router.subagent_task_event_service, "latest_event_id", latest_event_id)

    async def terminal_task(task_id, *, conversation_id=None, user_id=None):
        return live_record(status="completed")

    monkeypatch.setattr(conversation_router.subagent_task_service, "get_task", terminal_task)
    body = payload(await conversation_router.get_subagent_task_trail("conv_1", "t1", FakeRequest()))
    assert body["data"] == {"available": False}

    trail = [{"kind": "message", "id": "m1", "content": "历史过程"}]

    async def terminal_with_trail(task_id, *, conversation_id=None, user_id=None):
        return SimpleNamespace(
            task_id="t1",
            status="completed",
            is_terminal=True,
            result_meta={"subagent_trail": trail},
            trail_payload=lambda: {"available": True, "trail": trail, "compactions": []},
        )

    monkeypatch.setattr(conversation_router.subagent_task_service, "get_task", terminal_with_trail)
    body = payload(await conversation_router.get_subagent_task_trail("conv_1", "t1", FakeRequest()))
    assert body["data"] == {"available": True, "trail": trail, "compactions": []}

    monkeypatch.setattr(conversation_router.subagent_task_service, "get_task", get_task)
    missing = await conversation_router.get_subagent_task_trail("conv_1", "missing", FakeRequest())
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_subagent_task_token_usage_route(router_state, monkeypatch):
    monkeypatch.setattr(conversation_router, "_get_current_user_identity", identity_sync)

    async def get_task(task_id, *, conversation_id=None, user_id=None):
        if task_id == "missing":
            return None
        if task_id == "boom":
            raise RuntimeError("db boom")
        return _subagent_task_record()

    monkeypatch.setattr(conversation_router.subagent_task_service, "get_task", get_task)

    body = payload(await conversation_router.get_subagent_task_token_usage("conv_1", "t1", FakeRequest()))
    assert body["data"] == {
        "subagent_context_usage": {"used_tokens": 10},
        "subagent_token_usage_detail": {"used": 10, "breakdown": []},
    }

    missing = await conversation_router.get_subagent_task_token_usage("conv_1", "missing", FakeRequest())
    assert missing.status_code == 404

    failed = payload(await conversation_router.get_subagent_task_token_usage("conv_1", "boom", FakeRequest()))
    assert failed["code"] == ErrorCode.CHATDATA_BAD_REQUEST

    monkeypatch.setattr(
        conversation_router,
        "_get_current_user_identity",
        lambda *_a: (_ for _ in ()).throw(AuthenticationError(401, "unauthorized")),
    )
    with pytest.raises(HTTPException):
        await conversation_router.get_subagent_task_token_usage("conv_1", "t1", FakeRequest())
