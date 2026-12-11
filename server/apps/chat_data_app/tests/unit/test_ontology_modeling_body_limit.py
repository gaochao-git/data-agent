"""建模导入请求体大小上限中间件：超限请求不进入解析。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import MutableMapping
from typing import Any

from middleware.body_limit import (
    MAX_ONTOLOGY_MODELING_BODY_BYTES,
    OntologyModelingBodyLimitMiddleware,
)

_PATH = "/api/chatdata/admin/meta/ontology/modeling/preview"


def _dispatch(payload_size: int | None, *, path: str = _PATH, method: str = "POST") -> tuple[list[Any], bool]:
    sent: list[Any] = []
    called = {"app": False}

    async def app(scope, receive, send) -> None:
        called["app"] = True
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = OntologyModelingBodyLimitMiddleware(app)

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    headers = [(b"content-type", b"application/json")]
    if payload_size is not None:
        headers.append((b"content-length", str(payload_size).encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    asyncio.run(middleware(scope, receive, send))
    return sent, called["app"]


def test_oversized_modeling_body_is_rejected_before_parsing():
    sent, app_called = _dispatch(MAX_ONTOLOGY_MODELING_BODY_BYTES + 1)

    assert app_called is False
    assert sent[0]["status"] == 413
    assert "上限" in json.loads(sent[1]["body"])["msg"]


def test_modeling_body_within_limit_passes_through():
    sent, app_called = _dispatch(1024)

    assert app_called is True
    assert sent[0]["status"] == 200


def test_other_paths_are_not_limited():
    sent, app_called = _dispatch(MAX_ONTOLOGY_MODELING_BODY_BYTES + 1, path="/api/chatdata/sql/run")

    assert app_called is True
    assert sent[0]["status"] == 200


def test_missing_content_length_passes_through():
    sent, app_called = _dispatch(None)

    assert app_called is True
    assert sent[0]["status"] == 200
