"""通用智能体项目：配置、成员与运行权限编排。"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import io
import json
import os
import re
import shutil
import uuid
import zipfile
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn

from sqlalchemy.exc import IntegrityError

from apps.agent_app.agent_core.contracts.project_context import ProjectRuntimeContext
from utils.logger import get_logger
from utils.models import ChatDataProject, ChatDataProjectPermission
from utils.project_asset import (
    ProjectAssetBundle,
    ProjectAssetError,
    ProjectSourceSpec,
    dump_binding_values,
    list_project_source_candidates,
    parse_binding_values,
    project_source_specs,
    render_project_assets,
)
from utils.redis_lock import (
    file_lock,
    project_directory_lease_key,
    project_files_lease_key,
    redis_lease,
    redis_lease_enabled,
)
from utils.storage_paths import PROJECTS_DIR, project_dir
from utils.workspace_system_paths import (
    sanitize_project_directory_name,
    validate_project_directory_name,
)

from ..daos.project_dao import ProjectDao

logger = get_logger(__name__)

PROJECT_FILE_MAX_COUNT = 200
PROJECT_DIRECTORY_MAX_COUNT = 500
PROJECT_FILE_MAX_BYTES = 20 * 1024 * 1024
PROJECT_FILES_MAX_BYTES = 50 * 1024 * 1024
PROJECT_FILE_BINARY_PREFIX = "data:application/octet-stream;base64,"
PROJECT_FILE_TEXT_EXTENSIONS = frozenset({"txt", "md", "sql", "csv", "json", "xml", "yaml", "yml"})
PROJECT_FILE_BINARY_EXTENSIONS = frozenset({"docx", "xlsx", "pptx", "pdf", "png", "jpg", "jpeg", "webp", "gif"})
PROJECT_FILE_ALLOWED_EXTENSIONS = PROJECT_FILE_TEXT_EXTENSIONS | PROJECT_FILE_BINARY_EXTENSIONS
PROJECT_OFFICE_PREVIEW_EXTENSIONS = frozenset({"docx", "xlsx", "pptx"})
PROJECT_PLUGIN_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
PROJECT_FILE_SYSTEM_NAMES = frozenset({".DS_Store"})
ASSET_DIFF_PREVIEW_LIMIT = 50


def _is_project_system_file(name: str) -> bool:
    """macOS Finder 元数据文件，不属于项目内容。"""
    return name in PROJECT_FILE_SYSTEM_NAMES or name.startswith("._")


project_dao = ProjectDao()


class ProjectError(ValueError):
    """项目域可预期错误。"""


class ProjectNotFoundError(ProjectError):
    """项目不存在。"""


class ProjectPermissionError(ProjectError):
    """项目成员权限不足。"""


class ProjectValidationError(ProjectError):
    """项目配置非法。"""


class ProjectFileConflictError(ProjectError):
    """项目文件正在被其他节点修改。"""


def _json_list(value: str) -> list[str]:
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [str(item).strip() for item in data if str(item).strip()]


def _parse_bindings(raw: str) -> dict[str, str]:
    """解析项目绑定（JSON 文本）；空串视为空映射。

    ``bindings_json`` 是 text 列、没有 DB 默认值，手工 SQL 或数据导入插行仍可能
    留下空串，按空映射处理。其余非法 JSON 直接报错：绑定由内核写入，非法即代码
    缺陷，不能静默降级成目录型项目。
    """
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as err:
        raise ProjectValidationError(f"项目绑定不是合法 JSON: {err}") from err
    if not isinstance(data, dict):
        raise ProjectValidationError("项目绑定必须是键值对象")
    return {str(key).strip(): str(value).strip() for key, value in data.items() if str(key).strip()}


def _dump_bindings(bindings: Mapping[str, str]) -> str:
    """绑定序列化；键排序保证同一份绑定写出稳定文本。"""
    return json.dumps(dict(bindings), ensure_ascii=False, sort_keys=True)


def _source_specs_by_key() -> dict[str, ProjectSourceSpec]:
    """端口声明的来源，按绑定键索引。"""
    return {spec.binding_key: spec for spec in project_source_specs()}


def _source_label(bindings: Mapping[str, str]) -> str:
    """来源展示名，供后台显示项目来源；未绑定时为空。"""
    if not bindings:
        return ""
    spec = _source_specs_by_key().get(next(iter(bindings)))
    return spec.label if spec else ""


def _project_source(project: ChatDataProject) -> tuple[ProjectSourceSpec, str]:
    """项目绑定的来源声明与取值；未绑定或端口未声明该来源时抛校验错误。"""
    bindings = _parse_bindings(project.bindings_json)
    if not bindings:
        raise ProjectValidationError("项目未绑定来源，无需物化资产")
    binding_key, binding_value = next(iter(bindings.items()))
    spec = _source_specs_by_key().get(binding_key)
    if spec is None:
        raise ProjectValidationError(f"未声明的项目来源: {binding_key}")
    return spec, binding_value


async def list_project_source_options() -> list[dict[str, Any]]:
    """来源声明与候选列表，供后台创建项目时选择来源。"""
    options: list[dict[str, Any]] = []
    for spec in project_source_specs():
        candidates = await list_project_source_candidates(spec.binding_key)
        options.append(
            {
                "binding_key": spec.binding_key,
                "label": spec.label,
                "candidates": [{"value": item.value, "label": item.label} for item in candidates],
            }
        )
    return options


def _format_time(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""


def _project_file_binary_bytes(content: str) -> bytes | None:
    if not content.startswith(PROJECT_FILE_BINARY_PREFIX):
        return None
    payload = content[len(PROJECT_FILE_BINARY_PREFIX) :]
    try:
        return base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error) as err:
        raise ValueError("项目文件二进制内容非法") from err


def _project_file_extension(path: str) -> str:
    return PurePosixPath(path).suffix.lower().lstrip(".")


def _normalize_project_file_path(raw_path: str) -> str:
    path = str(raw_path or "").strip().replace("\\", "/")
    if not path:
        raise ProjectValidationError("项目文件路径不能为空")
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or any(part in {"", "."} for part in pure.parts):
        raise ProjectValidationError(f"项目文件路径非法: {raw_path!r}")
    normalized = pure.as_posix()
    if ".system" in pure.parts:
        raise ProjectValidationError("项目文件不能写入 .system 系统目录")
    extension = _project_file_extension(normalized)
    if extension not in PROJECT_FILE_ALLOWED_EXTENSIONS:
        raise ProjectValidationError(f"不支持的项目文件类型: {extension or '(无后缀)'}")
    return normalized


def _normalize_project_directory_path(raw_path: str) -> str:
    path = str(raw_path or "").strip().replace("\\", "/")
    if not path:
        raise ProjectValidationError("项目目录路径不能为空")
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or any(part in {"", "."} for part in pure.parts):
        raise ProjectValidationError(f"项目目录路径非法: {raw_path!r}")
    if ".system" in pure.parts:
        raise ProjectValidationError("项目目录不能使用 .system 系统目录")
    return pure.as_posix()


def _normalize_project_files(files: dict[str, str] | None) -> dict[str, str] | None:
    """校验全量文件映射；None 表示「不改动文件」，原样透传。"""
    if files is None:
        return None
    if not isinstance(files, dict):
        raise ProjectValidationError("project_files 必须是对象")
    if len(files) > PROJECT_FILE_MAX_COUNT:
        raise ProjectValidationError(f"项目文件最多 {PROJECT_FILE_MAX_COUNT} 个")
    normalized: dict[str, str] = {}
    total_bytes = 0
    for raw_path, raw_content in files.items():
        path = _normalize_project_file_path(raw_path)
        if not isinstance(raw_content, str):
            raise ProjectValidationError(f"项目文件内容必须是字符串: {path}")
        try:
            binary_content = _project_file_binary_bytes(raw_content)
        except ValueError as err:
            raise ProjectValidationError(f"{err}: {path}") from err
        size = len(binary_content) if binary_content is not None else len(raw_content.encode("utf-8"))
        if size > PROJECT_FILE_MAX_BYTES:
            raise ProjectValidationError(f"单个项目文件不能超过 {PROJECT_FILE_MAX_BYTES // 1024}KB: {path}")
        total_bytes += size
        if total_bytes > PROJECT_FILES_MAX_BYTES:
            raise ProjectValidationError(f"项目文件总大小不能超过 {PROJECT_FILES_MAX_BYTES // (1024 * 1024)}MB")
        normalized[path] = raw_content
    return normalized


def _safe_project_file_target(root: Path, relative_path: str) -> Path:
    root = root.resolve()
    target = (root / PurePosixPath(relative_path)).resolve(strict=False)
    if target != root and root not in target.parents:
        raise ProjectValidationError(f"项目文件路径越界: {relative_path}")
    return target


def _write_project_file(root: Path, relative_path: str, content: str) -> None:
    target = _safe_project_file_target(root, relative_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # 临时文件放在项目目录外：避免写入瞬间把 .xxx.tmp 暴露给只读挂载的智能体
    temporary = root.parent / f".{uuid.uuid4().hex}.tmp"
    try:
        binary_content = _project_file_binary_bytes(content)
        if binary_content is None:
            temporary.write_text(content, encoding="utf-8")
        else:
            temporary.write_bytes(binary_content)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _replace_project_files_sync(project_directory: str, files: dict[str, str]) -> None:
    root = project_dir(project_directory)
    parent = root.parent
    parent.mkdir(parents=True, exist_ok=True)
    stage = parent / f".{root.name}.{uuid.uuid4().hex}.tmp"
    backup = parent / f".{root.name}.{uuid.uuid4().hex}.bak"
    stage.mkdir()
    try:
        for relative_path, content in sorted(files.items()):
            _write_project_file(stage, relative_path, content)
        if root.exists():
            os.replace(root, backup)
        os.replace(stage, root)
        if backup.exists():
            shutil.rmtree(backup)
    except Exception:
        if backup.exists():
            if root.exists():
                shutil.rmtree(root)
            os.replace(backup, root)
        raise
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def _read_project_files_sync(project_directory: str) -> dict[str, str]:
    root = project_dir(project_directory)
    if not root.is_dir():
        return {}
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file() or _is_project_system_file(path.name):
            continue
        relative_path = path.relative_to(root).as_posix()
        data = path.read_bytes()
        if _project_file_extension(relative_path) in PROJECT_FILE_TEXT_EXTENSIONS:
            try:
                files[relative_path] = data.decode("utf-8")
            except UnicodeDecodeError as err:
                raise ProjectValidationError(f"项目文本文件不是 UTF-8 编码: {relative_path}") from err
        else:
            files[relative_path] = PROJECT_FILE_BINARY_PREFIX + base64.b64encode(data).decode("ascii")
    return files


def _count_project_files_sync(project_directory: str) -> int:
    root = project_dir(project_directory)
    if not root.is_dir():
        return 0
    return sum(
        1
        for path in root.rglob("*")
        if not path.is_symlink() and path.is_file() and not _is_project_system_file(path.name)
    )


def _remove_project_files_sync(project_directory: str) -> None:
    root = project_dir(project_directory)
    if root.exists():
        shutil.rmtree(root)
    parent = root.parent
    if parent.exists() and not any(parent.iterdir()):
        parent.rmdir()


async def _replace_project_files(project_directory: str, files: dict[str, str]) -> None:
    await asyncio.to_thread(_replace_project_files_sync, project_directory, files)


async def _read_project_files(project_directory: str) -> dict[str, str]:
    return await asyncio.to_thread(_read_project_files_sync, project_directory)


async def _count_project_files(project_directory: str) -> int:
    return await asyncio.to_thread(_count_project_files_sync, project_directory)


async def _remove_project_files(project_directory: str) -> None:
    await asyncio.to_thread(_remove_project_files_sync, project_directory)


def _project_file_entries_sync(project_directory: str) -> list[tuple[str, int, float]]:
    """返回 (相对路径, 字节数, mtime)；只统计真实文件，跳过符号链接与目录。"""
    root = project_dir(project_directory)
    if not root.is_dir():
        return []
    entries: list[tuple[str, int, float]] = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file() or _is_project_system_file(path.name):
            continue
        stat = path.stat()
        entries.append((path.relative_to(root).as_posix(), stat.st_size, stat.st_mtime))
    return entries


def _project_file_entry(path: str, size: int, mtime: float) -> dict[str, Any]:
    return {
        "path": path,
        "size": size,
        "update_time": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
    }


def _project_file_entry_sync(root: Path, relative_path: str) -> dict[str, Any]:
    stat = _safe_project_file_target(root, relative_path).stat()
    return _project_file_entry(relative_path, stat.st_size, stat.st_mtime)


def _project_directory_entries_sync(project_directory: str) -> list[dict[str, str]]:
    """返回项目内全部真实目录，包含空目录并排除符号链接。"""
    root = project_dir(project_directory)
    if not root.is_dir():
        return []
    return [
        {"path": path.relative_to(root).as_posix()}
        for path in sorted(root.rglob("*"))
        if not path.is_symlink() and path.is_dir()
    ]


async def _list_project_file_entries(project_directory: str) -> list[dict[str, Any]]:
    entries = await asyncio.to_thread(_project_file_entries_sync, project_directory)
    return [_project_file_entry(*entry) for entry in entries]


async def _list_project_directory_entries(project_directory: str) -> list[dict[str, str]]:
    return await asyncio.to_thread(_project_directory_entries_sync, project_directory)


def _remove_project_file_sync(root: Path, relative_path: str) -> None:
    target = _safe_project_file_target(root, relative_path)
    if not target.is_file():
        raise ProjectValidationError(f"项目文件不存在: {relative_path}")
    target.unlink()


def _write_project_file_with_source_sync(
    root: Path,
    relative_path: str,
    content: str,
    original_path: str,
) -> None:
    """写入目标文件后删除改名源文件；调用方必须持有项目写锁。"""
    source = _safe_project_file_target(root, original_path)
    if original_path != relative_path and not source.is_file():
        raise ProjectValidationError(f"项目文件不存在: {original_path}")
    _write_project_file(root, relative_path, content)
    if original_path != relative_path:
        source.unlink()


def _create_project_directory_sync(root: Path, relative_path: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    target = _safe_project_file_target(root, relative_path)
    if target.exists():
        if target.is_dir():
            raise ProjectValidationError(f"项目目录已存在: {relative_path}")
        raise ProjectValidationError(f"同名项目文件已存在: {relative_path}")
    try:
        target.mkdir(parents=True, exist_ok=False)
    except OSError as err:
        raise ProjectValidationError(f"项目目录创建失败: {relative_path}") from err


def _remove_project_directory_sync(root: Path, relative_path: str) -> None:
    target = _safe_project_file_target(root, relative_path)
    if target.is_symlink() or not target.is_dir():
        raise ProjectValidationError(f"项目目录不存在: {relative_path}")
    shutil.rmtree(target)


def _move_project_node_sync(
    root: Path,
    source_path: str,
    target_path: str,
) -> str:
    """在同一项目根内移动文件或目录，并返回节点类型。"""
    source = _safe_project_file_target(root, source_path)
    target = _safe_project_file_target(root, target_path)
    if source.is_symlink() or not (source.is_file() or source.is_dir()):
        raise ProjectValidationError(f"项目文件或目录不存在: {source_path}")
    if target.exists() or target.is_symlink():
        raise ProjectValidationError(f"目标路径已存在: {target_path}")
    if not target.parent.is_dir():
        raise ProjectValidationError(f"目标目录不存在: {target.parent.relative_to(root).as_posix()}")
    if source.is_dir() and source in target.parents:
        raise ProjectValidationError("项目目录不能移动到自身内部")
    node_type = "dir" if source.is_dir() else "file"
    try:
        source.rename(target)
    except OSError as err:
        raise ProjectValidationError(f"项目文件或目录移动失败: {source_path} -> {target_path}") from err
    return node_type


def _read_project_file_content_sync(target: Path, relative_path: str) -> dict[str, Any]:
    data = target.read_bytes()
    if _project_file_extension(relative_path) in PROJECT_FILE_TEXT_EXTENSIONS:
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError as err:
            raise ProjectValidationError(f"项目文本文件不是 UTF-8 编码: {relative_path}") from err
    else:
        content = PROJECT_FILE_BINARY_PREFIX + base64.b64encode(data).decode("ascii")
    return {"path": relative_path, "content": content, "size": len(data)}


def _build_project_zip_sync(root: Path) -> bytes:
    """按完整目录结构打包项目文件，保留空目录，跳过符号链接。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        base = root.resolve()
        if not base.is_dir():
            return buffer.getvalue()
        for current, dir_names, file_names in os.walk(base):
            dir_names.sort()
            file_names.sort()
            current_path = Path(current)
            relative_dir = current_path.relative_to(base).as_posix()
            # 不跟随符号链接目录，避免把项目外文件打进压缩包
            dir_names[:] = [name for name in dir_names if not (current_path / name).is_symlink()]
            file_names[:] = [name for name in file_names if not _is_project_system_file(name)]
            if relative_dir != ".":
                archive.writestr(f"{relative_dir}/", "")
            for name in file_names:
                file_path = current_path / name
                if file_path.is_symlink():
                    continue
                archive.write(
                    file_path,
                    arcname=f"{relative_dir}/{name}" if relative_dir != "." else name,
                )
    return buffer.getvalue()


@asynccontextmanager
async def _project_write_lock(project_id: str) -> AsyncIterator[None]:
    """项目文件写互斥：Redis 启用时 fail-closed，未启用才降级同机文件锁。"""
    if redis_lease_enabled():
        async with redis_lease(project_files_lease_key(project_id)) as leased:
            if not leased:
                raise ProjectFileConflictError("项目文件正在写入，请稍后重试")
            yield
        return
    # 锁文件放在项目目录之外，删除项目时不会被一并清掉
    lock_path = PROJECTS_DIR / ".locks" / f"{project_id}.lock"
    async with file_lock(lock_path):
        yield


@asynccontextmanager
async def _project_directory_lock(project_directory: str) -> AsyncIterator[None]:
    """目录粒度互斥：同名物理目录的创建与首次定名必须串行。

    项目锁只按 ``project_id`` 互斥，无法拦住「两个不同项目抢同一个目录名」；
    这里按目录名加锁，保证竞争失败方在写文件之前就被拒绝。
    """
    if redis_lease_enabled():
        async with redis_lease(project_directory_lease_key(project_directory)) as leased:
            if not leased:
                raise ProjectFileConflictError("项目目录正在初始化，请稍后重试")
            yield
        return
    digest = hashlib.sha1(project_directory.encode("utf-8")).hexdigest()
    async with file_lock(PROJECTS_DIR / ".locks" / f"dir_{digest}.lock"):
        yield


async def _write_project_file_locked(
    project_directory: str,
    *,
    file_path: str,
    content: str,
    original_path: str = "",
) -> dict[str, Any]:
    """在项目写锁内新增、覆盖或改名单个文件，并按最终状态检查配额。"""
    normalized, size = _normalize_project_file_write(file_path, content)
    normalized_original = _normalize_project_file_path(original_path) if original_path else normalized
    root = project_dir(project_directory)
    entries = await asyncio.to_thread(_project_file_entries_sync, project_directory)
    sizes = {path: entry_size for path, entry_size, _ in entries}
    source_exists = normalized_original in sizes
    target_exists = normalized in sizes
    if normalized_original != normalized and not source_exists:
        raise ProjectValidationError(f"项目文件不存在: {normalized_original}")

    if normalized_original == normalized:
        final_count = len(entries) + (0 if target_exists else 1)
        final_size = sum(sizes.values()) - sizes.get(normalized, 0) + size
    else:
        final_count = len(entries) - 1 - int(target_exists) + 1
        final_size = sum(sizes.values()) - sizes.get(normalized_original, 0) - sizes.get(normalized, 0) + size
    if final_count > PROJECT_FILE_MAX_COUNT:
        raise ProjectValidationError(f"项目文件最多 {PROJECT_FILE_MAX_COUNT} 个")
    if final_size > PROJECT_FILES_MAX_BYTES:
        raise ProjectValidationError(f"项目文件总大小不能超过 {PROJECT_FILES_MAX_BYTES // (1024 * 1024)}MB")

    await asyncio.to_thread(
        _write_project_file_with_source_sync,
        root,
        normalized,
        content,
        normalized_original,
    )
    return await asyncio.to_thread(_project_file_entry_sync, root, normalized)


async def _delete_project_file_locked(project_directory: str, file_path: str) -> None:
    normalized = _normalize_project_file_path(file_path)
    await asyncio.to_thread(
        _remove_project_file_sync,
        project_dir(project_directory),
        normalized,
    )


def _normalize_plugin_names(plugin_names: list[str] | None) -> list[str]:
    normalized: list[str] = []
    for raw_name in plugin_names or []:
        name = str(raw_name or "").strip()
        if not PROJECT_PLUGIN_NAME_PATTERN.fullmatch(name):
            raise ProjectValidationError(f"插件名非法: {raw_name!r}")
        if name not in normalized:
            normalized.append(name)
    return normalized


def _normalize_binding_value(raw: Any) -> str:
    """绑定值归一：接受字符串或字符串数组，统一编码成 JSON 数组字符串。

    存储口径统一为数组（单值也是数组），编码与读取共用 ``utils.project_asset``，
    两侧 app 不各写一份。
    """
    if isinstance(raw, (list, tuple, set)):
        return dump_binding_values(raw)
    text = str(raw or "").strip()
    return dump_binding_values([text]) if text else ""


def _normalize_bindings(raw: Any) -> dict[str, str]:
    """项目来源绑定：最多一个键，且键必须由业务端口声明过。

    空绑定（目录型项目）不查端口声明，只有真正绑定来源时才要求端口已装配。
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ProjectValidationError("bindings 必须是键值对象")
    bindings = {str(key).strip(): _normalize_binding_value(value) for key, value in raw.items() if str(key).strip()}
    bindings = {key: value for key, value in bindings.items() if value}
    if not bindings:
        return {}
    if len(bindings) > 1:
        raise ProjectValidationError("一个项目最多绑定一个来源")
    specs = _source_specs_by_key()
    for key in bindings:
        if key not in specs:
            raise ProjectValidationError(f"未声明的项目来源: {key}")
    return bindings


def _normalize_project_payload(payload: Any) -> dict[str, Any]:
    data = payload.model_dump() if hasattr(payload, "model_dump") else dict(payload or {})
    try:
        project_name = validate_project_directory_name(str(data.get("project_name") or ""))
    except ValueError as exc:
        raise ProjectValidationError(str(exc)) from exc
    return {
        "project_name": project_name,
        "description": str(data.get("description") or "").strip(),
        "project_files": _normalize_project_files(data.get("project_files")),
        "plugin_names": _normalize_plugin_names(data.get("plugin_names")),
        "bindings": _normalize_bindings(data.get("bindings")),
    }


def _normalize_project_file_write(file_path: str, content: str) -> tuple[str, int]:
    normalized = _normalize_project_file_path(file_path)
    if not isinstance(content, str):
        raise ProjectValidationError(f"项目文件内容必须是字符串: {normalized}")
    try:
        binary_content = _project_file_binary_bytes(content)
    except ValueError as err:
        raise ProjectValidationError(f"{err}: {normalized}") from err
    size = len(binary_content) if binary_content is not None else len(content.encode("utf-8"))
    if size > PROJECT_FILE_MAX_BYTES:
        raise ProjectValidationError(f"单个项目文件不能超过 {PROJECT_FILE_MAX_BYTES // 1024}KB: {normalized}")
    return normalized, size


def _normalize_file_mutations(
    changes: list[Any],
    delete_paths: list[str],
) -> tuple[list[dict[str, str]], list[str]]:
    normalized_changes: list[dict[str, str]] = []
    targets: set[str] = set()
    for raw in changes:
        item = raw.model_dump() if hasattr(raw, "model_dump") else dict(raw or {})
        path, _ = _normalize_project_file_write(str(item.get("path") or ""), str(item.get("content") or ""))
        if path in targets:
            raise ProjectValidationError(f"项目文件目标路径重复: {path}")
        targets.add(path)
        original_path = str(item.get("original_path") or "").strip()
        normalized_original = _normalize_project_file_path(original_path) if original_path else ""
        normalized_changes.append(
            {
                "path": path,
                "content": str(item.get("content") or ""),
                "original_path": normalized_original,
            }
        )
    normalized_deletes = [_normalize_project_file_path(path) for path in delete_paths]
    if len(set(normalized_deletes)) != len(normalized_deletes):
        raise ProjectValidationError("待删除项目文件路径重复")
    deleted = set(normalized_deletes)
    if targets & deleted:
        raise ProjectValidationError("同一项目文件不能同时写入和删除")
    _validate_file_rename_conflicts(normalized_changes, targets, deleted)
    return normalized_changes, normalized_deletes


def _validate_file_rename_conflicts(
    changes: list[dict[str, str]],
    targets: set[str],
    delete_paths: set[str],
) -> None:
    """拒绝同批变更中的改名源复用，避免处理顺序改变最终文件内容。"""
    rename_sources = [
        change["original_path"]
        for change in changes
        if change["original_path"] and change["original_path"] != change["path"]
    ]
    if len(set(rename_sources)) != len(rename_sources):
        raise ProjectValidationError("同一项目文件不能在多笔改名中重复作为源文件")
    source_paths = set(rename_sources)
    if source_paths & targets:
        raise ProjectValidationError("改名源不能同时作为本批次其他文件的目标路径")
    if source_paths & delete_paths:
        raise ProjectValidationError("同一项目文件不能同时改名和删除")


def _project_storage_directory(project: ChatDataProject) -> str:
    """项目物理目录名，同时是用户可见目录名与智能体挂载名。

    ``project_directory`` 由创建/首次导入定名。旧数据必须先执行
    ``scripts/migrate_project_directories.py``；为空说明尚未迁移，这里直接报错，
    不回退到 ``project_id``，避免读写到错误的物理目录。
    """
    directory = project.project_directory
    if not directory:
        raise ProjectValidationError("项目目录未初始化，请先执行项目目录迁移")
    return directory


def _raise_project_unique_error(
    err: IntegrityError,
    *,
    project_name: str = "",
    project_directory: str = "",
) -> NoReturn:
    """把未删除项目的唯一索引冲突转成业务校验错误；无法识别时原样抛出。"""
    message = str(getattr(err, "orig", err))
    if "uniq_project_name" in message:
        raise ProjectValidationError(f"项目名已存在: {project_name}" if project_name else "项目名已存在") from err
    if "uniq_project_directory" in message:
        raise ProjectValidationError(
            f"项目目录已存在: {project_directory}" if project_directory else "项目目录已存在"
        ) from err
    raise err


def _project_directory_has_content(root: Path) -> bool:
    """存储根下是否有用户内容；系统文件（``.DS_Store`` 等）不算。"""
    if not root.is_dir():
        return False
    return any(not entry.name.startswith(".") and not _is_project_system_file(entry.name) for entry in root.iterdir())


def _project_upload_top_directory(paths: Any) -> str:
    """返回一组上传路径公共的一级目录名；没有一级目录时返回空串。

    目录导入时浏览器会把所选文件夹名带进每个相对路径；一次只能确定一个
    上传目录，出现多个说明批次不合法。
    """
    tops: set[str] = set()
    for path in paths:
        parts = PurePosixPath(str(path)).parts
        if len(parts) > 1:
            tops.add(parts[0])
    if len(tops) > 1:
        raise ProjectValidationError("一次只能上传一个目录")
    return next(iter(tops), "")


def _strip_upload_prefix(path: str, mount_name: str) -> str:
    """去掉上传路径中的挂载目录前缀；路径不在该目录下时原样返回。"""
    if not mount_name:
        return path
    parts = PurePosixPath(path).parts
    if len(parts) > 1 and parts[0] == mount_name:
        return PurePosixPath(*parts[1:]).as_posix()
    return path


def _is_project_directory_established(project: ChatDataProject) -> bool:
    """项目存储根下是否已有内容。

    新建的空项目在首次导入目录时用上传文件夹名确定 ``project_directory``；
    一旦根下已有内容，就保持现有目录，不再改名。
    """
    return _project_directory_has_content(project_dir(_project_storage_directory(project)))


async def _establish_project_directory(
    project: ChatDataProject,
    directory_name: str,
    *,
    user_id: str,
    user_name: str,
) -> str:
    """首次导入目录时把项目存储根定名为上传目录，返回最终目录名。"""
    try:
        name = validate_project_directory_name(directory_name)
    except ValueError as exc:
        raise ProjectValidationError(str(exc)) from exc
    async with _project_directory_lock(name):
        await _establish_project_directory_locked(project, name, user_id=user_id, user_name=user_name)
    project.project_directory = name
    return name


async def _establish_project_directory_locked(
    project: ChatDataProject,
    name: str,
    *,
    user_id: str,
    user_name: str,
) -> None:
    """在目录锁内复查并定名；同名目录只能被一个项目占用。"""
    current = project_dir(_project_storage_directory(project))
    if current.name == name:
        return
    target = project_dir(name)
    if await project_dao.get_active_by_directory(name, exclude_project_id=project.project_id):
        raise ProjectValidationError(f"项目目录已存在: {name}")
    if target.exists():
        raise ProjectValidationError(f"项目目录已存在: {name}")
    if _project_directory_has_content(current):
        raise ProjectValidationError("项目目录已有内容，无法确定上传目录")
    if current.exists():
        await asyncio.to_thread(shutil.rmtree, current)
    try:
        await project_dao.update_project_directory(
            project_id=project.project_id,
            project_directory=name,
            operator_id=user_id,
            operator_name=user_name,
            now=datetime.now(),
        )
    except IntegrityError as err:
        _raise_project_unique_error(err, project_directory=name)


async def _project_to_dict(
    project: ChatDataProject,
    *,
    permission: ChatDataProjectPermission | None = None,
    include_files: bool = True,
) -> dict[str, Any]:
    """项目视图：详情只返回文件清单（路径/大小/更新时间），正文按需走单文件接口。"""
    storage_directory = _project_storage_directory(project)
    bindings = _parse_bindings(project.bindings_json)
    result: dict[str, Any] = {
        "plugin_names": _json_list(project.plugin_names_json),
        "project_file_count": 0,
        "directory_count": 0,
    }
    if include_files:
        file_entries = await _list_project_file_entries(storage_directory)
        directory_entries = await _list_project_directory_entries(storage_directory)
        result["project_file_count"] = len(file_entries)
        result["directory_count"] = len(directory_entries)
        result["project_files"] = file_entries
        result["project_directories"] = directory_entries
    else:
        result["project_file_count"] = await _count_project_files(storage_directory)
        result["directory_count"] = len(await _list_project_directory_entries(storage_directory))
    return {
        "project_id": project.project_id,
        "project_name": project.project_name,
        "project_directory": storage_directory,
        "description": project.project_description or "",
        "owner_user_id": project.owner_user_id,
        "owner_user_name": project.owner_user_name,
        "has_access": permission is not None,
        "bindings": bindings,
        "source_label": _source_label(bindings),
        "create_time": _format_time(project.create_time),
        "update_time": _format_time(project.update_time),
        **result,
    }


def _ensure_permission(project_id: str, permission: ChatDataProjectPermission | None) -> ChatDataProjectPermission:
    if permission is None:
        raise ProjectPermissionError(f"无权访问项目: {project_id}")
    return permission


def build_project_runtime_context(
    project: ChatDataProject,
) -> ProjectRuntimeContext:
    """构造运行上下文；文件正文留在项目文件目录，不进入数据库或 checkpoint。

    ``project_directory`` 即用户上传的一级目录：它同时是物理存储根和智能体
    可见的挂载名。新建项目尚未导入目录时以项目名作为占位目录。
    """
    storage_directory = _project_storage_directory(project)
    return ProjectRuntimeContext(
        project_id=project.project_id,
        project_name=project.project_name,
        owner_user_id=project.owner_user_id,
        project_root=str(project_dir(storage_directory)),
        project_directory_name=storage_directory,
        plugin_names=tuple(_json_list(project.plugin_names_json)),
        # 绑定原样透传，内核不解读键的业务含义；空映射即目录型项目。
        bindings=_parse_bindings(project.bindings_json),
    )


async def _ensure_project_name_available(project_name: str, *, exclude_project_id: str = "") -> None:
    """项目名在未删除项目中唯一。"""
    if await project_dao.get_active_by_name(project_name, exclude_project_id=exclude_project_id):
        raise ProjectValidationError(f"项目名已存在: {project_name}")


async def _ensure_project_directory_available(project_directory: str, *, exclude_project_id: str = "") -> None:
    """项目物理目录在未删除项目中唯一，避免多个项目共用同一目录。"""
    if await project_dao.get_active_by_directory(project_directory, exclude_project_id=exclude_project_id):
        raise ProjectValidationError(f"项目目录已存在: {project_directory}")


async def _render_project_assets(
    binding_key: str,
    binding_value: str,
    *,
    user_id: str,
    user_name: str,
) -> ProjectAssetBundle:
    """按绑定渲染来源资产，失败统一转项目校验错误，调用方不会落半套文件。"""
    try:
        bundle = await render_project_assets(
            binding_key,
            binding_value,
            user_id=user_id,
            operator_name=user_name,
        )
    except ProjectAssetError as exc:
        raise ProjectValidationError(f"项目资产物化失败: {exc}") from exc
    if not bundle.files:
        raise ProjectValidationError("项目资产物化结果为空，请检查来源配置")
    if len(bundle.files) > PROJECT_FILE_MAX_COUNT:
        raise ProjectValidationError(f"项目资产文件超过项目上限 {PROJECT_FILE_MAX_COUNT} 个")
    return bundle


def _project_directory_from_bundle(bundle: ProjectAssetBundle) -> str:
    """来源型项目的物理目录由端口给定，内核做目录名规范化与合法性校验。

    端口返回空目录名表示来源名不能作为目录名（例如来源非独占、可被多个项目共用），
    此时回落成项目名，与目录型项目的定名规则一致。
    """
    if not str(bundle.directory_name or "").strip():
        return ""
    try:
        return sanitize_project_directory_name(bundle.directory_name)
    except ValueError as exc:
        raise ProjectValidationError(f"来源名不能作为项目目录: {exc}") from exc


async def _ensure_source_available(
    spec: ProjectSourceSpec,
    value: str,
    *,
    exclude_project_id: str = "",
) -> None:
    """独占来源的值在未删除项目内唯一；非独占来源或空值直接跳过。

    绑定存的是 JSON 文本，无法走列等值查询，这里取未删除项目的绑定行解析比对。
    一个绑定值可以是多个来源值（如多个数据源组），独占约束按集合不相交判断：
    任意一个来源值已经属于别的项目就拒绝，保证一个来源值仍只归属一个项目。
    """
    requested = set(parse_binding_values(value))
    if not spec.exclusive or not requested:
        return
    label = spec.label or spec.binding_key
    for project_id, project_name, bindings_json in await project_dao.list_active_binding_rows():
        if exclude_project_id and project_id == exclude_project_id:
            continue
        existing = set(parse_binding_values(_parse_bindings(bindings_json).get(spec.binding_key) or ""))
        if existing & requested:
            raise ProjectValidationError(
                f"该{label}已创建项目: {project_name}（{project_id}），一个{label}只允许一个项目"
            )


async def _prepare_asset_project(
    binding_key: str,
    binding_value: str,
    *,
    user_id: str,
    user_name: str,
) -> tuple[dict[str, str], str]:
    """渲染来源资产并推导物理目录；返回 (项目文件, 项目目录名)。"""
    bundle = await _render_project_assets(
        binding_key,
        binding_value,
        user_id=user_id,
        user_name=user_name,
    )
    return bundle.files, _project_directory_from_bundle(bundle)


def _normalize_uploaded_project_files(
    project_files: dict[str, str],
) -> tuple[dict[str, str], str]:
    """目录型项目：上传的一级目录同时作物理目录；只有根级散文件时不建上传目录。"""
    upload_directory = _project_upload_top_directory(project_files)
    if not upload_directory:
        return project_files, ""
    if any(len(PurePosixPath(path).parts) == 1 for path in project_files):
        raise ProjectValidationError("项目文件必须位于同一个一级目录下")
    stripped = {_strip_upload_prefix(path, upload_directory): content for path, content in project_files.items()}
    return stripped, upload_directory


async def _resolve_project_source(
    bindings: Mapping[str, str],
    project_files: dict[str, str],
    *,
    user_id: str,
    user_name: str,
) -> tuple[dict[str, str], str]:
    """解析项目来源：来源型先查重再物化，目录型按上传目录归一。"""
    if not bindings:
        return _normalize_uploaded_project_files(project_files)
    binding_key, binding_value = next(iter(bindings.items()))
    spec = _source_specs_by_key()[binding_key]
    # 先查重再渲染：重复创建不必付一次全量物化成本
    await _ensure_source_available(spec, binding_value)
    return await _prepare_asset_project(
        binding_key,
        binding_value,
        user_id=user_id,
        user_name=user_name,
    )


async def create_project(payload: Any, *, user_id: str, user_name: str) -> dict[str, Any]:
    """创建项目；负责人仅作元信息，不自动授予成员权限。

    项目来源二选一：绑定来源时创建即物化该来源的资产文件，物理目录默认取项目名
    （来源名可被多个项目共用，不再作为目录名）；否则按上传目录建立目录型项目，上传的
    一级目录直接作为项目物理目录和挂载名。
    """
    data = _normalize_project_payload(payload)
    if not data["project_name"]:
        raise ProjectValidationError("project_name 不能为空")
    if not str(user_name or "").strip():
        raise ProjectValidationError("当前用户缺少用户名，无法创建项目")
    project_name = data["project_name"]
    bindings = data["bindings"]
    project_files = data["project_files"] or {}
    if bindings and project_files:
        raise ProjectValidationError("来源型项目不能同时提交项目文件，项目来源只能二选一")
    project_files, project_directory = await _resolve_project_source(
        bindings,
        project_files,
        user_id=user_id,
        user_name=user_name,
    )
    project_directory = project_directory or project_name
    try:
        project_directory = validate_project_directory_name(project_directory)
    except ValueError as exc:
        raise ProjectValidationError(f"项目目录名非法: {exc}") from exc
    async with _project_directory_lock(project_directory):
        await _ensure_project_name_available(project_name)
        if bindings:
            # 目录锁内二次查重：并发创建同一来源的项目时只允许一个成功
            binding_key, binding_value = next(iter(bindings.items()))
            await _ensure_source_available(_source_specs_by_key()[binding_key], binding_value)
        await _ensure_project_directory_available(project_directory)
        if _project_directory_has_content(project_dir(project_directory)):
            raise ProjectValidationError(f"项目目录已存在且不为空，请先清理: {project_directory}")
        now = datetime.now()
        project_id = uuid.uuid4().hex
        await _replace_project_files(project_directory, project_files)
        try:
            project = await project_dao.create_project(
                project_id=project_id,
                project_name=project_name,
                project_directory=project_directory,
                description=data["description"],
                owner_user_id=user_id,
                owner_user_name=user_name,
                plugin_names_json=json.dumps(data["plugin_names"], ensure_ascii=False),
                now=now,
                bindings_json=_dump_bindings(bindings),
            )
        except Exception as err:
            await _remove_project_files(project_directory)
            if isinstance(err, IntegrityError):
                _raise_project_unique_error(
                    err,
                    project_name=project_name,
                    project_directory=project_directory,
                )
            raise
    # 负责人只是元信息，权限只来自项目授权表；创建人需要被显式授权后才能使用项目。
    return await _project_to_dict(project, permission=None)


def _read_asset_scope_sync(project_directory: str, scope_dir: str) -> dict[str, str]:
    """读取端口声明范围内的现有资产文件，用于刷新差异；范围外的用户文件不受影响。"""
    root = project_dir(project_directory)
    scope = root / scope_dir if scope_dir else root
    if not scope.is_dir():
        return {}
    contents: dict[str, str] = {}
    for path in sorted(scope.rglob("*")):
        if path.is_symlink() or not path.is_file() or _is_project_system_file(path.name):
            continue
        contents[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8", errors="replace")
    return contents


def _read_asset_contents_sync(project_directory: str, paths: list[str]) -> dict[str, str]:
    """读取指定相对路径的文件原文；缺失文件直接跳过（资产文件都是文本）。"""
    root = project_dir(project_directory)
    contents: dict[str, str] = {}
    for path in paths:
        target = _safe_project_file_target(root, path)
        if target.is_file():
            contents[path] = target.read_text(encoding="utf-8", errors="replace")
    return contents


def _asset_diff(files: dict[str, str], disk: dict[str, str]) -> dict[str, list[str]]:
    """平台渲染结果与项目现有文件的差异。

    不落文件指纹：磁盘内容与渲染一致视为无变化；不一致一律视为「可能被人工修改」，
    需要显式确认才覆盖；平台不再生成但磁盘仍存在的文件进待删除，同样需要确认。
    """
    added = sorted(path for path in files if path not in disk)
    changed = sorted(path for path in files if path in disk and disk[path] != files[path])
    deleted = sorted(path for path in disk if path not in files)
    return {"added": added, "changed": changed, "deleted": deleted}


async def _load_asset_render(
    project: ChatDataProject,
    *,
    user_id: str,
    user_name: str,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """渲染资产并计算差异；返回 (渲染文件, 差异)。"""
    spec, binding_value = _project_source(project)
    bundle = await _render_project_assets(
        spec.binding_key,
        binding_value,
        user_id=user_id,
        user_name=user_name,
    )
    disk = await asyncio.to_thread(
        _read_asset_scope_sync,
        _project_storage_directory(project),
        spec.asset_scope_dir,
    )
    return bundle.files, _asset_diff(bundle.files, disk)


def _asset_diff_payload(
    project: ChatDataProject,
    files: dict[str, str],
    diff: dict[str, list[str]],
) -> dict[str, Any]:
    """资产差异响应：列表按上限截断，完整计数单独返回，供后台确认弹窗展示。"""
    counts = {key: len(value) for key, value in diff.items()}
    bindings = _parse_bindings(project.bindings_json)
    payload: dict[str, Any] = {
        "project_id": project.project_id,
        "bindings": bindings,
        "source_label": _source_label(bindings),
        "rendered_file_count": len(files),
        "counts": counts,
        "truncated": any(len(value) > ASSET_DIFF_PREVIEW_LIMIT for value in diff.values()),
    }
    for key, value in diff.items():
        payload[key] = value[:ASSET_DIFF_PREVIEW_LIMIT]
    return payload


def _ensure_asset_project(project: ChatDataProject) -> None:
    """只有绑定来源的项目才有平台资产需要刷新。"""
    if not _parse_bindings(project.bindings_json):
        raise ProjectValidationError("项目未绑定来源，无需物化资产")


async def preview_project_asset_refresh(
    project_id: str,
    *,
    user_id: str = "",
    user_name: str,
    allow_non_member: bool = False,
) -> dict[str, Any]:
    """预览资产刷新差异，不写任何文件。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    _ensure_asset_project(project)
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    files, diff = await _load_asset_render(project, user_id=user_id, user_name=user_name)
    return _asset_diff_payload(project, files, diff)


def _asset_delete_confirmation_error(deleted: list[str]) -> ProjectValidationError:
    preview = "、".join(deleted[:ASSET_DIFF_PREVIEW_LIMIT])
    return ProjectValidationError(f"以下平台文件已不再生成，确认删除后重试: {preview}")


def _asset_conflict_error(changed: list[str]) -> ProjectValidationError:
    preview = "、".join(changed[:ASSET_DIFF_PREVIEW_LIMIT])
    return ProjectValidationError(f"以下文件已存在且内容不同（可能被人工修改），确认覆盖后重试: {preview}")


def _validate_asset_quota(existing_paths: set[str], writes: dict[str, str], deletes: list[str]) -> None:
    final_count = len(existing_paths) - len([path for path in deletes if path in existing_paths])
    final_count += len([path for path in writes if path not in existing_paths])
    if final_count > PROJECT_FILE_MAX_COUNT:
        raise ProjectValidationError(f"项目文件最多 {PROJECT_FILE_MAX_COUNT} 个")


def _apply_asset_files_sync(project_directory: str, writes: dict[str, str], deletes: list[str]) -> None:
    root = project_dir(project_directory)
    for path in deletes:
        target = _safe_project_file_target(root, path)
        if target.is_file():
            target.unlink()
    for path, content in sorted(writes.items()):
        _write_project_file(root, path, content)


def _restore_asset_snapshot_sync(project_directory: str, snapshot: dict[str, str], written: list[str]) -> None:
    """失败回滚：删掉本轮新增文件，把原有文件内容写回。"""
    root = project_dir(project_directory)
    for path in written:
        if path in snapshot:
            continue
        target = _safe_project_file_target(root, path)
        if target.is_file():
            target.unlink()
    for path, content in snapshot.items():
        _write_project_file(root, path, content)


async def refresh_project_assets(
    project_id: str,
    *,
    confirm_delete: bool = False,
    overwrite_conflicts: bool = False,
    user_id: str,
    user_name: str,
    allow_non_member: bool = False,
) -> dict[str, Any]:
    """增量刷新项目资产：只写新增/变更文件，删除与覆盖必须显式确认。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    _ensure_asset_project(project)
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    async with _project_write_lock(project_id):
        current = await project_dao.get_project(project_id)
        if current is None:
            raise ProjectNotFoundError(f"项目不存在: {project_id}")
        files, diff = await _load_asset_render(current, user_id=user_id, user_name=user_name)
        if diff["deleted"] and not confirm_delete:
            raise _asset_delete_confirmation_error(diff["deleted"])
        if diff["changed"] and not overwrite_conflicts:
            raise _asset_conflict_error(diff["changed"])
        writes = {path: files[path] for path in [*diff["added"], *diff["changed"]]}
        deletes = diff["deleted"]
        project_directory = _project_storage_directory(current)
        snapshot = await asyncio.to_thread(
            _read_asset_contents_sync, project_directory, sorted(set(writes) | set(deletes))
        )
        entries = await asyncio.to_thread(_project_file_entries_sync, project_directory)
        _validate_asset_quota({path for path, _, _ in entries}, writes, deletes)
        try:
            await asyncio.to_thread(_apply_asset_files_sync, project_directory, writes, deletes)
        except Exception as err:
            logger.error(
                "项目资产刷新失败，回滚文件: project_id=%s error=%s",
                project_id,
                err,
                exc_info=True,
            )
            await asyncio.to_thread(_restore_asset_snapshot_sync, project_directory, snapshot, sorted(writes))
            raise
    return _asset_diff_payload(current, files, diff)


async def _sync_assets_after_binding_change(
    project_id: str,
    *,
    user_id: str,
    user_name: str,
) -> dict[str, Any]:
    """绑定变更后就地同步来源资产，结果随更新响应一起返回。

    授权在更新入口已完成，这里不再重复校验；来源资产是平台生成物（作用域仅来源声明的
    资产目录），直接覆盖与清理，不再二次确认。同步失败不回滚已保存的绑定，错误以可读
    文案返回给调用方提示。
    """
    try:
        payload = await refresh_project_assets(
            project_id,
            confirm_delete=True,
            overwrite_conflicts=True,
            user_id=user_id,
            user_name=user_name,
            allow_non_member=True,
        )
    except Exception as err:
        logger.error("绑定变更后同步来源资产失败: project_id=%s error=%s", project_id, err, exc_info=True)
        message = str(err) if isinstance(err, ProjectError) else "来源资产同步失败，请稍后在项目详情手动刷新"
        return {"added": 0, "changed": 0, "deleted": 0, "error": message}
    counts = payload["counts"]
    return {"added": counts["added"], "changed": counts["changed"], "deleted": counts["deleted"]}


def _bindings_equal(left: Mapping[str, str], right: Mapping[str, str]) -> bool:
    """绑定相等按来源值集合比较：多选顺序变化不算改绑，不触发多余的资产同步。"""
    if set(left) != set(right):
        return False
    return all(set(parse_binding_values(left[key])) == set(parse_binding_values(right[key])) for key in left)


def _ensure_binding_key_unchanged(project: ChatDataProject, requested: Mapping[str, str]) -> None:
    """来源键创建后不可变更：目录型不能补绑，来源型也不能换键。

    绑定决定物理目录名、资产归属与运行期能力，换键会同时破坏这三处一致性；
    同一个键内的来源值允许增删（例如给项目增减数据源组），保存时随更新接口同步资产。
    更新请求省略绑定表示不改动。
    """
    if not requested:
        return
    current = _parse_bindings(project.bindings_json)
    requested_key = next(iter(requested))
    if not current:
        raise ProjectValidationError("目录型项目不能补绑来源，请新建项目")
    current_key = next(iter(current))
    if requested_key != current_key:
        raise ProjectValidationError(f"项目来源 {requested_key} 创建后不可修改，请新建项目")


async def _ensure_bindings_available(
    requested: Mapping[str, str],
    *,
    exclude_project_id: str = "",
) -> None:
    """更新绑定前校验来源值独占：新增的来源值不能已属于别的项目。

    来源键在 ``_normalize_bindings`` 已校验由端口声明，这里只查值。
    """
    if not requested:
        return
    specs = _source_specs_by_key()
    for binding_key, binding_value in requested.items():
        await _ensure_source_available(specs[binding_key], binding_value, exclude_project_id=exclude_project_id)


def _normalize_project_update(
    payload: Any,
) -> tuple[dict[str, Any], dict[str, str] | None, list[dict[str, str]], list[str]]:
    raw_payload = payload.model_dump() if hasattr(payload, "model_dump") else dict(payload or {})
    data = _normalize_project_payload(payload)
    if not data["project_name"]:
        raise ProjectValidationError("project_name 不能为空")
    file_changes, delete_paths = _normalize_file_mutations(
        list(raw_payload.get("file_changes") or []),
        list(raw_payload.get("delete_paths") or []),
    )
    full_replace = data["project_files"]
    if full_replace is not None and (file_changes or delete_paths):
        raise ProjectValidationError("全量替换项目文件时不能再提交单文件变更")
    return data, full_replace, file_changes, delete_paths


async def _persist_project_update(
    project_id: str,
    data: dict[str, Any],
    *,
    user_id: str,
    user_name: str,
) -> ChatDataProject | None:
    """落项目元信息；只有显式提交绑定（同一来源键内增删值）时才改写绑定列。"""
    bindings = data["bindings"]
    return await project_dao.update_project(
        project_id=project_id,
        project_name=data["project_name"],
        description=data["description"],
        plugin_names_json=json.dumps(data["plugin_names"], ensure_ascii=False),
        operator_id=user_id,
        operator_name=user_name,
        now=datetime.now(),
        bindings_json=_dump_bindings(bindings) if bindings else None,
    )


async def _apply_project_file_mutations(
    project_directory: str,
    *,
    full_replace: dict[str, str] | None,
    file_changes: list[dict[str, str]],
    delete_paths: list[str],
) -> None:
    if full_replace is not None:
        await _replace_project_files(project_directory, full_replace)
        return
    for change in file_changes:
        await _write_project_file_locked(
            project_directory,
            file_path=change["path"],
            content=change["content"],
            original_path=change["original_path"],
        )
    for path in delete_paths:
        await _delete_project_file_locked(project_directory, path)


async def _ensure_project_mount_for_update(
    project: ChatDataProject,
    *,
    full_replace: dict[str, str] | None,
    file_changes: list[dict[str, str]],
    user_id: str,
    user_name: str,
) -> str:
    """更新文件前确定上传目录；空项目首次带目录更新时自动定名。

    定名会重命名空存储根并立即更新 ``project_directory``，不参与后续文件回滚；
    该分支只在项目根为空时触发，因此不存在数据丢失。
    """
    mount_name = project.project_directory
    if _is_project_directory_established(project):
        return mount_name
    candidate_paths = list(full_replace) if full_replace is not None else [change["path"] for change in file_changes]
    upload_directory = _project_upload_top_directory(candidate_paths) if candidate_paths else ""
    if not upload_directory:
        return mount_name
    if any(len(PurePosixPath(path).parts) == 1 for path in candidate_paths):
        raise ProjectValidationError("项目文件必须位于同一个一级目录下")
    return await _establish_project_directory(project, upload_directory, user_id=user_id, user_name=user_name)


def _strip_project_update_paths(
    mount_name: str,
    full_replace: dict[str, str] | None,
    file_changes: list[dict[str, str]],
    delete_paths: list[str],
) -> tuple[dict[str, str] | None, list[dict[str, str]], list[str]]:
    """把更新请求里的上传目录前缀剥掉，统一按项目根内相对路径落盘。"""
    if not mount_name:
        return full_replace, file_changes, delete_paths
    if full_replace is not None:
        full_replace = {_strip_upload_prefix(path, mount_name): content for path, content in full_replace.items()}
    if file_changes:
        file_changes = [
            {
                **change,
                "path": _strip_upload_prefix(change["path"], mount_name),
                "original_path": _strip_upload_prefix(change.get("original_path", ""), mount_name),
            }
            for change in file_changes
        ]
    if delete_paths:
        delete_paths = [_strip_upload_prefix(path, mount_name) for path in delete_paths]
    return full_replace, file_changes, delete_paths


async def _apply_project_update_locked(
    project_id: str,
    project_directory: str,
    data: dict[str, Any],
    *,
    full_replace: dict[str, str] | None,
    file_changes: list[dict[str, str]],
    delete_paths: list[str],
    user_id: str,
    user_name: str,
) -> ChatDataProject:
    """在项目锁内应用文件变更与元信息；失败时恢复原文件目录。"""
    previous_files = await _read_project_files(project_directory)
    try:
        await _apply_project_file_mutations(
            project_directory,
            full_replace=full_replace,
            file_changes=file_changes,
            delete_paths=delete_paths,
        )
        updated = await _persist_project_update(
            project_id,
            data,
            user_id=user_id,
            user_name=user_name,
        )
    except Exception:
        await _replace_project_files(project_directory, previous_files)
        raise
    if updated is None:
        await _replace_project_files(project_directory, previous_files)
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    return updated


async def _update_project_with_files(
    project_id: str,
    data: dict[str, Any],
    *,
    full_replace: dict[str, str] | None,
    file_changes: list[dict[str, str]],
    delete_paths: list[str],
    user_id: str,
    user_name: str,
) -> ChatDataProject:
    """在同一项目锁内写入文件和元信息；失败时恢复原文件目录。"""
    async with _project_write_lock(project_id):
        current = await project_dao.get_project(project_id)
        if current is None:
            raise ProjectNotFoundError(f"项目不存在: {project_id}")
        mount_name = await _ensure_project_mount_for_update(
            current,
            full_replace=full_replace,
            file_changes=file_changes,
            user_id=user_id,
            user_name=user_name,
        )
        full_replace, file_changes, delete_paths = _strip_project_update_paths(
            mount_name,
            full_replace,
            file_changes,
            delete_paths,
        )
        return await _apply_project_update_locked(
            project_id,
            _project_storage_directory(current),
            data,
            full_replace=full_replace,
            file_changes=file_changes,
            delete_paths=delete_paths,
            user_id=user_id,
            user_name=user_name,
        )


async def update_project(
    project_id: str,
    payload: Any,
    *,
    user_id: str,
    user_name: str,
    allow_non_member: bool = False,
) -> dict[str, Any]:
    """原子更新项目元信息与文件变更；元信息或文件失败时恢复原文件目录。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    permission = await project_dao.get_permission(project_id, user_name)
    data, full_replace, file_changes, delete_paths = _normalize_project_update(payload)
    # 省略或空 bindings 均表示不改动；只有显式提交了非空且不同的绑定才同步资产，
    # 避免只改名称/描述/插件时误触发来源资产覆盖。
    bindings_changed = bool(data["bindings"]) and not _bindings_equal(
        _parse_bindings(project.bindings_json), data["bindings"]
    )
    _ensure_binding_key_unchanged(project, data["bindings"])
    await _ensure_bindings_available(data["bindings"], exclude_project_id=project_id)
    await _ensure_project_name_available(data["project_name"], exclude_project_id=project_id)
    has_file_mutation = full_replace is not None or bool(file_changes) or bool(delete_paths)
    if has_file_mutation and not allow_non_member:
        _ensure_permission(project_id, permission)

    try:
        updated = (
            await _update_project_with_files(
                project_id,
                data,
                full_replace=full_replace,
                file_changes=file_changes,
                delete_paths=delete_paths,
                user_id=user_id,
                user_name=user_name,
            )
            if has_file_mutation
            else await _persist_project_update(project_id, data, user_id=user_id, user_name=user_name)
        )
    except IntegrityError as err:
        _raise_project_unique_error(err, project_name=data["project_name"])
    if updated is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    result = await _project_to_dict(updated, permission=permission)
    if bindings_changed:
        # 绑定变更与资产物化在同一次更新里完成，前端只提示一次，不再二次调用刷新接口
        result["asset_sync"] = await _sync_assets_after_binding_change(
            project_id,
            user_id=user_id,
            user_name=user_name,
        )
    return result


async def delete_project(
    project_id: str,
    *,
    user_id: str,
    user_name: str,
) -> None:
    """后台软删除项目，并清理项目文件目录。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    project_directory = _project_storage_directory(project)
    await project_dao.delete_project(
        project_id=project_id,
        operator_id=user_id,
        operator_name=user_name,
        now=datetime.now(),
    )
    try:
        # 与单文件写入共用项目锁，避免删除过程中被并发写重建目录
        async with _project_write_lock(project_id):
            await _remove_project_files(project_directory)
    except Exception as err:
        logger.error("删除项目文件失败: project_id=%s error=%s", project_id, err, exc_info=True)


async def list_projects(user_name: str) -> list[dict[str, Any]]:
    """后台列出全部项目，并标注当前用户是否已获授权。"""
    rows = await project_dao.list_all_for_user(user_name)
    return [await _project_to_dict(project, permission=permission, include_files=False) for project, permission in rows]


async def list_authorized_projects(user_name: str) -> list[dict[str, Any]]:
    """公共列表只返回当前用户已获授权的项目。"""
    rows = await project_dao.list_for_permission(user_name)
    return [await _project_to_dict(project, permission=permission, include_files=False) for project, permission in rows]


async def get_project_detail(
    project_id: str,
    *,
    user_name: str,
    allow_non_member: bool = False,
) -> dict[str, Any]:
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    permission = await project_dao.get_permission(project_id, user_name)
    if not allow_non_member:
        _ensure_permission(project_id, permission)
    return await _project_to_dict(project, permission=permission)


async def list_project_files(
    project_id: str,
    *,
    user_name: str,
    allow_non_member: bool = False,
) -> list[dict[str, Any]]:
    """项目文件清单（路径/大小/更新时间），不返回正文。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    return await _list_project_file_entries(_project_storage_directory(project))


async def list_project_directories(
    project_id: str,
    *,
    user_name: str,
    allow_non_member: bool = False,
) -> list[dict[str, str]]:
    """项目目录清单，包含空目录。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    return await _list_project_directory_entries(_project_storage_directory(project))


async def read_project_file_content(
    project_id: str,
    *,
    file_path: str,
    user_name: str,
    allow_non_member: bool = False,
) -> dict[str, Any]:
    """读取单个项目文件正文：文本返回原文，二进制返回 base64 数据封装。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    normalized = _normalize_project_file_path(file_path)
    target = _safe_project_file_target(project_dir(_project_storage_directory(project)), normalized)
    if not target.is_file():
        raise ProjectValidationError(f"项目文件不存在: {normalized}")
    return await asyncio.to_thread(_read_project_file_content_sync, target, normalized)


def _safe_project_export_name(name: str) -> str:
    """导出文件名：保留中文，替换路径分隔符与非法字符。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(name or "").strip())
    return cleaned[:80].strip() or "project"


async def export_project_zip(
    project_id: str,
    *,
    user_name: str,
    allow_non_member: bool = False,
) -> tuple[bytes, str]:
    """导出项目文件为 zip；保留完整目录结构与空目录。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    async with _project_write_lock(project_id):
        data = await asyncio.to_thread(
            _build_project_zip_sync,
            project_dir(_project_storage_directory(project)),
        )
    # 包名取项目物理目录名（即智能体挂载名），保证下载/解压后可直接回传导入
    base_name = _project_storage_directory(project)
    return data, f"{_safe_project_export_name(base_name)}.zip"


async def write_project_file(
    project_id: str,
    *,
    file_path: str,
    content: str,
    user_id: str,
    user_name: str,
    original_path: str = "",
    allow_non_member: bool = False,
) -> dict[str, Any]:
    """写入单个项目文件；只影响该文件，副作用限定在项目锁内。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))

    async with _project_write_lock(project_id):
        project = await project_dao.get_project(project_id)
        if project is None:
            raise ProjectNotFoundError(f"项目不存在: {project_id}")
        mount_name = project.project_directory
        normalized_path = _normalize_project_file_path(file_path)
        normalized_original = _normalize_project_file_path(original_path) if original_path else ""
        if not _is_project_directory_established(project):
            upload_directory = _project_upload_top_directory([normalized_path])
            if upload_directory:
                mount_name = await _establish_project_directory(
                    project,
                    upload_directory,
                    user_id=user_id,
                    user_name=user_name,
                )
        return await _write_project_file_locked(
            _project_storage_directory(project),
            file_path=_strip_upload_prefix(normalized_path, mount_name),
            content=content,
            original_path=_strip_upload_prefix(normalized_original, mount_name) if normalized_original else "",
        )


async def delete_project_file(
    project_id: str,
    *,
    file_path: str,
    user_name: str,
    allow_non_member: bool = False,
) -> None:
    """删除单个项目文件；目录作为显式资源保留，由目录删除接口单独管理。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    async with _project_write_lock(project_id):
        await _delete_project_file_locked(_project_storage_directory(project), file_path)


async def create_project_directory(
    project_id: str,
    *,
    directory_path: str,
    user_name: str,
    allow_non_member: bool = False,
) -> dict[str, str]:
    """创建项目目录；多级路径缺失的父目录一并创建。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    normalized = _normalize_project_directory_path(directory_path)
    project_directory = _project_storage_directory(project)
    async with _project_write_lock(project_id):
        directories = {item["path"] for item in await _list_project_directory_entries(project_directory)}
        parts = PurePosixPath(normalized).parts
        missing_count = sum(
            1 for index in range(1, len(parts) + 1) if PurePosixPath(*parts[:index]).as_posix() not in directories
        )
        if len(directories) + missing_count > PROJECT_DIRECTORY_MAX_COUNT:
            raise ProjectValidationError(f"项目目录最多 {PROJECT_DIRECTORY_MAX_COUNT} 个")
        await asyncio.to_thread(
            _create_project_directory_sync,
            project_dir(project_directory),
            normalized,
        )
    return {"path": normalized}


async def move_project_node(
    project_id: str,
    *,
    source_path: str,
    target_path: str,
    user_name: str,
    allow_non_member: bool = False,
) -> dict[str, str]:
    """移动或重命名项目文件、目录；目录移动会连同子节点一起处理。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    normalized_source = _normalize_project_directory_path(source_path)
    normalized_target = _normalize_project_directory_path(target_path)
    if normalized_source == normalized_target:
        raise ProjectValidationError("源路径和目标路径不能相同")

    async with _project_write_lock(project_id):
        root = project_dir(_project_storage_directory(project))
        source = _safe_project_file_target(root, normalized_source)
        if not source.is_symlink() and source.is_file():
            normalized_target = _normalize_project_file_path(target_path)
        node_type = await asyncio.to_thread(
            _move_project_node_sync,
            root,
            normalized_source,
            normalized_target,
        )
    return {
        "source_path": normalized_source,
        "target_path": normalized_target,
        "node_type": node_type,
    }


async def delete_project_directory(
    project_id: str,
    *,
    directory_path: str,
    user_name: str,
    allow_non_member: bool = False,
) -> None:
    """递归删除项目目录及其中的全部文件。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    normalized = _normalize_project_directory_path(directory_path)
    async with _project_write_lock(project_id):
        await asyncio.to_thread(
            _remove_project_directory_sync,
            project_dir(_project_storage_directory(project)),
            normalized,
        )


async def list_project_permissions(project_id: str) -> list[dict[str, Any]]:
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    rows = await project_dao.list_permissions(project_id)
    return [
        {
            "project_id": row.project_id,
            "user_name": row.user_name,
            "remark_text": row.remark_text,
            "create_by_name": row.create_by_name,
            "update_by_name": row.update_by_name,
            "create_time": _format_time(row.create_time),
            "update_time": _format_time(row.update_time),
        }
        for row in rows
    ]


def _normalize_permission_items(permissions: list[Any]) -> list[dict[str, str]]:
    # 唯一键在 MySQL 默认 collation 下大小写不敏感，这里按 casefold 判重并报错，
    # 避免 "Zhang" 与 "zhang" 被当成两名成员、入库时撞唯一键；不静默省略用户输入。
    normalized: dict[str, dict[str, str]] = {}
    for raw in permissions:
        item = raw.model_dump() if hasattr(raw, "model_dump") else dict(raw or {})
        user_name = str(item.get("user_name") or "").strip()
        if not user_name:
            raise ProjectValidationError("成员用户名不能为空")
        if len(user_name) > 100:
            raise ProjectValidationError(f"成员用户名过长: {user_name}")
        remark_text = str(item.get("remark_text") or "").strip()
        if len(remark_text) > 255:
            raise ProjectValidationError("成员备注过长")
        dedupe_key = user_name.casefold()
        if dedupe_key in normalized:
            raise ProjectValidationError(f"成员用户名重复: {user_name}")
        normalized[dedupe_key] = {"user_name": user_name, "remark_text": remark_text}
    return list(normalized.values())


async def replace_project_permissions(
    project_id: str,
    permissions: list[Any],
    *,
    user_id: str,
    user_name: str,
) -> list[dict[str, Any]]:
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    normalized = _normalize_permission_items(permissions)
    try:
        await project_dao.replace_permissions(
            project_id=project_id,
            permissions=normalized,
            operator_id=user_id,
            operator_name=user_name,
            now=datetime.now(),
        )
    except IntegrityError as err:
        if "uniq_project_permission" in str(getattr(err, "orig", err)):
            raise ProjectValidationError("成员用户名重复") from err
        raise
    return await list_project_permissions(project_id)


async def resolve_project_for_conversation(project_id: str, *, user_name: str) -> str:
    """创建会话时校验项目访问授权并绑定当前项目。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    return project.project_id


async def is_known_project_id(project_id: str) -> bool:
    """该 ID 是否是一个项目（含已软删），用于区分旧数据源组 ID 的残留绑定。"""
    normalized = str(project_id or "").strip()
    if not normalized:
        return False
    return await project_dao.get_project(normalized, include_deleted=True) is not None


async def get_runtime_context(project_id: str, *, user_name: str) -> ProjectRuntimeContext | None:
    """运行前实时校验成员关系并读取项目当前配置。"""
    if not project_id:
        return None
    # 项目内容与成员权限互不依赖，两次只读查询并行；远端库单次往返约百毫秒。
    project, permission = await asyncio.gather(
        project_dao.get_project(project_id),
        project_dao.get_permission(project_id, user_name),
    )
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    _ensure_permission(project_id, permission)
    return build_project_runtime_context(project)


async def authorize_tool_call(
    project_id: str,
    *,
    user_name: str,
) -> None:
    """工具执行前实时校验项目存在且当前用户仍是成员。"""
    await get_runtime_context(project_id, user_name=user_name)


async def resolve_project_office_preview_file(
    project_id: str,
    *,
    file_path: str,
    user_name: str,
    allow_non_member: bool = False,
) -> Path:
    """校验项目 Office 文件并返回可交给预览适配层渲染的本地路径。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    if not allow_non_member:
        _ensure_permission(project_id, await project_dao.get_permission(project_id, user_name))
    normalized_path = _normalize_project_file_path(file_path)
    if _project_file_extension(normalized_path) not in PROJECT_OFFICE_PREVIEW_EXTENSIONS:
        raise ProjectValidationError(f"仅支持预览 Office 文件: {normalized_path}")
    target = _safe_project_file_target(project_dir(_project_storage_directory(project)), normalized_path)
    if not target.is_file():
        raise ProjectValidationError(f"项目文件不存在: {normalized_path}")
    return target


__all__ = [
    "PROJECT_FILE_BINARY_PREFIX",
    "ProjectError",
    "ProjectFileConflictError",
    "ProjectNotFoundError",
    "ProjectPermissionError",
    "ProjectValidationError",
    "authorize_tool_call",
    "build_project_runtime_context",
    "create_project_directory",
    "create_project",
    "delete_project_directory",
    "delete_project",
    "delete_project_file",
    "get_project_detail",
    "get_runtime_context",
    "is_known_project_id",
    "list_project_files",
    "list_project_directories",
    "list_project_permissions",
    "list_projects",
    "list_authorized_projects",
    "read_project_file_content",
    "replace_project_permissions",
    "resolve_project_office_preview_file",
    "resolve_project_for_conversation",
    "move_project_node",
    "preview_project_asset_refresh",
    "refresh_project_assets",
    "update_project",
    "write_project_file",
]
