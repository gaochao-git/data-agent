"""工作区可变目录指纹与命令副作用归因（local / sandbox 共用）。

文件真源始终是应用侧共享存储：命令无论运行在宿主机还是沙箱（通过 Host 卷直接
挂载同一目录），执行前后都对比 ``workspace/`` 与 ``outputs/`` 的可变树指纹，
产出规范的可见路径变更清单。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .workspace_path_policy import USER_DATA_VIRTUAL_ROOT

# 间接写入归因的单类清单上限：超出部分丢弃明细只保留 truncated 标记，
# 防止命令批量生成大量文件时把工具结果撑爆（结果 >32k 会走卸载指针链路）。
OBSERVED_CHANGES_LIST_LIMIT = 50


def _iter_application_files(root: Path) -> list[tuple[str, Path]]:
    """Return regular files only; uploads must never follow application symlinks."""
    if not root.is_dir() or root.is_symlink():
        return []
    files: list[tuple[str, Path]] = []
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            files.append((path.relative_to(root).as_posix(), path))
    return files


def _file_fingerprint(path: Path) -> tuple[int, int, str]:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(64 * 1024), b""):
            digest.update(chunk)
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, digest.hexdigest()


def _is_hidden_system_local_path(workspace_root: Path, path: Path) -> bool:
    system_root = workspace_root / "workspace" / ".system"
    return path == system_root or system_root in path.parents


def _is_legacy_semantic_local_path(workspace_root: Path, path: Path) -> bool:
    semantic_root = workspace_root / "workspace" / "semantic"
    return path == semantic_root or semantic_root in path.parents


def _mutable_application_manifest(workspace_root: Path) -> dict[str, tuple[int, int, str]]:
    """Fingerprint only trees that a workspace operation is allowed to mutate."""
    manifest: dict[str, tuple[int, int, str]] = {}
    for directory_name in ("workspace", "outputs"):
        directory = workspace_root / directory_name
        for relative, path in _iter_application_files(directory):
            if _is_hidden_system_local_path(workspace_root, path) or _is_legacy_semantic_local_path(
                workspace_root, path
            ):
                continue
            manifest[f"{directory_name}/{relative}"] = _file_fingerprint(path)
    return manifest


def capture_mutable_manifest(workspace_root: Path | str) -> dict[str, tuple[int, int, str]]:
    """公开的 manifest 采集入口：命令执行前抓工作区基线，供间接写入归因使用。"""
    return _mutable_application_manifest(Path(workspace_root))


def _empty_observed_changes() -> dict[str, Any]:
    """每次返回全新结构：空结果对象若共享底层列表，调用方原地 append 会污染后续结果。"""
    return {"created": [], "updated": [], "deleted": [], "truncated": False}


def diff_mutable_manifests(
    previous: dict[str, tuple[int, int, str]] | None,
    current: dict[str, tuple[int, int, str]] | None,
) -> dict[str, Any]:
    """对比两次可变区 manifest，产出可见路径口径的间接写入变更归因。

    返回 ``{"created": [...], "updated": [...], "deleted": [...], "truncated": bool}``，
    路径为 ``/mnt/user-data/<workspace|outputs>/...`` 可见形式，与工具结果口径一致。
    任一为 None（无基线）时诚实返回空结果；空 dict 是「空工作区」的合法基线。
    """
    if previous is None or current is None:
        return _empty_observed_changes()
    created: list[str] = []
    updated: list[str] = []
    deleted: list[str] = []
    for relative, fingerprint in current.items():
        if relative not in previous:
            created.append(relative)
        elif previous[relative] != fingerprint:
            updated.append(relative)
    for relative in previous:
        if relative not in current:
            deleted.append(relative)
    truncated = False
    observed: dict[str, Any] = {}
    for key, entries in (("created", created), ("updated", updated), ("deleted", deleted)):
        entries.sort()
        if len(entries) > OBSERVED_CHANGES_LIST_LIMIT:
            entries = entries[:OBSERVED_CHANGES_LIST_LIMIT]
            truncated = True
        observed[key] = [f"{USER_DATA_VIRTUAL_ROOT}/{relative}" for relative in entries]
    observed["truncated"] = truncated
    return observed


__all__ = [
    "OBSERVED_CHANGES_LIST_LIMIT",
    "capture_mutable_manifest",
    "diff_mutable_manifests",
]
