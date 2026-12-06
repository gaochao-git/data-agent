"""workspace_project_mount.py 覆盖率补充测试。

覆盖项目映射的非法目标、无关符号链接、多项目冲突、只读/越界路径校验，
以及 prepare_project_mount 的旧目录清理与各类冲突分支。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from apps.agent_app.agent_core.workspace import workspace_project_mount as mount
from utils.workspace_system_paths import SYSTEM_DIR_NAME


def _system_root(tmp_path: Path) -> Path:
    root = tmp_path / "ws" / "workspace" / SYSTEM_DIR_NAME
    root.mkdir(parents=True)
    return root


def _project_source(tmp_path: Path, name: str = "proj-a") -> Path:
    source = tmp_path / "projects" / name
    source.mkdir(parents=True)
    return source


def test_load_project_mount_rejects_non_directory_and_outside_projects(tmp_path):
    system_root = _system_root(tmp_path)

    plain = tmp_path / "plain.txt"
    plain.write_text("x", encoding="utf-8")
    file_link = system_root / "file-link"
    file_link.symlink_to(plain)
    with pytest.raises(ValueError, match="不是目录"):
        mount._load_project_mount(file_link)

    outside = tmp_path / "outside"
    outside.mkdir()
    outside_link = system_root / "outside-link"
    outside_link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="不在 projects 根目录下"):
        mount._load_project_mount(outside_link)


def test_current_project_mount_returns_none_without_system_root(tmp_path):
    assert mount.current_project_mount(tmp_path / "missing") is None


def test_current_project_mount_skips_reserved_and_hidden_entries(tmp_path):
    system_root = _system_root(tmp_path)
    (system_root / "tool-result").mkdir()
    (system_root / ".hidden").mkdir()
    (system_root / "regular-dir").mkdir()

    assert mount.current_project_mount(tmp_path / "ws") is None
    assert mount.project_mount_source(tmp_path / "ws") is None
    assert mount.is_project_mount_relative_path(tmp_path / "ws", ".system/anything") is False


def test_current_project_mount_skips_unrelated_symlinks(tmp_path):
    system_root = _system_root(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (system_root / "not-a-project").symlink_to(outside, target_is_directory=True)
    broken = system_root / "broken"
    broken.symlink_to(tmp_path / "does-not-exist", target_is_directory=True)

    assert mount.current_project_mount(tmp_path / "ws") is None


def test_current_project_mount_rejects_multiple_projects(tmp_path):
    system_root = _system_root(tmp_path)
    first = _project_source(tmp_path, "proj-a")
    second = _project_source(tmp_path, "proj-b")
    (system_root / "proj-a").symlink_to(first, target_is_directory=True)
    (system_root / "proj-b").symlink_to(second, target_is_directory=True)

    with pytest.raises(ValueError, match="只能挂载一个项目"):
        mount.current_project_mount(tmp_path / "ws")


def test_is_project_mount_relative_path_matches_logical_root(tmp_path):
    system_root = _system_root(tmp_path)
    source = _project_source(tmp_path)
    (system_root / "proj-a").symlink_to(source, target_is_directory=True)

    assert mount.is_project_mount_relative_path(tmp_path / "ws", ".system/proj-a") is True
    assert mount.is_project_mount_relative_path(tmp_path / "ws", "/.system/proj-a/AGENTS.md") is True
    assert mount.is_project_mount_relative_path(tmp_path / "ws", ".system/other") is False


def test_resolve_project_mount_path_returns_none_without_mount(tmp_path):
    assert (
        mount.resolve_project_mount_path(
            tmp_path / "ws",
            relative_path=".system/proj-a/a.md",
            writable=False,
        )
        is None
    )


def test_resolve_project_mount_path_rejects_writable_and_outside_paths(tmp_path):
    system_root = _system_root(tmp_path)
    source = _project_source(tmp_path)
    (system_root / "proj-a").symlink_to(source, target_is_directory=True)

    assert mount.resolve_project_mount_path(tmp_path / "ws", relative_path=".system/other/a.md", writable=False) is None
    with pytest.raises(ValueError, match="只读上下文"):
        mount.resolve_project_mount_path(tmp_path / "ws", relative_path=".system/proj-a/a.md", writable=True)


def test_resolve_project_mount_path_rejects_nested_symlink_and_escape(tmp_path):
    system_root = _system_root(tmp_path)
    source = _project_source(tmp_path)
    (source / "sub").mkdir()
    (source / "sub" / "real.md").write_text("x", encoding="utf-8")
    (source / "sub" / "link.md").symlink_to(source / "sub" / "real.md")
    (system_root / "proj-a").symlink_to(source, target_is_directory=True)

    with pytest.raises(ValueError, match="不允许访问符号链接"):
        mount.resolve_project_mount_path(
            tmp_path / "ws",
            relative_path=".system/proj-a/sub/link.md",
            writable=False,
        )
    with pytest.raises(ValueError, match="越界"):
        mount.resolve_project_mount_path(
            tmp_path / "ws",
            relative_path=".system/proj-a/../escape.md",
            writable=False,
        )


def test_project_mount_visible_path_maps_inside_and_rejects_outside(tmp_path):
    system_root = _system_root(tmp_path)
    source = _project_source(tmp_path)
    (source / "AGENTS.md").write_text("x", encoding="utf-8")
    (system_root / "proj-a").symlink_to(source, target_is_directory=True)

    assert (
        mount.project_mount_visible_path(tmp_path / "ws", source / "AGENTS.md")
        == "/mnt/user-data/workspace/.system/proj-a/AGENTS.md"
    )
    assert mount.project_mount_visible_path(tmp_path / "ws", source) == "/mnt/user-data/workspace/.system/proj-a"
    assert mount.project_mount_visible_path(tmp_path / "ws", tmp_path / "outside.txt") is None
    assert mount.project_mount_visible_path(tmp_path / "missing", source) is None


def test_remove_managed_project_links_noop_without_system_root(tmp_path):
    mount._remove_managed_project_links(tmp_path / "missing")


def test_prepare_project_mount_cleans_legacy_copy_and_old_links(tmp_path):
    workspace = tmp_path / "ws"
    system_root = workspace / "workspace" / SYSTEM_DIR_NAME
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

    assert result == system_root / "proj-a"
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
    system_root = _system_root(tmp_path)
    source = _project_source(tmp_path)
    existing = system_root / "proj-a"
    existing.symlink_to(source, target_is_directory=True)

    assert mount.prepare_project_mount(tmp_path / "ws", None, "proj-a") is None
    assert not existing.exists()
    assert mount.prepare_project_mount(tmp_path / "ws", "   ", "proj-a") is None


def test_prepare_project_mount_rejects_file_and_outside_source(tmp_path):
    _system_root(tmp_path)
    not_dir = tmp_path / "not-a-dir.txt"
    not_dir.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="源路径不是目录"):
        mount.prepare_project_mount(tmp_path / "ws", not_dir, "proj-a")

    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(ValueError, match="必须位于 projects 根目录下"):
        mount.prepare_project_mount(tmp_path / "ws", outside, "proj-a")


def test_prepare_project_mount_replaces_existing_symlink_and_directory(tmp_path):
    system_root = _system_root(tmp_path)
    old_source = _project_source(tmp_path, "old-project")
    source = _project_source(tmp_path)
    mount_path = system_root / "proj-a"
    mount_path.symlink_to(old_source, target_is_directory=True)

    assert mount.prepare_project_mount(tmp_path / "ws", source, "proj-a") == mount_path
    assert mount_path.resolve() == source.resolve()

    mount_path.unlink()
    mount_path.mkdir()
    (mount_path / "stale.md").write_text("stale", encoding="utf-8")
    assert mount.prepare_project_mount(tmp_path / "ws", source, "proj-a") == mount_path
    assert mount_path.is_symlink()


def test_prepare_project_mount_rejects_regular_file_at_mount_path(tmp_path):
    system_root = _system_root(tmp_path)
    source = _project_source(tmp_path)
    mount_path = system_root / "proj-a"
    mount_path.write_text("file", encoding="utf-8")

    with pytest.raises(ValueError, match="已存在且不是目录"):
        mount.prepare_project_mount(tmp_path / "ws", source, "proj-a")

    mount_path.unlink()
    shutil.rmtree(system_root)
