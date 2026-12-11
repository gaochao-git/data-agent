import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.agent_app.routers.runtime import conversation_workspace as workspace_routes
from utils.error_codes import ErrorCode


def _install_accessible_workspace(monkeypatch):
    monkeypatch.setattr(
        workspace_routes,
        "_get_current_user",
        lambda _request: SimpleNamespace(user_id="user_a", username="测试用户"),
    )

    async def can_access(conversation_id, user_id):
        assert (conversation_id, user_id) == ("conv_a", "user_a")
        return True

    monkeypatch.setattr(workspace_routes, "can_access_conversation_workspace", can_access)


def test_conversation_workspace_file_routes_read_shared_persisted_workspace(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def list_tree(conversation_id, *, user_id):
        assert (conversation_id, user_id) == ("conv_a", "user_a")
        return SimpleNamespace(
            files=[
                {"path": "/workspace/data_context.json", "relative_path": "workspace/data_context.json"},
                {"path": "/outputs/chart.json", "relative_path": "outputs/chart.json"},
            ],
            directories=[{"path": "/mnt/user-data/outputs/123", "relative_path": "outputs/123", "name": "123"}],
        )

    async def read_file(conversation_id, *, user_id, path):
        assert (conversation_id, user_id, path) == ("conv_a", "user_a", "/outputs/chart.json")
        return {"path": "/outputs/chart.json", "content": "{}"}

    monkeypatch.setattr(workspace_routes, "list_conversation_workspace_tree", list_tree)
    monkeypatch.setattr(workspace_routes, "read_workspace_file_for_conversation", read_file)

    list_response = client.get("/api/chatdata/conversations/conv_a/workspace-files", headers=auth_headers)
    read_response = client.get(
        "/api/chatdata/conversations/conv_a/workspace-files/content",
        params={"path": "/outputs/chart.json"},
        headers=auth_headers,
    )

    assert list_response.status_code == 200
    assert list_response.json()["data"]["files"] == [
        {"path": "/outputs/chart.json", "relative_path": "outputs/chart.json"}
    ]
    assert list_response.json()["data"]["directories"] == [
        {"path": "/mnt/user-data/outputs/123", "relative_path": "outputs/123", "name": "123"}
    ]
    assert read_response.status_code == 200
    assert read_response.json()["data"]["content"] == "{}"


def test_conversation_workspace_hides_internal_context_file(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def read_file(**_kwargs):
        raise AssertionError("internal context file must not be read")

    monkeypatch.setattr(workspace_routes, "read_workspace_file_for_conversation", read_file)

    response = client.get(
        "/api/chatdata/conversations/conv_a/workspace-files/content",
        params={"path": "/mnt/user-data/workspace/data_context.json"},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND


def test_conversation_workspace_saves_text_file(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def save_file(conversation_id, *, user_id, path, content, expected_mtime):
        assert (conversation_id, user_id, path) == ("conv_a", "user_a", "/mnt/user-data/workspace/notes.md")
        assert content == "- [口径] 新值\n"
        assert expected_mtime == 123.5
        return {"path": path, "bytes": len(content.encode("utf-8")), "mtime": 124.5}

    monkeypatch.setattr(workspace_routes, "save_workspace_file_for_conversation", save_file)

    response = client.put(
        "/api/chatdata/conversations/conv_a/workspace-files/content",
        json={
            "path": "/mnt/user-data/workspace/notes.md",
            "content": "- [口径] 新值\n",
            "expected_mtime": 123.5,
        },
        headers=auth_headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["msg"] == "保存成功"
    assert payload["data"] == {
        "path": "/mnt/user-data/workspace/notes.md",
        "bytes": len("- [口径] 新值\n".encode()),
        "mtime": 124.5,
        "saved": True,
    }


def test_conversation_workspace_raw_route_hides_internal_context_file(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def read_raw_file(**_kwargs):
        raise AssertionError("internal context file must not be read through raw endpoint")

    monkeypatch.setattr(workspace_routes, "read_conversation_workspace_raw_file", read_raw_file)

    response = client.get(
        "/api/chatdata/conversations/conv_a/workspace-files/raw",
        params={"path": "/mnt/user-data/workspace/data_context.json"},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND


@pytest.mark.parametrize("path", ["outputs/report.docx", "outputs/data.xlsx", "outputs/briefing.pptx"])
def test_conversation_workspace_office_html_uses_application_copy(client, auth_headers, monkeypatch, path):
    _install_accessible_workspace(monkeypatch)

    async def render_preview(conversation_id, *, user_id, path):
        assert (conversation_id, user_id, path) == ("conv_a", "user_a", path)
        return {"available": True, "renderer": "officecli-html", "html": "<main>report</main>", "truncated": False}

    monkeypatch.setattr(workspace_routes, "render_conversation_workspace_office_preview", render_preview)

    response = client.get(
        "/api/chatdata/conversations/conv_a/workspace-files/office-html",
        params={"path": path},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["html"] == "<main>report</main>"


def test_conversation_workspace_office_html_reports_oversized_preview(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def render_preview(*_args, **_kwargs):
        return {"available": False, "reason": "preview_too_large"}

    monkeypatch.setattr(workspace_routes, "render_conversation_workspace_office_preview", render_preview)

    response = client.get(
        "/api/chatdata/conversations/conv_a/workspace-files/office-html",
        params={"path": "outputs/large-report.docx"},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["data"] == {"available": False, "reason": "preview_too_large"}


def test_conversation_workspace_rejects_inaccessible_conversation(client, auth_headers, monkeypatch):
    monkeypatch.setattr(
        workspace_routes,
        "_get_current_user",
        lambda _request: SimpleNamespace(user_id="user_a", username="测试用户"),
    )

    async def list_tree(_conversation_id, *, user_id):
        assert user_id == "user_a"
        return None

    monkeypatch.setattr(workspace_routes, "list_conversation_workspace_tree", list_tree)

    response = client.get("/api/chatdata/conversations/missing/workspace-files", headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND


def test_conversation_query_result_route_scopes_result_to_owned_conversation(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def read_result(conversation_id, *, user_id, result_id):
        assert (conversation_id, user_id, result_id) == ("conv_a", "user_a", "result_a")
        return {"columns": ["amount"], "data": [{"amount": 1}]}

    monkeypatch.setattr(workspace_routes, "read_conversation_query_result", read_result)

    response = client.get("/api/chatdata/conversations/conv_a/query-results/result_a", headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["data"]["data"] == [{"amount": 1}]


def test_conversation_query_result_route_handles_missing_invalid_and_inaccessible(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def missing_result(*_args, **_kwargs):
        return None

    monkeypatch.setattr(workspace_routes, "read_conversation_query_result", missing_result)
    missing = client.get("/api/chatdata/conversations/conv_a/query-results/missing", headers=auth_headers)
    assert missing.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND

    async def invalid_result(*_args, **_kwargs):
        raise ValueError("result_id 非法")

    monkeypatch.setattr(workspace_routes, "read_conversation_query_result", invalid_result)
    invalid = client.get("/api/chatdata/conversations/conv_a/query-results/invalid", headers=auth_headers)
    assert invalid.json()["code"] == ErrorCode.CHATDATA_BAD_REQUEST

    async def cannot_access(_conversation_id, _user_id):
        return False

    monkeypatch.setattr(workspace_routes, "can_access_conversation_workspace", cannot_access)
    inaccessible = client.get("/api/chatdata/conversations/other/query-results/result_a", headers=auth_headers)
    assert inaccessible.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND


def test_conversation_workspace_file_error_mapping(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def missing_file(*_args, **_kwargs):
        raise FileNotFoundError("文件不存在")

    async def bad_list(*_args, **_kwargs):
        raise ValueError("非法路径")

    async def bad_read(*_args, **_kwargs):
        raise ValueError("非法路径")

    async def crashed(*_args, **_kwargs):
        raise RuntimeError("storage down")

    monkeypatch.setattr(workspace_routes, "read_workspace_file_for_conversation", missing_file)
    missing_response = client.get(
        "/api/chatdata/conversations/conv_a/workspace-files/content",
        params={"path": "/outputs/missing.json"},
        headers=auth_headers,
    )
    monkeypatch.setattr(workspace_routes, "list_conversation_workspace_tree", bad_list)
    bad_list_response = client.get("/api/chatdata/conversations/conv_a/workspace-files", headers=auth_headers)
    monkeypatch.setattr(workspace_routes, "read_workspace_file_for_conversation", bad_read)
    bad_read_response = client.get(
        "/api/chatdata/conversations/conv_a/workspace-files/content",
        params={"path": "/outputs/../bad.json"},
        headers=auth_headers,
    )
    monkeypatch.setattr(workspace_routes, "list_conversation_workspace_tree", crashed)
    crashed_list_response = client.get("/api/chatdata/conversations/conv_a/workspace-files", headers=auth_headers)
    monkeypatch.setattr(workspace_routes, "read_workspace_file_for_conversation", crashed)
    crashed_read_response = client.get(
        "/api/chatdata/conversations/conv_a/workspace-files/content",
        params={"path": "/outputs/chart.json"},
        headers=auth_headers,
    )

    assert missing_response.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert bad_list_response.json()["code"] == ErrorCode.CHATDATA_BAD_REQUEST
    assert bad_read_response.json()["code"] == ErrorCode.CHATDATA_BAD_REQUEST
    assert crashed_list_response.json()["code"] == ErrorCode.CHATDATA_WORKSPACE_FILE_LIST_FAILED
    assert crashed_read_response.json()["code"] == ErrorCode.CHATDATA_WORKSPACE_FILE_READ_FAILED


def test_conversation_workspace_batch_reads_files_in_one_request(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)
    calls: list[list[str]] = []

    async def read_files(conversation_id, *, user_id, paths):
        assert (conversation_id, user_id) == ("conv_a", "user_a")
        calls.append(list(paths))
        return {"contents": {paths[0]: "object_type_name: account\n"}, "missing": [paths[1]]}

    monkeypatch.setattr(workspace_routes, "read_workspace_files_for_conversation", read_files)
    response = client.post(
        "/api/chatdata/conversations/conv_a/workspace-files/contents",
        json={
            "paths": [
                "/mnt/user-data/outputs/ontology/objects/account.yaml",
                "/mnt/user-data/outputs/ontology/objects/missing.yaml",
                "/mnt/user-data/workspace/data_context.json",
            ]
        },
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert calls == [
        [
            "/mnt/user-data/outputs/ontology/objects/account.yaml",
            "/mnt/user-data/outputs/ontology/objects/missing.yaml",
        ]
    ]
    data = response.json()["data"]
    assert data["contents"] == {"/mnt/user-data/outputs/ontology/objects/account.yaml": "object_type_name: account\n"}
    assert data["missing"] == [
        "/mnt/user-data/workspace/data_context.json",
        "/mnt/user-data/outputs/ontology/objects/missing.yaml",
    ]


def test_conversation_workspace_batch_rejects_too_many_paths(client, auth_headers):
    response = client.post(
        "/api/chatdata/conversations/conv_a/workspace-files/contents",
        json={"paths": [f"/outputs/{index}.md" for index in range(51)]},
        headers=auth_headers,
    )

    assert response.status_code == 422


def test_conversation_workspace_imports_presented_output_skill(client, auth_headers, monkeypatch, tmp_path):
    _install_accessible_workspace(monkeypatch)
    skill_dir = tmp_path / "outputs" / "generated-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: generated-skill\n---\n# Generated Skill\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        workspace_routes,
        "ensure_conversation_workspace",
        lambda _conversation_id, _user_id, *, created_date=None: {"root": str(tmp_path)},
    )

    async def import_skill(path: Path, user_id: str, operator_name: str = ""):
        assert path == skill_dir
        assert user_id == "user_a"
        assert operator_name == "测试用户"
        return {"skill_id": "skill_a"}

    monkeypatch.setattr(workspace_routes.skill_service, "import_user_skill_from_directory_async", import_skill)

    success_response = client.post(
        "/api/chatdata/conversations/conv_a/workspace-skills/import",
        # 严进路径策略后，API 只接受规范虚拟路径（与前端 toCanonicalWorkspacePath 发送形态一致）
        json={"skill_dir_path": "/mnt/user-data/outputs/generated-skill"},
        headers=auth_headers,
    )
    rejected_response = client.post(
        "/api/chatdata/conversations/conv_a/workspace-skills/import",
        json={"skill_dir_path": "/mnt/skills/data-analyzing"},
        headers=auth_headers,
    )

    assert success_response.status_code == 200
    assert success_response.json()["data"]["skill_id"] == "skill_a"
    assert rejected_response.json()["code"] == ErrorCode.CHATDATA_WORKSPACE_SKILL_IMPORT_INVALID


def test_can_access_conversation_workspace_queries_user_thread(monkeypatch):
    assert asyncio.run(workspace_routes.can_access_conversation_workspace("", "u1")) is False
    assert asyncio.run(workspace_routes.can_access_conversation_workspace("conv_a", "")) is False

    async def exists_hit(**kwargs):
        assert kwargs == {"conversation_id": "conv_a", "user_id": "u1", "agent_id": "chat_data"}
        return True

    monkeypatch.setattr(
        workspace_routes.can_access_conversation_workspace.__globals__["conversation_dao"],
        "exists_user_agent_thread",
        exists_hit,
    )

    assert asyncio.run(workspace_routes.can_access_conversation_workspace("conv_a", "u1")) is True


def test_conversation_workspace_delete_route_removes_file(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def delete_file(conversation_id, *, user_id, path):
        assert (conversation_id, user_id, path) == ("conv_a", "user_a", "/mnt/user-data/uploads/a.txt")
        return {"path": path, "type": "file", "record_cleaned": True}

    monkeypatch.setattr(workspace_routes, "delete_workspace_file_for_conversation", delete_file)

    response = client.delete(
        "/api/chatdata/conversations/conv_a/workspace-files",
        params={"path": "/mnt/user-data/uploads/a.txt"},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["data"] == {
        "path": "/mnt/user-data/uploads/a.txt",
        "type": "file",
        "record_cleaned": True,
    }


def test_conversation_workspace_delete_route_reports_running_run_as_conflict(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def delete_file(*_args, **_kwargs):
        raise workspace_routes.WorkspaceFileDeleteConflictError("智能体正在执行当前会话")

    monkeypatch.setattr(workspace_routes, "delete_workspace_file_for_conversation", delete_file)

    response = client.delete(
        "/api/chatdata/conversations/conv_a/workspace-files",
        params={"path": "/mnt/user-data/workspace/draft.md"},
        headers=auth_headers,
    )

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.CHATDATA_AGENT_RUN_ACTIVE


def test_conversation_workspace_delete_route_maps_audit_and_missing_files(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def reject_audit(*_args, **_kwargs):
        raise ValueError("查询结果需要留存审计，不支持删除")

    monkeypatch.setattr(workspace_routes, "delete_workspace_file_for_conversation", reject_audit)

    audit_response = client.delete(
        "/api/chatdata/conversations/conv_a/workspace-files",
        params={"path": "/mnt/user-data/workspace/.system/tool-result/result_1.json"},
        headers=auth_headers,
    )
    missing_response = client.delete(
        "/api/chatdata/conversations/conv_a/workspace-files",
        params={"path": "/mnt/user-data/workspace/data_context.json"},
        headers=auth_headers,
    )

    assert audit_response.json()["code"] == ErrorCode.CHATDATA_BAD_REQUEST
    # 内部上下文文件对外表现为「不存在」，与读取接口口径一致
    assert missing_response.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND


def test_conversation_workspace_delete_route_reports_unexpected_failure(client, auth_headers, monkeypatch):
    _install_accessible_workspace(monkeypatch)

    async def boom(*_args, **_kwargs):
        raise RuntimeError("disk offline")

    monkeypatch.setattr(workspace_routes, "delete_workspace_file_for_conversation", boom)

    response = client.delete(
        "/api/chatdata/conversations/conv_a/workspace-files",
        params={"path": "/mnt/user-data/workspace/draft.md"},
        headers=auth_headers,
    )

    assert response.json()["code"] == ErrorCode.CHATDATA_WORKSPACE_FILE_DELETE_FAILED
