"""Conversation filesystem tools backed by one local or sandbox runtime."""

from __future__ import annotations

import asyncio
import difflib
from pathlib import PurePosixPath
from typing import Any

from langchain_core.tools import tool

from apps.agent_app.agent_core.runtime_config import FILE_READ_MAX_CHARS
from apps.agent_app.agent_core.workspace.runtime import ConversationWorkspaceRuntime
from apps.agent_app.agent_core.workspace.workspace_text_budget import MAX_FILE_READ_LINE_CHARS

from .common import (
    DEFAULT_READ_LIMIT,
    MAX_GLOB_RESULTS,
    MAX_GREP_RESULTS,
    MAX_READ_LIMIT,
    format_lines,
    json_dumps,
    tool_result_payload,
)

_DEFAULT_GLOB_RESULTS = 100
_DEFAULT_GREP_RESULTS = 100

# 整体读取上限（字符）：file_diff 等全文读取场景使用
FULL_READ_MAX_CHARS = 2 * 1024 * 1024
# read_text_file 是分页接口（offset 0 起始、返回 lines 数组、has_more/next_offset 翻页），
# 不存在一次性全文读取；需要全文的场景必须经 read_text_file_full 翻页拼接。
_FULL_READ_PAGE_LINES = 2_000
_FULL_READ_MAX_PAGES = 50


async def _fetch_full_read_page(
    workspace_runtime: ConversationWorkspaceRuntime,
    raw_path: str,
    offset: int,
    max_chars: int,
) -> tuple[str, int | None]:
    """拉取单页并做存在性/类型/越界/超限校验。

    返回 ``(page_text, next_offset)``：``next_offset`` 为 ``None`` 表示应当停止翻页
    （已到文件末尾、无下一偏移或越界）；出错（不存在/目录/二进制/超限/空文件）直接抛
    ``ValueError``。
    """
    page = await workspace_runtime.read_text_file(
        file_path=raw_path,
        offset=offset,
        limit=_FULL_READ_PAGE_LINES,
        max_chars=max_chars + 1,
        max_line_chars=None,
    )
    if not page.get("exists"):
        raise ValueError(f"文件不存在，请确认工作区路径: {raw_path}")
    if page.get("is_dir"):
        raise ValueError(f"目标是目录而非文件: {raw_path}")
    if page.get("is_binary"):
        raise ValueError(f"不支持按文本读取二进制文件: {raw_path}")
    if page.get("offset_out_of_range"):
        return "", None
    if page.get("truncated_lines"):
        raise ValueError(f"文件超过 {max_chars} 字符上限，无法整体读取: {raw_path}")
    lines = [str(item) for item in page.get("lines") or []]
    if not lines and offset == 0:
        raise ValueError(f"文件为空: {raw_path}")
    page_text = "\n".join(lines)
    if not page.get("has_more"):
        return page_text, None
    return page_text, page.get("next_offset")


async def read_text_file_full(
    workspace_runtime: ConversationWorkspaceRuntime,
    file_path: str,
    *,
    max_chars: int = FULL_READ_MAX_CHARS,
) -> str:
    """按 read_text_file 分页契约拉取工作区文本文件全文。

    任一页出现 truncated_lines（行级预算截断）或累计字符超上限，或翻页次数超过
    上限仍未读完，都视为文件超过整体读取上限，直接报错；二进制、目录、不存在、
    空文件同样报错。
    """
    raw_path = str(file_path or "").strip()
    if not raw_path:
        raise ValueError("file_path 不能为空")
    chunks: list[str] = []
    collected = 0
    offset = 0
    for _ in range(_FULL_READ_MAX_PAGES):
        page_text, next_offset = await _fetch_full_read_page(workspace_runtime, raw_path, offset, max_chars)
        if page_text:
            # 分隔符只出现在相邻两页之间；最后一页不能多算一个字符，
            # 否则恰好等于 max_chars 的文件会被误判为超限。
            collected += len(page_text) + (1 if chunks else 0)
            chunks.append(page_text)
            if collected > max_chars:
                raise ValueError(f"文件超过 {max_chars} 字符上限，无法整体读取: {file_path}")
        if next_offset is None:
            break
        offset = int(next_offset)
    else:
        raise ValueError(f"文件超过 {_FULL_READ_MAX_PAGES * _FULL_READ_PAGE_LINES} 行上限，无法整体读取: {file_path}")
    text = "\n".join(chunks)
    if not text.strip():
        raise ValueError(f"文件为空: {file_path}")
    return text


def _validate_relative_glob(pattern: str, *, field_name: str) -> str:
    normalized = str(pattern or "").strip().replace("\\", "/")
    if not normalized:
        raise ValueError(f"{field_name} 不能为空")
    parsed = PurePosixPath(normalized)
    if parsed.is_absolute() or ".." in parsed.parts:
        raise ValueError(f"{field_name} 只能在指定目录内匹配，不能包含绝对路径或 ..")
    return normalized


def _validate_filename_pattern(pattern: str, *, field_name: str) -> str:
    """Validate the filename-only pattern used by OpenSandbox Files search."""
    normalized = str(pattern or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} 不能为空")
    if "/" in normalized or "\\" in normalized:
        raise ValueError(
            f"{field_name} 只能匹配文件名，不能包含路径、绝对路径或 ..；"
            "需要路径级匹配请用 file_grep 的 glob，或把 path 指到更深层目录"
        )
    if normalized in {".", ".."}:
        raise ValueError(f"{field_name} 只能匹配文件名，不能包含路径、绝对路径或 ..")
    return normalized


# ---------------------------------------------------------------------------
# 各文件工具的实现函数。工具注册闭包只做参数透传，保持工厂认知复杂度达标
# （Sonar S3776 ≤15）；模型可见的工具名、docstring 与输出格式均不变。
# ---------------------------------------------------------------------------


async def _file_read_impl(
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    file_path: str,
    offset: int,
    limit: int,
) -> str:
    if offset < 0:
        raise ValueError("offset 必须大于等于 0")
    if limit < 1 or limit > MAX_READ_LIMIT:
        raise ValueError(f"limit 必须在 1-{MAX_READ_LIMIT} 之间")
    result = await workspace_runtime.read_text_file(
        file_path=file_path,
        offset=offset,
        limit=limit,
        max_chars=FILE_READ_MAX_CHARS,
    )
    visible_path = str(result.get("path") or file_path)
    if not result.get("exists"):
        return f"文件不存在: {file_path}"
    if result.get("is_dir"):
        return f"目标是目录，不是文件: {file_path}"
    if result.get("is_binary"):
        return f"暂不支持以文本方式读取二进制文件: {visible_path}"
    if result.get("empty"):
        total_lines_text = result.get("total_lines")
        if total_lines_text is None:
            total_lines_text = "unknown"
        return f"[file_read]\nfile_path={visible_path}\nstatus=empty\ntotal_lines={total_lines_text}\n"
    if result.get("offset_out_of_range"):
        return _file_read_offset_error(result, offset)
    lines = [str(item) for item in result.get("lines") or []]
    return _format_file_read_result(result, visible_path=visible_path, offset=offset, limit=limit, lines=lines)


def _file_read_offset_error(result: dict, offset: int) -> str:
    total_lines = result.get("total_lines")
    if total_lines is None:
        return f"offset {offset} 超出文件可读范围（总行数统计失败）"
    return f"offset {offset} 超出文件总行数（共 {total_lines} 行）"


def _truncated_line_flags(item: dict[str, Any]) -> tuple[str, str] | None:
    """返回单行的 ``(可重读 offset, 超单行上限行号)`` 标记；行号非法返回 None。"""
    line_number = item.get("line_number")
    if not isinstance(line_number, int):
        return None
    original_chars = item.get("original_chars")
    returned_chars = item.get("returned_chars")
    exceeds_cap = isinstance(original_chars, int) and original_chars > MAX_FILE_READ_LINE_CHARS
    target_chars = min(original_chars, MAX_FILE_READ_LINE_CHARS) if isinstance(original_chars, int) else None
    if isinstance(returned_chars, int) and target_chars is not None:
        can_retry = returned_chars < target_chars
    else:
        can_retry = not exceeds_cap
    return (str(line_number - 1) if can_retry else "", str(line_number) if exceeds_cap else "")


def _format_truncated_line_hint(truncated_lines: list[dict[str, Any]]) -> str:
    """区分整页字符预算截断和单行上限截断，给模型可直接执行的恢复提示。"""
    retry_offsets: list[str] = []
    too_long_lines: list[str] = []
    for item in truncated_lines:
        flags = _truncated_line_flags(item)
        if flags is None:
            continue
        retry_offset, too_long_line = flags
        if retry_offset:
            retry_offsets.append(retry_offset)
        if too_long_line:
            too_long_lines.append(too_long_line)
    hints: list[str] = []
    if retry_offsets:
        hints.append(f"可分别用 offset={','.join(retry_offsets)} 单独重读对应行")
    if too_long_lines:
        hints.append(
            f"第 {','.join(too_long_lines)} 行本身超过 {MAX_FILE_READ_LINE_CHARS} 字符，超出部分无法通过 file_read 读取"
        )
    return "；".join(hints)


def _format_file_read_result(
    result: dict,
    *,
    visible_path: str,
    offset: int,
    limit: int,
    lines: list[str],
) -> str:
    total_lines = result.get("total_lines")
    start_line = int(result.get("start_line") or offset + 1)
    end_line = int(result.get("end_line") or offset + len(lines))
    truncated_lines = [item for item in result.get("truncated_lines") or [] if isinstance(item, dict)]
    truncated_text = ",".join(str(item.get("line_number")) for item in truncated_lines)
    truncated_hint = _format_truncated_line_hint(truncated_lines)
    truncated_hint_text = f"\ntruncated_hint={truncated_hint}" if truncated_hint else ""
    next_offset = result.get("next_offset")
    next_offset_text = f"\nnext_offset={next_offset}" if next_offset is not None else ""
    truncated_text = f"\ntruncated=true\ntruncated_lines={truncated_text}" if truncated_text else ""
    return (
        "[file_read]\n"
        f"file_path={visible_path}\n"
        f"offset={offset}\nlimit={limit}\nstart_line={start_line}\nend_line={end_line}\n"
        f"total_lines={total_lines if total_lines is not None else 'unknown'}\n"
        f"has_more={'true' if result.get('has_more') else 'false'}"
        f"{next_offset_text}{truncated_text}{truncated_hint_text}\n\n"
        f"{format_lines(lines, start_line)}"
    )


async def _file_edit_impl(
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    file_path: str,
    old_content: Any,
    new_content: Any,
) -> str:
    if not isinstance(old_content, str) or not old_content:
        raise ValueError("old_content 必须是非空字符串；请先用 file_read 读取文件后传入待替换的完整原文")
    text = new_content if isinstance(new_content, str) else json_dumps(new_content)
    if text == old_content:
        raise ValueError("old_content 与 new_content 相同，不会产生任何修改；请检查 new_content 是否为期望的新内容")
    payload = await workspace_runtime.replace_text_file(
        file_path=file_path,
        old_content=old_content,
        new_content=text,
    )
    return tool_result_payload("file_edit", payload)


async def _file_write_impl(
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    file_path: str,
    content: Any,
) -> str:
    text = content if isinstance(content, str) else json_dumps(content)
    payload = await workspace_runtime.write_text_file(
        file_path=file_path,
        content=text,
        mode="overwrite",
    )
    return tool_result_payload("file_write", payload)


async def _file_transfer_impl(
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    source_path: str,
    destination_path: str,
    operation: str,
) -> str:
    if operation == "move":
        payload = await workspace_runtime.move_path(
            source_path=source_path,
            destination_path=destination_path,
        )
    elif operation == "copy":
        payload = await workspace_runtime.copy_path(
            source_path=source_path,
            destination_path=destination_path,
        )
    else:
        raise ValueError("operation 必须是 move 或 copy")
    return tool_result_payload("file_transfer", {"operation": operation, **payload})


async def _file_delete_impl(
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    path: str,
    recursive: bool,
) -> str:
    payload = await workspace_runtime.delete_path(
        path=path,
        recursive=recursive,
        expected_type=None,
    )
    return tool_result_payload("file_delete", payload)


async def _file_glob_impl(
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    pattern: str,
    path: str,
    max_results: int,
) -> str:
    normalized_pattern = _validate_filename_pattern(pattern, field_name="pattern")
    if max_results < 1 or max_results > MAX_GLOB_RESULTS:
        raise ValueError(f"max_results 必须在 1-{MAX_GLOB_RESULTS} 之间")
    entries = await workspace_runtime.search_files(
        path=str(path or "/mnt/user-data/workspace").strip(),
        pattern=normalized_pattern,
        max_results=max_results,
    )
    payload = {
        "path": str(path or "/mnt/user-data/workspace").strip(),
        "pattern": normalized_pattern,
        "count": len(entries),
        "entries": entries,
    }
    return tool_result_payload("file_glob", payload)


def _validate_grep_options(*, max_results: int, output_mode: str, context_lines: int) -> None:
    """校验 file_grep 的输出模式与数量/上下文参数，非法时抛 ValueError。"""
    if max_results < 1 or max_results > MAX_GREP_RESULTS:
        raise ValueError(f"max_results 必须在 1-{MAX_GREP_RESULTS} 之间")
    if output_mode not in ("content", "files_with_matches", "count"):
        raise ValueError("output_mode 必须是 content / files_with_matches / count 之一")
    if context_lines < 0 or context_lines > 10:
        raise ValueError("context_lines 必须在 0-10 之间")


async def _file_grep_impl(
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    pattern: str,
    path: str,
    glob: str,
    max_results: int,
    use_regex: bool = False,
    ignore_case: bool = False,
    context_lines: int = 0,
    output_mode: str = "content",
) -> str:
    # 字面模式：| 是多关键词 OR 分隔符（既有约定）；正则模式：pattern 整体交给 rg，
    # 其中的 | 是正则交替语法——若再拆分，(a|b) 分组、[a|b] 字符类会被拆成非法正则。
    patterns = [str(pattern or "").strip()] if use_regex else [p for p in str(pattern or "").split("|") if p]
    if not patterns or not patterns[0]:
        raise ValueError("pattern 不能为空")
    normalized_glob = _validate_relative_glob(glob, field_name="glob")
    _validate_grep_options(
        max_results=max_results,
        output_mode=output_mode,
        context_lines=context_lines,
    )
    result = await workspace_runtime.grep_text(
        path=str(path or "/mnt/user-data/workspace").strip(),
        patterns=patterns,
        glob=normalized_glob,
        max_results=max_results,
        max_chars=FILE_READ_MAX_CHARS,
        use_regex=use_regex,
        ignore_case=ignore_case,
        context_lines=context_lines,
        output_mode=output_mode,
    )
    payload = {
        "path": str(path or "/mnt/user-data/workspace").strip(),
        "pattern": pattern,
        "glob": normalized_glob,
        "output_mode": output_mode,
        "count": len(result.get("matches") or result.get("entries") or []),
        "has_more": bool(result.get("has_more")),
        "skipped_binary": int(result.get("skipped_binary") or 0),
        "skipped_large": int(result.get("skipped_large") or 0),
    }
    if "matches" in result:
        payload["matches"] = result.get("matches") or []
    else:
        payload["entries"] = result.get("entries") or []
    return tool_result_payload("file_grep", payload)


def _count_diff_lines(diff_lines: list[str]) -> tuple[int, int]:
    """统计 unified diff 的新增/删除行数，口径与前端 splitFileDiffLines 一致。"""
    in_hunk = False
    added = 0
    removed = 0
    for line in diff_lines:
        if line.startswith("@@"):
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


async def _file_diff_impl(
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    file_a: str,
    file_b: str,
) -> str:
    text_a = await read_text_file_full(workspace_runtime, file_a)
    text_b = await read_text_file_full(workspace_runtime, file_b)
    if text_a == text_b:
        return tool_result_payload(
            "file_diff",
            {
                "file_a": str(file_a),
                "file_b": str(file_b),
                "status": "identical",
                "added_lines": 0,
                "removed_lines": 0,
                "message": "两个文件内容完全一致",
            },
        )
    # 与 file_read 的 LF 行模型一致：裸 CR / 其他 Unicode 行分隔符是行内正文，
    # 不能用 str.splitlines()（它会把两侧都拆成同样的行，产出空 diff）。
    lines_a = text_a.split("\n")
    lines_b = text_b.split("\n")

    def _compute_diff() -> tuple[list[str], int, int]:
        # 纯 CPU 且对「高度相似的大文件」最坏近 O(n·m)，必须放线程池——
        # 直接跑在事件循环里会阻塞整个 worker 的所有会话。
        diff_lines = list(
            difflib.unified_diff(
                lines_a,
                lines_b,
                fromfile=str(file_a),
                tofile=str(file_b),
                lineterm="",
            )
        )
        # 首个 @@ 之前是文件头（---/+++）；正文行也可能以 +/-/---/+++ 开头，
        # 因此进入 hunk 后不再按前缀排除，与前端 splitFileDiffLines 口径一致。
        added, removed = _count_diff_lines(diff_lines)
        return diff_lines, added, removed

    diff_lines, added, removed = await asyncio.to_thread(_compute_diff)
    return tool_result_payload(
        "file_diff",
        {
            "file_a": str(file_a),
            "file_b": str(file_b),
            "status": "changed",
            "added_lines": added,
            "removed_lines": removed,
            "diff": "\n".join(diff_lines),
        },
    )


async def _file_list_impl(
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    path: str,
    max_depth: int,
) -> str:
    if max_depth < 1 or max_depth > 5:
        raise ValueError("max_depth 必须在 1-5 之间")
    raw = str(path or "/mnt/user-data/workspace").strip().replace("\\", "/")
    entries = await workspace_runtime.list_dir(path=raw, max_depth=max_depth)
    if not entries:
        return f"[file_list]\npath={raw}\nis_dir=true\ncount=0\n(空目录)"
    lines = ["[file_list]", f"path={raw}", "is_dir=true", f"count={len(entries)}", ""]
    for item in entries:
        lines.append(f"type={item['type']}  path={item['path']}  size={item['size']}  mtime={item['mtime']}")
    return "\n".join(lines)


def create_filesystem_tools(workspace_runtime: ConversationWorkspaceRuntime) -> list:
    """Build the single model-visible filesystem toolset for one conversation.

    All filesystem access is delegated to ``ConversationWorkspaceRuntime``. The
    runtime selects the local or OpenSandbox backend, while this module keeps
    names, argument validation, output format, and user-facing policy uniform.

    各工具的执行逻辑在模块级 ``_*_impl`` 函数中；闭包只做参数透传，
    保证本工厂的 Sonar 认知复杂度 ≤15。
    """

    @tool("file_read", parse_docstring=True)
    async def file_read(
        file_path: str,
        offset: int = 0,
        limit: int = DEFAULT_READ_LIMIT,
        intent: str = "",
    ) -> str:
        """
        读取文件。

        返回头中的 total_lines 是文件真实总行数：大文件先按 total_lines 评估规模，优先用
        file_grep 定位或按 offset 精确分页，不要从文件头开始逐页翻完整个大文件。
        返回头出现 truncated=true 时，truncated_lines 中的行被截断；若 truncated_hint 给出
        offset，可按该 offset 单独重读该行。单行本身超过单行上限的部分无法通过 file_read 继续读取。

        Args:
            file_path: 要读取的文件路径。
            offset: 起始行偏移，从 0 开始，默认从头读取。
            limit: 本次最多读取的源行数，默认 200、最大 500。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return await _file_read_impl(workspace_runtime, file_path=file_path, offset=offset, limit=limit)

    @tool("file_edit", parse_docstring=True)
    async def file_edit(
        file_path: str,
        old_content: str,
        new_content: Any,
        intent: str = "",
    ) -> str:
        """
        修改已有文本文件的一处内容。

        修改前必须先用 file_read 获取最新内容。old_content 必须是文件中完整、非空且唯一的一段原文；
        找不到、匹配多处或 new_content 与 old_content 相同时都会失败，不修改文件。
        新建或整体重写用 file_write；追加也用本工具：取文件末尾一段唯一原文作 old_content，
        new_content 为这段原文加换行再加新增内容。

        Args:
            file_path: 要修改的文件路径。
            old_content: 文件中完整、非空且唯一的一段待替换原文。
            new_content: 替换后的新内容；非字符串值会序列化为 JSON 文本写入。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return await _file_edit_impl(
            workspace_runtime, file_path=file_path, old_content=old_content, new_content=new_content
        )

    @tool("file_write", parse_docstring=True)
    async def file_write(
        file_path: str,
        content: Any,
        intent: str = "",
    ) -> str:
        """
        新建文本文件，或整体重写已有文件。

        已有文件只需局部修改或追加时用 file_edit，不要整体覆盖。
        单次 content 受模型单轮输出上限约束，过长会在生成阶段被截断成半截文件；
        超过约 8000 字符必须分块写入：先用本工具写前段，再用 file_edit 逐段追加
        （以文件当前末尾的唯一内容作 old_content，new_content 为这段原文接续新增内容）。

        Args:
            file_path: 新建或覆盖的目标文件路径。
            content: 文件完整内容；非字符串值会序列化为 JSON 文本写入。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return await _file_write_impl(workspace_runtime, file_path=file_path, content=content)

    @tool("file_transfer", parse_docstring=True)
    async def file_transfer(
        source_path: str,
        destination_path: str,
        operation: str,
        intent: str = "",
    ) -> str:
        """
        移动或复制文件。operation 必填：
        - move：移动或重命名文件/目录；
        - copy：复制单个文件（不支持目录）。

        目标路径不得存在，且其父目录必须已存在。

        Args:
            source_path: 源文件或目录路径。
            destination_path: 目标路径，不得存在，父目录必须已存在。
            operation: 操作类型，必须是 move 或 copy。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return await _file_transfer_impl(
            workspace_runtime,
            source_path=source_path,
            destination_path=destination_path,
            operation=operation,
        )

    @tool("file_delete", parse_docstring=True)
    async def file_delete(
        path: str,
        recursive: bool = False,
        intent: str = "",
    ) -> str:
        """删除文件或目录。非空目录必须显式设置 recursive=true；不能删除根目录，uploads、project 与 tool-results 下的只读文件不可删改。

        Args:
            path: 要删除的文件或目录路径。
            recursive: 非空目录是否递归删除，默认 false；删除文件时忽略。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return await _file_delete_impl(workspace_runtime, path=path, recursive=recursive)

    @tool("file_glob", parse_docstring=True)
    async def file_glob(
        pattern: str,
        path: str = "/mnt/user-data/workspace",
        max_results: int = _DEFAULT_GLOB_RESULTS,
        intent: str = "",
    ) -> str:
        """在指定目录内递归按文件名匹配，例如 `*.json` 或 `README.*`。默认搜索 /mnt/user-data/workspace，最多返回 500 项。

        Args:
            pattern: 文件名匹配模式，如 `*.json`。
            path: 搜索起始目录，默认 /mnt/user-data/workspace。
            max_results: 最多返回的匹配项数，范围 1-500。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return await _file_glob_impl(workspace_runtime, pattern=pattern, path=path, max_results=max_results)

    @tool("file_grep", parse_docstring=True)
    async def file_grep(
        pattern: str,
        path: str = "/mnt/user-data/workspace",
        glob: str = "**/*",
        max_results: int = _DEFAULT_GREP_RESULTS,
        use_regex: bool = False,
        ignore_case: bool = False,
        context_lines: int = 0,
        output_mode: str = "content",
        intent: str = "",
    ) -> str:
        """
        在文本文件中查找内容，默认递归搜索 /mnt/user-data/workspace。

        最多返回 200 条匹配，每条最多 500 字符，整体正文受 CHAT_DATA_FILE_READ_MAX_CHARS 限制；不限制单个文件大小，不遵循 .gitignore 等忽略规则，二进制文件按 ripgrep 的默认规则处理。
        大结果集先用 output_mode="files_with_matches" 看哪些文件命中，再用 output_mode="count" 看热点分布，最后收敛 path/glob 后取 content。

        Args:
            pattern: 要查找的内容。默认按字面匹配，可用 | 分隔多个关键词做 OR（如 error|warn）；use_regex=true 时整个 pattern 按 ripgrep 正则解释，| 是正则交替语法（如 (a|b)+c），不再按 | 拆分。
            path: 搜索起始目录，默认 /mnt/user-data/workspace。
            glob: 文件范围过滤模式，例如 `**/*.md`，默认匹配全部文件。
            max_results: 最多返回的条数（content 为匹配条数，其余模式为文件条数），范围 1-200。
            use_regex: true 时 pattern 按正则匹配（rg 引擎），默认 false 按字面匹配。
            ignore_case: true 时忽略大小写，默认 false。
            context_lines: content 模式下每条命中附带的前后上下文行数，0-10，默认 0。
            output_mode: 输出模式：content（默认，逐条匹配）、files_with_matches（命中文件清单）、count（每文件命中计数）。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return await _file_grep_impl(
            workspace_runtime,
            pattern=pattern,
            path=path,
            glob=glob,
            max_results=max_results,
            use_regex=use_regex,
            ignore_case=ignore_case,
            context_lines=context_lines,
            output_mode=output_mode,
        )

    @tool("file_diff", parse_docstring=True)
    async def file_diff(file_a: str, file_b: str, intent: str = "") -> str:
        """
        对比当前会话内两个文本文件的差异（unified diff），修改文件后自查改动范围用。

        两个文件整体读取（单文件上限 2 MiB，二进制不支持），输出 added_lines /
        removed_lines 统计与完整 unified diff；内容完全一致时 status=identical。
        file_edit/file_write/officecli 修改之后应先对比确认改动范围与预期一致，再继续下一步。
        docx/xlsx/pptx 是二进制不能直接对比：先用 officecli_run 执行 view <文件> text 并传
        save_stdout_to 把转存文本写到 workspace（需核对格式改动改用 annotated），再对比两个转存文本。

        Args:
            file_a: 原文件路径（diff 的 from 侧）。
            file_b: 对比文件路径（diff 的 to 侧）。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return await _file_diff_impl(workspace_runtime, file_a=file_a, file_b=file_b)

    @tool("file_mkdir", parse_docstring=True)
    async def file_mkdir(path: str, intent: str = "") -> str:
        """创建目录。不能创建根目录，也不能在 uploads、project 或 tool-results 只读目录下创建。

        Args:
            path: 要创建的目录路径。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return tool_result_payload("file_mkdir", await workspace_runtime.create_dir(path=path))

    @tool("file_list", parse_docstring=True)
    async def file_list(path: str = "/mnt/user-data/workspace", max_depth: int = 2, intent: str = "") -> str:
        """
        列出当前会话目录内容。path 必须是规范形式：/mnt/user-data/workspace、/mnt/user-data/outputs、/mnt/user-data/uploads、/mnt/user-data/memory 之一，或只读技能路径 /mnt/skills/<技能名>/...。

        max_depth 默认 2，范围 1-5。

        Args:
            path: 要列出的目录路径，必须使用规范形式。
            max_depth: 递归列出的最大深度，范围 1-5，默认 2。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        return await _file_list_impl(workspace_runtime, path=path, max_depth=max_depth)

    return [
        file_read,
        file_edit,
        file_write,
        file_transfer,
        file_delete,
        file_glob,
        file_grep,
        file_diff,
        file_mkdir,
        file_list,
    ]


__all__ = ["create_filesystem_tools", "read_text_file_full"]
