"""Internal Dashboard MCP API contract."""

from apps.chat_data_app.routers import dashboard_internal


def test_internal_dashboard_validate_forwards_trusted_context(client, auth_headers, monkeypatch):
    captured = {}

    async def fake_validate(**kwargs):
        captured.update(kwargs)
        return {"valid": True, "valid_count": 1, "warnings": [], "panels": [{"index": 0}]}

    monkeypatch.setattr(dashboard_internal, "validate_dashboard_spec_payload", fake_validate)
    response = client.post(
        "/internal/dashboard/validate",
        headers=auth_headers,
        json={
            "datasource_id": "ds_a",
            "dashboard_spec": {
                "dashboard_name": "SQL 看板",
                "cards": [{"title": "卡片", "chart_type": "table", "layout": {}, "sql": "SELECT 1"}],
            },
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["valid_count"] == 1
    assert captured["datasource_id"] == "ds_a"
    assert captured["user_id"] == "user_a"
    assert captured["username"] == "测试用户"
    assert "execute_sql" not in captured


def test_internal_dashboard_validate_requires_service_token(client):
    response = client.post(
        "/internal/dashboard/validate",
        json={"datasource_id": "ds_a", "dashboard_spec": {"dashboard_name": "x", "cards": []}},
    )

    assert response.status_code == 401
