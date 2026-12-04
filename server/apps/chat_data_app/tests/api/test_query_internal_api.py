"""Internal Query MCP API contract."""

from apps.chat_data_app.routers import query_internal
from apps.chat_data_app.services.query.actions import QueryActionResult


def test_internal_query_action_forwards_trusted_context(client, auth_headers, monkeypatch):
    captured = {}

    async def fake_dispatch(**kwargs):
        captured.update(kwargs)
        return QueryActionResult(
            action="list_execution_targets",
            payload={"success": True, "execution_targets": []},
        )

    monkeypatch.setattr(query_internal, "dispatch_query_action", fake_dispatch)
    response = client.post(
        "/internal/query/actions",
        headers=auth_headers,
        json={
            "action": "list_execution_targets",
            "action_payload": {},
            "datasource_id": "ds_a",
            "conversation_id": "conv_a",
            "query_text": "查机构",
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["action"] == "list_execution_targets"
    assert captured["context"].datasource_id == "ds_a"
    assert captured["context"].conversation_id == "conv_a"
    assert captured["context"].user_id == "user_a"
    assert captured["context"].operator_name == "测试用户"


def test_internal_query_check_yaml_reads_conversation_workspace(client, auth_headers, monkeypatch):
    captured = {}

    async def fake_read(*_args, **_kwargs):
        return {"content": "version: '1.0'"}

    async def fake_dispatch(**kwargs):
        captured.update(kwargs)
        return QueryActionResult(action="check_yaml", payload={"success": True})

    monkeypatch.setattr(query_internal, "read_conversation_workspace_file", fake_read)
    monkeypatch.setattr(query_internal, "dispatch_query_action", fake_dispatch)
    response = client.post(
        "/internal/query/actions",
        headers=auth_headers,
        json={
            "action": "check_yaml",
            "action_payload": {"file_path": "/mnt/user-data/workspace/model.yaml"},
            "datasource_id": "ds_a",
            "conversation_id": "conv_a",
        },
    )

    assert response.status_code == 200
    assert captured["yaml_content"] == "version: '1.0'"


def test_internal_query_action_returns_business_error(client, auth_headers, monkeypatch):
    async def fake_dispatch(**_kwargs):
        raise ValueError("语义模型不存在")

    monkeypatch.setattr(query_internal, "dispatch_query_action", fake_dispatch)
    response = client.post(
        "/internal/query/actions",
        headers=auth_headers,
        json={
            "action": "validate_dsl",
            "action_payload": {"dsl": {}, "semantic_config_id": "missing"},
            "datasource_id": "ds_a",
        },
    )

    assert response.status_code == 400
    assert response.json()["status"] == "error"
    assert response.json()["msg"] == "语义模型不存在"


def test_internal_query_requires_service_token(client):
    response = client.post(
        "/internal/query/actions",
        json={
            "action": "list_execution_targets",
            "action_payload": {},
            "datasource_id": "ds_a",
        },
    )

    assert response.status_code == 401
