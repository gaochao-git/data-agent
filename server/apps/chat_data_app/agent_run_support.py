"""Agent 运行支撑层：从 agent_stream.py（原 handlers.py）拆出的运行准备与历史持久化。

- 运行准备：语义会话上下文、会话工作区、技能快照、附件解析、超长输入转文件、checkpoint 恢复对齐与初始状态解析
- 历史持久化：轮次历史落盘、模型快照串行写入器、checkpoint 消息对齐工具
- 回调持久化：_AgentRunStreamCallbacks 及 persist/flush/mark 系列回调

依赖方向：本模块只依赖 services 层与 agent 域服务，不反向依赖 handlers
（SSE 渲染层）；对 _AgentSseStreamAdapter 的引用仅为字符串注解（TYPE_CHECKING）。
"""

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast
from uuid import uuid4

from fastapi import Request
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.types import Command

from apps.agent_app import AgentRuntimeOptions
from apps.agent_app.context.context_budget import compact_context_usage_for_history, sanitize_context_usage_for_response
from apps.agent_app.contracts.project_context import ProjectRuntimeContext
from apps.agent_app.middleware.steering import SteeringMessageTracker
from apps.agent_app.skills import format_skills_prompt
from apps.agent_app.streaming.sse_protocol import SSE_EVENT_CONVERSATION_TITLE_UPDATED, SSE_EVENT_ERROR, format_sse
from apps.agent_app.workspace.runtime_skill_snapshot import (
    list_snapshot_skill_metadata,
)
from apps.agent_app.workspace.workspace_project_mount import prepare_project_mount
from apps.chat_data_app.services.agent_run.agent_inbox_service import agent_inbox_service
from apps.chat_data_app.services.agent_run.agent_run_event_service import agent_run_event_service
from apps.chat_data_app.services.agent_run.conversation_event_service import conversation_event_service
from utils.logger import get_logger

from .services import conversation_service as conversation
from .services.agent_run.conversation_workspace import (
    ConversationWorkspaceRuntime,
    ensure_conversation_workspace,
    get_conversation_created_date,
)
from .services.agent_run.uploaded_file_service import get_file_info
from .services.datasource.manager import get_datasource_manager
from .services.semantic.run.semantic_conversation_context import (
    SemanticConversationContext,
    prepare_semantic_conversation_context,
)
from .services.semantic.run.semantic_materializer import prematerialize_enabled_semantic_models

if TYPE_CHECKING:
    from .agent_stream import _AgentSseStreamAdapter

logger = get_logger(__name__)


# 用户输入超长时自动转为文件，阈值单位：字符数
USER_INPUT_OFFLOAD_THRESHOLD = 4000
USER_INPUT_PREVIEW_CHARS = 200


def _get_timestamp() -> str:
    """获取当前时间戳字符串，格式：YYYY-MM-DD HH:MM:SS"""
    return time.strftime("%Y-%m-%d %H:%M:%S")


async def prepare_conversation_workspace(
    conversation_id: str,
    user_id: str = "system",
    *,
    created_date: str | None = None,
) -> dict[str, str]:
    """异步准备 ChatData 会话工作目录（``created_date`` 为会话创建日期 YYYY-MM-DD）。"""
    return await asyncio.to_thread(
        _prepare_conversation_workspace_sync, conversation_id, user_id, created_date=created_date
    )


def _prepare_conversation_workspace_sync(
    conversation_id: str,
    user_id: str = "system",
    *,
    created_date: str | None = None,
) -> dict[str, str]:
    """同步创建 ChatData 会话工作目录。"""
    return ensure_conversation_workspace(conversation_id, user_id, created_date=created_date)


async def materialize_conversation_semantic_models(
    conversation_id: str,
    *,
    user_id: str,
    datasource_id: str | None,
) -> dict[str, Any]:
    """会话创建时把当前数据源组全部启用语义模型物化到 ``workspace/.system/semantic/``。

    输入框 @ 引用改走工作区文件后，语义模型以 YAML 文件形态出现在 @ 菜单里；
    在建会话时就物化，用户第一条消息即可引用，不必等首轮 run。物化本身幂等
    （sha256 缓存），首轮 run 的预物化自然降级为兜底。仅本地后端落盘：@ 菜单
    与工作区文件列表都读物理目录，运行期再按 runtime_options 换后端重刷。
    整体失败不抛出（返回 total=0）：创建会话不应因物化故障被阻断，首轮 run
    的 fail-fast 语义保持不变。
    """
    normalized_datasource_id = str(datasource_id or "").strip()
    if not normalized_datasource_id:
        return {"total": 0, "failed_ids": []}
    try:
        created_date = await get_conversation_created_date(conversation_id, user_id=user_id)
        workspace_paths = await prepare_conversation_workspace(conversation_id, user_id, created_date=created_date)
        workspace_runtime = ConversationWorkspaceRuntime(
            workspace_root=workspace_paths["root"],
            user_id=user_id,
        )
        source_type = ""
        try:
            datasource_meta = await get_datasource_manager().get_datasource_meta_async(normalized_datasource_id)
            source_type = str((datasource_meta or {}).get("source_type") or "")
        except Exception as meta_err:
            logger.warning("会话创建物化：读取数据源组元信息失败: %s", meta_err)
        return await prematerialize_enabled_semantic_models(
            workspace_runtime=workspace_runtime,
            datasource_id=normalized_datasource_id,
            user_id=user_id,
            source_type=source_type,
        )
    except Exception as err:
        logger.warning(
            "会话创建时语义模型物化失败（首轮运行将重试）: conversation_id=%s datasource_id=%s error=%s",
            conversation_id,
            normalized_datasource_id,
            err,
        )
        return {"total": 0, "failed_ids": []}


def _build_agent_context_state(
    *,
    conversation_id: str,
    **extra_state: Any,
) -> dict[str, Any]:
    """构造单一 Agent 的状态字段。"""
    state = {"conversation_id": conversation_id}
    state.update(extra_state)
    return state


def _latest_ai_message_in_state(state: Any | None) -> Any | None:
    """取 checkpoint 状态里最后一条 AIMessage；没有则 None。"""
    values = getattr(state, "values", None) if state is not None else None
    messages = values.get("messages") if isinstance(values, dict) else []
    for message in reversed(messages or []):
        if isinstance(message, AIMessage):
            return message
    return None


def _stamp_ai_message(
    patched: Any,
    additional_kwargs: dict[str, Any],
    *,
    has_timestamp: bool,
    completed_at_ms: int | None,
    generation_stats: dict[str, int] | None,
) -> None:
    patched.additional_kwargs = dict(additional_kwargs)
    if not has_timestamp or completed_at_ms is not None:
        if completed_at_ms is not None:
            patched.additional_kwargs["timestamp"] = time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(completed_at_ms / 1000)
            )
        else:
            patched.additional_kwargs["timestamp"] = _get_timestamp()
    if generation_stats:
        patched.additional_kwargs["generation_stats"] = generation_stats


def _replace_ai_message(messages: list[Any], latest: Any, patched: Any) -> list[Any] | None:
    for index, message in enumerate(messages):
        if message is latest:
            replaced = list(messages)
            replaced[index] = patched
            return replaced
    return None


def _patch_ai_message_in_state(state: Any | None, latest: Any, patched: Any) -> Any | None:
    if state is None:
        return state
    values = getattr(state, "values", None)
    messages = values.get("messages") if isinstance(values, dict) else None
    if not isinstance(messages, list):
        return state
    patched_messages = _replace_ai_message(messages, latest, patched)
    if patched_messages is None or not hasattr(state, "_replace"):
        return state
    typed_values: dict[str, Any] = dict(cast(dict[str, Any], values))
    typed_values["messages"] = patched_messages
    return state._replace(values=typed_values)


async def _persist_latest_ai_message_timestamp(
    agent: Any,
    config: dict[str, Any],
    state: Any | None,
    generation_stats: dict[str, int] | None = None,
    completed_at_ms: int | None = None,
    write_checkpoint: bool = True,
) -> Any | None:
    """为最新 AIMessage 补充完成时间与生成统计，保持历史消息时间口径一致。

    generation_stats（服务端口径生成统计）与 timestamp 同通道写入 additional_kwargs，
    随 checkpoint 进入 turn 历史持久化，历史回放可见。
    completed_at_ms：流结束墙钟（毫秒）。传入时把时间戳覆盖为流结束时刻，与
    generation_stats.total_duration_ms 共用同一完成锚点，保证「用户发送时刻 +
    用时 ≈ AI 消息时间戳」的口径自洽；不传时保留 ResponseTimestampMiddleware
    的模型响应章（回退口径）。
    """
    latest_ai_message = _latest_ai_message_in_state(state)
    if latest_ai_message is None:
        return state
    # 图停在 LangGraph interrupt（如 ask_user_question 人工应答）时禁止补写：
    # aupdate_state(as_node="model") 会创建新 checkpoint 并抹掉 pending interrupt，
    # 导致 question_requested 不下发、Run 被误判为 completed（0cb2fdd 引入的回归）。
    # 本轮 generation_stats 一并跳过，待用户应答恢复后的下一轮 finish 再盖章。
    if getattr(state, "interrupts", None):
        return state
    additional_kwargs = getattr(latest_ai_message, "additional_kwargs", None) or {}
    # ResponseTimestampMiddleware 在模型响应时盖的章是中途时刻（之后还有流收尾），
    # 传入 completed_at_ms 时统一覆盖为流结束时刻。
    has_timestamp = bool(additional_kwargs.get("timestamp"))
    if (has_timestamp or not hasattr(agent, "aupdate_state")) and not generation_stats and completed_at_ms is None:
        return state
    try:
        patched_message = (
            latest_ai_message.model_copy(deep=True)
            if hasattr(latest_ai_message, "model_copy")
            else latest_ai_message.copy(deep=True)
        )
        _stamp_ai_message(
            patched_message,
            additional_kwargs,
            has_timestamp=has_timestamp,
            completed_at_ms=completed_at_ms,
            generation_stats=generation_stats,
        )
        if not write_checkpoint:
            return _patch_ai_message_in_state(state, latest_ai_message, patched_message)
        await agent.aupdate_state(config, {"messages": [patched_message]}, as_node="model")
        return await agent.aget_state(config) if hasattr(agent, "aget_state") else state
    except Exception as exc:
        logger.warning("保存 DataAnalyze 助手消息时间失败: %s", exc)
        return state


def _resolve_history_turn_ids(messages: list[Any], turn_id: str) -> list[str]:
    turn_ids = [
        message_id
        for message in messages
        if isinstance(message, HumanMessage) and (message_id := _stream_message_id(message))
    ]
    if turn_id and turn_id not in turn_ids:
        turn_ids.insert(0, turn_id)
    return turn_ids


def _resolve_history_usage(values: dict[str, Any] | None, stream_adapter: "_AgentSseStreamAdapter") -> Any:
    usage = (values or {}).get("token_usage")
    latest_usage = getattr(stream_adapter, "latest_token_usage", None)
    if isinstance(latest_usage, dict) and (latest_usage.get("breakdown") or latest_usage.get("llm_calls")):
        usage = latest_usage
    return usage


def _resolve_history_stream_id(
    snapshot_stream_id: str | None,
    stream_event_id_provider: Callable[[], str | None] | None,
) -> str | None:
    if snapshot_stream_id is not None:
        return snapshot_stream_id
    return stream_event_id_provider() if stream_event_id_provider else None


def _merge_generation_stats_into_latest_ai(
    messages: list[BaseMessage],
    generation_stats: dict[str, int] | None,
) -> list[BaseMessage]:
    """把失败轮次的统计补到最后一条 AI 消息，供部分历史回放展示。"""
    if not generation_stats:
        return messages
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if not isinstance(message, AIMessage):
            continue
        additional_kwargs = dict(getattr(message, "additional_kwargs", None) or {})
        existing = additional_kwargs.get("generation_stats")
        additional_kwargs["generation_stats"] = {
            **(existing if isinstance(existing, dict) else {}),
            **generation_stats,
        }
        patched = message.model_copy(update={"additional_kwargs": additional_kwargs})
        return [*messages[:index], patched, *messages[index + 1 :]]
    return messages


def _failure_generation_stats(stream_adapter: Any | None) -> dict[str, int]:
    """失败轮次可观测统计：仅取已经完成推进的图步数，不补造未完成步骤。"""
    supersteps = getattr(stream_adapter, "supersteps", 0)
    if not isinstance(supersteps, int) or supersteps <= 0:
        return {}
    stats = {"supersteps": supersteps}
    config = getattr(stream_adapter, "config", None)
    recursion_limit = config.get("recursion_limit") if isinstance(config, dict) else None
    if isinstance(recursion_limit, int) and recursion_limit > 0:
        stats["recursion_limit"] = recursion_limit
    return stats


async def _persist_agent_turn_history(
    stream_adapter: "_AgentSseStreamAdapter",
    *,
    conversation_id: str,
    user_id: str,
    username: str | None,
    turn_id: str,
    state_override: dict[str, Any] | None = None,
    run_id: str | None = None,
    owner_token: str | None = None,
    stream_event_id_provider: Callable[[], str | None] | None = None,
    snapshot_stream_id: str | None = None,
    generation_stats: dict[str, int] | None = None,
) -> None:
    """将本轮完整消息、工具结果和思考分段追加到独立历史。"""
    values = state_override
    if values is None:
        values = getattr(getattr(stream_adapter, "state", None), "values", None)
    state_messages = values.get("messages") if isinstance(values, dict) else []
    if not isinstance(state_messages, list):
        return
    messages = _merge_archived_turn_messages(
        getattr(stream_adapter, "archived_turn_messages", []),
        state_messages,
        turn_id=turn_id,
    )
    messages = _merge_generation_stats_into_latest_ai(messages, generation_stats)
    turn_ids = _resolve_history_turn_ids(messages, turn_id)
    usage = _resolve_history_usage(values, stream_adapter)
    history_signatures = getattr(stream_adapter, "history_event_signatures", None)
    for current_turn_id in turn_ids:
        # token_usage 是会话级单行快照（event_key 固定），只随最后一轮写一次即可。
        is_last_turn = current_turn_id == turn_ids[-1]
        persist_kwargs = {
            "conversation_id": conversation_id,
            "user_id": user_id,
            "operator_name": username or "",
            "turn_id": current_turn_id,
            "messages": messages,
            "reasoning_segments": stream_adapter.reasoning_segments,
            "context_compression_events": (values or {}).get("context_compression_events") or [],
            "token_usage": compact_context_usage_for_history(sanitize_context_usage_for_response(usage))
            if is_last_turn
            else None,
        }
        if run_id and stream_event_id_provider is not None:
            # persist_kwargs 为异构 dict 展开，mypy 无法把 dict[str, 联合类型] 对齐到
            # 具名 kwargs 签名（键值在上方逐一构造、与签名一一对应）；此为 mypy 已知限制。
            await conversation_event_service.persist_turn_with_checkpoint(
                **persist_kwargs,  # type: ignore[arg-type]
                run_id=run_id,
                owner_token=owner_token,
                stream_id=_resolve_history_stream_id(snapshot_stream_id, stream_event_id_provider),
                persisted_signatures=history_signatures,
            )
        else:
            await conversation_event_service.persist_turn(
                **persist_kwargs,  # type: ignore[arg-type]
                persisted_signatures=history_signatures,
            )


class _LatestModelSnapshotWriter:
    """Serialize snapshot writes while coalescing an obsolete pending snapshot."""

    def __init__(
        self,
        write_snapshot: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        task_name: str,
    ) -> None:
        self._write_snapshot = write_snapshot
        self._task_name = task_name
        self._pending: dict[str, Any] | None = None
        self._task: asyncio.Task[None] | None = None

    def submit(self, state: dict[str, Any]) -> None:
        snapshot = dict(state or {})
        if isinstance(snapshot.get("messages"), list):
            snapshot["messages"] = list(snapshot["messages"])
        if isinstance(snapshot.get("context_compression_events"), list):
            snapshot["context_compression_events"] = list(snapshot["context_compression_events"])
        self._pending = snapshot
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name=self._task_name)

    async def flush(self) -> None:
        while self._task is not None:
            task = self._task
            await task
            if self._task is task and self._pending is None:
                return

    async def _run(self) -> None:
        while self._pending is not None:
            snapshot = self._pending
            self._pending = None
            try:
                await self._write_snapshot(snapshot)
            except Exception:
                logger.warning("模型调用完成后的会话历史快照写入失败", exc_info=True)


def _merge_archived_turn_messages(
    archived_messages: list[BaseMessage],
    state_messages: list[BaseMessage],
    *,
    turn_id: str,
) -> list[BaseMessage]:
    """Merge pre-compression snapshots with the final checkpoint turn."""
    current_state_turn = _messages_from_turn(state_messages, turn_id)
    if not archived_messages:
        return current_state_turn or state_messages
    return _merge_message_snapshots(archived_messages, current_state_turn)


def _messages_from_turn(messages: list[BaseMessage], turn_id: str) -> list[BaseMessage]:
    for index, message in enumerate(messages):
        if isinstance(message, HumanMessage) and _stream_message_id(message) == turn_id:
            return list(messages[index:])
    return []


def _merge_message_snapshots(
    existing: list[BaseMessage],
    incoming: list[BaseMessage],
) -> list[BaseMessage]:
    """Merge monotonic turn snapshots while retaining original full payloads."""
    merged = list(existing)
    seen = {key for index, message in enumerate(merged) if (key := _stream_message_key(message, index)) is not None}
    for index, message in enumerate(incoming):
        key = _stream_message_key(message, index)
        if key is not None and key in seen:
            continue
        merged.append(message)
        if key is not None:
            seen.add(key)
    return merged


def _tool_call_ids_of(message: AIMessage) -> tuple[str, ...]:
    tool_call_ids = tuple(
        str((tool_call or {}).get("id") or "").strip()
        for tool_call in getattr(message, "tool_calls", None) or []
        if str((tool_call or {}).get("id") or "").strip()
    )
    return tool_call_ids


def _tool_message_key(message: ToolMessage) -> tuple[Any, ...] | None:
    tool_call_id = str(getattr(message, "tool_call_id", "") or "").strip()
    return ("tool", tool_call_id) if tool_call_id else None


def _stream_message_key(message: BaseMessage, index: int) -> tuple[Any, ...] | None:
    message_id = _stream_message_id(message)
    if message_id:
        return ("id", message_id)
    if isinstance(message, ToolMessage):
        return _tool_message_key(message)
    if isinstance(message, AIMessage):
        tool_call_ids = _tool_call_ids_of(message)
        if tool_call_ids:
            return ("ai_tools", *tool_call_ids)
        return ("ai", str(message.content or ""))
    if isinstance(message, HumanMessage):
        return ("human", str(message.content or ""))
    return (message.__class__.__name__, str(getattr(message, "content", "") or ""), index)


def _stream_message_id(message: BaseMessage) -> str:
    return str(getattr(message, "id", "") or "").strip()


async def _persist_partial_agent_turn_history(
    stream_adapter: "_AgentSseStreamAdapter | None",
    *,
    conversation_id: str,
    user_id: str,
    username: str | None,
    turn_id: str,
    run_id: str | None = None,
    owner_token: str | None = None,
    stream_event_id_provider: Callable[[], str | None] | None = None,
) -> None:
    """流中断时尽力保存已写入 checkpoint 的可见历史，不影响原始异常。"""
    if stream_adapter is None:
        return
    try:
        if stream_adapter.state is None and hasattr(stream_adapter.agent, "aget_state"):
            stream_adapter.state = await stream_adapter.agent.aget_state(stream_adapter.config)
        generation_stats = _failure_generation_stats(stream_adapter)
        await _persist_agent_turn_history(
            stream_adapter,
            conversation_id=conversation_id,
            user_id=user_id,
            username=username,
            turn_id=turn_id,
            run_id=run_id,
            owner_token=owner_token,
            stream_event_id_provider=stream_event_id_provider,
            generation_stats=generation_stats,
        )
    except Exception:
        logger.warning("流异常后的会话历史补写失败: conversation_id=%s", conversation_id, exc_info=True)


class _AgentRunPreparationError(Exception):
    """Agent 流准备阶段致命失败；message 即下发前端的 error 文案。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _resolve_agent_turn_id(
    resume_turn_id: str | None,
    turn_id: str | None,
    user_message: HumanMessage | None,
    adopted_messages: list[HumanMessage] | None,
) -> str:
    """当前轮次 ID：恢复轮 > 请求轮 > 用户消息 ID > 首条接管消息 ID。"""
    return (
        resume_turn_id
        or turn_id
        or str(user_message.id if user_message else (adopted_messages[0].id if adopted_messages else ""))
        or ""
    )


async def _resolve_workspace_created_date(thread_id: str, user_id: str | None) -> str | None:
    """解析会话创建日期（工作区日期分层）；无依赖的准备项，供准备段并行调用。

    经本模块命名空间转发 get_conversation_created_date，测试桩与既有口径一致。
    """
    return await get_conversation_created_date(thread_id, user_id=user_id or "system")


async def _prepare_agent_semantic_context(
    *,
    thread_id: str,
    datasource_id: str | None,
    user_id: str | None,
    semantic_config_id: str | None,
) -> SemanticConversationContext:
    """准备语义会话上下文并校验数据源绑定；致命失败抛 _AgentRunPreparationError。"""
    semantic_context = await prepare_semantic_conversation_context(
        datasource_id=datasource_id,
        semantic_config_id=semantic_config_id,
        user_id=user_id,
    )
    if semantic_context.semantic_config_error:
        logger.warning("智能问数指标集准备失败: %s", semantic_context.semantic_config_error)
        raise _AgentRunPreparationError(semantic_context.semantic_config_error)
    if semantic_context.datasource_id and semantic_context.datasource_meta is not None:
        bound_datasource_id = await conversation.resolve_datasource_binding(
            thread_id,
            user_id or "system",
            semantic_context.datasource_id,
        )
        if bound_datasource_id != semantic_context.datasource_id:
            raise _AgentRunPreparationError("当前会话已绑定其他数据源组，请新建会话后再切换。")
    if semantic_context.semantic_config:
        logger.info(
            "智能问数使用手选指标集: %s",
            semantic_context.semantic_config.get("name") or semantic_context.semantic_config.get("id"),
        )
    else:
        logger.info("智能问数未手动选择指标集，将由模型按需调用选择工具")
    return semantic_context


async def _prepare_agent_workspace_runtime(
    *,
    thread_id: str,
    datasource_id: str | None,
    user_id: str | None,
    username: str | None,
    semantic_context: SemanticConversationContext,
    runtime_options: AgentRuntimeOptions,
    created_date: str | None,
    project_context: ProjectRuntimeContext | None = None,
) -> tuple[dict[str, str], ConversationWorkspaceRuntime, str]:
    """准备会话工作区并预物化语义目录；目录整体失败抛 _AgentRunPreparationError。

    created_date 由调用方在准备段并行解析后传入（只依赖 thread_id，与本函数无依赖）；
    会话不存在时为 None，prepare_conversation_workspace 回退当前日期。
    返回（workspace 路径表, workspace 运行时, 语义物化缺失说明）。
    """
    user_id_str = user_id or "system"
    workspace_paths = await prepare_conversation_workspace(thread_id, user_id_str, created_date=created_date)
    workspace_runtime = ConversationWorkspaceRuntime(
        workspace_root=workspace_paths["root"],
        user_id=user_id_str,
        backend=runtime_options.workspace_backend,
        username=str(username or "").strip(),
        project_id=project_context.project_id if project_context is not None else "",
        project_plugin_names=project_context.plugin_names if project_context is not None else None,
        project_files_root=Path(project_context.files_root) if project_context is not None else None,
    )
    await _mount_project_files(workspace_paths["root"], project_context)
    # 语义目录预物化：agent 循环前把全部启用模型写好，模型可不经 semantic_search
    # 直接 dir_list/file_grep/file_read 检索 /mnt/user-data/workspace/.system/semantic/。
    # 目录是语义检索的唯一来源，物化异常属基础设施故障：带着空目录继续只会让
    # 模型误判为“没有语义模型”，因此直接终止本轮，不进入 agent 循环。
    # 部分模型物化失败不终止本轮，但把缺失清单注入上下文，让模型能区分
    # “数据源组没有该模型”和“该模型本轮未物化”。
    try:
        prematerialized = await prematerialize_enabled_semantic_models(
            workspace_runtime=workspace_runtime,
            datasource_id=datasource_id,
            user_id=user_id,
            source_type=str((semantic_context.datasource_meta or {}).get("source_type") or ""),
        )
    except Exception as err:
        logger.error(
            "语义模型预物化失败，终止本轮: thread_id=%s datasource_id=%s error=%s",
            thread_id,
            datasource_id,
            err,
        )
        raise _AgentRunPreparationError("语义模型目录初始化失败，请稍后重试。") from None
    if prematerialized["total"]:
        logger.info(
            "语义模型预物化完成: thread_id=%s datasource_id=%s files=%s",
            thread_id,
            datasource_id,
            prematerialized["total"],
        )
    failed_ids = [str(item) for item in prematerialized.get("failed_ids") or [] if str(item).strip()]
    if not failed_ids:
        return workspace_paths, workspace_runtime, ""
    logger.error(
        "语义模型预物化部分失败: thread_id=%s datasource_id=%s failed_ids=%s",
        thread_id,
        datasource_id,
        failed_ids,
    )
    materialize_note = (
        "注意：本轮语义目录物化不完整，以下语义模型未能生成 YAML 文件："
        + "、".join(failed_ids)
        + "。目录中检索不到这些模型不代表数据源组没有该模型；如用户问题命中这些模型，如实说明本轮无法查询它们，不要判定为数据缺失。"
    )
    return workspace_paths, workspace_runtime, materialize_note


async def _mount_project_files(
    workspace_root: str,
    project_context: ProjectRuntimeContext | None,
) -> None:
    """把项目源目录映射到 workspace/.system/project，不复制文件正文。"""
    if project_context is None:
        return
    try:
        await asyncio.to_thread(prepare_project_mount, workspace_root, project_context.files_root)
    except Exception as err:
        logger.error(
            "项目文件映射失败: project_id=%s error=%s",
            project_context.project_id,
            err,
        )
        raise _AgentRunPreparationError("项目文件挂载失败，请稍后重试。") from None


async def _load_runtime_skills_xml(
    user_id: str,
    thread_id: str,
    workspace_runtime: ConversationWorkspaceRuntime,
) -> str:
    """加载会话技能快照并生成系统提示词技能清单；失败时本轮不提供技能。"""
    available_skills: list[dict[str, Any]] = []
    available_skills_xml = format_skills_prompt([])
    # runtime-skills 是模型实际读取、file_read 解析及沙箱挂载的唯一技能真相。
    # 先构建/复用该用户的共享快照，再从同一目录生成系统提示词技能清单，不能回退管理域。
    try:
        # 本轮固定使用用户共享快照 ``threads/<uid>/runtime/skills``（按指纹重建）。
        snapshot_dir = await workspace_runtime.ensure_runtime_skills_async()
        available_skills = await asyncio.to_thread(list_snapshot_skill_metadata, snapshot_dir)
        available_skills_xml = format_skills_prompt(available_skills)
    except Exception as err:
        logger.warning("会话技能快照加载失败，本轮不提供技能: %s", err)
    workspace_runtime.available_skill_names = [str(s.get("name") or "") for s in available_skills]
    return available_skills_xml


async def _resolve_file_attachments(
    file_ids: list[str] | None,
    *,
    user_id: str | None,
    thread_id: str,
) -> list[dict[str, Any]]:
    """解析 file_ids 对应的文件信息，用于追加到用户消息。

    上传与解析已解耦：只要求文件存在且归属当前会话，不再要求预解析完成。
    """
    attachments: list[dict[str, Any]] = []
    if not file_ids:
        return attachments
    for fid in file_ids:
        info = await get_file_info(fid, user_id=user_id or "system", thread_id=thread_id)
        if not info:
            logger.warning("关联文件不存在或无权限，已忽略: file_id=%s thread_id=%s", fid, thread_id)
            continue
        if info.get("thread_id") and thread_id and info["thread_id"] != thread_id:
            logger.warning("关联文件会话归属不匹配，已忽略: file_id=%s", fid)
            continue
        attachments.append(
            {
                "file_id": fid,
                "original_filename": info["original_filename"],
                "file_type": info["file_type"],
                "file_size": info["file_size"],
                "virtual_path": f"/mnt/user-data/uploads/{info['storage_dir']}",
            }
        )
    return attachments


async def _offload_oversized_user_input(
    user_query: str,
    workspace_runtime: ConversationWorkspaceRuntime,
    thread_id: str,
) -> tuple[str, dict[str, str]]:
    """用户输入超长时自动转为文件写入 workspace outputs。

    返回（注入消息的正文, 附件描述字典）。
    """
    offload_name = f"input-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    visible_path = f"/mnt/user-data/outputs/{offload_name}"
    await workspace_runtime.write_text_file(
        file_path=visible_path,
        content=user_query,
        mode="overwrite",
    )
    preview = user_query[:USER_INPUT_PREVIEW_CHARS]
    user_message_content = (
        f"{preview}...\n\n"
        f"[用户输入较长（共 {len(user_query)} 字符），完整内容已保存到 {visible_path}，"
        "请用 file_read 分批读取后再回答。]"
    )
    logger.info("用户输入超长已转文件: conversation_id=%s chars=%d path=%s", thread_id, len(user_query), visible_path)
    return user_message_content, {
        "original_filename": offload_name,
        "parsed_path": visible_path,
    }


def _resolve_agent_initial_state(
    *,
    resume_answer: dict[str, Any] | None,
    conversation_id: str,
    adopted_messages: list[HumanMessage] | None,
    user_message: HumanMessage | None,
    semantic_context: SemanticConversationContext,
    runtime_options: AgentRuntimeOptions,
    workspace_root: str,
) -> Any:
    """决定本轮 agent 的初始状态：有恢复答案则续跑，否则构建全新上下文。"""
    if resume_answer is not None:
        return Command(resume=resume_answer)
    return _build_agent_context_state(
        conversation_id=conversation_id,
        messages=[*(adopted_messages or []), *([user_message] if user_message else [])],
        workspace={
            "workspace_root": workspace_root,
            "workspace_backend": runtime_options.workspace_backend,
        },
    )


@dataclass
class StreamStateView:
    """从 astream(values) 捕获的最终状态视图，避免收尾再读完整 checkpoint。"""

    values: dict[str, Any]
    interrupts: tuple[Any, ...] = ()

    def _replace(self, **kwargs: Any) -> "StreamStateView":
        return StreamStateView(**{**self.__dict__, **kwargs})


def finish_use_stream_state_enabled() -> bool:
    raw = str(os.getenv("CHAT_DATA_FINISH_USE_STREAM_STATE") or "1").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def parse_agent_stream_event(event: Any) -> tuple[str, Any]:
    """解析 create_agent 的 stream_mode 二元组。"""
    if isinstance(event, tuple) and len(event) == 2:
        stream_mode, payload = event
        if isinstance(stream_mode, str) and stream_mode in {"custom", "messages", "values"}:
            return stream_mode, payload
        message_chunk, metadata = event
        return "messages", (message_chunk, metadata)
    return "unknown", event


@dataclass
class _AgentRunStreamCallbacks:
    """_run_chat_data_agent_stream 拆出的持久化/收口回调共享的运行期上下文。

    user_message / stream_adapter / model_snapshot_writer / adopted_messages
    在主流程推进过程中被就地赋值，各回调在触发时读取最新值。
    """

    thread_id: str
    user_id: str
    username: str | None
    run_id: str | None
    owner_token: str | None
    request: Request | None
    resume_answer: dict[str, Any] | None
    resume_turn_id: str | None
    turn_id: str | None
    stream_event_id_provider: Callable[[], str | None] | None
    log_phase: Callable[[str], Any]
    steering_tracker: SteeringMessageTracker
    model_id: str | None = None
    workspace_root: str = ""
    adopted_messages: list[HumanMessage] | None = None
    user_message: HumanMessage | None = None
    stream_adapter: "_AgentSseStreamAdapter | None" = None
    model_snapshot_writer: "_LatestModelSnapshotWriter | None" = None

    @property
    def effective_turn_id(self) -> str:
        return _resolve_agent_turn_id(
            self.resume_turn_id,
            self.turn_id,
            self.user_message,
            self.adopted_messages,
        )


async def _write_agent_model_snapshot(
    callbacks: _AgentRunStreamCallbacks,
    state: dict[str, Any],
) -> None:
    adapter = callbacks.stream_adapter
    if adapter is None:
        return
    snapshot_stream_id = state.get("__history_stream_id") if isinstance(state, dict) else None
    await _persist_agent_turn_history(
        adapter,
        conversation_id=callbacks.thread_id,
        user_id=callbacks.user_id,
        username=callbacks.username,
        turn_id=callbacks.effective_turn_id,
        state_override=state,
        run_id=callbacks.run_id,
        owner_token=callbacks.owner_token,
        stream_event_id_provider=callbacks.stream_event_id_provider,
        snapshot_stream_id=snapshot_stream_id,
    )


async def _persist_agent_model_snapshot(
    callbacks: _AgentRunStreamCallbacks,
    state: dict[str, Any],
) -> None:
    """Queue the latest snapshot so model-to-tool transition stays immediate."""
    snapshot = dict(state or {})
    # after_model 是异步合并写入。游标必须在提交快照时捕获，
    # 不能等后台 writer 真正写库时再读取，否则可能跨过未包含
    # 在该快照内的 Redis 事件，恢复时会跳过内容。
    snapshot["__history_stream_id"] = (
        callbacks.stream_event_id_provider() if callbacks.stream_event_id_provider else None
    )
    if callbacks.model_snapshot_writer is not None:
        callbacks.model_snapshot_writer.submit(snapshot)


async def _flush_agent_model_snapshots(callbacks: _AgentRunStreamCallbacks) -> None:
    """Wait until the newest submitted snapshot is durable."""
    if callbacks.model_snapshot_writer is None:
        return
    await callbacks.model_snapshot_writer.flush()


def should_persist_early_user_message(
    query: str, queued_message_id: str | None, preserve_queued_messages: bool
) -> bool:
    """普通新消息才提前落库；队列执行/保留队列路径由 admission 负责。"""
    return bool(query and not queued_message_id and not preserve_queued_messages)


async def persist_early_user_message_if_needed(
    conversation_id: str,
    user_id: str,
    operator_name: str,
    run_id: str,
    query: str,
    queued_message_id: str | None,
    preserve_queued_messages: bool,
) -> None:
    """普通新消息才提前落库；队列执行/保留队列路径由 admission 负责。"""
    if should_persist_early_user_message(query, queued_message_id, preserve_queued_messages):
        await persist_early_user_message(conversation_id, user_id, operator_name, run_id, query)


async def persist_early_user_message(
    conversation_id: str,
    user_id: str,
    operator_name: str,
    run_id: str,
    query: str,
) -> None:
    """Run 启动前先落一条用户消息；运行期持久化会按同一 event_key 幂等覆盖。

    覆盖 prepare/模型启动阶段被取消或进程退出、还没来得及创建持久化任务的场景。
    """
    content = query if len(query) <= 4000 else f"{query[:4000]}\n\n[消息过长，完整内容以运行期为准]"
    message = HumanMessage(
        id=run_id,
        content=content,
        additional_kwargs={"timestamp": _get_timestamp(), "reasoning_turn_id": run_id},
    )
    try:
        await conversation_event_service.persist_user_message(
            conversation_id=conversation_id,
            user_id=user_id,
            operator_name=operator_name,
            message=message,
            insert_only=True,
        )
    except Exception:
        logger.warning(
            "ChatData 用户消息提前落库失败（运行期仍会重试）: conversation_id=%s run_id=%s",
            conversation_id,
            run_id,
            exc_info=True,
        )


async def _persist_agent_user_message(callbacks: _AgentRunStreamCallbacks) -> None:
    if callbacks.user_message is None:
        return
    await conversation_event_service.persist_user_message(
        conversation_id=callbacks.thread_id,
        user_id=callbacks.user_id,
        operator_name=callbacks.username or "",
        message=callbacks.user_message,
    )
    # 标题是会话元数据：用户消息落库后再异步生成，不阻塞主回答。
    # 每轮都调度，服务层只会在标题仍是占位符时真正调用模型。
    conversation.schedule_title_generation(
        conversation_id=callbacks.thread_id,
        user_id=callbacks.user_id,
        model_id=callbacks.model_id,
        on_updated=partial(_publish_agent_title_updated, callbacks),
    )
    callbacks.log_phase("persist_user_message")


async def _publish_agent_title_updated(callbacks: _AgentRunStreamCallbacks, title: str) -> None:
    """把标题结果追加到当前 Run 的 SSE；Run 已收口时由列表刷新兜底。"""
    if not callbacks.run_id or not callbacks.owner_token:
        return
    payload = format_sse(
        SSE_EVENT_CONVERSATION_TITLE_UPDATED,
        {"conversation_id": callbacks.thread_id, "title": title},
    )
    try:
        await agent_run_event_service.append(
            run_id=callbacks.run_id,
            conversation_id=callbacks.thread_id,
            user_id=callbacks.user_id,
            event_id=f"{callbacks.run_id}:title:{uuid4().hex}",
            payload=payload,
            owner_token=callbacks.owner_token,
        )
    except Exception:
        logger.info("标题事件推送失败，等待会话列表刷新兜底: %s", callbacks.thread_id, exc_info=True)


async def _persist_agent_turn_history_snapshot(callbacks: _AgentRunStreamCallbacks) -> None:
    await _flush_agent_model_snapshots(callbacks)
    if callbacks.stream_adapter is None:
        return
    await _persist_agent_turn_history(
        callbacks.stream_adapter,
        conversation_id=callbacks.thread_id,
        user_id=callbacks.user_id,
        username=callbacks.username,
        turn_id=callbacks.effective_turn_id,
        run_id=callbacks.run_id,
        owner_token=callbacks.owner_token,
        stream_event_id_provider=callbacks.stream_event_id_provider,
    )


async def _persist_agent_partial_history(callbacks: _AgentRunStreamCallbacks) -> None:
    await _flush_agent_model_snapshots(callbacks)
    await _persist_partial_agent_turn_history(
        callbacks.stream_adapter,
        conversation_id=callbacks.thread_id,
        user_id=callbacks.user_id,
        username=callbacks.username,
        turn_id=callbacks.effective_turn_id,
        run_id=callbacks.run_id,
        owner_token=callbacks.owner_token,
        stream_event_id_provider=callbacks.stream_event_id_provider,
    )
    # A stream can fail after LangGraph has checkpointed the
    # answer but before the normal finish hook. Inspecting the
    # durable state here prevents the old question from being
    # resurrected on the next worker.
    if (
        callbacks.resume_answer is not None
        and callbacks.run_id
        and callbacks.stream_adapter is not None
        and callbacks.stream_adapter.graph_started
        and callbacks.stream_adapter.state is not None
        and not callbacks.stream_adapter.pending_interrupt()
    ):
        await agent_inbox_service.mark_question_resume_started(callbacks.run_id, callbacks.owner_token)


class _TurnFailureRequest(Protocol):
    """失败收口只需要请求里的会话与轮次定位字段。"""

    @property
    def thread_id(self) -> str: ...

    @property
    def user_id(self) -> str: ...

    @property
    def username(self) -> str | None: ...

    @property
    def turn_id(self) -> str | None: ...

    @property
    def resume_turn_id(self) -> str | None: ...

    @property
    def run_id(self) -> str | None: ...


async def _persist_agent_failure(
    req: _TurnFailureRequest,
    callbacks: _AgentRunStreamCallbacks | None,
    exc: Exception,
    error: str,
) -> str:
    """尽力持久化本轮终止原因，并返回下发的 error SSE；落库失败不阻断原始异常。"""
    adapter = callbacks.stream_adapter if callbacks is not None else None
    stats = _failure_generation_stats(adapter)
    turn_id = callbacks.effective_turn_id if callbacks is not None else (req.turn_id or req.resume_turn_id or "")
    try:
        await conversation_event_service.persist_turn_error(
            conversation_id=req.thread_id,
            user_id=req.user_id,
            operator_name=req.username or "",
            turn_id=turn_id,
            error=error,
            error_type=exc.__class__.__name__,
            run_id=req.run_id,
            supersteps=stats.get("supersteps"),
            recursion_limit=stats.get("recursion_limit"),
        )
    except Exception:
        logger.warning(
            "失败轮次错误事件落库失败: conversation_id=%s turn_id=%s",
            req.thread_id,
            turn_id,
            exc_info=True,
        )
    return format_sse(SSE_EVENT_ERROR, {"error": error})


async def _mark_agent_resume_checkpointed(callbacks: _AgentRunStreamCallbacks) -> None:
    if (
        callbacks.resume_answer is not None
        and callbacks.run_id
        and callbacks.stream_adapter is not None
        and callbacks.stream_adapter.graph_started
        and not callbacks.stream_adapter.pending_interrupt()
    ):
        await agent_inbox_service.mark_question_resume_started(callbacks.run_id, callbacks.owner_token)
