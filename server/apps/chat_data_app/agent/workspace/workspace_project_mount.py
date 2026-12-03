"""项目文件目录的只读映射。

项目文件由平台项目域统一维护。会话工作区只暴露固定虚拟根
``/mnt/user-data/workspace/.system/project``，不在每轮对话时复制文件正文。
local 后端使用一个受控符号链接，sandbox 后端使用宿主机目录只读 bind mount。
"""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path, PurePosixPath

from utils.workspace_system_paths import PROJECT_DIR_NAME, PROJECT_VIRTUAL_ROOT, SYSTEM_DIR_NAME

_PROJECT_LOGICAL_PREFIX = f"{SYSTEM_DIR_NAME}/{PROJECT_DIR_NAME}"


def project_mount_path(workspace_root: str | Path) -> Path:
    """返回会话工作区内固定项目映射路径。"""
    return Path(workspace_root).resolve() / "workspace" / SYSTEM_DIR_NAME / PROJECT_DIR_NAME


def legacy_project_copy_path(workspace_root: str | Path) -> Path:
    """旧实现逐文件复制项目正文的目录；仅用于启动时清理。"""
    return Path(workspace_root).resolve() / "workspace" / ".project"


def is_project_mount_relative_path(relative_path: str) -> bool:
    normalized = str(relative_path or "").strip().strip("/")
    return normalized == _PROJECT_LOGICAL_PREFIX or normalized.startswith(f"{_PROJECT_LOGICAL_PREFIX}/")


def _project_mount_source(workspace_root: str | Path) -> Path | None:
    mount_path = project_mount_path(workspace_root)
    if not mount_path.is_symlink():
        return None
    source = mount_path.resolve(strict=True)
    if not source.is_dir():
        raise ValueError(f"项目映射目标不是目录: {mount_path}")
    return source


def project_mount_source(workspace_root: str | Path) -> Path | None:
    """返回当前会话项目映射的受控源目录；未挂载时返回 ``None``。"""
    return _project_mount_source(workspace_root)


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
    normalized = str(relative_path or "").strip().strip("/")
    if not is_project_mount_relative_path(normalized):
        return None
    if writable:
        raise ValueError("项目文件是只读上下文，不能修改")
    source_root = _project_mount_source(workspace_root)
    if source_root is None:
        raise FileNotFoundError("项目文件目录未挂载")
    suffix = normalized[len(_PROJECT_LOGICAL_PREFIX) :].lstrip("/")
    _reject_nested_symlinks(source_root, suffix)
    target = (source_root / suffix).resolve(strict=False)
    if target != source_root and source_root not in target.parents:
        raise ValueError(f"项目路径越界: {normalized}")
    return target


def project_mount_visible_path(workspace_root: str | Path, path: str | Path) -> str | None:
    """把项目源目录内物理路径映射回固定虚拟根。"""
    try:
        source_root = _project_mount_source(workspace_root)
    except FileNotFoundError:
        return None
    if source_root is None:
        return None
    target = Path(path).resolve()
    if target != source_root and source_root not in target.parents:
        return None
    relative = target.relative_to(source_root).as_posix()
    return PROJECT_VIRTUAL_ROOT if relative == "." else f"{PROJECT_VIRTUAL_ROOT}/{relative}"


def prepare_project_mount(workspace_root: str | Path, source_root: str | Path | None) -> Path | None:
    """准备 local 后端项目目录映射，并清理旧复制目录。"""
    root = Path(workspace_root).resolve()
    legacy = legacy_project_copy_path(root)
    if legacy.is_symlink():
        legacy.unlink()
    elif legacy.exists():
        shutil.rmtree(legacy)

    mount_path = project_mount_path(root)
    mount_path.parent.mkdir(parents=True, exist_ok=True)
    if source_root is None or not str(source_root).strip():
        if mount_path.is_symlink():
            mount_path.unlink()
        return None

    source = Path(source_root).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError(f"项目文件源路径不是目录: {source}")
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
    "PROJECT_VIRTUAL_ROOT",
    "is_project_mount_relative_path",
    "legacy_project_copy_path",
    "prepare_project_mount",
    "project_mount_path",
    "project_mount_source",
    "project_mount_visible_path",
    "resolve_project_mount_path",
]
