"""项目文件目录的只读映射。

项目文件由平台项目域统一维护。会话工作区把当前项目映射到固定只读根
``/mnt/user-data/project``（宿主侧 ``user-data/project`` 为指向项目源目录的受控符号链接，
逻辑解析直接落到源目录），不在每轮对话时复制文件正文。

一个会话只允许一个项目：local 后端通过固定符号链接记录映射并由路径解析直达源目录，
sandbox 后端在容器内把源目录只读 bind mount 到 ``/mnt/user-data/project``（不挂宿主符号链接）。
存量 ``workspace/.system`` 目录由发版迁移脚本一次性迁移，不在运行期回退读取旧目录。
"""

from __future__ import annotations

import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from utils.workspace_system_paths import (
    PROJECT_DIR_NAME,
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
        return PROJECT_DIR_NAME

    @property
    def virtual_root(self) -> str:
        return project_virtual_root()


def project_mount_path(workspace_root: str | Path, project_name: str | None = None) -> Path:
    """返回会话工作区内当前项目的固定映射路径 ``<user-data>/project``。

    ``project_name`` 参数仅为兼容旧调用签名保留，不参与路径拼接。
    """
    return Path(workspace_root).resolve() / PROJECT_DIR_NAME


def legacy_project_copy_path(workspace_root: str | Path) -> Path:
    """旧实现逐文件复制项目正文的目录；仅用于启动时清理。"""
    return Path(workspace_root).resolve() / "workspace" / ".project"


def _legacy_system_root(workspace_root: str | Path) -> Path:
    """旧版项目符号链接所在目录 ``<user-data>/workspace/.system``（仅清理时定位）。"""
    return Path(workspace_root).resolve() / "workspace" / SYSTEM_DIR_NAME


def _is_source_under_projects_root(source: Path) -> bool:
    """项目源目录必须位于 projects 根之下（允许直接是其中某个原始目录）。"""
    return any(parent.name == "projects" for parent in source.parents)


def _load_project_mount(mount_path: Path) -> ProjectMount:
    source = mount_path.resolve(strict=True)
    if not source.is_dir():
        raise ValueError(f"项目映射目标不是目录: {mount_path}")
    if not _is_source_under_projects_root(source):
        raise ValueError(f"项目映射目标不在 projects 根目录下: {mount_path}")
    # 固定链接名恒为 project，真实项目目录名取源目录名。
    return ProjectMount(
        project_name=source.name,
        mount_path=mount_path,
        source_root=source,
    )


def current_project_mount(workspace_root: str | Path) -> ProjectMount | None:
    """返回当前会话唯一的项目映射；未挂载时返回 ``None``。"""
    fixed = Path(workspace_root).resolve() / PROJECT_DIR_NAME
    if not fixed.is_symlink():
        return None
    try:
        return _load_project_mount(fixed)
    except (OSError, ValueError):
        # 悬空链接或目标已迁出 projects 根时视为未挂载，目录工具按未挂载报错。
        return None


def project_mount_source(workspace_root: str | Path) -> Path | None:
    """返回当前会话项目映射的受控源目录；未挂载时返回 ``None``。"""
    project = current_project_mount(workspace_root)
    return project.source_root if project is not None else None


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
    """把项目内相对路径（如 ``ontology/a.yaml``，空串表示项目根）解析为源目录真实路径。"""
    project = current_project_mount(workspace_root)
    if project is None:
        return None
    if writable:
        raise ValueError("项目文件是只读上下文，不能修改")
    suffix = str(relative_path or "").strip().strip("/")
    if "\\" in suffix or any(part in {".", ".."} for part in PurePosixPath(suffix).parts):
        raise ValueError(f"项目路径越界: {relative_path}")
    _reject_nested_symlinks(project.source_root, suffix)
    target = (project.source_root / suffix).resolve(strict=False)
    if target != project.source_root and project.source_root not in target.parents:
        raise ValueError(f"项目路径越界: {relative_path}")
    return target


def project_mount_visible_path(workspace_root: str | Path, path: str | Path) -> str | None:
    """把项目源目录内物理路径映射回固定虚拟根 ``/mnt/user-data/project``。"""
    project = current_project_mount(workspace_root)
    if project is None:
        return None
    target = Path(path).resolve()
    if target != project.source_root and project.source_root not in target.parents:
        return None
    relative = target.relative_to(project.source_root).as_posix()
    return project.virtual_root if relative == "." else f"{project.virtual_root}/{relative}"


def _remove_managed_project_links(system_root: Path) -> None:
    """清理旧布局 ``.system`` 下遗留的项目符号链接（保留 tool-result 普通目录）。"""
    if not system_root.is_dir():
        return
    for child in system_root.iterdir():
        if child.name in _RESERVED_SYSTEM_DIR_NAMES or child.name.startswith("."):
            continue
        if child.is_symlink():
            child.unlink()


def prepare_project_mount(
    workspace_root: str | Path,
    source_root: str | Path | None,
    project_name: str,
) -> Path | None:
    """准备固定 ``<user-data>/project`` 符号链接，并清理旧复制目录与旧位置项目链接。"""
    root = Path(workspace_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    legacy = legacy_project_copy_path(root)
    if legacy.is_symlink():
        legacy.unlink()
    elif legacy.exists():
        shutil.rmtree(legacy)

    name = validate_project_directory_name(project_name)
    mount_path = project_mount_path(root, name)
    _remove_managed_project_links(_legacy_system_root(root))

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

    temporary = root / f".{PROJECT_DIR_NAME}.{uuid.uuid4().hex}.tmp"
    try:
        os.symlink(source, temporary, target_is_directory=True)
        os.replace(temporary, mount_path)
    finally:
        temporary.unlink(missing_ok=True)
    return mount_path


__all__ = [
    "ProjectMount",
    "current_project_mount",
    "legacy_project_copy_path",
    "prepare_project_mount",
    "project_mount_path",
    "project_mount_source",
    "project_mount_visible_path",
    "resolve_project_mount_path",
]
