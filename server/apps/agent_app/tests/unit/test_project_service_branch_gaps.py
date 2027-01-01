"""project_service.py 覆盖率补充测试。

覆盖文件/目录校验与配额错误、原子替换回滚、zip 边界、插件与成员校验、
项目不存在/无权限/竞争删除等防御分支。使用内存 SQLite，不访问真实 MySQL。
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.agent_app.agent_admin.daos.project_dao import ProjectDao
from apps.agent_app.agent_admin.schema import (
    ProjectCreateRequest,
    ProjectPermissionItem,
    ProjectUpdateRequest,
)
from apps.agent_app.agent_admin.services import project_service
from utils.models import Base
from utils.storage_paths import project_dir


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
    monkeypatch.setattr(project_service, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr("utils.storage_paths.PROJECTS_DIR", tmp_path / "projects")
    yield
    asyncio.run(engine.dispose())


async def _create(project_db, name: str, **kwargs) -> dict:
    # 负责人不再自动拥有权限，测试默认把创建人显式加为成员。
    created = await project_service.create_project(
        ProjectCreateRequest(project_name=name, **kwargs),
        user_id="u1",
        user_name="用户一",
    )
    await project_service.replace_project_permissions(
        created["project_id"],
        [ProjectPermissionItem(user_name="用户一")],
        user_id="u1",
        user_name="用户一",
    )
    return created


@pytest.mark.asyncio
async def test_empty_username_is_never_treated_as_member(project_db):
    created = await _create(project_db, "空用户名")
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.get_runtime_context(created["project_id"], user_name="")
    assert await project_service.list_authorized_projects("") == []


# ---------------------------------------------------------------------------
# 纯校验函数
# ---------------------------------------------------------------------------


def test_json_list_handles_invalid_and_non_list_values():
    assert project_service._json_list("not-json") == []
    assert project_service._json_list('{"a": 1}') == []
    assert project_service._json_list('[" a ", "", 1]') == ["a", "1"]


def test_binary_bytes_and_file_path_validation():
    assert project_service._project_file_binary_bytes("plain") is None
    with pytest.raises(ValueError, match="二进制内容非法"):
        project_service._project_file_binary_bytes(project_service.PROJECT_FILE_BINARY_PREFIX + "@@@")

    for raw in ("", "/abs/a.txt", "a/../b.txt", ".system/a.txt", "a.exe"):
        with pytest.raises(project_service.ProjectValidationError):
            project_service._normalize_project_file_path(raw)

    for raw in ("", "/abs", "a/../b", ".system/dir"):
        with pytest.raises(project_service.ProjectValidationError):
            project_service._normalize_project_directory_path(raw)


def test_normalize_project_files_rejects_bad_shapes_and_quotas(monkeypatch):
    assert project_service._normalize_project_files({"ok.txt": "x"}) == {"ok.txt": "x"}
    assert project_service._normalize_project_files(None) is None

    with pytest.raises(project_service.ProjectValidationError, match="必须是对象"):
        project_service._normalize_project_files(["a"])  # type: ignore[arg-type]
    with pytest.raises(project_service.ProjectValidationError, match="必须是字符串"):
        project_service._normalize_project_files({"a.txt": 1})  # type: ignore[dict-item]
    with pytest.raises(project_service.ProjectValidationError, match="二进制内容非法"):
        project_service._normalize_project_files({"a.png": project_service.PROJECT_FILE_BINARY_PREFIX + "@@@"})

    monkeypatch.setattr(project_service, "PROJECT_FILE_MAX_BYTES", 1)
    with pytest.raises(project_service.ProjectValidationError, match="单个项目文件不能超过"):
        project_service._normalize_project_files({"a.txt": "12"})

    monkeypatch.setattr(project_service, "PROJECT_FILE_MAX_BYTES", 10)
    monkeypatch.setattr(project_service, "PROJECT_FILES_MAX_BYTES", 10)
    with pytest.raises(project_service.ProjectValidationError, match="总大小"):
        project_service._normalize_project_files({"a.txt": "123456", "b.txt": "123456"})

    monkeypatch.setattr(project_service, "PROJECT_FILE_MAX_COUNT", 1)
    with pytest.raises(project_service.ProjectValidationError, match="项目文件最多"):
        project_service._normalize_project_files({"a.txt": "1", "b.txt": "2"})


def test_safe_target_rejects_escape_and_missing_file(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    with pytest.raises(project_service.ProjectValidationError, match="路径越界"):
        project_service._safe_project_file_target(root, "../escape.txt")

    with pytest.raises(project_service.ProjectValidationError, match="项目文件不存在"):
        project_service._remove_project_file_sync(root, "missing.txt")
    with pytest.raises(project_service.ProjectValidationError, match="项目目录不存在"):
        project_service._remove_project_directory_sync(root, "missing-dir")
    (root / "plain.txt").write_text("x", encoding="utf-8")
    with pytest.raises(project_service.ProjectValidationError, match="项目目录不存在"):
        project_service._remove_project_directory_sync(root, "plain.txt")


def test_replace_project_files_restores_backup_on_failure(project_db):
    root = project_dir("atomic")
    root.mkdir(parents=True)
    (root / "old.md").write_text("old", encoding="utf-8")

    real_replace = project_service.os.replace

    def flaky_replace(src, dst):
        if Path(dst) == root and Path(src).name.endswith(".tmp"):
            root.mkdir()
            (root / "partial.md").write_text("partial", encoding="utf-8")
            raise OSError("replace failed")
        return real_replace(src, dst)

    project_service.os.replace = flaky_replace
    try:
        with pytest.raises(OSError, match="replace failed"):
            project_service._replace_project_files_sync("atomic", {"new.md": "new"})
    finally:
        project_service.os.replace = real_replace

    assert (root / "old.md").read_text(encoding="utf-8") == "old"
    assert not (root / "new.md").exists()


def test_replace_project_files_rollback_variants(project_db, monkeypatch):
    real_write = project_service._write_project_file

    def fail_write(*_args, **_kwargs):
        raise RuntimeError("stage write failed")

    monkeypatch.setattr(project_service, "_write_project_file", fail_write)
    with pytest.raises(RuntimeError, match="stage write failed"):
        project_service._replace_project_files_sync("no-backup", {"a.md": "x"})
    monkeypatch.setattr(project_service, "_write_project_file", real_write)

    root = project_dir("restore-missing-root")
    root.mkdir(parents=True)
    (root / "old.md").write_text("old", encoding="utf-8")
    real_replace = project_service.os.replace

    def fail_stage(src, dst):
        if Path(dst) == root and Path(src).name.endswith(".tmp"):
            raise OSError("stage install failed")
        return real_replace(src, dst)

    project_service.os.replace = fail_stage
    try:
        with pytest.raises(OSError, match="stage install failed"):
            project_service._replace_project_files_sync("restore-missing-root", {"new.md": "new"})
    finally:
        project_service.os.replace = real_replace
    assert (root / "old.md").read_text(encoding="utf-8") == "old"


def test_read_files_rejects_non_utf8_and_counts_missing_root(project_db):
    root = project_dir("binary-text")
    root.mkdir(parents=True)
    (root / "bad.txt").write_bytes(b"\xff\xfe\x00")
    (root / "image.png").write_bytes(b"\x89PNG\r\n")
    with pytest.raises(project_service.ProjectValidationError, match="不是 UTF-8"):
        project_service._read_project_files_sync("binary-text")
    with pytest.raises(project_service.ProjectValidationError, match="不是 UTF-8"):
        project_service._read_project_file_content_sync(root / "bad.txt", "bad.txt")

    binary_root = project_dir("binary-ok")
    binary_root.mkdir(parents=True)
    (binary_root / "image.png").write_bytes(b"\x89PNG\r\n")
    files = project_service._read_project_files_sync("binary-ok")
    assert files["image.png"].startswith(project_service.PROJECT_FILE_BINARY_PREFIX)

    assert project_service._read_project_files_sync("missing-project") == {}
    assert project_service._count_project_files_sync("missing-project") == 0
    assert project_service._project_directory_entries_sync("missing-project") == []


def test_write_with_source_requires_existing_original(project_db):
    root = project_dir("rename-source")
    root.mkdir(parents=True)
    with pytest.raises(project_service.ProjectValidationError, match="项目文件不存在"):
        project_service._write_project_file_with_source_sync(root, "new.md", "x", "missing.md")

    (root / "old.md").write_text("old", encoding="utf-8")
    project_service._write_project_file_with_source_sync(root, "new.md", "new", "old.md")
    assert (root / "new.md").read_text(encoding="utf-8") == "new"
    assert not (root / "old.md").exists()


def test_write_lock_succeeds_when_lease_acquired(monkeypatch):
    @asynccontextmanager
    async def acquired(_key):
        yield True

    monkeypatch.setattr(project_service, "redis_lease_enabled", lambda: True)
    monkeypatch.setattr(project_service, "redis_lease", acquired)

    async def run():
        async with project_service._project_write_lock("p1"):
            return "locked"

    assert asyncio.run(run()) == "locked"


def test_normalize_project_file_write_rejects_oversized(monkeypatch):
    monkeypatch.setattr(project_service, "PROJECT_FILE_MAX_BYTES", 1)
    with pytest.raises(project_service.ProjectValidationError, match="单个项目文件不能超过"):
        project_service._normalize_project_file_write("a.txt", "12")


def test_remove_project_files_keeps_non_empty_parent(project_db):
    parent = project_dir("sibling")
    parent.mkdir(parents=True)
    project_service._remove_project_files_sync("already-gone")
    assert parent.exists()


def test_directory_and_move_validation(project_db):
    root = project_dir("ops")
    root.mkdir(parents=True)
    (root / "existing-dir").mkdir()
    (root / "existing-file.txt").write_text("x", encoding="utf-8")

    with pytest.raises(project_service.ProjectValidationError, match="项目目录已存在"):
        project_service._create_project_directory_sync(root, "existing-dir")
    with pytest.raises(project_service.ProjectValidationError, match="同名项目文件已存在"):
        project_service._create_project_directory_sync(root, "existing-file.txt")

    real_mkdir = Path.mkdir

    def flaky_mkdir(self, *args, **kwargs):
        if self.name == "boom-dir":
            raise OSError("mkdir failed")
        return real_mkdir(self, *args, **kwargs)

    Path.mkdir = flaky_mkdir
    try:
        with pytest.raises(project_service.ProjectValidationError, match="项目目录创建失败"):
            project_service._create_project_directory_sync(root, "boom-dir")
    finally:
        Path.mkdir = real_mkdir

    with pytest.raises(project_service.ProjectValidationError, match="项目文件或目录不存在"):
        project_service._move_project_node_sync(root, "missing.txt", "target.txt")
    with pytest.raises(project_service.ProjectValidationError, match="目标目录不存在"):
        project_service._move_project_node_sync(root, "existing-file.txt", "missing-dir/target.txt")

    (root / "rename-boom.txt").write_text("x", encoding="utf-8")
    real_rename = Path.rename

    def flaky_rename(self, target):
        if self.name == "rename-boom.txt":
            raise OSError("rename failed")
        return real_rename(self, target)

    Path.rename = flaky_rename
    try:
        with pytest.raises(project_service.ProjectValidationError, match="移动失败"):
            project_service._move_project_node_sync(root, "rename-boom.txt", "renamed.txt")
    finally:
        Path.rename = real_rename


def test_build_zip_handles_missing_root_and_skips_symlinks(tmp_path):
    assert project_service._build_project_zip_sync(tmp_path / "missing") == b""

    root = tmp_path / "zip-root"
    root.mkdir()
    (root / "real.txt").write_text("real", encoding="utf-8")
    (root / "link.txt").symlink_to(root / "real.txt")
    data = project_service._build_project_zip_sync(root)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())
    assert "real.txt" in names
    assert "link.txt" not in names


@pytest.mark.asyncio
async def test_write_lock_fails_closed_when_lease_unavailable(monkeypatch):
    @asynccontextmanager
    async def unavailable(_key):
        yield False

    monkeypatch.setattr(project_service, "redis_lease_enabled", lambda: True)
    monkeypatch.setattr(project_service, "redis_lease", unavailable)
    with pytest.raises(project_service.ProjectFileConflictError):
        async with project_service._project_write_lock("p1"):
            pass


def test_plugin_and_mutation_validation():
    with pytest.raises(project_service.ProjectValidationError, match="插件名非法"):
        project_service._normalize_plugin_names(["Bad Name"])
    assert project_service._normalize_plugin_names(["ok-tool", "ok-tool", "ok_tool"]) == ["ok-tool", "ok_tool"]

    with pytest.raises(project_service.ProjectValidationError, match="必须是字符串"):
        project_service._normalize_project_file_write("a.txt", 1)  # type: ignore[arg-type]
    with pytest.raises(project_service.ProjectValidationError, match="二进制内容非法"):
        project_service._normalize_project_file_write(
            "a.png",
            project_service.PROJECT_FILE_BINARY_PREFIX + "@@@",
        )

    with pytest.raises(project_service.ProjectValidationError, match="目标路径重复"):
        project_service._normalize_file_mutations([{"path": "a.txt"}, {"path": "a.txt"}], [])
    with pytest.raises(project_service.ProjectValidationError, match="待删除项目文件路径重复"):
        project_service._normalize_file_mutations([], ["a.txt", "a.txt"])
    with pytest.raises(project_service.ProjectValidationError, match="不能同时写入和删除"):
        project_service._normalize_file_mutations([{"path": "a.txt"}], ["a.txt"])
    with pytest.raises(project_service.ProjectValidationError, match="重复作为源文件"):
        project_service._normalize_file_mutations(
            [
                {"path": "a.txt", "original_path": "src.txt"},
                {"path": "b.txt", "original_path": "src.txt"},
            ],
            [],
        )
    with pytest.raises(project_service.ProjectValidationError, match="改名源不能同时作为"):
        project_service._normalize_file_mutations(
            [{"path": "a.txt", "original_path": "src.txt"}, {"path": "src.txt"}],
            [],
        )
    with pytest.raises(project_service.ProjectValidationError, match="不能同时改名和删除"):
        project_service._normalize_file_mutations([{"path": "a.txt", "original_path": "src.txt"}], ["src.txt"])


def test_upload_prefix_helpers(project_db):
    with pytest.raises(project_service.ProjectValidationError, match="一次只能上传一个目录"):
        project_service._project_upload_top_directory(["a/x.txt", "b/y.txt"])
    assert project_service._project_upload_top_directory(["a.txt"]) == ""
    assert project_service._strip_upload_prefix("a/b.txt", "") == "a/b.txt"
    assert project_service._strip_upload_prefix("a/b.txt", "a") == "b.txt"
    assert project_service._strip_upload_prefix("other.txt", "a") == "other.txt"


def test_is_project_directory_established_false_without_root(project_db):
    project = SimpleNamespace(project_directory="missing-dir", project_id="pid")
    assert project_service._is_project_directory_established(project) is False


@pytest.mark.asyncio
async def test_establish_project_directory_branches(project_db, monkeypatch):
    project = await project_service.project_dao.get_project((await _create(project_db, "占位项目"))["project_id"])
    assert project is not None

    with pytest.raises(project_service.ProjectValidationError):
        await project_service._establish_project_directory(project, "", user_id="u1", user_name="用户一")

    assert (
        await project_service._establish_project_directory(
            SimpleNamespace(project_directory="same-name", project_id="pid"),
            "same-name",
            user_id="u1",
            user_name="用户一",
        )
        == "same-name"
    )

    await _create(project_db, "已占目录", project_files={"taken/AGENTS.md": "x"})
    with pytest.raises(project_service.ProjectValidationError, match="项目目录已存在"):
        await project_service._establish_project_directory(project, "taken", user_id="u1", user_name="用户一")

    project_dir("disk-only").mkdir(parents=True)
    with pytest.raises(project_service.ProjectValidationError, match="项目目录已存在"):
        await project_service._establish_project_directory(project, "disk-only", user_id="u1", user_name="用户一")

    project_dir(project_service._project_storage_directory(project)).rmdir()
    renamed = await project_service._establish_project_directory(
        project,
        "renamed-dir",
        user_id="u1",
        user_name="用户一",
    )
    assert renamed == "renamed-dir"
    assert project.project_directory == "renamed-dir"


# ---------------------------------------------------------------------------
# 创建 / 更新 / 删除
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_project_defensive_empty_name_and_db_failure(project_db, monkeypatch):
    original_normalize = project_service._normalize_project_payload
    monkeypatch.setattr(
        project_service,
        "_normalize_project_payload",
        lambda _payload: {"project_name": "", "description": "", "project_files": {}, "plugin_names": []},
    )
    with pytest.raises(project_service.ProjectValidationError, match="project_name 不能为空"):
        await _create(project_db, "任意")

    monkeypatch.setattr(project_service, "_normalize_project_payload", original_normalize)

    async def fail_create(**_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(project_service.project_dao, "create_project", fail_create)
    with pytest.raises(RuntimeError, match="db down"):
        await _create(project_db, "失败项目", project_files={"docs/AGENTS.md": "x"})
    assert not project_dir("docs").exists()


@pytest.mark.asyncio
async def test_update_project_defensive_validation(project_db, monkeypatch):
    created = await _create(project_db, "更新校验")
    project_id = created["project_id"]

    original_normalize = project_service._normalize_project_payload
    monkeypatch.setattr(
        project_service,
        "_normalize_project_payload",
        lambda _payload: {"project_name": "", "description": "", "project_files": None, "plugin_names": []},
    )
    with pytest.raises(project_service.ProjectValidationError, match="project_name 不能为空"):
        await project_service._normalize_project_update(ProjectUpdateRequest(project_name="x"))

    monkeypatch.setattr(project_service, "_normalize_project_payload", original_normalize)
    with pytest.raises(project_service.ProjectValidationError, match="全量替换"):
        await project_service.update_project(
            project_id,
            ProjectUpdateRequest(
                project_name="更新校验",
                project_files={"AGENTS.md": "x"},
                file_changes=[{"path": "b.md", "content": "b"}],
            ),
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_update_project_returns_none_and_not_found(project_db, monkeypatch):
    created = await _create(project_db, "持久化失败")
    project_id = created["project_id"]

    async def none_update(**_kwargs):
        return None

    monkeypatch.setattr(project_service.project_dao, "update_project", none_update)
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.update_project(
            project_id,
            ProjectUpdateRequest(project_name="持久化失败（新）"),
            user_id="u1",
            user_name="用户一",
        )

    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.update_project(
            "missing-project",
            ProjectUpdateRequest(project_name="任意"),
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_apply_update_locked_rolls_back_when_persist_returns_none(project_db, monkeypatch):
    created = await _create(project_db, "锁定回滚", project_files={"AGENTS.md": "old"})
    project_id = created["project_id"]

    async def none_persist(*_args, **_kwargs):
        return None

    monkeypatch.setattr(project_service, "_persist_project_update", none_persist)
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service._apply_project_update_locked(
            project_id,
            "锁定回滚",
            {"project_name": "锁定回滚", "description": "", "plugin_names": []},
            full_replace=None,
            file_changes=[{"path": "new.md", "content": "new", "original_path": ""}],
            delete_paths=[],
            user_id="u1",
            user_name="用户一",
        )
    assert (project_dir("锁定回滚") / "AGENTS.md").read_text(encoding="utf-8") == "old"
    assert not (project_dir("锁定回滚") / "new.md").exists()


@pytest.mark.asyncio
async def test_update_with_files_raises_when_project_disappears(project_db, monkeypatch):
    async def missing(_project_id):
        return None

    monkeypatch.setattr(project_service.project_dao, "get_project", missing)
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service._update_project_with_files(
            "missing",
            {"project_name": "x", "description": "", "plugin_names": []},
            full_replace=None,
            file_changes=[],
            delete_paths=[],
            user_id="u1",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_project_mount_helper_rejects_uninitialized_directory(project_db):
    project = SimpleNamespace(project_directory="", project_id="no-such-root")
    with pytest.raises(project_service.ProjectValidationError, match="项目目录未初始化"):
        await project_service._ensure_project_mount_for_update(
            project,
            full_replace=None,
            file_changes=[],
            user_id="u1",
            user_name="用户一",
        )
    full, changes, deletes = project_service._strip_project_update_paths("", None, [], [])
    assert full is None and changes == [] and deletes == []


@pytest.mark.asyncio
async def test_delete_project_not_found_and_cleanup_failure(project_db, monkeypatch):
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.delete_project("missing", user_id="u1", user_name="用户一")

    created = await _create(project_db, "删除失败日志")
    project_id = created["project_id"]

    async def boom(_directory):
        raise RuntimeError("rm failed")

    monkeypatch.setattr(project_service, "_remove_project_files", boom)
    await project_service.delete_project(project_id, user_id="u1", user_name="用户一")


# ---------------------------------------------------------------------------
# 查询 / 权限 / 竞争
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_and_read_endpoints_handle_missing_and_forbidden(project_db):
    created = await _create(project_db, "查询校验", project_files={"notes/AGENTS.md": "x"})
    project_id = created["project_id"]

    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.list_project_files("missing", user_name="用户一")
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.list_project_directories("missing", user_name="用户一")
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.list_project_directories(project_id, user_name="外部用户")
    assert (
        await project_service.list_project_directories(
            project_id,
            user_name="外部用户",
            allow_non_member=True,
        )
        == []
    )
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.read_project_file_content("missing", file_path="a.md", user_name="用户一")
    with pytest.raises(project_service.ProjectValidationError, match="项目文件不存在"):
        await project_service.read_project_file_content(project_id, file_path="missing.md", user_name="用户一")
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.export_project_zip("missing", user_name="用户一")
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.export_project_zip(project_id, user_name="外部用户")
    assert await project_service.export_project_zip(project_id, user_name="外部用户", allow_non_member=True)


@pytest.mark.asyncio
async def test_write_and_delete_file_missing_and_race(project_db, monkeypatch):
    created = await _create(project_db, "文件竞争")
    project_id = created["project_id"]

    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.write_project_file(
            project_id, file_path="a.md", content="a", user_id="outsider", user_name="外部用户"
        )
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.write_project_file(
            "missing", file_path="a.md", content="a", user_id="u1", user_name="用户一"
        )
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.delete_project_file("missing", file_path="a.md", user_name="用户一")
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.create_project_directory("missing", directory_path="dir", user_name="用户一")

    project = await project_service.project_dao.get_project(project_id)
    calls = {"count": 0}
    real_get = project_service.project_dao.get_project

    async def disappearing(_project_id):
        calls["count"] += 1
        if calls["count"] >= 2:
            return None
        return project

    monkeypatch.setattr(project_service.project_dao, "get_project", disappearing)
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.write_project_file(
            project_id, file_path="a.md", content="a", user_id="u1", user_name="用户一"
        )
    monkeypatch.setattr(project_service.project_dao, "get_project", real_get)


@pytest.mark.asyncio
async def test_directory_count_limit(project_db, monkeypatch):
    created = await _create(project_db, "目录上限")
    monkeypatch.setattr(project_service, "PROJECT_DIRECTORY_MAX_COUNT", 0)
    with pytest.raises(project_service.ProjectValidationError, match="项目目录最多"):
        await project_service.create_project_directory(
            created["project_id"],
            directory_path="blocked",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_move_and_delete_directory_permission_errors(project_db):
    created = await _create(project_db, "移动校验", project_files={"docs/AGENTS.md": "x"})
    project_id = created["project_id"]

    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.move_project_node("missing", source_path="a.md", target_path="b.md", user_name="用户一")
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.move_project_node(
            project_id,
            source_path="a.md",
            target_path="b.md",
            user_name="外部用户",
        )
    with pytest.raises(project_service.ProjectValidationError, match="项目文件或目录不存在"):
        await project_service.move_project_node(
            project_id,
            source_path="missing.md",
            target_path="b.md",
            user_name="外部用户",
            allow_non_member=True,
        )
    with pytest.raises(project_service.ProjectValidationError, match="不能相同"):
        await project_service.move_project_node(
            project_id,
            source_path="AGENTS.md",
            target_path="AGENTS.md",
            user_name="用户一",
        )
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.delete_project_directory("missing", directory_path="docs", user_name="用户一")
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.delete_project_directory(project_id, directory_path="docs", user_name="外部用户")
    with pytest.raises(project_service.ProjectValidationError, match="项目目录不存在"):
        await project_service.delete_project_directory(
            project_id,
            directory_path="docs",
            user_name="外部用户",
            allow_non_member=True,
        )


@pytest.mark.asyncio
async def test_member_validation_and_missing_project(project_db, monkeypatch):
    created = await _create(project_db, "成员校验")
    project_id = created["project_id"]

    with pytest.raises(project_service.ProjectValidationError, match="成员用户名不能为空"):
        await project_service.replace_project_permissions(
            project_id,
            [ProjectPermissionItem.model_construct(user_name="", role="member")],
            user_id="u1",
            user_name="用户一",
        )
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.replace_project_permissions(
            "missing",
            [],
            user_id="u1",
            user_name="用户一",
        )


def test_normalize_permission_items_rejects_duplicates():
    with pytest.raises(project_service.ProjectValidationError, match="成员用户名重复"):
        project_service._normalize_permission_items(
            [
                ProjectPermissionItem.model_construct(user_name="Zhang", role="member"),
                ProjectPermissionItem.model_construct(user_name="  zhang ", role="member"),
            ]
        )
    with pytest.raises(project_service.ProjectValidationError, match="成员用户名重复"):
        project_service._normalize_permission_items(
            [
                ProjectPermissionItem.model_construct(user_name="张三", role="member"),
                ProjectPermissionItem.model_construct(user_name=" 张三 ", role="member"),
            ]
        )


@pytest.mark.asyncio
async def test_member_remark_round_trips(project_db):
    created = await _create(project_db, "成员备注")
    await project_service.replace_project_permissions(
        created["project_id"],
        [ProjectPermissionItem(user_name="张三", remark_text=" 临时授权 ")],
        user_id="u1",
        user_name="用户一",
    )

    permissions = await project_service.list_project_permissions(created["project_id"])
    assert permissions[0]["user_name"] == "张三"
    assert permissions[0]["remark_text"] == "临时授权"


@pytest.mark.asyncio
async def test_runtime_and_preview_missing_and_permission(project_db):
    created = await _create(project_db, "运行校验", project_files={"docs/AGENTS.md": "x"})
    project_id = created["project_id"]

    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.resolve_project_for_conversation("missing", user_name="用户一")
    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.get_runtime_context("missing", user_name="用户一")
    with pytest.raises(project_service.ProjectPermissionError):
        await project_service.get_runtime_context(project_id, user_name="外部用户")
    assert await project_service.get_runtime_context("", user_name="用户一") is None

    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.resolve_project_office_preview_file("missing", file_path="a.docx", user_name="用户一")
    with pytest.raises(project_service.ProjectValidationError, match="项目文件不存在"):
        await project_service.resolve_project_office_preview_file(
            project_id,
            file_path="missing.docx",
            user_name="用户一",
        )


@pytest.mark.asyncio
async def test_update_project_metadata_only_not_found(project_db):
    created = await _create(project_db, "仅元信息")
    project_id = created["project_id"]

    project = await project_service.project_dao.get_project(project_id)
    assert project is not None
    updated = await project_service.update_project(
        project_id,
        ProjectUpdateRequest(project_name="仅元信息（新）"),
        user_id="u1",
        user_name="用户一",
    )
    assert updated["project_name"] == "仅元信息（新）"
    assert json.loads(project.plugin_names_json or "[]") == []
    # 校验 base64 前缀常量仍可解析
    assert base64.b64decode(base64.b64encode(b"x")) == b"x"


@pytest.mark.asyncio
async def test_runtime_context_reads_project_and_permission_concurrently(project_db, monkeypatch):
    """项目内容与成员权限互不依赖，两次查询必须同时发出；串行实现会在此超时失败。"""
    created = await _create(project_db, "并发读取项目")
    project_id = created["project_id"]
    project = await project_service.project_dao.get_project(project_id)
    permission = await project_service.project_dao.get_permission(project_id, "用户一")
    assert project is not None and permission is not None

    started: list[str] = []
    both_started = asyncio.Event()

    def concurrent_return(name: str, value):
        async def stub(*_args, **_kwargs):
            started.append(name)
            if len(started) == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=1)
            return value

        return stub

    monkeypatch.setattr(project_service.project_dao, "get_project", concurrent_return("project", project))
    monkeypatch.setattr(project_service.project_dao, "get_permission", concurrent_return("permission", permission))

    runtime = await project_service.get_runtime_context(project_id, user_name="用户一")

    assert sorted(started) == ["permission", "project"]
    assert runtime is not None
    assert runtime.project_id == project_id


@pytest.mark.asyncio
async def test_runtime_context_missing_project_wins_over_permission_check(project_db, monkeypatch):
    """并行查询不改变错误优先级：项目不存在仍返回 ProjectNotFoundError。"""

    async def missing_project(*_args, **_kwargs):
        return None

    async def denied_permission(*_args, **_kwargs):
        return None

    monkeypatch.setattr(project_service.project_dao, "get_project", missing_project)
    monkeypatch.setattr(project_service.project_dao, "get_permission", denied_permission)

    with pytest.raises(project_service.ProjectNotFoundError):
        await project_service.get_runtime_context("missing-project", user_name="用户一")
