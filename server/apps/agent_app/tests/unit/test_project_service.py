import asyncio
import base64
import io
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.agent_app.agent_admin.daos.project_dao import ProjectDao
from apps.agent_app.agent_admin.schema import (
    ProjectCreateRequest,
    ProjectPermissionItem,
    ProjectUpdateRequest,
)
from apps.agent_app.agent_admin.services import project_service
from apps.agent_app.agent_core.contracts.project_context import ProjectRuntimeContext
from apps.agent_app.agent_core.workspace.runtime import resolve_workspace_path, to_visible_path
from apps.agent_app.agent_core.workspace.workspace_project_mount import (
    current_project_mount,
    prepare_project_mount,
)
from apps.agent_app.agent_service.conversation import conversation_service as conversation_module
from apps.agent_app.agent_service.conversation.agent_run_support import _mount_project_files
from utils.models import Base, ChatDataProject, ChatDataProjectPermission
from utils.project_asset import ProjectAssetBundle
from utils.storage_paths import project_dir
from utils.workspace_system_paths import validate_project_directory_name

_REAL_GET_PROJECT_BINDING = conversation_module.get_project_binding


def test_project_tables_use_multi_word_column_names():
    for table in (ChatDataProject.__table__, ChatDataProjectPermission.__table__):
        invalid = [column.name for column in table.columns if column.name != "id" and "_" not in column.name]
        assert invalid == []
    assert "project_files_json" not in ChatDataProject.__table__.columns
    # 成员身份以用户名唯一标识，不再保留 user_id 列。
    assert "user_id" not in ChatDataProjectPermission.__table__.columns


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


async def _create_and_grant(
    payload,
    *,
    user_id: str = "u1",
    user_name: str = "用户一",
) -> dict:
    """创建项目后把创建人显式加为成员：负责人不再自动拥有权限。"""
    created = await project_service.create_project(payload, user_id=user_id, user_name=user_name)
    await project_service.replace_project_permissions(
        created["project_id"],
        [ProjectPermissionItem(user_name=user_name)],
        user_id=user_id,
        user_name=user_name,
    )
    return created


@pytest.mark.asyncio
async def test_project_config_members_and_runtime_permission(project_db):
    created = await project_service.create_project(
        ProjectCreateRequest(
            project_name="支付监管",
            description="项目制运行上下文",
            project_files={"知识库/AGENTS.md": "只使用项目内规则", "知识库/knowledge/context.md": "支付业务说明"},
            plugin_names=["ontology-tools"],
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]
    # 负责人只是元信息，创建后不会自动获得成员权限。
    assert created["has_access"] is False
    assert created["project_file_count"] == 2
    assert "current_version_no" not in created
    await project_service.replace_project_permissions(
        project_id,
        [ProjectPermissionItem(user_name="用户一")],
        user_id="u1",
        user_name="用户一",
    )

    listed = await project_service.list_authorized_projects("用户一")
    assert [item["project_id"] for item in listed] == [project_id]
    assert listed[0]["has_access"] is True
    assert listed[0]["project_file_count"] == 2
    assert "project_files" not in listed[0]

    runtime = await project_service.get_runtime_context(project_id, user_name="用户一")
    assert runtime is not None
    assert runtime.project_directory_name == "知识库"
    assert (Path(runtime.project_root) / "AGENTS.md").read_text(encoding="utf-8") == "只使用项目内规则"
    assert runtime.plugin_names == ("ontology-tools",)

    await project_service.authorize_tool_call(project_id, user_name="用户一")

    updated = await project_service.update_project(
        project_id,
        ProjectUpdateRequest(
            project_name="支付监管（增强）",
            description="更新后的项目配置",
            project_files={"知识库/AGENTS.md": "更新后的规则"},
            plugin_names=[],
        ),
        user_id="u1",
        user_name="用户一",
    )
    assert updated["project_name"] == "支付监管（增强）"
    latest_runtime = await project_service.get_runtime_context(project_id, user_name="用户一")
    assert latest_runtime is not None
    assert latest_runtime.project_directory_name == "知识库"
    assert (Path(latest_runtime.project_root) / "AGENTS.md").read_text(encoding="utf-8") == "更新后的规则"

    await project_service.replace_project_permissions(
        project_id,
        [ProjectPermissionItem(user_name="用户二")],
        user_id="u1",
        user_name="用户一",
    )
    assert await project_service.get_runtime_context(project_id, user_name="用户二") is not None
    await project_service.replace_project_permissions(project_id, [], user_id="u1", user_name="用户一")
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.get_runtime_context(project_id, user_name="用户二")


@pytest.mark.asyncio
async def test_conversation_binds_project_id(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="通用项目"),
        user_id="u1",
        user_name="用户一",
    )
    project_id = await project_service.resolve_project_for_conversation(
        project_id=created["project_id"], user_name="用户一"
    )
    result = await conversation_module.create("chat_data", user_id="u1", project_id=project_id)
    assert await conversation_module.get_project_binding(result["id"], "u1") == project_id
    assert await conversation_module.get_project_binding(result["id"], "u2") is None


@pytest.mark.asyncio
async def test_project_name_and_directory_must_be_unique(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="唯一项目"),
        user_id="u1",
        user_name="用户一",
    )
    with pytest.raises(project_service.ProjectValidationError, match="项目名已存在"):
        await project_service.create_project(
            ProjectCreateRequest(project_name="唯一项目"),
            user_id="u2",
            user_name="用户二",
        )

    other = await project_service.create_project(
        ProjectCreateRequest(project_name="另一个项目"),
        user_id="u1",
        user_name="用户一",
    )
    with pytest.raises(project_service.ProjectValidationError, match="项目名已存在"):
        await project_service.update_project(
            other["project_id"],
            ProjectUpdateRequest(project_name="唯一项目"),
            user_id="u1",
            user_name="用户一",
        )

    # 改名不搬目录：原目录继续属于该项目，新名字只是展示名
    await project_service.update_project(
        created["project_id"],
        ProjectUpdateRequest(project_name="唯一项目（新）"),
        user_id="u1",
        user_name="用户一",
    )
    assert project_dir("唯一项目").is_dir()
    assert not project_dir("唯一项目（新）").exists()
    # 名称已释放，但原目录仍被占用，创建同名项目必须失败
    with pytest.raises(project_service.ProjectValidationError, match="项目目录已存在"):
        await project_service.create_project(
            ProjectCreateRequest(project_name="唯一项目"),
            user_id="u2",
            user_name="用户二",
        )


@pytest.mark.asyncio
async def test_create_project_rejects_non_empty_existing_directory(project_db):
    orphan = project_dir("孤儿目录")
    orphan.mkdir(parents=True)
    (orphan / "AGENTS.md").write_text("旧内容", encoding="utf-8")

    with pytest.raises(project_service.ProjectValidationError, match="项目目录已存在且不为空"):
        await project_service.create_project(
            ProjectCreateRequest(project_name="孤儿项目", project_files={"孤儿目录/AGENTS.md": "新内容"}),
            user_id="u1",
            user_name="用户一",
        )

    # 拒绝发生在写文件之前，残留目录必须原样保留
    assert (orphan / "AGENTS.md").read_text(encoding="utf-8") == "旧内容"


@pytest.mark.asyncio
async def test_create_project_maps_directory_unique_conflict(project_db, monkeypatch):
    async def raise_duplicate(**_kwargs):
        raise IntegrityError(
            "INSERT INTO chat_data_project",
            {},
            Exception("Duplicate entry 'semantic' for key 'uniq_project_directory_del'"),
        )

    monkeypatch.setattr(project_service.project_dao, "create_project", raise_duplicate)
    with pytest.raises(project_service.ProjectValidationError, match="项目目录已存在: semantic"):
        await project_service.create_project(
            ProjectCreateRequest(project_name="并发目录", project_files={"semantic/AGENTS.md": "x"}),
            user_id="u1",
            user_name="用户一",
        )

    assert not project_dir("semantic").exists()


@pytest.mark.asyncio
async def test_update_project_maps_name_unique_conflict(project_db, monkeypatch):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="并发改名源"),
        user_id="u1",
        user_name="用户一",
    )

    async def raise_duplicate(**_kwargs):
        raise IntegrityError(
            "UPDATE chat_data_project",
            {},
            Exception("Duplicate entry '目标名字' for key 'uniq_project_name_del'"),
        )

    monkeypatch.setattr(project_service.project_dao, "update_project", raise_duplicate)
    with pytest.raises(project_service.ProjectValidationError, match="项目名已存在: 目标名字"):
        await project_service.update_project(
            created["project_id"],
            ProjectUpdateRequest(project_name="目标名字"),
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_project_uniqueness_is_enforced_by_database(project_db):
    dao = project_service.project_dao

    async def create(project_id: str) -> None:
        await dao.create_project(
            project_id=project_id,
            project_name="数据库唯一项目",
            project_directory="数据库唯一目录",
            description="",
            owner_user_id="u1",
            owner_user_name="用户一",
            plugin_names_json="[]",
            now=datetime.now(),
        )

    await create("db-p1")
    # 绕过应用层查重，直接验证数据库唯一约束
    with pytest.raises(IntegrityError):
        await create("db-p2")

    await dao.delete_project(project_id="db-p1", operator_id="u1", operator_name="用户一", now=datetime.now())
    # 软删行改写墓碑名后释放名称与目录，可重新创建同名项目
    await create("db-p3")
    # 第二次删除同名项目不能再撞 (name, delete_flag) 唯一键
    await dao.delete_project(project_id="db-p3", operator_id="u1", operator_name="用户一", now=datetime.now())


@pytest.mark.asyncio
async def test_admin_project_management_is_separate_from_runtime_membership(project_db):
    owner_project = await project_service.create_project(
        ProjectCreateRequest(project_name="所有者项目", project_files={"AGENTS.md": "规则"}),
        user_id="owner_user",
        user_name="项目所有者",
    )
    await project_service.create_project(
        ProjectCreateRequest(project_name="其他项目"),
        user_id="other_user",
        user_name="其他负责人",
    )

    listed = await project_service.list_projects("后台管理员")
    assert {item["project_name"] for item in listed} == {"所有者项目", "其他项目"}
    assert {item["has_access"] for item in listed} == {False}
    assert await project_service.list_authorized_projects("后台管理员") == []

    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.get_project_detail(owner_project["project_id"], user_name="后台管理员")

    detail = await project_service.get_project_detail(
        owner_project["project_id"],
        user_name="后台管理员",
        allow_non_member=True,
    )
    assert detail["has_access"] is False
    permissions = await project_service.list_project_permissions(owner_project["project_id"])
    # 创建人不会自动成为成员，需要显式授予权限。
    assert permissions == []

    updated = await project_service.update_project(
        owner_project["project_id"],
        ProjectUpdateRequest(
            project_name="后台更新项目",
            description="后台管理员维护",
            plugin_names=[],
        ),
        user_id="admin_user",
        user_name="后台管理员",
        allow_non_member=True,
    )
    assert updated["project_name"] == "后台更新项目"
    assert [item["path"] for item in updated["project_files"]] == ["AGENTS.md"]

    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.get_runtime_context(owner_project["project_id"], user_name="后台管理员")

    await project_service.replace_project_permissions(
        owner_project["project_id"],
        [ProjectPermissionItem(user_name="后台管理员")],
        user_id="admin_user",
        user_name="后台管理员",
    )
    runtime = await project_service.get_runtime_context(owner_project["project_id"], user_name="后台管理员")
    assert runtime is not None


@pytest.mark.asyncio
async def test_project_files_are_mounted_read_only_without_copying(tmp_path):
    binary = b"%PDF-1.4\nproject reference"
    project_root = tmp_path / "projects" / "project-files"
    (project_root / "references").mkdir(parents=True)
    (project_root / "AGENTS.md").write_bytes(b"rules")
    (project_root / "references" / "regulation.pdf").write_bytes(binary)
    project_context = ProjectRuntimeContext(
        project_id="p1",
        project_name="支付监管",
        owner_user_id="u1",
        project_root=str(project_root),
    )

    workspace_root = tmp_path / "user-data"
    await _mount_project_files(str(workspace_root), project_context)

    mount = prepare_project_mount(workspace_root, project_root, project_context.project_name)
    assert mount is not None and mount.is_symlink()
    assert mount == workspace_root.resolve() / "project"
    assert not (workspace_root / "project" / "AGENTS.md").is_symlink()
    assert (
        resolve_workspace_path(
            str(workspace_root),
            "/mnt/user-data/project/AGENTS.md",
        ).read_bytes()
        == b"rules"
    )
    assert (
        to_visible_path(
            str(workspace_root),
            project_root / "references" / "regulation.pdf",
        )
        == "/mnt/user-data/project/references/regulation.pdf"
    )
    with pytest.raises(ValueError, match="只允许写入"):
        resolve_workspace_path(
            str(workspace_root),
            "/mnt/user-data/project/AGENTS.md",
            writable=True,
        )


@pytest.mark.asyncio
async def test_project_mount_uses_original_directory_name(tmp_path):
    original = tmp_path / "projects" / "p1" / "支付监管资料"
    original.mkdir(parents=True)
    (original / "AGENTS.md").write_bytes(b"rules")
    project_context = ProjectRuntimeContext(
        project_id="p1",
        project_name="支付监管",
        owner_user_id="u1",
        project_root=str(original),
        project_directory_name="支付监管资料",
    )

    workspace_root = tmp_path / "user-data"
    await _mount_project_files(str(workspace_root), project_context)

    mount = workspace_root / "project"
    assert mount.is_symlink()
    current = current_project_mount(workspace_root)
    assert current is not None and current.project_name == "支付监管资料"
    assert (
        resolve_workspace_path(
            str(workspace_root),
            "/mnt/user-data/project/AGENTS.md",
        ).read_bytes()
        == b"rules"
    )


@pytest.mark.asyncio
async def test_project_mount_retries_transient_failure(tmp_path, monkeypatch):
    source = tmp_path / "projects" / "retry-project"
    source.mkdir(parents=True)
    project_context = ProjectRuntimeContext(
        project_id="p1",
        project_name="重试项目",
        owner_user_id="u1",
        project_root=str(source),
    )
    workspace_root = tmp_path / "user-data"
    calls = {"count": 0}
    real_prepare = prepare_project_mount

    def flaky_prepare(workspace_root_arg, source_root_arg, project_name_arg):
        calls["count"] += 1
        if calls["count"] == 1:
            raise OSError("transient filesystem error")
        return real_prepare(workspace_root_arg, source_root_arg, project_name_arg)

    monkeypatch.setattr(
        "apps.agent_app.agent_service.conversation.agent_run_support.prepare_project_mount",
        flaky_prepare,
    )

    await _mount_project_files(str(workspace_root), project_context)

    assert calls["count"] == 2
    assert (workspace_root / "project").is_symlink()


def test_project_directory_from_bundle_sanitizes_colon_for_sandbox_mount():
    """来源目录名含冒号时规范为安全目录名，避免 Docker 挂载路径非法。"""
    bundle = ProjectAssetBundle(directory_name="mysql-62.234.152.217:3307-fxcjg_ai")

    assert project_service._project_directory_from_bundle(bundle) == "mysql-62.234.152.217_3307-fxcjg_ai"


def test_validate_project_directory_name_rejects_colon():
    """冒号是 Docker bind 语法分隔符，项目目录名必须拒绝。"""
    with pytest.raises(ValueError, match="冒号"):
        validate_project_directory_name("mysql-62.234.152.217:3307-fxcjg_ai")


def test_build_project_runtime_context_uses_project_directory(tmp_path, monkeypatch):
    root = tmp_path / "projects" / "ontology"
    monkeypatch.setattr(project_service, "project_dir", lambda _name: root)
    project = SimpleNamespace(
        project_id="p1",
        project_name="支付监管",
        project_directory="ontology",
        owner_user_id="u1",
        plugin_names_json="[]",
        bindings_json='{"source_key": "src_1"}',
    )

    context = project_service.build_project_runtime_context(project)

    assert context.project_root == str(root)
    assert context.project_directory_name == "ontology"
    assert context.bindings == {"source_key": "src_1"}


def test_build_project_runtime_context_treats_empty_bindings_as_directory_project(tmp_path, monkeypatch):
    """加列迁移留下的历史行是空串而非 ``{}``，解析时必须容错成空映射。"""
    root = tmp_path / "projects" / "ontology"
    monkeypatch.setattr(project_service, "project_dir", lambda _name: root)
    project = SimpleNamespace(
        project_id="p1",
        project_name="支付监管",
        project_directory="ontology",
        owner_user_id="u1",
        plugin_names_json="[]",
        bindings_json="",
    )

    context = project_service.build_project_runtime_context(project)

    assert context.bindings == {}


@pytest.mark.asyncio
async def test_create_project_rejects_uploaded_directory_with_colon(project_db):
    """上传目录名含冒号时返回项目校验错误，不因非法挂载目录名冒泡为未知错误。"""
    with pytest.raises(project_service.ProjectValidationError, match="冒号"):
        await project_service.create_project(
            ProjectCreateRequest(project_name="冒号目录项目", project_files={"bad:dir/AGENTS.md": "rules"}),
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_create_project_mounts_uploaded_directory(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="本体项目",
            project_files={"ontology/AGENTS.md": "rules"},
        ),
        user_id="u1",
        user_name="用户一",
    )

    runtime = await project_service.get_runtime_context(created["project_id"], user_name="用户一")
    assert runtime is not None
    assert created["project_directory"] == "ontology"
    assert runtime.project_directory_name == "ontology"
    assert Path(runtime.project_root) == project_dir("ontology")


@pytest.mark.asyncio
async def test_create_project_rejects_files_outside_single_uploaded_directory(project_db):
    with pytest.raises(project_service.ProjectValidationError, match="同一个一级目录"):
        await project_service.create_project(
            ProjectCreateRequest(
                project_name="混放项目",
                project_files={"AGENTS.md": "rules", "ontology/a.md": "a"},
            ),
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_write_project_file_establishes_uploaded_directory(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="增量上传项目"),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    written = await project_service.write_project_file(
        project_id,
        file_path="ontology/AGENTS.md",
        content="rules",
        user_id="u1",
        user_name="用户一",
    )
    runtime = await project_service.get_runtime_context(project_id, user_name="用户一")
    assert runtime is not None
    assert runtime.project_directory_name == "ontology"
    assert Path(runtime.project_root) == project_dir("ontology")
    assert written["path"] == "AGENTS.md"
    assert (project_dir("ontology") / "AGENTS.md").read_text(encoding="utf-8") == "rules"

    await project_service.write_project_file(
        project_id,
        file_path="AGENTS.md",
        content="root rules",
        user_id="u1",
        user_name="用户一",
    )
    assert (project_dir("ontology") / "AGENTS.md").read_text(encoding="utf-8") == "root rules"


@pytest.mark.asyncio
async def test_update_project_establishes_uploaded_directory(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="更新导入项目"),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    with pytest.raises(project_service.ProjectValidationError, match="同一个一级目录"):
        await project_service.update_project(
            project_id,
            ProjectUpdateRequest(
                project_name="更新导入项目",
                project_files={"AGENTS.md": "root", "ontology/AGENTS.md": "rules"},
            ),
            user_id="u1",
            user_name="用户一",
        )

    updated = await project_service.update_project(
        project_id,
        ProjectUpdateRequest(
            project_name="更新导入项目",
            project_files={"ontology/AGENTS.md": "rules"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    assert updated["project_directory"] == "ontology"
    assert (project_dir("ontology") / "AGENTS.md").read_text(encoding="utf-8") == "rules"
    runtime = await project_service.get_runtime_context(project_id, user_name="用户一")
    assert runtime is not None
    assert runtime.project_directory_name == "ontology"


@pytest.mark.asyncio
async def test_write_project_file_rejects_legacy_project_without_directory(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="旧数据项目", project_files={"AGENTS.md": "old"}),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]
    await project_service.project_dao.update_project_directory(
        project_id=project_id,
        project_directory="",
        operator_id="system",
        operator_name="system",
        now=datetime.now(),
    )

    # 旧数据必须先跑目录迁移；不再回退 projects/<project_id>
    with pytest.raises(project_service.ProjectValidationError, match="项目目录未初始化"):
        await project_service.write_project_file(
            project_id,
            file_path="new.md",
            content="new",
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_establish_project_directory_refuses_non_empty_root(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="非空项目", project_files={"AGENTS.md": "old"}),
        user_id="u1",
        user_name="用户一",
    )
    project = await project_service.project_dao.get_project(created["project_id"])
    assert project is not None

    with pytest.raises(project_service.ProjectValidationError, match="项目目录已有内容"):
        await project_service._establish_project_directory(
            project,
            "ontology",
            user_id="u1",
            user_name="用户一",
        )

    assert (project_dir(created["project_name"]) / "AGENTS.md").read_text(encoding="utf-8") == "old"


def test_project_mount_replaces_fixed_name_and_removes_renamed_link(tmp_path):
    project_root = tmp_path / "projects" / "p1"
    project_root.mkdir(parents=True)
    workspace_root = tmp_path / "user-data"
    fixed = workspace_root / "project"
    workspace_root.mkdir(parents=True)
    fixed.symlink_to(project_root, target_is_directory=True)
    legacy_system = workspace_root / "workspace" / ".system"
    legacy_system.mkdir(parents=True)
    (legacy_system / "旧项目名").symlink_to(project_root, target_is_directory=True)

    mount = prepare_project_mount(workspace_root, project_root, "支付监管")

    assert mount == workspace_root.resolve() / "project"
    assert mount.is_symlink()
    assert not (legacy_system / "旧项目名").exists()

    renamed = prepare_project_mount(workspace_root, project_root, "非现场管理项目")

    assert renamed == workspace_root.resolve() / "project"
    assert renamed.is_symlink()


@pytest.mark.parametrize("project_name", ["tool-result", ".hidden", "支付/监管"])
def test_project_name_must_be_one_safe_system_directory_segment(project_name):
    with pytest.raises(project_service.ProjectValidationError):
        project_service._normalize_project_payload({"project_name": project_name})


def test_project_name_semantic_is_not_reserved():
    assert project_service._normalize_project_payload({"project_name": "semantic"})["project_name"] == "semantic"


@pytest.mark.asyncio
async def test_binary_project_file_is_saved_to_file_root_and_round_trips(project_db):
    binary = b"%PDF-1.4\nproject reference"
    encoded = project_service.PROJECT_FILE_BINARY_PREFIX + base64.b64encode(binary).decode("ascii")
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="二进制文件项目",
            project_files={"references/regulation.pdf": encoded},
        ),
        user_id="u1",
        user_name="用户一",
    )

    stored = project_dir("references") / "regulation.pdf"
    assert stored.read_bytes() == binary

    detail = await project_service.get_project_detail(created["project_id"], user_name="用户一")
    # 详情只返回清单，不再内联正文
    assert detail["project_files"] == [
        {
            "path": "regulation.pdf",
            "size": len(binary),
            "update_time": detail["project_files"][0]["update_time"],
        }
    ]
    assert detail["project_file_count"] == 1

    content = await project_service.read_project_file_content(
        created["project_id"],
        file_path="regulation.pdf",
        user_name="用户一",
    )
    assert content["content"] == encoded
    assert content["size"] == len(binary)


@pytest.mark.asyncio
async def test_single_file_write_and_delete_only_touch_that_file(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="单文件读写项目",
            project_files={"notes/AGENTS.md": "规则", "notes/a.md": "A"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    written = await project_service.write_project_file(
        project_id,
        file_path="notes/b.md",
        content="B 正文",
        user_id="u1",
        user_name="用户一",
    )
    assert written["path"] == "b.md"
    assert written["size"] == len("B 正文".encode())

    files = {item["path"] for item in await project_service.list_project_files(project_id, user_name="用户一")}
    assert files == {"AGENTS.md", "a.md", "b.md"}

    await project_service.delete_project_file(project_id, file_path="a.md", user_name="用户一")
    files_after_delete = {
        item["path"] for item in await project_service.list_project_files(project_id, user_name="用户一")
    }
    assert files_after_delete == {"AGENTS.md", "b.md"}

    # 删除文件不影响项目根目录本身
    await project_service.delete_project_file(project_id, file_path="b.md", user_name="用户一")
    assert project_dir("notes").is_dir()
    assert (project_dir("notes") / "AGENTS.md").read_text(encoding="utf-8") == "规则"


@pytest.mark.asyncio
async def test_project_directory_crud_and_node_move(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="目录管理",
            project_files={"docs/sub/a.md": "A", "docs/root.md": "root"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    empty_directory = await project_service.create_project_directory(
        project_id,
        directory_path="sub/empty/templates",
        user_name="用户一",
    )
    assert empty_directory == {"path": "sub/empty/templates"}
    assert [
        item["path"] for item in await project_service.list_project_directories(project_id, user_name="用户一")
    ] == [
        "sub",
        "sub/empty",
        "sub/empty/templates",
    ]

    moved_file = await project_service.move_project_node(
        project_id,
        source_path="root.md",
        target_path="root-moved.md",
        user_name="用户一",
    )
    assert moved_file["node_type"] == "file"

    renamed_directory = await project_service.move_project_node(
        project_id,
        source_path="sub",
        target_path="knowledge",
        user_name="用户一",
    )
    assert renamed_directory["node_type"] == "dir"
    assert {item["path"] for item in await project_service.list_project_files(project_id, user_name="用户一")} == {
        "knowledge/a.md",
        "root-moved.md",
    }
    assert [
        item["path"] for item in await project_service.list_project_directories(project_id, user_name="用户一")
    ] == [
        "knowledge",
        "knowledge/empty",
        "knowledge/empty/templates",
    ]

    await project_service.create_project_directory(
        project_id,
        directory_path="archive",
        user_name="用户一",
    )
    await project_service.move_project_node(
        project_id,
        source_path="knowledge",
        target_path="archive/knowledge",
        user_name="用户一",
    )
    await project_service.delete_project_directory(
        project_id,
        directory_path="archive",
        user_name="用户一",
    )
    await project_service.delete_project_file(
        project_id,
        file_path="root-moved.md",
        user_name="用户一",
    )
    assert await project_service.list_project_files(project_id, user_name="用户一") == []
    assert await project_service.list_project_directories(project_id, user_name="用户一") == []


@pytest.mark.asyncio
async def test_project_directory_move_rejects_invalid_targets(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="目录校验"),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]
    await project_service.create_project_directory(project_id, directory_path="sub", user_name="用户一")

    with pytest.raises(project_service.ProjectValidationError, match="自身内部"):
        await project_service.move_project_node(
            project_id,
            source_path="sub",
            target_path="sub/deep",
            user_name="用户一",
        )

    await project_service.write_project_file(
        project_id, file_path="sub/a.md", content="A", user_id="u1", user_name="用户一"
    )
    await project_service.write_project_file(
        project_id, file_path="a.md", content="existing", user_id="u1", user_name="用户一"
    )
    with pytest.raises(project_service.ProjectValidationError, match="目标路径已存在"):
        await project_service.move_project_node(
            project_id,
            source_path="sub/a.md",
            target_path="a.md",
            user_name="用户一",
        )
    with pytest.raises(project_service.ProjectValidationError, match="不支持的项目文件类型"):
        await project_service.move_project_node(
            project_id,
            source_path="a.md",
            target_path="a.exe",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_project_directory_mutations_require_membership(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="目录权限"),
        user_id="owner",
        user_name="项目所有者",
    )
    project_id = created["project_id"]
    await project_service.replace_project_permissions(
        project_id,
        [ProjectPermissionItem(user_name="普通成员")],
        user_id="owner",
        user_name="项目所有者",
    )

    await project_service.create_project_directory(project_id, directory_path="member-dir", user_name="普通成员")
    await project_service.move_project_node(
        project_id,
        source_path="member-dir",
        target_path="moved-dir",
        user_name="普通成员",
    )
    await project_service.delete_project_directory(project_id, directory_path="moved-dir", user_name="普通成员")

    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.create_project_directory(project_id, directory_path="blocked", user_name="外部用户")

    assert (
        await project_service.create_project_directory(
            project_id,
            directory_path="admin-dir",
            user_name="外部用户",
            allow_non_member=True,
        )
    ) == {"path": "admin-dir"}


@pytest.mark.asyncio
async def test_update_project_without_project_files_keeps_existing_files(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="只改元信息", project_files={"AGENTS.md": "规则"}),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    updated = await project_service.update_project(
        project_id,
        ProjectUpdateRequest(project_name="只改元信息（新）"),
        user_id="u1",
        user_name="用户一",
    )

    assert updated["project_name"] == "只改元信息（新）"
    assert [item["path"] for item in updated["project_files"]] == ["AGENTS.md"]
    assert (project_dir(created["project_name"]) / "AGENTS.md").read_text(encoding="utf-8") == "规则"


@pytest.mark.asyncio
async def test_single_file_write_rejects_oversized_project(project_db, monkeypatch):
    monkeypatch.setattr(project_service, "PROJECT_FILES_MAX_BYTES", 10)
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="总量上限"),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    await project_service.write_project_file(
        project_id, file_path="a.txt", content="123456", user_id="u1", user_name="用户一"
    )
    with pytest.raises(project_service.ProjectValidationError, match="总大小"):
        await project_service.write_project_file(
            project_id, file_path="b.txt", content="123456", user_id="u1", user_name="用户一"
        )

    # 覆盖同一个文件时按「减旧加新」计算，不重复计入旧体积
    await project_service.write_project_file(
        project_id, file_path="a.txt", content="12345", user_id="u1", user_name="用户一"
    )


@pytest.mark.asyncio
async def test_single_file_write_serializes_concurrent_writers(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="并发写"),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    await asyncio.gather(
        *(
            project_service.write_project_file(
                project_id,
                file_path=f"f{index}.txt",
                content=str(index),
                user_id="u1",
                user_name="用户一",
            )
            for index in range(5)
        )
    )

    files = {item["path"] for item in await project_service.list_project_files(project_id, user_name="用户一")}
    assert files == {f"f{index}.txt" for index in range(5)}


@pytest.mark.asyncio
async def test_project_office_preview_resolves_file_for_renderer(project_db):
    encoded = project_service.PROJECT_FILE_BINARY_PREFIX + base64.b64encode(b"docx-content").decode("ascii")
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="Office 文件项目",
            project_files={"references/report.docx": encoded},
        ),
        user_id="u1",
        user_name="用户一",
    )

    target = await project_service.resolve_project_office_preview_file(
        created["project_id"],
        file_path="report.docx",
        user_name="用户一",
    )

    assert target == project_dir("references") / "report.docx"


@pytest.mark.asyncio
async def test_project_office_preview_rejects_non_office_file(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="文本文件项目", project_files={"AGENTS.md": "规则"}),
        user_id="u1",
        user_name="用户一",
    )

    with pytest.raises(project_service.ProjectValidationError, match="仅支持预览 Office 文件"):
        await project_service.resolve_project_office_preview_file(
            created["project_id"],
            file_path="AGENTS.md",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_project_file_access_follows_membership(project_db):
    encoded = project_service.PROJECT_FILE_BINARY_PREFIX + base64.b64encode(b"docx-content").decode("ascii")
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="权限项目",
            project_files={"references/AGENTS.md": "规则", "references/report.docx": encoded},
        ),
        user_id="owner",
        user_name="项目所有者",
    )
    project_id = created["project_id"]
    await project_service.replace_project_permissions(
        project_id,
        [ProjectPermissionItem(user_name="项目所有者"), ProjectPermissionItem(user_name="普通成员")],
        user_id="owner",
        user_name="项目所有者",
    )

    for user_id, user_name in (("owner", "项目所有者"), ("permission", "普通成员")):
        assert len(await project_service.list_project_files(project_id, user_name=user_name)) == 2
        assert (
            await project_service.read_project_file_content(
                project_id,
                file_path="AGENTS.md",
                user_name=user_name,
            )
        )["content"] == "规则"
        assert await project_service.resolve_project_office_preview_file(
            project_id,
            file_path="report.docx",
            user_name=user_name,
        )
        written = await project_service.write_project_file(
            project_id,
            file_path=f"notes/{user_id}.md",
            content=user_id,
            user_id=user_id,
            user_name=user_name,
        )
        assert written["path"] == f"notes/{user_id}.md"
        await project_service.delete_project_file(
            project_id,
            file_path=f"notes/{user_id}.md",
            user_name=user_name,
        )

    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.list_project_files(project_id, user_name="外部用户")
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.read_project_file_content(
            project_id,
            file_path="AGENTS.md",
            user_name="外部用户",
        )
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.resolve_project_office_preview_file(
            project_id,
            file_path="report.docx",
            user_name="外部用户",
        )
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.write_project_file(
            project_id,
            file_path="notes/outsider.md",
            content="outsider",
            user_id="outsider",
            user_name="外部用户",
        )

    assert len(await project_service.list_project_files(project_id, user_name="外部用户", allow_non_member=True)) == 2
    assert (
        await project_service.read_project_file_content(
            project_id,
            file_path="AGENTS.md",
            user_name="外部用户",
            allow_non_member=True,
        )
    )["content"] == "规则"
    assert await project_service.resolve_project_office_preview_file(
        project_id,
        file_path="report.docx",
        user_name="外部用户",
        allow_non_member=True,
    )
    written = await project_service.write_project_file(
        project_id,
        file_path="notes/admin.md",
        content="admin",
        user_id="outsider",
        user_name="外部用户",
        allow_non_member=True,
    )
    assert written["path"] == "notes/admin.md"
    await project_service.delete_project_file(
        project_id,
        file_path="notes/admin.md",
        user_name="外部用户",
        allow_non_member=True,
    )


@pytest.mark.asyncio
async def test_project_file_rename_works_at_count_limit(project_db, monkeypatch):
    monkeypatch.setattr(project_service, "PROJECT_FILE_MAX_COUNT", 2)
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="数量上限改名",
            project_files={"a.md": "A", "b.md": "B"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    renamed = await project_service.write_project_file(
        project_id,
        file_path="c.md",
        content="C",
        original_path="a.md",
        user_id="u1",
        user_name="用户一",
    )
    assert renamed["path"] == "c.md"
    assert {item["path"] for item in await project_service.list_project_files(project_id, user_name="用户一")} == {
        "b.md",
        "c.md",
    }
    with pytest.raises(project_service.ProjectValidationError, match="最多"):
        await project_service.write_project_file(
            project_id,
            file_path="d.md",
            content="D",
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_project_file_rename_works_at_size_limit(project_db, monkeypatch):
    monkeypatch.setattr(project_service, "PROJECT_FILES_MAX_BYTES", 10)
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="大小上限改名",
            project_files={"a.md": "12345", "b.md": "12345"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    await project_service.write_project_file(
        project_id,
        file_path="c.md",
        content="12345",
        original_path="a.md",
        user_id="u1",
        user_name="用户一",
    )
    with pytest.raises(project_service.ProjectValidationError, match="总大小"):
        await project_service.write_project_file(
            project_id,
            file_path="d.md",
            content="1",
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_project_file_write_rejects_missing_rename_source(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="改名源校验"),
        user_id="u1",
        user_name="用户一",
    )

    with pytest.raises(project_service.ProjectValidationError, match="项目文件不存在"):
        await project_service.write_project_file(
            created["project_id"],
            file_path="new.md",
            content="new",
            original_path="missing.md",
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_update_project_rejects_rename_source_reused_by_another_change(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="改名冲突",
            project_files={"a.md": "A", "b.md": "B"},
        ),
        user_id="u1",
        user_name="用户一",
    )

    with pytest.raises(project_service.ProjectValidationError, match="改名源"):
        await project_service.update_project(
            created["project_id"],
            ProjectUpdateRequest(
                project_name="不应保存",
                file_changes=[
                    {"path": "b.md", "content": "A2", "original_path": "a.md"},
                    {"path": "a.md", "content": "A3"},
                ],
            ),
            user_id="u1",
            user_name="用户一",
        )

    detail = await project_service.get_project_detail(created["project_id"], user_name="用户一")
    assert detail["project_name"] == "改名冲突"
    assert [item["path"] for item in detail["project_files"]] == ["a.md", "b.md"]


@pytest.mark.asyncio
async def test_update_project_atomically_persists_metadata_and_file_changes(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="原子保存",
            project_files={"AGENTS.md": "old", "remove.md": "remove"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    updated = await project_service.update_project(
        project_id,
        ProjectUpdateRequest(
            project_name="原子保存（新）",
            file_changes=[
                {
                    "path": "rules.md",
                    "content": "new",
                    "original_path": "AGENTS.md",
                }
            ],
            delete_paths=["remove.md"],
        ),
        user_id="u1",
        user_name="用户一",
    )

    assert updated["project_name"] == "原子保存（新）"
    assert {item["path"] for item in updated["project_files"]} == {"rules.md"}
    assert (project_dir(created["project_name"]) / "rules.md").read_text(encoding="utf-8") == "new"
    assert not (project_dir(created["project_name"]) / "AGENTS.md").exists()
    assert not (project_dir(created["project_name"]) / "remove.md").exists()


@pytest.mark.asyncio
async def test_update_project_rolls_back_files_when_metadata_save_fails(project_db, monkeypatch):
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="回滚项目",
            project_files={"AGENTS.md": "old"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]

    async def fail_update(**_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(project_service.project_dao, "update_project", fail_update)

    with pytest.raises(RuntimeError, match="db down"):
        await project_service.update_project(
            project_id,
            ProjectUpdateRequest(
                project_name="不应保存",
                file_changes=[{"path": "new.md", "content": "new"}],
            ),
            user_id="u1",
            user_name="用户一",
        )

    detail = await project_service.get_project_detail(project_id, user_name="用户一")
    assert detail["project_name"] == "回滚项目"
    assert [item["path"] for item in detail["project_files"]] == ["AGENTS.md"]
    assert (project_dir(created["project_name"]) / "AGENTS.md").read_text(encoding="utf-8") == "old"
    assert not (project_dir(created["project_name"]) / "new.md").exists()


@pytest.mark.asyncio
async def test_project_write_lock_fails_closed_when_redis_lease_is_unavailable(project_db, monkeypatch):
    @asynccontextmanager
    async def unavailable(_key):
        yield False

    monkeypatch.setattr(project_service, "redis_lease_enabled", lambda: True)
    monkeypatch.setattr(project_service, "redis_lease", unavailable)

    with pytest.raises(project_service.ProjectFileConflictError):
        async with project_service._project_write_lock("p1"):
            pass


@pytest.mark.asyncio
async def test_delete_project_soft_deletes_metadata_and_removes_files(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="待删除项目",
            project_files={"AGENTS.md": "规则"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]
    project_root = project_dir(created["project_name"])
    assert project_root.is_dir()

    await project_service.delete_project(project_id, user_id="u1", user_name="用户一")

    assert not project_root.exists()
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.get_project_detail(project_id, user_name="用户一")
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.list_project_permissions(project_id)
    # 已删除 ID 仍能被识别为项目，避免定时任务把它误判成旧数据源组后继续执行。
    assert await project_service.is_known_project_id(project_id) is True
    assert await project_service.is_known_project_id("not-a-project") is False


@pytest.mark.asyncio
async def test_export_project_zip_keeps_full_directory_structure(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="导出项目",
            project_files={"docs/guide.md": "指南", "docs/sub/data.csv": "a,b\n1,2"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]
    await project_service.create_project_directory(project_id, directory_path="empty", user_name="用户一")

    data, filename = await project_service.export_project_zip(project_id, user_name="用户一")

    # 包名取物理目录名（docs），而不是展示名（导出项目）
    assert filename == "docs.zip"
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())
        assert {"sub/", "guide.md", "sub/data.csv", "empty/"} <= names
        assert archive.read("sub/data.csv").decode("utf-8") == "a,b\n1,2"


@pytest.mark.asyncio
async def test_project_files_ignore_macos_metadata(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(
            project_name="系统文件过滤",
            project_files={"notes/AGENTS.md": "规则", "notes/a.md": "A"},
        ),
        user_id="u1",
        user_name="用户一",
    )
    project_id = created["project_id"]
    root = project_dir("notes")
    (root / ".DS_Store").write_bytes(b"\x00\x01")
    (root / "._AGENTS.md").write_bytes(b"\x00\x01")
    (root / "sub").mkdir()
    (root / "sub" / ".DS_Store").write_bytes(b"\x00\x02")

    files = {item["path"] for item in await project_service.list_project_files(project_id, user_name="用户一")}
    assert files == {"AGENTS.md", "a.md"}

    detail = await project_service.get_project_detail(project_id, user_name="用户一")
    assert detail["project_file_count"] == 2

    data, _ = await project_service.export_project_zip(project_id, user_name="用户一")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())
    assert ".DS_Store" not in names
    assert "._AGENTS.md" not in names
    assert "sub/.DS_Store" not in names
    assert {"AGENTS.md", "a.md"} <= names


@pytest.mark.asyncio
async def test_export_project_zip_requires_membership(project_db):
    created = await _create_and_grant(
        ProjectCreateRequest(project_name="权限项目", project_files={"a.md": "A"}),
        user_id="u1",
        user_name="用户一",
    )

    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.export_project_zip(created["project_id"], user_name="stranger")


def test_safe_project_export_name_replaces_illegal_characters():
    assert project_service._safe_project_export_name('a/b:c*?"<>|') == "a_b_c_"
    assert project_service._safe_project_export_name("  ") == "project"
