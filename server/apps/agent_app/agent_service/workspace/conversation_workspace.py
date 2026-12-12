"""ChatData 会话工作区编排层：会话文件列表/读取/预览 API 与 DAO 校验。

路径解析、Runtime 门面、后端协议等核心已下沉 ``agent_app/workspace/runtime.py``；
本模块保留会话级编排（依赖 DAO 与 asyncio.to_thread），并 re-export 核心符号兼容旧导入。
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import mimetypes
import os
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from apps.agent_app.agent_core.workspace.runtime import (  # noqa: F401
    OFFICE_PREVIEW_MAX_CHARS,
    WORKSPACE_DIR_NAMES,
    ConversationWorkspaceRuntime,
    WorkspacePathMapping,
    _absolute_command_path_tokens,
    _ensure_workspace_root_in_chat_data_home,
    _officecli_selector_token_indices,
    _render_local_office_html,
    create_workspace_backend,
    current_project_mount,
    ensure_conversation_workspace,
    is_system_result_workspace_path,
    resolve_output_skill_directory,
    resolve_uploads_root,
    resolve_workspace_path,
    to_visible_path,
    workspace_runtime_from_state,
)
from apps.agent_app.agent_core.workspace.workspace_local_backend import (
    delete_local_workspace_file,
    write_local_workspace_text_file,
)
from apps.agent_app.agent_core.workspace.workspace_path_policy import (
    USER_DATA_VIRTUAL_ROOT,
    WORKSPACE_PATH_POLICY,
)
from apps.agent_app.agent_service.daos.agent_inbox_dao import AgentInboxDao
from apps.agent_app.agent_service.daos.conversation_dao import ConversationDao
from apps.agent_app.agent_service.memory.conversation_memory_service import (
    MemoryDocumentConflictError,
    replace_memory_document,
)
from apps.agent_app.agent_service.registry import get_default_agent_id
from utils.database import get_session
from utils.file_limits import WORKSPACE_RAW_PREVIEW_MAX_BYTES
from utils.file_limits import format_size_limit as _format_size_limit
from utils.logger import get_logger
from utils.runtime_settings import get_runtime_setting
from utils.tool_result_store import ToolResultStore
from utils.workspace_system_paths import SYSTEM_DIR_NAME

logger = get_logger(__name__)

conversation_dao = ConversationDao(session_context=lambda: get_session())
agent_inbox_dao = AgentInboxDao()

# 预览/打包上限（字节）：运行期经后台配置变量表读取（表覆盖 > env > 默认），异步入口
# 经 _text_preview_max_bytes 等解析后显式传参；以下常量仅作同步函数签名的兜底默认值
# （直接调用同步函数且未传参时生效，等价注册表默认 5MB/50MB/50MB）。
# 注意与 OFFICE_PREVIEW_MAX_CHARS（Office 转出 HTML 的字符上限）是两回事。
WORKSPACE_TEXT_PREVIEW_MAX_BYTES = 5 * 1024 * 1024
WORKSPACE_OFFICE_SOURCE_MAX_BYTES = 50 * 1024 * 1024

# raw（原始字节）预览上限目前无对应 env，主对话与技能管理预览共用 utils.file_limits 的单一来源。

WORKSPACE_ARCHIVE_MAX_BYTES = 50 * 1024 * 1024


async def _text_preview_max_bytes() -> int:
    """文本预览源上限（字节）：CHAT_DATA_TEXT_PREVIEW_MAX_MB 运行期读取。"""
    text_preview_max_mb = await get_runtime_setting("CHAT_DATA_TEXT_PREVIEW_MAX_MB", 5)
    return text_preview_max_mb * 1024 * 1024


async def _office_preview_source_max_bytes() -> int:
    """Office 预览源上限（字节）：CHAT_DATA_OFFICE_PREVIEW_SOURCE_MAX_MB 运行期读取。"""
    office_source_max_mb = await get_runtime_setting("CHAT_DATA_OFFICE_PREVIEW_SOURCE_MAX_MB", 50)
    return office_source_max_mb * 1024 * 1024


async def _archive_max_bytes() -> int:
    """目录打包下载 zip 产物上限（字节）：CHAT_DATA_WORKSPACE_ARCHIVE_MAX_MB 运行期读取。"""
    archive_max_mb = await get_runtime_setting("CHAT_DATA_WORKSPACE_ARCHIVE_MAX_MB", 50)
    return archive_max_mb * 1024 * 1024


# 这些状态下的 Run 正在写工作区，此时删除会让沙箱回写被判成「应用侧已变更」而使该 Run 落盘失败。
# 「waiting_user」是挂起等待用户输入，Run 自身不在写盘，且前端 runBusy 已为 false，故放行。
_BLOCKING_WORKSPACE_DELETE_RUN_STATUSES = frozenset({"pending", "active", "cancelling"})
_WORKSPACE_EDIT_LOCK_FILE_NAME = ".workspace-edit.lock"


class WorkspaceFileDeleteConflictError(RuntimeError):
    """删除请求与正在执行的 Run 冲突。"""


class WorkspaceFileSaveConflictError(RuntimeError):
    """保存请求与正在执行的 Run 或并发写入冲突。"""


class WorkspaceArchiveTooLargeError(RuntimeError):
    """目录打包下载的压缩包产物超过大小上限（限 zip 产物字节，非源文件大小）。"""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        super().__init__(f"压缩包超过大小限制（{_format_size_limit(max_bytes)}），已中止打包")


@dataclass(frozen=True)
class ConversationWorkspaceTree:
    """一次工作区遍历得到的文件与目录清单。"""

    files: list[dict[str, Any]]
    directories: list[dict[str, Any]]


def resolve_workspace_date(create_time: datetime | None) -> str:
    """解析会话创建日期（``YYYY-MM-DD``）作为工作区日期分层；``None`` 回退当前日期。

    会话工作区按创建时间归档（``threads/<uid>/<yyyy-MM-DD>/<cid>/``），不随后续活跃时间变化。
    """
    if create_time:
        return create_time.strftime("%Y-%m-%d")
    return datetime.now().strftime("%Y-%m-%d")


async def get_conversation_created_date(conversation_id: str, *, user_id: str) -> str | None:
    """返回当前用户会话的创建日期；会话不存在或无权访问时返回 ``None``。

    这是各入口获取工作区日期分层的权威入口：先经 ``ensure_conversation_workspace``
    落盘的路径必须与这里解析出的日期一致，避免同一会话分裂出多个日期目录。
    """
    thread = await conversation_dao.get_thread(conversation_id, user_id)
    if thread is None:
        return None
    return resolve_workspace_date(thread.create_time)


def delete_workspace_file(
    conversation_id: str,
    path: str,
    user_id: str = "system",
    *,
    created_date: str | None = None,
) -> dict[str, Any]:
    """删除会话工作区中的单个文件（同步实现，由 ``asyncio.to_thread`` 调用）。

    只删文件、不删目录：目录递归删除需要单独的确认交互，不在这里代劳。
    路径安全全部下沉到 ``delete_local_workspace_file``（符号链接拒绝、realpath 越界校验、
    系统结果目录拒绝），因此 ``workspace/.system/tool-result`` 在这里已被挡住。
    """
    logical_path = WORKSPACE_PATH_POLICY.parse(path)
    if logical_path.is_system_root:
        raise ValueError("系统数据目录只读，不支持删除")
    workspace = ensure_conversation_workspace(conversation_id, user_id, created_date=created_date)
    return delete_local_workspace_file(workspace["root"], path, allow_uploads=True)


async def _has_running_agent_run(conversation_id: str, user_id: str) -> bool:
    async with get_session() as session:
        run = await agent_inbox_dao.get_active_run_snapshot(session, conversation_id, user_id)
    return bool(run) and str(getattr(run, "status", "") or "") in _BLOCKING_WORKSPACE_DELETE_RUN_STATUSES


async def _delete_uploaded_file_record(
    conversation_id: str,
    user_id: str,
    relative_path: str,
) -> bool:
    """按 uploads 里的存储文件名清理上传记录（原文件 + 解析产物 + 软删记录）。

    uploads 是上传文件的权威存储，``uploaded_files.storage_dir`` 就是该目录下的文件名；
    不清理记录，历史消息里的附件卡片会指向一个已不存在的文件。
    返回是否命中记录——命中时物理删除已由上传文件服务完成。
    """
    if "/" in relative_path:
        # 记录里的 storage_dir 是文件名，子目录中的文件不由上传记录管理
        return False
    # 延迟导入：上传文件服务依赖本模块的工作区路径解析，模块级导入会形成环。
    from apps.agent_app.agent_service.uploaded_file_service import get_uploaded_file_service

    service = get_uploaded_file_service()
    for row in await service.get_files_by_thread(conversation_id, user_id=user_id):
        if str(row.get("storage_dir") or "") != relative_path:
            continue
        return await service.delete_file(
            str(row.get("id") or ""),
            user_id=user_id,
            thread_id=conversation_id,
        )
    return False


async def delete_conversation_workspace_file(
    conversation_id: str,
    *,
    user_id: str,
    path: str,
) -> dict[str, Any]:
    """删除当前用户会话工作区中的单个文件。

    三条约束：
    1. ``workspace/.system/tool-result`` 是查询结果与工具大结果的审计留存，永不删除；
    2. Run 正在执行时拒绝，避免把该 Run 的沙箱回写判成「应用侧已变更」而让它落盘失败；
    3. uploads 删除连带清理 ``uploaded_files`` 记录，避免历史附件卡片指向不存在的文件。
    """
    if await _has_running_agent_run(conversation_id, user_id):
        raise WorkspaceFileDeleteConflictError("智能体正在执行当前会话，请等本轮结束后再删除文件")

    logical_path = WORKSPACE_PATH_POLICY.parse(path)
    if logical_path.is_system_root:
        raise ValueError("系统数据目录只读，不支持删除")

    # uploads 命中上传记录时整条交给 UploadedFileService：它同时负责物理文件、解析产物与记录，
    # 不会留下「文件删了但账还在」的窗口；未命中记录（例如解析产物）才走纯物理删除。
    if logical_path.kind == "uploads" and await _delete_uploaded_file_record(
        conversation_id, user_id, logical_path.relative_path
    ):
        return {
            "path": f"{USER_DATA_VIRTUAL_ROOT}/{logical_path.normalized}",
            "type": "file",
            "record_cleaned": True,
        }

    result = await asyncio.to_thread(
        delete_workspace_file,
        conversation_id,
        path,
        user_id,
        created_date=await get_conversation_created_date(conversation_id, user_id=user_id),
    )
    return {**result, "record_cleaned": False}


def _tree_bytes(root: Path, *, exclude: Path | None = None) -> int:
    """统计目录下普通文件字节数；可排除旧目录，缺失/异常按 0 处理。"""
    if not root.is_dir():
        return 0
    total = 0
    for item in root.rglob("*"):
        if not item.is_file() or item.is_symlink():
            continue
        if exclude is not None and (item == exclude or exclude in item.parents):
            continue
        try:
            total += item.stat().st_size
        except OSError:
            continue
    return total


def get_workspace_total_size(workspace_root: str | Path) -> int:
    """统计会话工作区四个目录的总字节数。

    只统计普通文件；缺失目录按 0 处理。上传前校验与文件列表里的占用展示共用这一口径。
    """
    root = Path(workspace_root)
    legacy_semantic = root / "workspace" / "semantic"
    return sum(_tree_bytes(root / directory_name, exclude=legacy_semantic) for directory_name in WORKSPACE_DIR_NAMES)


def _is_stale_legacy_semantic(root: Path, path: Path) -> bool:
    """无条件忽略共享目录里的历史 semantic 文件（是否命中当前缓存都不计）。"""
    legacy_semantic = root / "workspace" / "semantic"
    return path == legacy_semantic or legacy_semantic in path.parents


def _append_project_workspace_entries(
    root: Path,
    files: list[dict[str, Any]],
    directories: list[dict[str, Any]],
) -> None:
    """把受控项目挂载点中的普通文件和目录一次投影到工作区清单。"""
    try:
        project = current_project_mount(root)
    except (OSError, ValueError) as err:
        logger.warning("读取项目文件挂载点失败: root=%s error=%s", root, err)
        return
    if project is None:
        return
    source_root = project.source_root
    logical_root = f"workspace/{project.logical_root}"

    def append_directory_item(item: Path, relative_path: str, name: str) -> None:
        try:
            stat = item.stat()
        except OSError:
            return
        directories.append(
            {
                "path": f"{USER_DATA_VIRTUAL_ROOT}/{relative_path}",
                "relative_path": relative_path,
                "directory": "workspace",
                "name": name,
                "mtime": stat.st_mtime,
                "source": "workspace",
            }
        )

    append_directory_item(source_root, logical_root, project.project_name)
    try:
        entries = sorted(source_root.rglob("*"))
    except OSError as err:
        logger.warning("遍历项目文件目录失败: root=%s error=%s", source_root, err)
        return
    for item in entries:
        if item.is_symlink():
            continue
        suffix = item.relative_to(source_root).as_posix()
        if item.is_dir():
            append_directory_item(item, f"{logical_root}/{suffix}", item.name)
            continue
        if not item.is_file():
            continue
        try:
            stat = item.stat()
        except OSError:
            continue
        relative_path = f"{logical_root}/{suffix}"
        files.append(
            {
                "path": f"{USER_DATA_VIRTUAL_ROOT}/{relative_path}",
                "relative_path": relative_path,
                "directory": "workspace",
                "name": item.name,
                "size": stat.st_size,
                "mtime": stat.st_mtime,
                "source": "workspace",
            }
        )


def _append_workspace_fs_entry(
    root: Path,
    directory_name: str,
    item: Path,
    files: list[dict[str, Any]],
    directories: list[dict[str, Any]],
) -> None:
    """把工作区中的一个普通文件或目录追加到对应清单。"""
    if item.is_symlink() or _is_stale_legacy_semantic(root, item):
        return
    try:
        relative_path = item.relative_to(root).as_posix()
        if item.is_dir():
            stat = item.stat()
            directories.append(
                {
                    "path": f"{USER_DATA_VIRTUAL_ROOT}/{relative_path}",
                    "relative_path": relative_path,
                    "directory": directory_name,
                    "name": item.name,
                    "mtime": stat.st_mtime,
                    "source": directory_name,
                }
            )
            return
        if not item.is_file():
            return
        resolved_item = resolve_workspace_path(
            str(root),
            f"{USER_DATA_VIRTUAL_ROOT}/{relative_path}",
            materialize_uploads=False,
        )
        stat = item.stat()
    except (OSError, ValueError):
        return
    files.append(
        {
            "path": to_visible_path(str(root), resolved_item),
            "relative_path": relative_path,
            "directory": directory_name,
            "name": item.name,
            "size": stat.st_size,
            "mtime": stat.st_mtime,
            "source": directory_name,
        }
    )


def list_workspace_entries(
    conversation_id: str,
    user_id: str = "system",
    *,
    created_date: str | None = None,
) -> ConversationWorkspaceTree:
    """一次遍历工作区，同时产出文件与目录清单，不跟随符号链接。"""
    paths = ensure_conversation_workspace(conversation_id, user_id, created_date=created_date)
    root = Path(paths["root"]).resolve()
    files: list[dict[str, Any]] = []
    directories: list[dict[str, Any]] = []
    for directory_name in WORKSPACE_DIR_NAMES:
        directory = root / directory_name
        if not directory.exists():
            continue
        for item in sorted(directory.rglob("*")):
            _append_workspace_fs_entry(root, directory_name, item, files, directories)
    _append_project_workspace_entries(root, files, directories)
    return ConversationWorkspaceTree(files=files, directories=directories)


def list_workspace_files(
    conversation_id: str,
    user_id: str = "system",
    *,
    created_date: str | None = None,
) -> list[dict[str, Any]]:
    """列出会话工作区中的文件；保留为单清单调用入口。"""
    return list_workspace_entries(
        conversation_id,
        user_id,
        created_date=created_date,
    ).files


def list_workspace_directories(
    conversation_id: str,
    user_id: str = "system",
    *,
    created_date: str | None = None,
) -> list[dict[str, Any]]:
    """列出会话工作区中的目录；保留为单清单调用入口。"""
    return list_workspace_entries(
        conversation_id,
        user_id,
        created_date=created_date,
    ).directories


def read_workspace_text_file(
    conversation_id: str,
    path: str,
    max_bytes: int = WORKSPACE_TEXT_PREVIEW_MAX_BYTES,
    user_id: str = "system",
    *,
    created_date: str | None = None,
) -> dict[str, Any]:
    """读取会话工作区中的文本文件。"""
    paths = ensure_conversation_workspace(conversation_id, user_id, created_date=created_date)
    root = paths["root"]
    target = resolve_workspace_path(root, path)
    # 系统数据目录只读展示：可预览、可下载（按会话鉴权），删改由写侧 assert_writable 拦截。
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"文件不存在: {path}")
    stat = target.stat()
    size = stat.st_size
    if size > max_bytes:
        raise ValueError(f"文件过大，暂不支持预览超过 {_format_size_limit(max_bytes)} 的文件")
    content = target.read_text(encoding="utf-8", errors="replace")
    visible_path = to_visible_path(root, target)
    return {
        "path": visible_path,
        "relative_path": visible_path.removeprefix("/mnt/user-data/"),
        "content": content,
        "size": size,
        "mtime": stat.st_mtime,
    }


def save_workspace_text_file(
    conversation_id: str,
    path: str,
    content: str,
    expected_mtime: float,
    max_bytes: int,
    user_id: str = "system",
    *,
    created_date: str | None = None,
) -> dict[str, Any]:
    """保存已存在的工作区文本文件（同步实现，由 ``asyncio.to_thread`` 调用）。"""
    logical_path = WORKSPACE_PATH_POLICY.parse(path)
    WORKSPACE_PATH_POLICY.assert_writable(logical_path)
    if logical_path.is_system_root:
        raise ValueError("workspace/.system 系统目录不能编辑")
    content_size = len(str(content or "").encode("utf-8"))
    if content_size > max_bytes:
        raise ValueError(f"文件内容超过大小限制（{_format_size_limit(max_bytes)}）")

    paths = ensure_conversation_workspace(conversation_id, user_id, created_date=created_date)
    root = str(Path(paths["root"]).resolve())
    lock_path = Path(root) / _WORKSPACE_EDIT_LOCK_FILE_NAME
    with open(lock_path, "a+", encoding="utf-8") as lock_fd:
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)
        try:
            if logical_path.normalized == "memory/memory.md":
                try:
                    return replace_memory_document(
                        root,
                        content,
                        expected_mtime=expected_mtime,
                        max_bytes=max_bytes,
                    )
                except MemoryDocumentConflictError as exc:
                    raise WorkspaceFileSaveConflictError(str(exc)) from exc

            target = resolve_workspace_path(root, path, writable=True)
            if not target.exists():
                raise FileNotFoundError(f"文件不存在: {path}")
            if not target.is_file():
                raise ValueError(f"目标是目录，不是文件: {path}")
            stat = target.stat()
            if stat.st_size > max_bytes:
                raise ValueError(f"文件过大，暂不支持编辑超过 {_format_size_limit(max_bytes)} 的文件")
            if abs(stat.st_mtime - float(expected_mtime)) > 1e-6:
                raise WorkspaceFileSaveConflictError("文件已被更新，请刷新后重试")
            result = write_local_workspace_text_file(root, path, content)
            return {
                "path": f"{USER_DATA_VIRTUAL_ROOT}/{logical_path.normalized}",
                "bytes": result["bytes"],
                "mtime": result["mtime"],
            }
        finally:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)


async def can_access_conversation_workspace(conversation_id: str, user_id: str) -> bool:
    """校验当前用户是否可访问 ChatData 会话工作区。"""
    if not str(conversation_id or "").strip() or not str(user_id or "").strip():
        return False
    agent_id = get_default_agent_id()
    if not agent_id:
        return False
    return await conversation_dao.exists_user_agent_thread(
        conversation_id=conversation_id,
        user_id=user_id,
        agent_id=agent_id,
    )


async def list_conversation_workspace_tree(
    conversation_id: str,
    *,
    user_id: str,
) -> ConversationWorkspaceTree | None:
    """校验会话权限并返回工作区树；无权限时返回 ``None``。"""
    normalized_conversation_id = str(conversation_id or "").strip()
    normalized_user_id = str(user_id or "").strip()
    if not normalized_conversation_id or not normalized_user_id:
        return None
    agent_id = get_default_agent_id()
    if not agent_id:
        return None
    thread = await conversation_dao.get_user_agent_thread(
        conversation_id=normalized_conversation_id,
        user_id=normalized_user_id,
        agent_id=agent_id,
    )
    if thread is None:
        return None
    return await asyncio.to_thread(
        list_workspace_entries,
        normalized_conversation_id,
        normalized_user_id,
        created_date=resolve_workspace_date(thread.create_time),
    )


async def list_conversation_workspace_files(
    conversation_id: str,
    *,
    user_id: str,
) -> list[dict[str, Any]]:
    """读取当前用户会话的持久化工作区文件。"""
    return await asyncio.to_thread(
        list_workspace_files,
        conversation_id,
        user_id,
        created_date=await get_conversation_created_date(conversation_id, user_id=user_id),
    )


async def list_conversation_workspace_directories(
    conversation_id: str,
    *,
    user_id: str,
) -> list[dict[str, Any]]:
    """读取当前用户会话工作区目录（用于展示空目录）。"""
    return await asyncio.to_thread(
        list_workspace_directories,
        conversation_id,
        user_id,
        created_date=await get_conversation_created_date(conversation_id, user_id=user_id),
    )


async def read_conversation_workspace_file(
    conversation_id: str,
    *,
    user_id: str,
    path: str,
    max_bytes: int | None = None,
) -> dict[str, Any]:
    """读取当前用户会话持久化工作区中的文本文件（上限运行期读取，None=按配置解析）。"""
    return await asyncio.to_thread(
        read_workspace_text_file,
        conversation_id,
        path,
        max_bytes if max_bytes is not None else await _text_preview_max_bytes(),
        user_id,
        created_date=await get_conversation_created_date(conversation_id, user_id=user_id),
    )


async def read_conversation_workspace_files(
    conversation_id: str,
    *,
    user_id: str,
    paths: list[str],
    max_bytes: int | None = None,
) -> dict[str, Any]:
    """批量读取会话工作区文本文件。

    会话归属与创建日期只解析一次，随后在同一个线程里顺序读文件；
    单个文件不存在、超限或不可读只记入 missing，不影响其它文件。
    """
    effective_max = max_bytes if max_bytes is not None else await _text_preview_max_bytes()
    created_date = await get_conversation_created_date(conversation_id, user_id=user_id)

    def _read_batch() -> dict[str, Any]:
        contents: dict[str, str] = {}
        missing: list[str] = []
        for path in paths:
            try:
                payload = read_workspace_text_file(
                    conversation_id,
                    path,
                    effective_max,
                    user_id,
                    created_date=created_date,
                )
            except (FileNotFoundError, ValueError, OSError):
                missing.append(path)
                continue
            contents[path] = str(payload.get("content") or "")
        return {"contents": contents, "missing": missing}

    return await asyncio.to_thread(_read_batch)


async def save_conversation_workspace_file(
    conversation_id: str,
    *,
    user_id: str,
    path: str,
    content: str,
    expected_mtime: float,
) -> dict[str, Any]:
    """保存当前用户会话中已存在的文本文件（人工在线编辑通道）。"""
    if await _has_running_agent_run(conversation_id, user_id):
        raise WorkspaceFileSaveConflictError("智能体正在执行当前会话，请等本轮结束后再保存文件")
    return await asyncio.to_thread(
        save_workspace_text_file,
        conversation_id,
        path,
        content,
        expected_mtime,
        await _text_preview_max_bytes(),
        user_id,
        created_date=await get_conversation_created_date(conversation_id, user_id=user_id),
    )


async def read_conversation_workspace_raw_file(
    conversation_id: str,
    *,
    user_id: str,
    path: str,
    max_bytes: int = WORKSPACE_RAW_PREVIEW_MAX_BYTES,
) -> dict[str, Any]:
    """读取会话工作区中的原始字节文件（用于 PDF/Word 等二进制预览/下载）。"""
    return await asyncio.to_thread(
        read_workspace_raw_file,
        conversation_id,
        path,
        max_bytes,
        user_id,
        created_date=await get_conversation_created_date(conversation_id, user_id=user_id),
    )


def normalize_archive_directory(directory: str | None) -> str:
    """归一化打包目录参数：顶层目录名或其下的子目录路径（如 ``outputs/月报/2026``）。

    放开到子目录后目录参数变成用户可控的路径，必须自己守住边界：
    - 首段必须在 ``WORKSPACE_DIR_NAMES`` 内，避免把打包范围指到工作区之外；
    - ``..`` / ``.`` / 空段一律拒绝（``..`` 直接报错，空段与 ``.`` 丢弃后重组）；
    - 统一 Windows 分隔符并去掉首尾斜杠，使前后端口径一致。

    可打包的顶层范围由前端白名单决定（当前只放开 outputs），这里只做路径合法性校验，
    不在后端重复一份产品白名单。
    """
    normalized = str(directory or "").strip().replace("\\", "/").strip("/")
    segments = [segment for segment in normalized.split("/") if segment and segment != "."]
    if not segments:
        raise ValueError("目录不能为空")
    if any(segment == ".." for segment in segments):
        raise ValueError(f"目录不支持打包: {directory}")
    if segments[0] not in WORKSPACE_DIR_NAMES:
        raise ValueError(f"目录不支持打包: {directory}")
    return "/".join(segments)


def _is_under_archive_directory(relative_path: str, directory: str) -> bool:
    """判断文件相对路径是否落在待打包目录内（含其子目录）。"""
    path = str(relative_path or "").strip().replace("\\", "/").strip("/")
    return path == directory or path.startswith(f"{directory}/")


def _archive_arcname(relative_path: str, directory: str) -> str:
    """压缩包内路径：以所选目录为根，避免子目录包解压后多出一层父目录。

    顶层 ``outputs`` 打包保持 ``outputs/...`` 结构；``outputs/月报`` 则打成
    ``月报/...``，解压后就是用户点击的那个目录本身。
    """
    parent = directory.rsplit("/", 1)[0] if "/" in directory else ""
    prefix = f"{parent}/"
    if parent and relative_path.startswith(prefix):
        return relative_path[len(prefix) :]
    return relative_path


def _archive_workspace_directory(
    conversation_id: str,
    directory: str,
    user_id: str = "system",
    *,
    created_date: str | None = None,
    archive_max_bytes: int | None = None,
) -> dict[str, Any]:
    """把会话工作区的目录（顶层目录或其下子目录）打成 zip，写入临时文件并返回其路径等信息。

    archive_max_bytes=None 时回退同步兜底常量（异步入口会显式传热值）。
    内容来源是 ``list_workspace_files`` 返回的可见清单（已排除内部文件与逃逸符号链接），
    **不重新遍历磁盘**；此处再显式排除 ``workspace/.system``；打包范围只放开 outputs 是产品交互选择，不是安全边界。
    注意与单文件下载口径不同：单文件下载已对所有可见文件（含 .system）放开，打包顶层范围
    仍只有 outputs（前端 ``ARCHIVE_DOWNLOADABLE_DIRECTORIES`` 与之对应）。

    大小限制针对 zip 产物字节（用户拍板 2026-09-19）：压缩率不可控，无法预检，故
    边写边计量（每个文件落包后核对临时文件大小），超限抛 WorkspaceArchiveTooLargeError。
    列表与打包之间文件可能被并发中的 Run 删除，消失的文件跳过而不失败；若因此
    一个文件都没打进包，按空目录处理报错。
    """
    normalized_directory = normalize_archive_directory(directory)
    if archive_max_bytes is None:
        archive_max_bytes = WORKSPACE_ARCHIVE_MAX_BYTES
    paths = ensure_conversation_workspace(conversation_id, user_id, created_date=created_date)
    root = str(Path(paths["root"]).resolve())
    files = [
        item
        for item in list_workspace_files(conversation_id, user_id, created_date=created_date)
        if _is_under_archive_directory(str(item["relative_path"]), normalized_directory)
        and not str(item["relative_path"]).startswith(f"workspace/{SYSTEM_DIR_NAME}/")
        and not is_system_result_workspace_path(
            root,
            resolve_workspace_path(root, f"{USER_DATA_VIRTUAL_ROOT}/{item['relative_path']}"),
        )
    ]
    if not files:
        raise FileNotFoundError(f"{normalized_directory} 目录下没有可打包的文件")

    # 临时文件名与 zip 名只用末段：子目录打包时全路径含斜杠，不能进文件名
    archive_name = normalized_directory.rsplit("/", 1)[-1]
    fd, tmp_path = tempfile.mkstemp(prefix=f"chatdata-{archive_name}-", suffix=".zip")
    os.close(fd)
    written = 0
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for item in files:
                relative_path = str(item["relative_path"])
                target = resolve_workspace_path(root, f"{USER_DATA_VIRTUAL_ROOT}/{relative_path}")
                if not target.is_file():
                    continue
                # arcname 以所选目录为根：顶层 outputs 包仍是 outputs/...，子目录包不再多套父目录
                zf.write(target, arcname=_archive_arcname(relative_path, normalized_directory))
                written += 1
                if os.path.getsize(tmp_path) > archive_max_bytes:
                    raise WorkspaceArchiveTooLargeError(archive_max_bytes)
        if not written:
            raise FileNotFoundError(f"{normalized_directory} 目录下没有可打包的文件")
    except Exception:
        # 失败一律清理临时文件（含超限中止），不留半成品
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise
    return {
        "temp_path": tmp_path,
        "filename": f"{archive_name}.zip",
        "file_count": written,
        "size": os.path.getsize(tmp_path),
    }


async def archive_conversation_workspace_directory(
    conversation_id: str,
    *,
    user_id: str,
    directory: str,
) -> dict[str, Any]:
    """打包当前用户会话工作区的目录（顶层目录或其下子目录，异步包装，打包走线程）。"""
    return await asyncio.to_thread(
        _archive_workspace_directory,
        conversation_id,
        directory,
        user_id,
        created_date=await get_conversation_created_date(conversation_id, user_id=user_id),
        archive_max_bytes=await _archive_max_bytes(),
    )


def _validate_office_preview_source(workspace_root: str, path: str, *, max_bytes: int | None = None) -> None:
    if max_bytes is None:
        max_bytes = WORKSPACE_OFFICE_SOURCE_MAX_BYTES
    target = resolve_workspace_path(workspace_root, path)
    if is_system_result_workspace_path(workspace_root, target):
        raise ValueError("工具结果缓存不支持 Office 预览")
    if target.suffix.lower() not in {".docx", ".xlsx", ".pptx"}:
        raise ValueError("OfficeCLI HTML 预览仅支持 .docx、.xlsx、.pptx 文件")
    if not target.is_file():
        raise FileNotFoundError(f"文件不存在: {path}")
    if target.stat().st_size > max_bytes:
        raise ValueError(f"文件过大，暂不支持预览超过 {_format_size_limit(max_bytes)} 的 Office 文件")


async def render_conversation_workspace_office_preview(
    conversation_id: str,
    *,
    user_id: str,
    path: str,
) -> dict[str, Any]:
    """Render an owned Office file from the application-side authoritative copy."""
    created_date = await get_conversation_created_date(conversation_id, user_id=user_id)
    workspace = ensure_conversation_workspace(conversation_id, user_id, created_date=created_date)
    workspace_root = workspace["root"]
    await asyncio.to_thread(
        _validate_office_preview_source,
        workspace_root,
        path,
        max_bytes=await _office_preview_source_max_bytes(),
    )
    runtime = ConversationWorkspaceRuntime(
        workspace_root=workspace_root,
        user_id=user_id,
        backend="local",
    )
    preview = await runtime.render_office_html(
        file_path=path,
        max_chars=OFFICE_PREVIEW_MAX_CHARS,
    )
    html = str(preview.get("html") or "")
    if bool(preview.get("truncated")):
        return {"available": False, "reason": "preview_too_large"}
    if not html:
        raise RuntimeError("OfficeCLI 未返回 HTML 预览内容")
    return {
        "available": True,
        "renderer": "officecli-html",
        "html": html,
        "truncated": False,
    }


def read_workspace_raw_file(
    conversation_id: str,
    path: str,
    max_bytes: int = WORKSPACE_RAW_PREVIEW_MAX_BYTES,
    user_id: str = "system",
    *,
    created_date: str | None = None,
) -> dict[str, Any]:
    """读取会话工作区中的原始字节文件，返回 bytes 与 mime 类型。"""
    paths = ensure_conversation_workspace(conversation_id, user_id, created_date=created_date)
    root = paths["root"]
    target = resolve_workspace_path(root, path)
    # 系统数据目录只读展示：原始字节可预览、可下载（按会话鉴权），删改由写侧 assert_writable 拦截。
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"文件不存在: {path}")
    size = target.stat().st_size
    if size > max_bytes:
        raise ValueError(f"文件过大，暂不支持预览超过 {max_bytes} 字节的文件")
    mime, _ = mimetypes.guess_type(str(target))
    visible_path = to_visible_path(root, target)
    return {
        "path": visible_path,
        "relative_path": visible_path.removeprefix("/mnt/user-data/"),
        "data": target.read_bytes(),
        "size": size,
        "mime": mime or "application/octet-stream",
    }


async def read_conversation_query_result(
    conversation_id: str,
    *,
    user_id: str,
    result_id: str,
) -> dict[str, Any] | None:
    """读取当前用户当前会话内被卸载的大查询结果。"""
    created_date = await get_conversation_created_date(conversation_id, user_id=user_id)
    return await asyncio.to_thread(
        ToolResultStore().load_query_result_for_conversation,
        result_id=result_id,
        conversation_id=conversation_id,
        user_id=user_id,
        created_date=created_date,
    )


def __getattr__(name: str) -> Any:
    """向后兼容：Local/Sandbox 后端实现类转发到 agent.workspace.runtime。"""
    if name in {"LocalWorkspaceBackend", "SandboxWorkspaceBackend"}:
        import importlib

        return getattr(importlib.import_module("apps.agent_app.agent_core.workspace.runtime"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
