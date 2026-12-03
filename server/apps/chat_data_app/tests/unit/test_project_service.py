import asyncio
import base64
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.chat_data_app.agent.workspace.runtime import resolve_workspace_path, to_visible_path
from apps.chat_data_app.agent.workspace.workspace_project_mount import prepare_project_mount
from apps.chat_data_app.agent_run_support import _mount_project_files
from apps.chat_data_app.daos.project_dao import ProjectDao
from apps.chat_data_app.schema import (
    ProjectCreateRequest,
    ProjectMemberItem,
    ProjectUpdateRequest,
)
from apps.chat_data_app.services import conversation_service as conversation_module
from apps.chat_data_app.services import project_service
from apps.chat_data_app.services.project_types import ProjectRuntimeContext
from utils.models import Base, ChatDataProject, ChatDataProjectMember
from utils.storage_paths import project_files_dir

_REAL_GET_PROJECT_BINDING = conversation_module.get_project_binding


def test_project_tables_use_multi_word_column_names():
    for table in (ChatDataProject.__table__, ChatDataProjectMember.__table__):
        invalid = [column.name for column in table.columns if column.name != "id" and "_" not in column.name]
        assert invalid == []
    assert "project_files_json" not in ChatDataProject.__table__.columns


@pytest.fixture()
def project_db(monkeypatch, tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)

    async def create_tables():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(create_tables())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def fake_get_session():
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(project_service, "project_dao", ProjectDao(session_context=lambda: fake_get_session()))
    monkeypatch.setattr(conversation_module, "get_session", fake_get_session)
    monkeypatch.setattr(conversation_module, "get_project_binding", _REAL_GET_PROJECT_BINDING)
    monkeypatch.setattr("utils.storage_paths.PROJECTS_DIR", tmp_path / "projects")
    yield
    asyncio.run(engine.dispose())


@pytest.mark.asyncio
async def test_project_config_members_and_runtime_permission(project_db):
    created = await project_service.create_project(
        ProjectCreateRequest(
            project_name="支付监管",
            description="项目制运行上下文",
            project_files={"AGENTS.md": "只使用项目内规则", "knowledge/context.md": "支付业务说明"},
            plugin_names=["ontology-tools"],
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]
    assert created["role"] == "owner"
    assert created["project_file_count"] == 2
    assert "current_version_no" not in created

    listed = await project_service.list_projects("u1")
    assert [item["project_id"] for item in listed] == [project_id]
    assert listed[0]["project_file_count"] == 2
    assert "project_files" not in listed[0]

    runtime = await project_service.get_runtime_context(project_id, user_id="u1")
    assert runtime is not None
    assert (Path(runtime.files_root) / "AGENTS.md").read_text(encoding="utf-8") == "只使用项目内规则"
    assert runtime.plugin_names == ("ontology-tools",)

    await project_service.authorize_tool_call(project_id, user_id="u1")

    updated = await project_service.update_project(
        project_id,
        ProjectUpdateRequest(
            project_name="支付监管（增强）",
            description="更新后的项目配置",
            project_files={"AGENTS.md": "更新后的规则"},
            plugin_names=[],
        ),
        user_id="u1",
        user_name="用户一",
    )
    assert updated["project_name"] == "支付监管（增强）"
    latest_runtime = await project_service.get_runtime_context(project_id, user_id="u1")
    assert latest_runtime is not None
    assert (Path(latest_runtime.files_root) / "AGENTS.md").read_text(encoding="utf-8") == "更新后的规则"

    await project_service.replace_project_members(
        project_id,
        [ProjectMemberItem(user_id="u2", user_name="用户二", role="viewer")],
        user_id="u1",
        user_name="用户一",
    )
    assert (await project_service.get_runtime_context(project_id, user_id="u2")).role == "viewer"
    await project_service.replace_project_members(project_id, [], user_id="u1", user_name="用户一")
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.get_runtime_context(project_id, user_id="u2")


@pytest.mark.asyncio
async def test_conversation_binds_project_id(project_db):
    created = await project_service.create_project(
        ProjectCreateRequest(project_name="通用项目"),
        user_id="u1",
        user_name="用户一",
    )
    project_id = await project_service.resolve_project_for_conversation(project_id=created["project_id"], user_id="u1")
    result = await conversation_module.create("chat_data", user_id="u1", project_id=project_id)
    assert await conversation_module.get_project_binding(result["id"], "u1") == project_id
    assert await conversation_module.get_project_binding(result["id"], "u2") is None


@pytest.mark.asyncio
async def test_admin_project_management_is_separate_from_runtime_membership(project_db):
    owner_project = await project_service.create_project(
        ProjectCreateRequest(project_name="所有者项目"),
        user_id="owner_user",
        user_name="项目所有者",
    )
    await project_service.create_project(
        ProjectCreateRequest(project_name="其他项目"),
        user_id="other_user",
        user_name="其他负责人",
    )

    listed = await project_service.list_projects("admin_user")
    assert {item["project_name"] for item in listed} == {"所有者项目", "其他项目"}
    assert {item["role"] for item in listed} == {""}

    detail = await project_service.get_project_detail(
        owner_project["project_id"],
        user_id="admin_user",
    )
    assert detail["role"] == ""
    members = await project_service.list_project_members(owner_project["project_id"])
    assert members[0]["user_id"] == "owner_user"

    updated = await project_service.update_project(
        owner_project["project_id"],
        ProjectUpdateRequest(
            project_name="后台更新项目",
            description="后台管理员维护",
            project_files={},
            plugin_names=[],
        ),
        user_id="admin_user",
        user_name="后台管理员",
    )
    assert updated["project_name"] == "后台更新项目"

    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.get_runtime_context(owner_project["project_id"], user_id="admin_user")

    await project_service.replace_project_members(
        owner_project["project_id"],
        [ProjectMemberItem(user_id="admin_user", user_name="后台管理员", role="member")],
        user_id="admin_user",
        user_name="后台管理员",
    )
    runtime = await project_service.get_runtime_context(owner_project["project_id"], user_id="admin_user")
    assert runtime.role == "member"


@pytest.mark.asyncio
async def test_project_files_are_mounted_read_only_without_copying(tmp_path):
    binary = b"%PDF-1.4\nproject reference"
    files_root = tmp_path / "project-files"
    (files_root / "references").mkdir(parents=True)
    (files_root / "AGENTS.md").write_bytes(b"rules")
    (files_root / "references" / "regulation.pdf").write_bytes(binary)
    project_context = ProjectRuntimeContext(
        project_id="p1",
        project_name="支付监管",
        owner_user_id="u1",
        role="owner",
        files_root=str(files_root),
    )

    workspace_root = tmp_path / "user-data"
    (workspace_root / "workspace" / ".system").mkdir(parents=True)
    await _mount_project_files(str(workspace_root), project_context)

    mount = prepare_project_mount(workspace_root, files_root)
    assert mount is not None and mount.is_symlink()
    assert not (workspace_root / "workspace" / ".system" / "project" / "AGENTS.md").is_symlink()
    assert (
        resolve_workspace_path(
            str(workspace_root),
            "/mnt/user-data/workspace/.system/project/AGENTS.md",
        ).read_bytes()
        == b"rules"
    )
    assert (
        to_visible_path(
            str(workspace_root),
            files_root / "references" / "regulation.pdf",
        )
        == "/mnt/user-data/workspace/.system/project/references/regulation.pdf"
    )
    with pytest.raises(ValueError, match="不允许修改"):
        resolve_workspace_path(
            str(workspace_root),
            "/mnt/user-data/workspace/.system/project/AGENTS.md",
            writable=True,
        )


@pytest.mark.asyncio
async def test_binary_project_file_is_saved_to_file_root_and_round_trips(project_db):
    binary = b"%PDF-1.4\nproject reference"
    encoded = project_service.PROJECT_FILE_BINARY_PREFIX + base64.b64encode(binary).decode("ascii")
    created = await project_service.create_project(
        ProjectCreateRequest(
            project_name="二进制文件项目",
            project_files={"references/regulation.pdf": encoded},
        ),
        user_id="u1",
        user_name="用户一",
    )

    stored = project_files_dir(created["project_id"]) / "references" / "regulation.pdf"
    assert stored.read_bytes() == binary

    detail = await project_service.get_project_detail(created["project_id"], user_id="u1")
    assert detail["project_files"]["references/regulation.pdf"] == encoded


@pytest.mark.asyncio
async def test_project_office_preview_resolves_file_for_renderer(project_db):
    encoded = project_service.PROJECT_FILE_BINARY_PREFIX + base64.b64encode(b"docx-content").decode("ascii")
    created = await project_service.create_project(
        ProjectCreateRequest(
            project_name="Office 文件项目",
            project_files={"references/report.docx": encoded},
        ),
        user_id="u1",
        user_name="用户一",
    )

    target = await project_service.resolve_project_office_preview_file(
        created["project_id"],
        file_path="references/report.docx",
    )

    assert target == project_files_dir(created["project_id"]) / "references" / "report.docx"


@pytest.mark.asyncio
async def test_project_office_preview_rejects_non_office_file(project_db):
    created = await project_service.create_project(
        ProjectCreateRequest(project_name="文本文件项目", project_files={"AGENTS.md": "规则"}),
        user_id="u1",
        user_name="用户一",
    )

    with pytest.raises(project_service.ProjectValidationError, match="仅支持预览 Office 文件"):
        await project_service.resolve_project_office_preview_file(
            created["project_id"],
            file_path="AGENTS.md",
        )


@pytest.mark.asyncio
async def test_delete_project_soft_deletes_metadata_and_removes_files(project_db):
    created = await project_service.create_project(
        ProjectCreateRequest(
            project_name="待删除项目",
            project_files={"AGENTS.md": "规则"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]
    files_root = project_files_dir(project_id)
    assert files_root.is_dir()

    await project_service.delete_project(project_id, user_id="u1", user_name="用户一")

    assert not files_root.exists()
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.get_project_detail(project_id, user_id="u1")
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.list_project_members(project_id)
