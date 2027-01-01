"""workspace_project_mount.py 覆盖率补充测试。

覆盖固定 ``<user-data>/project`` 符号链接映射的非法目标、只读/越界路径校验，
以及 prepare_project_mount 的旧目录/旧链接清理与各类冲突分支。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.agent_app.agent_core.workspace import workspace_project_mount as mount


def _mount_path(workspace_root: Path) -> Path:
    workspace_root.mkdir(parents=True, exist_ok=True)
    return workspace_root / "project"


def _project_source(tmp_path: Path, name: str = "proj-a") -> Path:
    source = tmp_path / "projects" / name
    source.mkdir(parents=True)
    return source


def test_load_project_mount_rejects_non_directory_and_outside_projects(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    plain = tmp_path / "plain.txt"
    plain.write_text("x", encoding="utf-8")

    file_link = workspace / "file-link"
    file_link.symlink_to(plain)
    with pytest.raises(ValueError, match="不是目录"):
        mount._load_project_mount(file_link)

    outside = tmp_path / "outside"
    outside.mkdir()
    outside_link = workspace / "outside-link"
    outside_link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="不在 projects 根目录下"):
        mount._load_project_mount(outside_link)


def test_current_project_mount_returns_none_without_fixed_link(tmp_path):
    assert mount.current_project_mount(tmp_path / "missing") is None
    # 仅存在旧 .system 下项目链接而未迁移时，运行时不回退读取。
    legacy = tmp_path / "ws" / "workspace" / ".system" / "proj-a"
    legacy.parent.mkdir(parents=True)
    source = _project_source(tmp_path)
    legacy.symlink_to(source, target_is_directory=True)
    assert mount.current_project_mount(tmp_path / "ws") is None
    assert mount.project_mount_source(tmp_path / "ws") is None


def test_current_project_mount_ignores_non_symlink_and_broken_links(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    fixed = workspace / "project"
    fixed.mkdir()
    assert mount.current_project_mount(workspace) is None

    outside = tmp_path / "outside"
    outside.mkdir()
    fixed.rmdir()
    fixed.symlink_to(outside, target_is_directory=True)
    assert mount.current_project_mount(workspace) is None

    fixed.unlink()
    broken = tmp_path / "does-not-exist"
    fixed.symlink_to(broken, target_is_directory=True)
    assert mount.current_project_mount(workspace) is None


def test_resolve_project_mount_path_returns_none_without_mount(tmp_path):
    assert (
        mount.resolve_project_mount_path(
            tmp_path / "ws",
            relative_path="a.md",
            writable=False,
        )
        is None
    )


def test_resolve_project_mount_path_rejects_writable_and_outside_paths(tmp_path):
    workspace = tmp_path / "ws"
    source = _project_source(tmp_path)
    (source / "a.md").write_text("x", encoding="utf-8")
    _mount_path(workspace).symlink_to(source, target_is_directory=True)

    assert (
        mount.resolve_project_mount_path(workspace, relative_path="a.md", writable=False) == (source / "a.md").resolve()
    )
    assert mount.resolve_project_mount_path(workspace, relative_path="", writable=False) == source.resolve()
    with pytest.raises(ValueError, match="只读上下文"):
        mount.resolve_project_mount_path(workspace, relative_path="a.md", writable=True)


def test_resolve_project_mount_path_rejects_nested_symlink_and_escape(tmp_path):
    workspace = tmp_path / "ws"
    source = _project_source(tmp_path)
    (source / "sub").mkdir()
    (source / "sub" / "real.md").write_text("x", encoding="utf-8")
    (source / "sub" / "link.md").symlink_to(source / "sub" / "real.md")
    _mount_path(workspace).symlink_to(source, target_is_directory=True)

    with pytest.raises(ValueError, match="不允许访问符号链接"):
        mount.resolve_project_mount_path(
            workspace,
            relative_path="sub/link.md",
            writable=False,
        )
    with pytest.raises(ValueError, match="越界"):
        mount.resolve_project_mount_path(
            workspace,
            relative_path="../escape.md",
            writable=False,
        )


def test_project_mount_visible_path_maps_inside_and_rejects_outside(tmp_path):
    workspace = tmp_path / "ws"
    source = _project_source(tmp_path)
    (source / "AGENTS.md").write_text("x", encoding="utf-8")
    _mount_path(workspace).symlink_to(source, target_is_directory=True)

    assert mount.project_mount_visible_path(workspace, source / "AGENTS.md") == "/mnt/user-data/project/AGENTS.md"
    assert mount.project_mount_visible_path(workspace, source) == "/mnt/user-data/project"
    assert mount.project_mount_visible_path(workspace, tmp_path / "outside.txt") is None
    assert mount.project_mount_visible_path(tmp_path / "missing", source) is None


def test_project_mount_logical_and_virtual_roots(tmp_path):
    workspace = tmp_path / "ws"
    source = _project_source(tmp_path, "真实目录名")
    _mount_path(workspace).symlink_to(source, target_is_directory=True)
    project = mount.current_project_mount(workspace)
    assert project is not None
    assert project.project_name == "真实目录名"
    assert project.logical_root == "project"
    assert project.virtual_root == "/mnt/user-data/project"
    assert mount.project_mount_path(workspace, "任意参数") == workspace.resolve() / "project"


def test_prepare_project_mount_cleans_legacy_copy_and_old_links(tmp_path):
    workspace = tmp_path / "ws"
    system_root = workspace / "workspace" / ".system"
    system_root.mkdir(parents=True)
    legacy = workspace / "workspace" / ".project"
    legacy.mkdir()
    (legacy / "old.md").write_text("old", encoding="utf-8")

    old_source = _project_source(tmp_path, "old-project")
    (system_root / "old-name").symlink_to(old_source, target_is_directory=True)
    regular = system_root / "keep.txt"
    regular.write_text("keep", encoding="utf-8")

    source = _project_source(tmp_path)
    result = mount.prepare_project_mount(workspace, source, "proj-a")

    assert result == workspace.resolve() / "project"
    assert result.is_symlink()
    assert not legacy.exists()
    assert not (system_root / "old-name").exists()
    assert regular.read_text(encoding="utf-8") == "keep"


def test_prepare_project_mount_removes_legacy_symlink(tmp_path):
    workspace = tmp_path / "ws"
    legacy_target = tmp_path / "legacy-target"
    legacy_target.mkdir()
    legacy = workspace / "workspace" / ".project"
    legacy.parent.mkdir(parents=True)
    legacy.symlink_to(legacy_target, target_is_directory=True)

    source = _project_source(tmp_path)
    assert mount.prepare_project_mount(workspace, source, "proj-a") is not None
    assert not legacy.exists()
    assert not legacy.is_symlink()


def test_prepare_project_mount_clears_mount_when_source_missing(tmp_path):
    workspace = tmp_path / "ws"
    source = _project_source(tmp_path)
    existing = _mount_path(workspace)
    existing.symlink_to(source, target_is_directory=True)

    assert mount.prepare_project_mount(workspace, None, "proj-a") is None
    assert not existing.exists()
    existing.symlink_to(source, target_is_directory=True)
    assert mount.prepare_project_mount(workspace, "   ", "proj-a") is None
    assert not existing.exists()


def test_prepare_project_mount_rejects_file_and_outside_source(tmp_path):
    workspace = tmp_path / "ws"
    not_dir = tmp_path / "not-a-dir.txt"
    not_dir.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="源路径不是目录"):
        mount.prepare_project_mount(workspace, not_dir, "proj-a")

    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(ValueError, match="必须位于 projects 根目录下"):
        mount.prepare_project_mount(workspace, outside, "proj-a")


def test_prepare_project_mount_replaces_existing_symlink_and_directory(tmp_path):
    workspace = tmp_path / "ws"
    old_source = _project_source(tmp_path, "old-project")
    source = _project_source(tmp_path)
    mount_path = _mount_path(workspace)
    mount_path.symlink_to(old_source, target_is_directory=True)

    assert mount.prepare_project_mount(workspace, source, "proj-a") == mount_path
    assert mount_path.resolve() == source.resolve()

    mount_path.unlink()
    mount_path.mkdir()
    (mount_path / "stale.md").write_text("stale", encoding="utf-8")
    assert mount.prepare_project_mount(workspace, source, "proj-a") == mount_path
    assert mount_path.is_symlink()


def test_prepare_project_mount_rejects_regular_file_at_mount_path(tmp_path):
    workspace = tmp_path / "ws"
    source = _project_source(tmp_path)
    mount_path = _mount_path(workspace)
    mount_path.write_text("file", encoding="utf-8")

    with pytest.raises(ValueError, match="已存在且不是目录"):
        mount.prepare_project_mount(workspace, source, "proj-a")
