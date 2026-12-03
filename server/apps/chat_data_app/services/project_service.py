"""通用智能体项目：配置、成员与运行权限编排。"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from utils.logger import get_logger
from utils.models import ChatDataProject, ChatDataProjectMember
from utils.storage_paths import project_files_dir

from ..daos.project_dao import ProjectDao
from .project_types import (
    PROJECT_ROLES,
    ProjectRuntimeContext,
)

logger = get_logger(__name__)

PROJECT_FILE_MAX_COUNT = 200
PROJECT_FILE_MAX_BYTES = 20 * 1024 * 1024
PROJECT_FILES_MAX_BYTES = 50 * 1024 * 1024
PROJECT_FILE_BINARY_PREFIX = "data:application/octet-stream;base64,"
PROJECT_FILE_TEXT_EXTENSIONS = frozenset({"txt", "md", "sql", "csv", "json", "xml", "yaml", "yml"})
PROJECT_FILE_BINARY_EXTENSIONS = frozenset({"docx", "xlsx", "pptx", "pdf", "png", "jpg", "jpeg", "webp", "gif"})
PROJECT_FILE_ALLOWED_EXTENSIONS = PROJECT_FILE_TEXT_EXTENSIONS | PROJECT_FILE_BINARY_EXTENSIONS
PROJECT_OFFICE_PREVIEW_EXTENSIONS = frozenset({"docx", "xlsx", "pptx"})
PROJECT_PLUGIN_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")

project_dao = ProjectDao()


class ProjectError(ValueError):
    """项目域可预期错误。"""


class ProjectNotFoundError(ProjectError):
    """项目不存在。"""


class ProjectPermissionError(ProjectError):
    """项目成员权限不足。"""


class ProjectValidationError(ProjectError):
    """项目配置非法。"""


def _json_list(value: str) -> list[str]:
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [str(item).strip() for item in data if str(item).strip()]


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
    if normalized.startswith(".system/") or normalized == ".system":
        raise ProjectValidationError("项目文件不能写入 .system 系统目录")
    extension = _project_file_extension(normalized)
    if extension not in PROJECT_FILE_ALLOWED_EXTENSIONS:
        raise ProjectValidationError(f"不支持的项目文件类型: {extension or '(无后缀)'}")
    return normalized


def _normalize_project_files(files: dict[str, str] | None) -> dict[str, str]:
    raw_files = files or {}
    if not isinstance(raw_files, dict):
        raise ProjectValidationError("project_files 必须是对象")
    if len(raw_files) > PROJECT_FILE_MAX_COUNT:
        raise ProjectValidationError(f"项目文件最多 {PROJECT_FILE_MAX_COUNT} 个")
    normalized: dict[str, str] = {}
    total_bytes = 0
    for raw_path, raw_content in raw_files.items():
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
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        binary_content = _project_file_binary_bytes(content)
        if binary_content is None:
            temporary.write_text(content, encoding="utf-8")
        else:
            temporary.write_bytes(binary_content)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _replace_project_files_sync(project_id: str, files: dict[str, str]) -> None:
    root = project_files_dir(project_id)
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


def _read_project_files_sync(project_id: str) -> dict[str, str]:
    root = project_files_dir(project_id)
    if not root.is_dir():
        return {}
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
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


def _count_project_files_sync(project_id: str) -> int:
    root = project_files_dir(project_id)
    if not root.is_dir():
        return 0
    return sum(1 for path in root.rglob("*") if not path.is_symlink() and path.is_file())


def _remove_project_files_sync(project_id: str) -> None:
    root = project_files_dir(project_id)
    if root.exists():
        shutil.rmtree(root)
    parent = root.parent
    if parent.exists() and not any(parent.iterdir()):
        parent.rmdir()


async def _replace_project_files(project_id: str, files: dict[str, str]) -> None:
    await asyncio.to_thread(_replace_project_files_sync, project_id, files)


async def _read_project_files(project_id: str) -> dict[str, str]:
    return await asyncio.to_thread(_read_project_files_sync, project_id)


async def _count_project_files(project_id: str) -> int:
    return await asyncio.to_thread(_count_project_files_sync, project_id)


async def _remove_project_files(project_id: str) -> None:
    await asyncio.to_thread(_remove_project_files_sync, project_id)


def _normalize_plugin_names(plugin_names: list[str] | None) -> list[str]:
    normalized: list[str] = []
    for raw_name in plugin_names or []:
        name = str(raw_name or "").strip()
        if not PROJECT_PLUGIN_NAME_PATTERN.fullmatch(name):
            raise ProjectValidationError(f"插件名非法: {raw_name!r}")
        if name not in normalized:
            normalized.append(name)
    return normalized


def _normalize_project_payload(payload: Any) -> dict[str, Any]:
    data = payload.model_dump() if hasattr(payload, "model_dump") else dict(payload or {})
    return {
        "project_name": str(data.get("project_name") or "").strip(),
        "description": str(data.get("description") or "").strip(),
        "project_files": _normalize_project_files(data.get("project_files")),
        "plugin_names": _normalize_plugin_names(data.get("plugin_names")),
    }


async def _project_to_dict(
    project: ChatDataProject,
    *,
    member: ChatDataProjectMember | None = None,
    include_files: bool = True,
) -> dict[str, Any]:
    result = {
        "plugin_names": _json_list(project.plugin_names_json),
        "project_file_count": 0,
    }
    if include_files:
        project_files = await _read_project_files(project.project_id)
        result["project_file_count"] = len(project_files)
        result["project_files"] = project_files
    else:
        result["project_file_count"] = await _count_project_files(project.project_id)
    return {
        "project_id": project.project_id,
        "project_name": project.project_name,
        "description": project.project_description or "",
        "owner_user_id": project.owner_user_id,
        "owner_user_name": project.owner_user_name,
        "role": member.member_role if member is not None else "",
        "create_time": _format_time(project.create_time),
        "update_time": _format_time(project.update_time),
        **result,
    }


def _ensure_member(project_id: str, member: ChatDataProjectMember | None) -> ChatDataProjectMember:
    if member is None:
        raise ProjectPermissionError(f"无权访问项目: {project_id}")
    if member.member_role not in PROJECT_ROLES:
        raise ProjectPermissionError(f"项目角色非法: {member.member_role}")
    return member


def build_project_runtime_context(
    project: ChatDataProject,
    member: ChatDataProjectMember,
) -> ProjectRuntimeContext:
    """构造运行上下文；文件正文留在项目文件目录，不进入数据库或 checkpoint。"""
    return ProjectRuntimeContext(
        project_id=project.project_id,
        project_name=project.project_name,
        owner_user_id=project.owner_user_id,
        role=member.member_role,
        files_root=str(project_files_dir(project.project_id)),
        plugin_names=tuple(_json_list(project.plugin_names_json)),
    )


async def create_project(payload: Any, *, user_id: str, user_name: str) -> dict[str, Any]:
    """创建项目及 owner 成员。"""
    data = _normalize_project_payload(payload)
    if not data["project_name"]:
        raise ProjectValidationError("project_name 不能为空")
    now = datetime.now()
    project_id = uuid.uuid4().hex
    await _replace_project_files(project_id, data["project_files"])
    try:
        project, _ = await project_dao.create_project(
            project_id=project_id,
            project_name=data["project_name"],
            description=data["description"],
            owner_user_id=user_id,
            owner_user_name=user_name,
            plugin_names_json=json.dumps(data["plugin_names"], ensure_ascii=False),
            now=now,
        )
    except Exception:
        await _remove_project_files(project_id)
        raise
    member = await project_dao.get_member(project.project_id, user_id)
    return await _project_to_dict(project, member=member)


async def update_project(
    project_id: str,
    payload: Any,
    *,
    user_id: str,
    user_name: str,
) -> dict[str, Any]:
    """后台更新项目基本信息和当前执行配置。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    member = await project_dao.get_member(project_id, user_id)
    data = _normalize_project_payload(payload)
    if not data["project_name"]:
        raise ProjectValidationError("project_name 不能为空")
    previous_files = await _read_project_files(project_id)
    await _replace_project_files(project_id, data["project_files"])
    try:
        updated = await project_dao.update_project(
            project_id=project_id,
            project_name=data["project_name"],
            description=data["description"],
            plugin_names_json=json.dumps(data["plugin_names"], ensure_ascii=False),
            operator_id=user_id,
            operator_name=user_name,
            now=datetime.now(),
        )
    except Exception:
        await _replace_project_files(project_id, previous_files)
        raise
    if updated is None:
        await _replace_project_files(project_id, previous_files)
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    return await _project_to_dict(updated, member=member)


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
    await project_dao.delete_project(
        project_id=project_id,
        operator_id=user_id,
        operator_name=user_name,
        now=datetime.now(),
    )
    try:
        await _remove_project_files(project_id)
    except Exception as err:
        logger.error("删除项目文件失败: project_id=%s error=%s", project_id, err, exc_info=True)


async def list_projects(user_id: str) -> list[dict[str, Any]]:
    """后台列出全部项目，并标注当前用户的项目角色。"""
    rows = await project_dao.list_all_for_user(user_id)
    return [await _project_to_dict(project, member=member, include_files=False) for project, member in rows]


async def get_project_detail(project_id: str, *, user_id: str) -> dict[str, Any]:
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    member = await project_dao.get_member(project_id, user_id)
    return await _project_to_dict(project, member=member)


async def list_project_members(project_id: str) -> list[dict[str, Any]]:
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    rows = await project_dao.list_members(project_id)
    return [
        {
            "project_id": row.project_id,
            "user_id": row.user_id,
            "user_name": row.user_name,
            "role": row.member_role,
            "create_time": _format_time(row.create_time),
            "update_time": _format_time(row.update_time),
        }
        for row in rows
    ]


def _normalize_member_items(members: list[Any]) -> list[dict[str, str]]:
    normalized: dict[str, dict[str, str]] = {}
    for raw in members:
        item = raw.model_dump() if hasattr(raw, "model_dump") else dict(raw or {})
        user_id = str(item.get("user_id") or "").strip()
        if not user_id:
            raise ProjectValidationError("成员 user_id 不能为空")
        role = str(item.get("role") or "member").strip().lower()
        if role not in PROJECT_ROLES:
            raise ProjectValidationError(f"成员角色非法: {role!r}")
        normalized[user_id] = {
            "user_id": user_id,
            "user_name": str(item.get("user_name") or "").strip(),
            "role": role,
        }
    return list(normalized.values())


async def replace_project_members(
    project_id: str,
    members: list[Any],
    *,
    user_id: str,
    user_name: str,
) -> list[dict[str, Any]]:
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    normalized = _normalize_member_items(members)
    owner = await project_dao.get_member(project_id, project.owner_user_id)
    if owner is None:
        raise ProjectValidationError("项目 owner 成员记录缺失")
    await project_dao.replace_members(
        project_id=project_id,
        owner=owner,
        members=normalized,
        operator_id=user_id,
        operator_name=user_name,
        now=datetime.now(),
    )
    return await list_project_members(project_id)


async def resolve_project_for_conversation(project_id: str, *, user_id: str) -> str:
    """创建会话时校验项目成员关系并绑定当前项目。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    _ensure_member(project_id, await project_dao.get_member(project_id, user_id))
    return project.project_id


async def get_runtime_context(project_id: str, *, user_id: str) -> ProjectRuntimeContext | None:
    """运行前实时校验成员关系并读取项目当前配置。"""
    if not project_id:
        return None
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    member = _ensure_member(project_id, await project_dao.get_member(project_id, user_id))
    return build_project_runtime_context(project, member)


async def authorize_tool_call(
    project_id: str,
    *,
    user_id: str,
) -> None:
    """工具执行前实时校验项目存在且当前用户仍是成员。"""
    await get_runtime_context(project_id, user_id=user_id)


async def resolve_project_office_preview_file(
    project_id: str,
    *,
    file_path: str,
) -> Path:
    """校验项目 Office 文件并返回可交给预览适配层渲染的本地路径。"""
    project = await project_dao.get_project(project_id)
    if project is None:
        raise ProjectNotFoundError(f"项目不存在: {project_id}")
    normalized_path = _normalize_project_file_path(file_path)
    if _project_file_extension(normalized_path) not in PROJECT_OFFICE_PREVIEW_EXTENSIONS:
        raise ProjectValidationError(f"仅支持预览 Office 文件: {normalized_path}")
    target = _safe_project_file_target(project_files_dir(project_id), normalized_path)
    if not target.is_file():
        raise ProjectValidationError(f"项目文件不存在: {normalized_path}")
    return target


__all__ = [
    "PROJECT_FILE_BINARY_PREFIX",
    "ProjectError",
    "ProjectNotFoundError",
    "ProjectPermissionError",
    "ProjectValidationError",
    "authorize_tool_call",
    "build_project_runtime_context",
    "create_project",
    "delete_project",
    "get_project_detail",
    "get_runtime_context",
    "list_project_members",
    "list_projects",
    "replace_project_members",
    "resolve_project_office_preview_file",
    "resolve_project_for_conversation",
    "update_project",
]
