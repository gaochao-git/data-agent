from pathlib import Path

from apps.agent_app.agent_admin.services import project_service
from apps.agent_app.routers.admin import projects as projects_router


def test_project_api_contract(client, auth_headers, monkeypatch):
    async def create_project(payload, *, user_id, user_name):
        assert payload.project_name == "支付监管"
        assert (user_id, user_name) == ("user_a", "测试用户")
        return {
            "project_id": "p1",
            "project_name": payload.project_name,
            "has_access": True,
        }

    async def list_authorized_projects(user_name):
        assert user_name == "测试用户"
        return [{"project_id": "p1", "project_name": "支付监管", "has_access": True}]

    async def list_projects(user_name):
        assert user_name == "测试用户"
        return [{"project_id": "p1", "project_name": "支付监管", "has_access": False}]

    async def update_project(project_id, payload, *, user_id, user_name, allow_non_member=False):
        assert (
            project_id,
            payload.project_name,
            user_id,
            user_name,
            allow_non_member,
        ) == (
            "p1",
            "支付监管（增强）",
            "user_a",
            "测试用户",
            True,
        )
        return {
            "project_id": "p1",
            "project_name": payload.project_name,
        }

    async def delete_project(project_id, *, user_id, user_name):
        assert (project_id, user_id, user_name) == ("p1", "user_a", "测试用户")

    monkeypatch.setattr(project_service, "create_project", create_project)
    monkeypatch.setattr(project_service, "list_authorized_projects", list_authorized_projects)
    monkeypatch.setattr(project_service, "list_projects", list_projects)
    monkeypatch.setattr(project_service, "update_project", update_project)
    monkeypatch.setattr(project_service, "delete_project", delete_project)

    created = client.post(
        "/api/chatdata/admin/projects",
        json={
            "project_name": "支付监管",
            "project_files": {"AGENTS.md": "规则"},
            "plugin_names": ["ontology-tools"],
        },
        headers=auth_headers,
    )
    assert created.status_code == 200
    assert created.json()["data"]["project_id"] == "p1"

    listed = client.get("/api/chatdata/projects", headers=auth_headers)
    assert listed.json()["data"]["projects"][0]["project_name"] == "支付监管"

    admin_listed = client.get("/api/chatdata/admin/projects", headers=auth_headers)
    assert admin_listed.json()["data"]["projects"][0]["has_access"] is False

    updated = client.put(
        "/api/chatdata/admin/projects/p1",
        json={
            "project_name": "支付监管（增强）",
            "description": "更新后的项目",
            "project_files": {},
            "plugin_names": [],
        },
        headers=auth_headers,
    )
    assert updated.json()["data"]["project_name"] == "支付监管（增强）"

    deleted = client.delete("/api/chatdata/admin/projects/p1", headers=auth_headers)
    assert deleted.json()["msg"] == "项目已删除"


def test_project_api_maps_permission_error(client, auth_headers, monkeypatch):
    async def list_authorized_projects(_user_name):
        raise project_service.ProjectPermissionError("无权访问项目")

    monkeypatch.setattr(project_service, "list_authorized_projects", list_authorized_projects)
    response = client.get("/api/chatdata/projects", headers=auth_headers)
    assert response.json()["code"] == 40301


def test_project_file_api_uses_single_file_endpoints(client, auth_headers, monkeypatch):
    async def list_project_files(project_id, *, user_name, allow_non_member=False):
        assert (project_id, user_name, allow_non_member) == ("p1", "测试用户", False)
        return [{"path": "AGENTS.md", "size": 6, "update_time": "2026-12-03 10:00:00"}]

    async def list_project_directories(project_id, *, user_name, allow_non_member=False):
        assert (project_id, user_name, allow_non_member) == ("p1", "测试用户", False)
        return [{"path": "references"}]

    async def read_project_file_content(project_id, *, file_path, user_name, allow_non_member=False):
        assert (project_id, file_path, user_name, allow_non_member) == ("p1", "AGENTS.md", "测试用户", False)
        return {"path": "AGENTS.md", "content": "规则", "size": 6}

    async def write_project_file(
        project_id, *, file_path, content, original_path, user_id, user_name, allow_non_member=False
    ):
        assert (project_id, file_path, content, original_path, user_id, user_name, allow_non_member) == (
            "p1",
            "AGENTS.md",
            "新规则",
            "old.md",
            "user_a",
            "测试用户",
            True,
        )
        return {"path": "AGENTS.md", "size": 9, "update_time": "2026-12-03 10:05:00"}

    async def delete_project_file(project_id, *, file_path, user_name, allow_non_member=False):
        assert (project_id, file_path, user_name, allow_non_member) == ("p1", "AGENTS.md", "测试用户", True)

    async def create_project_directory(project_id, *, directory_path, user_name, allow_non_member=False):
        assert (project_id, directory_path, user_name, allow_non_member) == (
            "p1",
            "references/空目录",
            "测试用户",
            True,
        )
        return {"path": "references/空目录"}

    async def move_project_node(project_id, *, source_path, target_path, user_name, allow_non_member=False):
        assert (project_id, source_path, target_path, user_name, allow_non_member) == (
            "p1",
            "references",
            "archive/references",
            "测试用户",
            True,
        )
        return {
            "source_path": source_path,
            "target_path": target_path,
            "node_type": "dir",
        }

    async def delete_project_directory(project_id, *, directory_path, user_name, allow_non_member=False):
        assert (project_id, directory_path, user_name, allow_non_member) == ("p1", "archive", "测试用户", True)

    monkeypatch.setattr(project_service, "list_project_files", list_project_files)
    monkeypatch.setattr(project_service, "list_project_directories", list_project_directories)
    monkeypatch.setattr(project_service, "read_project_file_content", read_project_file_content)
    monkeypatch.setattr(project_service, "write_project_file", write_project_file)
    monkeypatch.setattr(project_service, "delete_project_file", delete_project_file)
    monkeypatch.setattr(project_service, "create_project_directory", create_project_directory)
    monkeypatch.setattr(project_service, "move_project_node", move_project_node)
    monkeypatch.setattr(project_service, "delete_project_directory", delete_project_directory)

    listed = client.get("/api/chatdata/projects/p1/files", headers=auth_headers)
    assert listed.json()["data"]["files"] == [{"path": "AGENTS.md", "size": 6, "update_time": "2026-12-03 10:00:00"}]
    assert listed.json()["data"]["directories"] == [{"path": "references"}]

    read = client.get(
        "/api/chatdata/projects/p1/files/content",
        params={"file_path": "AGENTS.md"},
        headers=auth_headers,
    )
    assert read.json()["data"]["content"] == "规则"

    written = client.put(
        "/api/chatdata/admin/projects/p1/files/content",
        json={"path": "AGENTS.md", "content": "新规则", "original_path": "old.md"},
        headers=auth_headers,
    )
    assert written.json()["data"]["size"] == 9

    deleted = client.delete(
        "/api/chatdata/admin/projects/p1/files/content",
        params={"file_path": "AGENTS.md"},
        headers=auth_headers,
    )
    assert deleted.json()["msg"] == "文件已删除"

    created_directory = client.post(
        "/api/chatdata/admin/projects/p1/files/directories",
        json={"path": "references/空目录"},
        headers=auth_headers,
    )
    assert created_directory.json()["data"]["path"] == "references/空目录"

    moved = client.put(
        "/api/chatdata/admin/projects/p1/files/node",
        json={"source_path": "references", "target_path": "archive/references"},
        headers=auth_headers,
    )
    assert moved.json()["data"]["node_type"] == "dir"

    deleted_directory = client.delete(
        "/api/chatdata/admin/projects/p1/files/directories",
        params={"directory_path": "archive"},
        headers=auth_headers,
    )
    assert deleted_directory.json()["msg"] == "目录已删除"


def test_project_file_conflict_returns_http_409(client, auth_headers, monkeypatch):
    async def write_project_file(
        project_id, *, file_path, content, original_path, user_id, user_name, allow_non_member=False
    ):
        raise project_service.ProjectFileConflictError("项目文件正在写入，请稍后重试")

    monkeypatch.setattr(project_service, "write_project_file", write_project_file)
    response = client.put(
        "/api/chatdata/admin/projects/p1/files/content",
        json={"path": "AGENTS.md", "content": "新规则"},
        headers=auth_headers,
    )

    assert response.status_code == 409
    assert response.json()["code"] == 40977


def test_project_office_preview_api_reuses_renderer(client, auth_headers, monkeypatch):
    target_path = Path("/tmp/report.docx")

    async def resolve_preview_file(project_id, *, file_path, user_name, allow_non_member=False):
        assert (project_id, file_path, user_name, allow_non_member) == (
            "p1",
            "references/report.docx",
            "测试用户",
            False,
        )
        return target_path

    async def render_preview(target, user_id, *, max_bytes):
        assert target == target_path
        assert user_id == "system"
        assert max_bytes == project_service.PROJECT_FILE_MAX_BYTES
        return {
            "available": True,
            "renderer": "officecli-html",
            "html": "<div>项目报告</div>",
            "truncated": False,
        }

    monkeypatch.setattr(project_service, "resolve_project_office_preview_file", resolve_preview_file)
    monkeypatch.setattr(projects_router, "render_skill_office_preview", render_preview)
    response = client.get(
        "/api/chatdata/projects/p1/files/office-preview",
        params={"file_path": "references/report.docx"},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["html"] == "<div>项目报告</div>"
