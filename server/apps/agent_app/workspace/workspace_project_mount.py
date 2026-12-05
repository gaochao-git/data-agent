"""项目文件目录的只读映射。

项目文件由平台项目域统一维护。会话工作区把当前项目映射到
``/mnt/user-data/workspace/.system/<项目目录名>``，不在每轮对话时复制文件正文。
项目目录名优先取项目根下唯一的原始目录名，缺省退回项目名。
一个会话只允许一个项目：local 后端使用一个受控符号链接，sandbox 后端使用宿主机
目录只读 bind mount。
"""

from __future__ import annotations

import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from utils.workspace_system_paths import (
    SYSTEM_DIR_NAME,
    TOOL_RESULT_DIR_NAME,
    project_virtual_root,
    validate_project_directory_name,
)

_RESERVED_SYSTEM_DIR_NAMES = frozenset({TOOL_RESULT_DIR_NAME})


@dataclass(frozen=True)
class ProjectMount:
    """当前会话唯一的项目只读映射。"""

    project_name: str
    mount_path: Path
    source_root: Path

    @property
    def logical_root(self) -> str:
        return f"{SYSTEM_DIR_NAME}/{self.project_name}"

    @property
    def virtual_root(self) -> str:
        return project_virtual_root(self.project_name)


def project_mount_path(workspace_root: str | Path, project_name: str) -> Path:
    """返回会话工作区内当前项目的映射路径。"""
    name = validate_project_directory_name(project_name)
    return Path(workspace_root).resolve() / "workspace" / SYSTEM_DIR_NAME / name


def legacy_project_copy_path(workspace_root: str | Path) -> Path:
    """旧实现逐文件复制项目正文的目录；仅用于启动时清理。"""
    return Path(workspace_root).resolve() / "workspace" / ".project"


def _is_source_under_projects_root(source: Path) -> bool:
    """项目源目录必须位于 projects 根之下（允许直接是其中某个原始目录）。"""
    return any(parent.name == "projects" for parent in source.parents)


def _load_project_mount(mount_path: Path) -> ProjectMount:
    source = mount_path.resolve(strict=True)
    if not source.is_dir():
        raise ValueError(f"项目映射目标不是目录: {mount_path}")
    if not _is_source_under_projects_root(source):
        raise ValueError(f"项目映射目标不在 projects 根目录下: {mount_path}")
    return ProjectMount(
        project_name=mount_path.name,
        mount_path=mount_path,
        source_root=source,
    )


def current_project_mount(workspace_root: str | Path) -> ProjectMount | None:
    """返回当前会话唯一的项目映射；未挂载时返回 ``None``。

    ``.system`` 下只有 tool-result 是固定目录，其余受控符号链接就是
    当前项目。每次读取都从实际映射推导项目名，避免历史会话把固定 ``project``
    当成项目名。
    """
    system_root = Path(workspace_root).resolve() / "workspace" / SYSTEM_DIR_NAME
    if not system_root.is_dir():
        return None
    projects: list[ProjectMount] = []
    for child in sorted(system_root.iterdir()):
        if child.name in _RESERVED_SYSTEM_DIR_NAMES or child.name.startswith("."):
            continue
        if child.is_symlink():
            try:
                projects.append(_load_project_mount(child))
            except (OSError, ValueError):
                # 工作区里的其它符号链接不是项目映射，后续目录遍历会继续拒绝。
                continue
    if len(projects) > 1:
        names = ", ".join(item.project_name for item in projects)
        raise ValueError(f"当前会话只能挂载一个项目，发现多个项目映射: {names}")
    return projects[0] if projects else None


def project_mount_source(workspace_root: str | Path) -> Path | None:
    """返回当前会话项目映射的受控源目录；未挂载时返回 ``None``。"""
    project = current_project_mount(workspace_root)
    return project.source_root if project is not None else None


def is_project_mount_relative_path(workspace_root: str | Path, relative_path: str) -> bool:
    """判断路径是否落在当前项目映射的逻辑根内。"""
    project = current_project_mount(workspace_root)
    if project is None:
        return False
    normalized = str(relative_path or "").strip().strip("/")
    return normalized == project.logical_root or normalized.startswith(f"{project.logical_root}/")


def _reject_nested_symlinks(source_root: Path, relative_path: str) -> None:
    current = source_root
    for part in PurePosixPath(relative_path).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"项目映射内不允许访问符号链接: {relative_path}")


def resolve_project_mount_path(
    workspace_root: str | Path,
    *,
    relative_path: str,
    writable: bool,
) -> Path | None:
    """把项目虚拟路径解析为平台项目源目录中的真实路径。"""
    project = current_project_mount(workspace_root)
    if project is None:
        return None
    normalized = str(relative_path or "").strip().strip("/")
    if normalized != project.logical_root and not normalized.startswith(f"{project.logical_root}/"):
        return None
    if writable:
        raise ValueError("项目文件是只读上下文，不能修改")
    suffix = normalized[len(project.logical_root) :].lstrip("/")
    _reject_nested_symlinks(project.source_root, suffix)
    target = (project.source_root / suffix).resolve(strict=False)
    if target != project.source_root and project.source_root not in target.parents:
        raise ValueError(f"项目路径越界: {normalized}")
    return target


def project_mount_visible_path(workspace_root: str | Path, path: str | Path) -> str | None:
    """把项目源目录内物理路径映射回 ``.system/<项目目录名>`` 虚拟根。"""
    project = current_project_mount(workspace_root)
    if project is None:
        return None
    target = Path(path).resolve()
    if target != project.source_root and project.source_root not in target.parents:
        return None
    relative = target.relative_to(project.source_root).as_posix()
    return project.virtual_root if relative == "." else f"{project.virtual_root}/{relative}"


def _remove_managed_project_links(system_root: Path, *, keep: Path | None = None) -> None:
    """清理旧的固定项目链接和改名前的项目链接。"""
    if not system_root.is_dir():
        return
    for child in system_root.iterdir():
        if child.name in _RESERVED_SYSTEM_DIR_NAMES or child == keep:
            continue
        if child.is_symlink():
            child.unlink()


def prepare_project_mount(
    workspace_root: str | Path,
    source_root: str | Path | None,
    project_name: str,
) -> Path | None:
    """准备 local 后端项目目录映射，并清理旧复制目录和旧项目链接。"""
    root = Path(workspace_root).resolve()
    legacy = legacy_project_copy_path(root)
    if legacy.is_symlink():
        legacy.unlink()
    elif legacy.exists():
        shutil.rmtree(legacy)

    name = validate_project_directory_name(project_name)
    mount_path = project_mount_path(root, name)
    system_root = mount_path.parent
    system_root.mkdir(parents=True, exist_ok=True)
    _remove_managed_project_links(system_root, keep=mount_path)
    if source_root is None or not str(source_root).strip():
        if mount_path.is_symlink():
            mount_path.unlink()
        return None

    source = Path(source_root).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError(f"项目文件源路径不是目录: {source}")
    if not _is_source_under_projects_root(source):
        raise ValueError(f"项目文件源路径必须位于 projects 根目录下: {source}")
    if mount_path.is_symlink():
        if mount_path.resolve() == source:
            return mount_path
        mount_path.unlink()
    elif mount_path.exists():
        if not mount_path.is_dir():
            raise ValueError(f"项目映射目标已存在且不是目录: {mount_path}")
        shutil.rmtree(mount_path)

    temporary = mount_path.with_name(f".{mount_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        os.symlink(source, temporary, target_is_directory=True)
        os.replace(temporary, mount_path)
    finally:
        temporary.unlink(missing_ok=True)
    return mount_path


__all__ = [
    "ProjectMount",
    "current_project_mount",
    "is_project_mount_relative_path",
    "legacy_project_copy_path",
    "prepare_project_mount",
    "project_mount_path",
    "project_mount_source",
    "project_mount_visible_path",
    "resolve_project_mount_path",
]
