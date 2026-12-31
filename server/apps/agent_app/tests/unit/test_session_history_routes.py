"""主对话与子智能体会话历史路由。"""

import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from apps.agent_app.agent_service.session_history import (
    SessionHistoryCursorError,
    SessionHistoryNotFoundError,
)
from apps.agent_app.routers.runtime import conversations as router
from auth import AuthenticationError
from utils.error_codes import ErrorCode

REQUEST: Any = SimpleNamespace()

PAGE = {
    "session": {"session_id": "conv-1"},
    "history_events": [],
    "turns": [],
    "has_more_turns": False,
    "next_cursor": None,
    "turn_offset": 0,
    "token_usage": None,
    "active_run": None,
}


def _body(response):
    return json.loads(response.body.decode("utf-8"))


def _identity(_request):
    return "u1", "用户一"


@pytest.mark.asyncio
async def test_main_history_route_passes_cursor_and_returns_page(monkeypatch) -> None:
    captured: dict = {}

    async def fake_page(**kwargs):
        captured.update(kwargs)
        return PAGE

    monkeypatch.setattr(router, "_get_current_user_identity", _identity)
    monkeypatch.setattr(router.session_history_service, "get_page", fake_page)

    response = await router.get_conversation_history("conv-1", REQUEST, cursor=None)
    body = _body(response)

    assert response.status_code == 200
    assert body["data"]["history_events"] == []
    assert captured == {
        "kind": "main",
        "conversation_id": "conv-1",
        "session_id": "conv-1",
        "user_id": "u1",
        "cursor": None,
    }


@pytest.mark.asyncio
async def test_subagent_history_route_passes_session_and_cursor(monkeypatch) -> None:
    captured: dict = {}

    async def fake_page(**kwargs):
        captured.update(kwargs)
        return PAGE

    monkeypatch.setattr(router, "_get_current_user_identity", _identity)
    monkeypatch.setattr(router.session_history_service, "get_page", fake_page)

    response = await router.get_subagent_session_history(
        "conv-1",
        "session-1",
        REQUEST,
        cursor="opaque",
    )

    assert response.status_code == 200
    assert captured == {
        "kind": "subagent",
        "conversation_id": "conv-1",
        "session_id": "session-1",
        "user_id": "u1",
        "cursor": "opaque",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "code", "status_code"),
    [
        (SessionHistoryCursorError("bad cursor"), ErrorCode.CHATDATA_BAD_REQUEST, 400),
        (SessionHistoryNotFoundError("missing"), ErrorCode.CHATDATA_NOT_FOUND, 404),
        (RuntimeError("boom"), ErrorCode.CHATDATA_CONVERSATION_DETAIL_FAILED, 500),
    ],
)
async def test_main_history_route_maps_errors(monkeypatch, error, code, status_code) -> None:
    async def boom(**_kwargs):
        raise error

    monkeypatch.setattr(router, "_get_current_user_identity", _identity)
    monkeypatch.setattr(router.session_history_service, "get_page", boom)

    response = await router.get_conversation_history("conv-1", REQUEST, cursor=None)
    body = _body(response)

    assert response.status_code == status_code
    assert body["code"] == code


@pytest.mark.asyncio
async def test_subagent_history_route_maps_not_found(monkeypatch) -> None:
    async def missing(**_kwargs):
        raise SessionHistoryNotFoundError("missing")

    monkeypatch.setattr(router, "_get_current_user_identity", _identity)
    monkeypatch.setattr(router.session_history_service, "get_page", missing)

    response = await router.get_subagent_session_history("conv-1", "session-1", REQUEST, cursor=None)

    assert response.status_code == 404
    assert _body(response)["code"] == ErrorCode.CHATDATA_NOT_FOUND


@pytest.mark.asyncio
async def test_history_routes_rethrow_authentication_error(monkeypatch) -> None:
    def unauthorized(_request):
        raise AuthenticationError("unauthorized", 401)

    monkeypatch.setattr(router, "_get_current_user_identity", unauthorized)

    with pytest.raises(HTTPException):
        await router.get_conversation_history("conv-1", REQUEST, cursor=None)
    with pytest.raises(HTTPException):
        await router.get_subagent_session_history("conv-1", "session-1", REQUEST, cursor=None)
