"""Single result-budget boundary for every ChatData tool call."""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest, wrap_tool_call
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from apps.agent_app.agent_core.runtime_config import TOOL_RESULT_OFFLOAD_SIZE
from apps.agent_app.agent_core.workspace.runtime import workspace_runtime_from_state
from utils.logger import get_logger
from utils.query_result import query_result_status
from utils.tool_result_store import ToolResultKind, ToolResultRecord

from ..tool_results import (
    build_tool_result_recovery,
    build_tool_result_response,
    merge_tool_result_recovery_artifact,
    parse_internal_tool_result,
)
from ..tools.skill import SKILL_TOOL_NAME

logger = get_logger(__name__)

_READ_PAGINATED_TOOLS = frozenset({"file_read"})
# load_skill 的正文就是模型要读的指令，且技能门禁不依赖内容解析；不能被外置成 result_path。
_SKILL_CONTENT_TOOL = SKILL_TOOL_NAME
_TERMINAL_SUCCESS_STATUSES = frozenset({"succeeded", "partial"})
TOOL_RESULT_OFFLOADED_MARKER = "[tool_result_offloaded]"


def _join_member_errors(results: list[dict[str, Any]]) -> str:
    return "；".join(text for text in (str(item.get("error") or "").strip() for item in results) if text)


def _query_tool_status(query_result: dict[str, Any]) -> tuple[str, str | None]:
    """Map the query contract to the generic tool-result status."""
    status = query_result_status(query_result)
    results = [dict(item) for item in (query_result.get("results") or []) if isinstance(item, dict)]
    if status == "succeeded":
        failed_members = [item for item in results if query_result_status(item) in {"failed", "cancelled"}]
        if failed_members:
            return "partial", _join_member_errors(failed_members) or "部分执行对象失败"
        return "succeeded", None
    if status in {"pending", "running"}:
        return status, None
    return status, str(query_result.get("error") or "").strip() or None


def _query_render_context(
    query_result: dict[str, Any],
    meta: dict[str, Any],
) -> dict[str, Any]:
    context: dict[str, Any] = {}
    query_mode = str(meta.get("query_mode") or "").strip()
    sql = str(query_result.get("sql") or "").strip()
    if query_mode:
        context["query_mode"] = query_mode
    if sql:
        context["sql"] = sql
    return context


def create_tool_result_middleware() -> AgentMiddleware:
    """Create the sole boundary that turns raw tool output into model output."""

    @wrap_tool_call(name="ToolResultMiddleware")
    async def tool_result_middleware(
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        result = await handler(request)
        if not isinstance(result, ToolMessage) or result.status == "error":
            return result
        return await _finalize_tool_message(result, request)

    return tool_result_middleware


async def _finalize_tool_message(
    message: ToolMessage,
    request: Any,
) -> ToolMessage:
    tool_name = str(message.name or "").strip()
    if tool_name == _SKILL_CONTENT_TOOL:
        return message
    internal = parse_internal_tool_result(message.content)
    if internal is not None:
        content, recovery = await _finalize_query_result(internal, request, source_tool=tool_name)
        return _replace_tool_message(message, content=content, recovery=recovery)
    if tool_name in _READ_PAGINATED_TOOLS:
        recovery = _read_tool_recovery(tool_name, request, message.content)
        return _replace_tool_message(message, recovery=recovery) if recovery else message
    text = _tool_message_text(message.content)
    if text is None:
        return message
    if len(text) <= TOOL_RESULT_OFFLOAD_SIZE:
        return message
    externalized, recovery = await _externalize_generic_text(
        text,
        tool_name,
        _request_state(request),
        _request_user_id(request),
    )
    return _replace_tool_message(message, content=externalized, recovery=recovery)


async def _finalize_query_result(
    internal: dict[str, Any],
    request: Any,
    *,
    source_tool: str,
) -> tuple[str, dict[str, Any] | None]:
    query_result = dict(internal["payload"])
    meta = dict(internal["meta"])
    status, err = _query_tool_status(query_result)
    if status not in _TERMINAL_SUCCESS_STATUSES:
        return build_tool_result_response(
            status=status,
            err=err,
            render_format="none",
            render_data=None,
        ), None

    serialized_result = json.dumps(query_result, ensure_ascii=False, indent=2)
    result_size_chars = len(serialized_result)
    try:
        record = await _write_private_tool_result(
            content=serialized_result,
            suffix=".json",
            result_kind="query",
            state=_request_state(request),
            user_id=_request_user_id(request),
        )
    except Exception as exc:
        logger.error("保存查询工具结果恢复副本失败: %s", exc, exc_info=True)
        return build_tool_result_response(
            status="failed",
            err="查询已执行，但结果保存失败，当前无法展示或继续分析",
            render_format="none",
            render_data=None,
        ), None

    recovery = build_tool_result_recovery(
        source_tool=source_tool,
        result_path=record.virtual_path,
        result_kind="query",
        render_format="result_set",
        result_size_chars=result_size_chars,
        result_id=record.result_id,
    )

    render_data = {
        "result_id": record.result_id,
        "result_path": record.virtual_path,
        "total_count": query_result.get("total_count", 0),
        "execution_time_ms": query_result.get("execution_time_ms"),
        "result_size_chars": result_size_chars,
        "content_in_context": False,
        "context": _query_render_context(query_result, meta),
    }

    logger.info(
        "查询工具结果已保存: result_id=%s size_chars=%s rows=%s",
        record.result_id,
        result_size_chars,
        query_result.get("total_count", 0),
    )
    return build_tool_result_response(
        status=status,
        err=err,
        render_format="result_set",
        render_data=render_data,
    ), recovery


async def _externalize_generic_text(
    content: str,
    tool_name: str,
    state: dict[str, Any],
    user_id: str,
    *,
    suffix: str = ".txt",
    preview_chars: int = 512,
) -> tuple[str, dict[str, Any] | None]:
    try:
        record = await _write_private_tool_result(
            content=content,
            suffix=suffix,
            state=state,
            user_id=user_id,
        )
    except Exception as exc:
        logger.error("卸载工具结果失败: tool=%s error=%s", tool_name, exc, exc_info=True)
        return _build_truncated_tool_result_message(tool_name, len(content)), None
    recovery = build_tool_result_recovery(
        source_tool=tool_name,
        result_path=record.virtual_path,
        result_kind="text",
        render_format="none",
        result_size_chars=len(content),
        result_id=record.result_id,
    )
    return _build_offloaded_tool_result_message(
        tool_name=tool_name,
        result_path=record.virtual_path,
        result_size_chars=len(content),
        preview=_clip_text_to_chars(content, preview_chars),
    ), recovery


async def externalize_tool_text(
    content: str,
    *,
    source_tool: str,
    state: dict[str, Any],
    user_id: str,
    suffix: str = ".txt",
    preview_chars: int = 512,
) -> tuple[str, dict[str, Any] | None]:
    """把超限文本落盘并返回统一 offload 信封。

    供非工具结果的超长内容（如子智能体报告）复用同一条写盘与信封通路；
    写盘失败时返回截断事实消息，不向上抛异常。
    """
    return await _externalize_generic_text(
        content,
        source_tool,
        state,
        user_id,
        suffix=suffix,
        preview_chars=preview_chars,
    )


def _build_offloaded_tool_result_message(
    *,
    tool_name: str,
    result_path: str,
    result_size_chars: int,
    preview: str | None,
) -> str:
    """Return offload facts only; the system prompt owns their disposition."""
    lines = [
        TOOL_RESULT_OFFLOADED_MARKER,
        f"source_tool={tool_name}",
        f"result_path={result_path}",
        "content_in_context=false",
        f"result_size_chars={result_size_chars}",
    ]
    if preview:
        lines.extend(["", "preview:", preview])
    return "\n".join(lines)


def _build_truncated_tool_result_message(tool_name: str, result_size_chars: int) -> str:
    """Return facts only when an oversized result cannot be persisted."""
    required_lines = [
        "[tool_result_truncated]",
        "content_complete=false",
    ]
    required_content = "\n".join(required_lines)
    message_limit = max(TOOL_RESULT_OFFLOAD_SIZE, len(required_content))
    optional_lines = [
        f"source_tool={tool_name or '-'}",
        f"original_size_chars={max(int(result_size_chars), 0)}",
    ]
    lines = list(required_lines)
    for line in optional_lines:
        candidate = "\n".join([*lines, line])
        if len(candidate) <= message_limit:
            lines.append(line)
    return "\n".join(lines)


async def _write_private_tool_result(
    *,
    content: str,
    suffix: str,
    user_id: str,
    result_kind: ToolResultKind = "text",
    state: dict[str, Any],
) -> ToolResultRecord:
    """Persist one hidden result through the active conversation backend.

    Sandbox runs must write the remote workspace first so subsequent tools read
    the same filesystem view. Agent requests without a workspace are invalid;
    allowing a direct local-store fallback would reintroduce a second write path.
    """
    conversation_id = _required_state_field(state, "conversation_id")
    if not str(user_id or "").strip():
        raise ValueError("缺少工具结果归属字段: user_id")
    workspace = _state_workspace(state)
    workspace_root = str(workspace.get("workspace_root") or "").strip()
    if not workspace_root:
        raise ValueError("当前请求缺少会话工作区，无法保存工具结果")

    record = ToolResultRecord(
        result_id=str(uuid.uuid4()),
        suffix=suffix,
        conversation_id=conversation_id,
        user_id=user_id,
        result_kind=result_kind,
    )
    runtime = workspace_runtime_from_state(state, user_id=user_id)
    await runtime.write_tool_result(file_path=record.virtual_path, content=content)
    return record


def _clip_text_to_chars(content: str, char_limit: int) -> str:
    if not content:
        return content
    if char_limit <= 0:
        return ""
    if len(content) <= char_limit:
        return content
    marker = "\n\n[... 工具结果已截断 ...]\n\n"
    if char_limit <= len(marker) + 2:
        return content[:char_limit]
    head_size = max(1, (char_limit - len(marker)) * 2 // 3)
    tail_size = max(1, char_limit - len(marker) - head_size)
    return f"{content[:head_size]}{marker}{content[-tail_size:]}"


def _request_state(request: Any) -> dict[str, Any]:
    state = getattr(request, "state", None)
    return state if isinstance(state, dict) else {}


def _request_user_id(request: Any) -> str:
    """归属用户只读 run context；state 不再承载身份。"""
    context = getattr(getattr(request, "runtime", None), "context", None)
    return str(context.get("user_id") or "").strip() if isinstance(context, dict) else ""


def _state_workspace(state: dict[str, Any]) -> dict[str, Any]:
    workspace = state.get("workspace")
    return workspace if isinstance(workspace, dict) else {}


def _required_state_field(state: dict[str, Any], field: str) -> str:
    value = str(state.get(field) or "").strip()
    if not value:
        raise ValueError(f"缺少工具结果归属字段: {field}")
    return value


def _tool_message_text(content: Any) -> str | None:
    """Serialize structured tool content before applying the shared budget."""
    if isinstance(content, str):
        return content
    if isinstance(content, (dict, list)):
        return json.dumps(content, ensure_ascii=False, default=str)
    return None


def _read_tool_recovery(tool_name: str, request: Any, content: Any) -> dict[str, Any] | None:
    args = _request_tool_args(request)
    if tool_name == "file_read":
        result_path = str(args.get("file_path") or "").strip()
        if not result_path:
            return None
        return build_tool_result_recovery(
            source_tool=tool_name,
            result_path=result_path,
            result_size_chars=len(_tool_message_text(content) or ""),
            offset=_non_negative_int(args.get("offset"), default=0),
            limit=_positive_int(args.get("limit"), default=200),
        )
    return None


def _request_tool_args(request: Any) -> dict[str, Any]:
    tool_call = getattr(request, "tool_call", None)
    if not isinstance(tool_call, dict):
        return {}
    args = tool_call.get("args")
    return args if isinstance(args, dict) else {}


def _non_negative_int(value: Any, *, default: int) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return default


def _positive_int(value: Any, *, default: int) -> int:
    try:
        return max(int(value), 1)
    except (TypeError, ValueError):
        return default


def _replace_tool_message(
    message: ToolMessage,
    *,
    content: str | None = None,
    recovery: dict[str, Any] | None = None,
) -> ToolMessage:
    update: dict[str, Any] = {}
    if content is not None:
        update["content"] = content
    if recovery is not None:
        update["artifact"] = merge_tool_result_recovery_artifact(message.artifact, recovery)
    return message.model_copy(update=update) if update else message
