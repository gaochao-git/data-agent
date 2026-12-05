"""本体建模导入 Admin API 契约测试。"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from apps.chat_data_app.routers import ontology_modeling_admin as routes

_PREVIEW_URL = "/api/chatdata/admin/meta/ontology/modeling/preview"
_APPLY_URL = "/api/chatdata/admin/meta/ontology/modeling/apply"


def test_preview_contract(client, auth_headers, monkeypatch):
    model = AsyncMock(
        return_value={
            "digest": "a" * 64,
            "can_apply": True,
            "summary": {"blocking_issue_count": 0},
        }
    )
    monkeypatch.setattr(routes.modeling_import_service, "preview_async", model)

    response = client.post(
        _PREVIEW_URL,
        json={
            "content": "format: chatdata.ontology-modeling",
        },
        headers=auth_headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["data"]["can_apply"] is True
    model.assert_awaited_once_with("format: chatdata.ontology-modeling")


def test_apply_contract(client, auth_headers, monkeypatch):
    model = AsyncMock(return_value={"digest": "a" * 64, "objects": [], "relations": []})
    monkeypatch.setattr(routes.modeling_import_service, "apply_async", model)

    response = client.post(
        _APPLY_URL,
        json={
            "content": "format: chatdata.ontology-modeling",
            "expected_digest": "a" * 64,
        },
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "success"
    model.assert_awaited_once()
    assert model.await_args.kwargs["operator"] == "user_a"
    assert model.await_args.kwargs["operator_name"] == "测试用户"


def test_preview_maps_invalid_file_to_business_error(client, auth_headers, monkeypatch):
    monkeypatch.setattr(
        routes.modeling_import_service,
        "preview_async",
        AsyncMock(side_effect=ValueError("建模文件不符合契约")),
    )

    response = client.post(
        _PREVIEW_URL,
        json={"content": "bad"},
        headers=auth_headers,
    )

    payload = response.json()
    assert response.status_code == 200
    assert payload["status"] == "error"
    assert payload["code"] == 40080
    assert payload["msg"] == "建模文件不符合契约"


@pytest.mark.parametrize("url", [_PREVIEW_URL, _APPLY_URL])
def test_modeling_import_requires_auth(url, client):
    response = client.post(
        url,
        json={
            "content": "x",
            "expected_digest": "a" * 64,
        },
    )
    assert response.status_code in (401, 403)
