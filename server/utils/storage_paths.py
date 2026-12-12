"""Shared filesystem paths derived from CHAT_DATA_HOME settings."""

from __future__ import annotations

import os
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

from utils.workspace_system_paths import validate_project_directory_name


def _resolve_chat_data_home() -> Path:
    # chat 会话数据根目录必须显式指定，禁止回退到其它变量推导。
    # 作为 chat 应用唯一的数据根，local / sandbox 模式共用同一份显式根。未设置直接 fail-fast。
    value = os.getenv("CHAT_DATA_HOME")
    if not value:
        raise RuntimeError("CHAT_DATA_HOME is required: chat 会话数据根目录必须显式指定，禁止回退到其它变量推导")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise RuntimeError("CHAT_DATA_HOME 必须是绝对路径")
    return path.resolve()


CHAT_DATA_HOME = str(_resolve_chat_data_home())
THREADS_DIR = Path(CHAT_DATA_HOME) / "threads"
PROJECTS_DIR = Path(CHAT_DATA_HOME) / "projects"

_CREATED_DATE_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")

_SEGMENT_SAFE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")


def _normalize_segment(
    value: str | None,
    *,
    replace_invalid: bool,
) -> str:
    if not isinstance(value, str):
        raise ValueError("Invalid path segment type")

    trimmed = value.strip()
    if not trimmed:
        raise ValueError("Path segment must not be empty")

    if replace_invalid:
        # Percent-encoding keeps one-to-one mapping for IDs such as ``a/b`` and
        # ``a_b``. Replacing with underscores would let different users share a
        # workspace directory.
        normalized = quote(trimmed, safe="._-")
    elif not _SEGMENT_SAFE_PATTERN.fullmatch(trimmed):
        raise ValueError("Path segment contains unsupported characters")
    else:
        normalized = trimmed

    if not normalized or normalized in {".", ".."} or normalized.startswith("."):
        raise ValueError("Path segment must contain valid characters")

    return normalized


def normalize_user_id(user_id: str) -> str:
    """Return a filesystem-safe representation of the authenticated user id."""
    return _normalize_segment(user_id, replace_invalid=True)


def normalize_conversation_id(conversation_id: str) -> str:
    """Return a collision-free filesystem path segment for a conversation ID."""
    return _normalize_segment(conversation_id, replace_invalid=True)


def normalize_created_date(created_date: str | None = None) -> str:
    """规整会话工作区日期分层：``None`` 取当前日期；非法格式抛 ``ValueError``。

    会话磁盘目录按会话创建日期（``YYYY-MM-DD``）归档，只按创建时间分层、
    不随后续活跃时间变化。
    """
    if created_date is None:
        return date.today().strftime("%Y-%m-%d")
    if not isinstance(created_date, str) or not _CREATED_DATE_PATTERN.fullmatch(created_date):
        raise ValueError(f"created_date 必须为 'YYYY-MM-DD' 格式: {created_date!r}")
    # 正则只能校验形状（2026-02-31 也会通过），这里再做一次真实日历校验，避免
    # 生成语义上不存在的日期目录。
    datetime.strptime(created_date, "%Y-%m-%d")
    return created_date


def conversation_thread_dir(user_id: str, conversation_id: str, *, created_date: str | None = None) -> Path:
    """会话磁盘目录唯一拼装点：``<CHAT_DATA_HOME>/threads/<uid>/<yyyy-MM-DD>/<cid>``。

    所有会话磁盘路径（工作区、uploads、技能快照、工具结果）必须经由本函数拼装，
    禁止各自拼路径，避免同一会话分裂出多个日期目录。
    """
    return (
        THREADS_DIR
        / normalize_user_id(user_id or "system")
        / normalize_created_date(created_date)
        / normalize_conversation_id(conversation_id)
    )


def find_conversation_thread_dir(user_id: str, conversation_id: str) -> Path | None:
    """按 uid + cid 反查已存在的会话磁盘目录（日期分层未知时按日期目录扫描）。

    会话磁盘目录由 :func:`conversation_thread_dir` 唯一拼装，日期取自会话创建日期。
    调用方拿不到创建日期时（例如 MCP 边界层只有已验签的 uid/cid）用本函数反查，
    仍然是同一套路径拼装规则，不另建一套目录结构。
    """
    if not str(conversation_id or "").strip():
        return None
    try:
        conversation_segment = normalize_conversation_id(conversation_id)
    except ValueError:
        return None
    user_dir = THREADS_DIR / normalize_user_id(user_id or "system")
    try:
        date_dirs = sorted(
            (entry for entry in user_dir.iterdir() if entry.is_dir() and _CREATED_DATE_PATTERN.fullmatch(entry.name)),
            reverse=True,
        )
    except OSError:
        return None
    return next(
        (date_dir / conversation_segment for date_dir in date_dirs if (date_dir / conversation_segment).is_dir()), None
    )


def user_runtime_dir(user_id: str) -> Path:
    """用户级运行依赖目录：``THREADS_DIR/<uid>/runtime``。"""
    return THREADS_DIR / normalize_user_id(user_id or "system") / "runtime"


def project_dir(project_directory: str) -> Path:
    """项目根目录：``CHAT_DATA_HOME/projects/<project_directory>``。

    ``project_directory`` 是用户上传的一级目录名，同时作为智能体挂载名。
    路径段规则与智能体工作区挂载共用 ``validate_project_directory_name``，
    避免两处口径漂移。
    """
    return PROJECTS_DIR / validate_project_directory_name(project_directory)


def _workspace_relative_parts(workspace_root: str) -> tuple[str, str, str]:
    """从 ``.../threads/<uid>/<date>/<cid>/user-data`` 推导 uid/date/cid。"""
    workspace = Path(str(workspace_root or "")).expanduser().resolve()
    thread_dir = workspace.parent
    try:
        relative = thread_dir.relative_to(THREADS_DIR.resolve())
    except ValueError:
        # 兼容测试/临时工作区：从路径中的 threads 段推导，推导失败再用稳定占位身份。
        parts = thread_dir.parts
        indexes = [index for index, part in enumerate(parts) if part == "threads"]
        if not indexes:
            return "system", date.today().strftime("%Y-%m-%d"), thread_dir.name or "adhoc"
        tail = parts[indexes[-1] + 1 :]
        if len(tail) >= 3:
            return tail[0], tail[1], tail[2]
        if len(tail) == 2:
            return tail[0], date.today().strftime("%Y-%m-%d"), tail[1]
        return "system", date.today().strftime("%Y-%m-%d"), thread_dir.name or "adhoc"
    parts = relative.parts
    if len(parts) < 3:
        return parts[0] if parts else "system", date.today().strftime("%Y-%m-%d"), thread_dir.name or "adhoc"
    return parts[0], parts[1], parts[2]


def _workspace_user_id(workspace_root: str) -> str:
    return _workspace_relative_parts(workspace_root)[0]


def workspace_user_id(workspace_root: str) -> str:
    """返回工作区所属用户的规范化 ID。"""
    return _workspace_user_id(workspace_root)


def runtime_skills_cache_dir(user_id: str) -> Path:
    """用户运行技能快照目录：``threads/<uid>/runtime/skills``。"""
    return user_runtime_dir(user_id) / "skills"


def project_runtime_skills_cache_dir(user_id: str, project_id: str) -> Path:
    """项目技能快照目录：``threads/<uid>/runtime/projects/<project>/skills``。"""
    project_segment = _normalize_segment(project_id, replace_invalid=True)
    return user_runtime_dir(user_id) / "projects" / project_segment / "skills"


def assert_workspace_root(
    workspace_root: str,
    *,
    chat_data_home: str | None = None,
    require_user_data_name: bool = False,
) -> Path:
    """校验 workspace root 属于 ChatData 共享数据目录。

    会话工作区、sandbox 同步和本地后端各自需要同一套边界；集中在这里，避免
    “某个入口只检查了一半”的漂移。``require_user_data_name`` 供 sandbox 使用：
    工作区根必须正好是 ``.../<uid>/<date>/<cid>/user-data``。
    """
    root = Path(chat_data_home or CHAT_DATA_HOME).expanduser().resolve()
    target = Path(str(workspace_root or "")).expanduser().resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"会话工作区不在 CHAT_DATA_HOME 内: {workspace_root}")
    if require_user_data_name and target.name != "user-data":
        raise ValueError(f"会话工作区必须是 user-data 目录: {workspace_root}")
    return target


__all__ = [
    "CHAT_DATA_HOME",
    "assert_workspace_root",
    "THREADS_DIR",
    "PROJECTS_DIR",
    "user_runtime_dir",
    "workspace_user_id",
    "conversation_thread_dir",
    "find_conversation_thread_dir",
    "normalize_conversation_id",
    "runtime_skills_cache_dir",
    "normalize_created_date",
    "normalize_user_id",
    "project_dir",
]
