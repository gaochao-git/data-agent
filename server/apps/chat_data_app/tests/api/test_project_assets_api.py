"""项目来源资产刷新 API：参数透传与错误映射。"""

from apps.agent_app.agent_admin.services import project_service

URL = "/api/chatdata/admin/projects/p1/assets/refresh"
ASSET_DIFF = {
    "project_id": "p1",
    "bindings": {"datasource_group_id": "ds_1"},
    "source_label": "数据源组（语义查询）",
    "rendered_file_count": 2,
    "counts": {"added": 1, "changed": 1, "deleted": 0},
    "added": ["semantic/模型B__abcd1234.yaml"],
    "changed": ["semantic/模型A__efgh5678.yaml"],
    "deleted": [],
    "truncated": False,
}


def test_preview_project_assets_passes_operator(client, auth_headers, monkeypatch):
    async def preview(project_id, *, user_id="", user_name, allow_non_member=False):
        assert (project_id, user_id, user_name, allow_non_member) == ("p1", "user_a", "测试用户", True)
        return ASSET_DIFF

    monkeypatch.setattr(project_service, "preview_project_asset_refresh", preview)

    response = client.get(URL, headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["data"]["counts"] == {"added": 1, "changed": 1, "deleted": 0}


def test_refresh_project_assets_passes_confirmation(client, auth_headers, monkeypatch):
    async def refresh(
        project_id,
        *,
        confirm_delete=False,
        overwrite_conflicts=False,
        user_id,
        user_name,
        allow_non_member=False,
    ):
        assert (project_id, confirm_delete, overwrite_conflicts) == ("p1", True, True)
        assert (user_id, user_name, allow_non_member) == ("user_a", "测试用户", True)
        return ASSET_DIFF

    monkeypatch.setattr(project_service, "refresh_project_assets", refresh)

    response = client.post(
        URL,
        json={"confirm_delete": True, "overwrite_conflicts": True},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["msg"] == "项目资产已刷新"


def test_project_assets_api_maps_validation_error(client, auth_headers, monkeypatch):
    async def preview(project_id, *, user_id="", user_name, allow_non_member=False):
        raise project_service.ProjectValidationError("项目未绑定来源，无需物化资产")

    monkeypatch.setattr(project_service, "preview_project_asset_refresh", preview)

    response = client.get(URL, headers=auth_headers)

    assert response.json()["status"] == "error"
    assert response.json()["msg"] == "项目未绑定来源，无需物化资产"
