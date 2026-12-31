"""
公共会话路由模块
提供统一的会话管理 API 接口
"""

import inspect
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import status as http_status
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from apps.agent_app.agent_admin.services import project_service
from apps.agent_app.agent_core.context.context_budget import (
    strip_context_usage_content_for_history,
    strip_local_resolvable_usage_content,
)
from apps.agent_app.agent_core.contracts.subagent_task import (
    ACTIVE_TASK_STATUSES,
    CANCEL_ORIGIN_USER,
    SubagentSessionActiveError,
)
from apps.agent_app.agent_core.middleware.subagent_trail_snapshot import load_live_trail_snapshot
from apps.agent_app.agent_core.workspace.runtime_skill_snapshot import build_runtime_skill_snapshot_async
from apps.agent_app.agent_service.conversation import conversation_service as conversation
from apps.agent_app.agent_service.registry import (  # noqa: F401  # 供 bootstrap 与测试复用注册入口
    _agent_configs,
    _completion_handlers,
    get_agent_config,
    get_default_agent_id,
    register_agent,
    register_completion_handler,
)
from apps.agent_app.agent_service.run.agent_inbox_service import (
    AgentQuestionNotFoundError,
    AgentQuestionNotWaitingError,
    AgentRunConflictError,
    AgentRunNotActiveError,
    SteerMessageNotFoundError,
    SteerMessageNotPendingError,
    agent_inbox_service,
)
from apps.agent_app.agent_service.run.agent_run_event_service import agent_run_event_service
from apps.agent_app.agent_service.run.agent_run_runtime import agent_run_runtime
from apps.agent_app.agent_service.run.completion_options import parse_file_selections, parse_quoted_snippets
from apps.agent_app.agent_service.run.conversation_event_service import conversation_event_service
from apps.agent_app.agent_service.run.subagent_task_event_service import subagent_task_event_service
from apps.agent_app.agent_service.run.subagent_task_service import (
    TASK_STATUS_LABELS,
    TERMINAL_TASK_STATUSES,
    parse_task_status_filter,
    subagent_task_service,
)
from apps.agent_app.agent_service.session_history import (
    SessionHistoryCursorError,
    SessionHistoryNotFoundError,
    session_history_service,
)
from auth import AuthenticatedUser, AuthenticationError, get_forwarded_user
from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import business_response

logger = get_logger(__name__)

_SUBAGENT_ACTIVE_TASK_LIMIT = 100


# ============ 请求模型 ============


class CreateConversationRequest(BaseModel):
    """创建会话请求"""

    agent_id: str
    datasource_id: str | None = None  # 建会话即绑定的数据源组（问数 agent 用）
    project_id: str | None = None  # 建会话即绑定项目


class UpdateTitleRequest(BaseModel):
    """更新标题请求"""

    title: str


class GenerateTitleRequest(BaseModel):
    """生成标题请求；model_id 省略时沿用注册表默认模型。"""

    model_id: str | None = None


class StartRunRequest(BaseModel):
    """创建运行请求（提交本轮用户消息并启动执行）"""

    query: str = ""
    agent_id: str
    options: dict[str, Any] | None = None  # 通用扩展参数
    file_ids: list[str] | None = None  # 本次消息关联的文件ID列表
    queued_message_id: str | None = None  # 停止后从队列中明确执行的消息
    preserve_queued_messages: bool = False  # 新输入作为当前任务，不提前接管旧队列
    # 客户端点击发送时刻（epoch 毫秒）：harness 计时与用户气泡显示同锚「点击时刻」；
    # 服务端校验钟偏后采信，非法/缺失回退服务端接收章
    client_timestamp_ms: int | None = Field(default=None, ge=0)


SteerQueueType = Literal["next-step", "next-turn"]


class RunInputCreateRequest(BaseModel):
    """运行中追加消息（正文 + 随行元数据）。

    file_selections / file_ids / quoted_snippets 以引用形式存入 inbox 行 meta，续跑构建
    HumanMessage 时还原进 additional_kwargs，由 agent_stream 采纳点统一
    校验解析（白名单 + 引用短句 + 划选标记块 + 附件占位/视觉装载）——排队消息与
    普通发送路径共享同一条「存引用、晚解析」语义。
    """

    # 与主链路 USER_INPUT_OFFLOAD_THRESHOLD 对齐：steering 语义是运行中追加短指令，
    # 超长输入会原样进 state/checkpoint 每步重复落库，必须在入口拦下
    query: str = Field(..., min_length=1, max_length=4000)
    queue_type: SteerQueueType | None = None  # 缺省 next-turn：本轮结束后作为下一轮处理
    file_selections: list[str] | None = None  # @ 引用的会话工作区相对路径列表
    quoted_snippets: list[dict[str, str]] | None = None  # 划选引用片段 [{"text": ...}]
    file_ids: list[str] | None = None  # 本次消息关联的上传文件ID列表（附件/截图）


# 随行元数据单类引用数量上限：meta 列为 TEXT（64KB），引用均人工逐个添加，
# 正常场景远低于上限；超出截断，防异常超大 payload 撞存储上限
_STEER_META_MAX_ITEMS = 50


class RunInputUpdateRequest(BaseModel):
    """编辑排队中的运行输入；query 和 queue_type 至少提供一个。"""

    # 编辑后的内容同样经 inbox 进 state/checkpoint，与 RunInputCreateRequest 同限
    query: str | None = Field(default=None, min_length=1, max_length=4000)
    queue_type: SteerQueueType | None = None


def _normalize_string_list(values: list[str] | None) -> list[str]:
    """strip、去空、按序去重的通用字符串列表归一。"""
    if not values:
        return []
    normalized: list[str] = []
    for value in values:
        item = str(value or "").strip()
        if item and item not in normalized:
            normalized.append(item)
    return normalized


def _normalize_steer_meta(request: RunInputCreateRequest) -> dict[str, list[Any]] | None:
    """归一排队消息随行元数据；三类引用都为空时返回 None（不占列）。

    file_selections 复用主链路的 parse_file_selections（strip/去重/首尾斜杠
    容错）；quoted_snippets 复用 parse_quoted_snippets（strip/去重/上限截断）；
    存在性与白名单校验延后到消费时（agent_stream 采纳点，届时工作区
    才就绪）——与普通发送路径同一条「存引用、晚解析」语义。
    数量护栏：meta 列为 TEXT（64KB），异常超大 payload 会撞存储上限；附件/引用
    均为人工逐个添加，正常场景远低于上限，超出部分直接截断（消费端无感）。
    """
    file_selections = parse_file_selections(request.file_selections)[:_STEER_META_MAX_ITEMS]
    quoted_snippets = parse_quoted_snippets(request.quoted_snippets)[:_STEER_META_MAX_ITEMS]
    file_ids = _normalize_string_list(request.file_ids)[:_STEER_META_MAX_ITEMS]
    if not file_selections and not quoted_snippets and not file_ids:
        return None
    meta: dict[str, list[Any]] = {}
    if file_selections:
        meta["file_selections"] = file_selections
    if quoted_snippets:
        meta["quoted_snippets"] = quoted_snippets
    if file_ids:
        meta["file_ids"] = file_ids
    return meta


class QuestionAnswerItem(BaseModel):
    id: str
    selected: list[str] = Field(default_factory=list)
    custom: str = ""
    skipped: bool = False


class QuestionAnswerRequest(BaseModel):
    answers: list[QuestionAnswerItem]


# ============ Agent 配置注册 ============

# Agent 图工厂与 completion 处理器状态由 agent_service.registry 统一持有；
# 本模块 re-export 注册入口，兼容 bootstrap 与既有测试的直接引用。


async def get_agent_config_by_conversation(conversation_id: str, user_id: str | None = None) -> dict[str, Any] | None:
    """
    通过 conversation_id 获取 agent 配置

    Args:
        conversation_id: 会话ID

    Returns:
        agent 配置，找不到返回 None
    """
    if not _agent_configs:
        return None

    agent_id = await conversation.get_agent_id(conversation_id, user_id)
    if not agent_id:
        return None

    return _agent_configs.get(agent_id)


async def _get_existing_agent_for_completion(conversation_id: str, request_agent_id: str, user_id: str) -> str | None:
    """校验会话归属并读取本用户会话的 agent_id。"""
    existing_agent_id = await conversation.get_agent_id(conversation_id, user_id)
    if existing_agent_id and existing_agent_id != request_agent_id:
        return None
    if existing_agent_id:
        return existing_agent_id

    unowned_agent_id = await conversation.get_agent_id(conversation_id)
    return None if unowned_agent_id else ""


async def _completion_datasource_binding_response(
    conversation_id: str,
    user_id: str,
    requested_datasource_id: str,
) -> tuple[str | None, JSONResponse | None]:
    """恢复会话已有绑定，并拒绝与它冲突的请求。"""
    bound_datasource_id = await conversation.get_datasource_id(conversation_id, user_id)
    if requested_datasource_id and bound_datasource_id and bound_datasource_id != requested_datasource_id:
        return None, business_response(
            msg="当前会话已绑定其他数据源组，请新建会话后再切换数据源组",
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
        )
    return bound_datasource_id or requested_datasource_id or None, None


def _build_completion_handler_kwargs(
    handler: Callable,
    conversation_id: str,
    request: StartRunRequest,
    options: dict[str, Any],
    req: Request,
    user_id: str,
    username: str,
) -> dict[str, Any]:
    """按 handler 签名构造运行启动入参。"""
    sig = inspect.signature(handler)
    kwargs: dict[str, Any] = {
        "conversation_id": conversation_id,
        "query": request.query,
        "options": options,
    }
    if "file_ids" in sig.parameters:
        kwargs["file_ids"] = request.file_ids
    if "queued_message_id" in sig.parameters:
        kwargs["queued_message_id"] = request.queued_message_id
    if "preserve_queued_messages" in sig.parameters:
        kwargs["preserve_queued_messages"] = request.preserve_queued_messages
    if "client_timestamp_ms" in sig.parameters:
        kwargs["client_timestamp_ms"] = request.client_timestamp_ms
    if "user_id" in sig.parameters:
        kwargs["user_id"] = user_id
    if "username" in sig.parameters:
        kwargs["username"] = username
    if "request" in sig.parameters:
        kwargs["request"] = req
    return kwargs


# ============ 认证辅助 ============


def _get_current_user(request: Request) -> AuthenticatedUser:
    """解析可信代理转发的当前用户，不负责 service token 校验。"""
    try:
        return get_forwarded_user(request)
    except AuthenticationError as exc:
        logger.warning(f"认证失败: {exc.message}, path={request.url.path}")
        raise exc


def _get_user_id(request: Request) -> str:
    """获取当前用户ID，未登录抛出 AuthenticationError"""
    user = _get_current_user(request)
    return getattr(user, "user_id", None) or getattr(user, "username", None) or "system"


def _get_current_user_identity(request: Request) -> tuple[str, str]:
    """获取当前用户 ID 与可信 username；username 缺失时不回退为 user_id。"""
    user = _get_current_user(request)
    user_id = getattr(user, "user_id", None) or getattr(user, "username", None) or "system"
    username = str(getattr(user, "username", "") or "").strip()
    return str(user_id), username


# ============ 路由 ============

from utils.response import JSON_API_RESPONSES, SSE_RESPONSES

router = APIRouter(prefix="/conversations", tags=["ChatData 会话"], responses=JSON_API_RESPONSES)


async def _resolve_project_binding_for_create(
    request: CreateConversationRequest,
    user_name: str,
) -> str:
    project_id = str(request.project_id or "").strip()
    if not project_id:
        return ""
    return await project_service.resolve_project_for_conversation(project_id, user_name=user_name)


async def _initialize_chat_data_conversation(
    *,
    conversation_id: str,
    user_id: str,
    user_name: str,
    project_id: str,
) -> None:
    """初始化会话技能快照，失败只告警并由首轮运行重试。"""
    try:
        project_context = (
            await project_service.get_runtime_context(project_id, user_name=user_name) if project_id else None
        )
        await build_runtime_skill_snapshot_async(
            user_id,
            conversation_id,
            project_id=project_id,
            project_bindings=(project_context.bindings if project_context is not None else {}),
            plugin_names=project_context.plugin_names if project_context is not None else (),
        )
    except Exception as err:
        logger.warning("创建会话时技能快照构建失败，首次运行将重试: %s", err)


@router.post("")
async def create_conversation(request: CreateConversationRequest, req: Request) -> JSONResponse:
    """
    创建新会话

    POST /api/chatdata/conversations
    Body: {"agent_id": "...", "datasource_id": "..."}  # datasource_id 可选

    返回：
    {
        "status": "success",
        "data": {"id": "...", "create_time": "..."}
    }
    """
    try:
        user_id, username = _get_current_user_identity(req)

        config = get_agent_config(request.agent_id)
        if not config:
            return business_response(
                msg=f"未知的 agent_id: {request.agent_id}", code=ErrorCode.CHATDATA_UNKNOWN_AGENT, status="error"
            )
        normalized_datasource_id = str(request.datasource_id or "").strip()
        normalized_project_id = await _resolve_project_binding_for_create(request, username)
        result = await conversation.create(
            request.agent_id,
            user_id,
            datasource_id=normalized_datasource_id or None,
            project_id=normalized_project_id,
        )
        conversation_id = str(result.get("id") or "")
        if request.agent_id == get_default_agent_id():
            await _initialize_chat_data_conversation(
                conversation_id=conversation_id,
                user_id=user_id,
                user_name=username,
                project_id=normalized_project_id,
            )
        return business_response(data=result, msg="创建对话成功")
    except project_service.ProjectPermissionError as e:
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_PERMISSION_DENIED, status="error")
    except project_service.ProjectNotFoundError as e:
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_PROJECT_NOT_FOUND, status="error")
    except project_service.ProjectValidationError as e:
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_PROJECT_INVALID, status="error")
    except AuthenticationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except Exception as e:
        logger.error(f"创建对话失败: {e}", exc_info=True)
        return business_response(
            msg="创建对话失败，请稍后重试", code=ErrorCode.CHATDATA_CONVERSATION_CREATE_FAILED, status="error"
        )


def _flat_conversation_page_result(rows: list[dict[str, Any]], page: int, page_size: int) -> dict[str, Any]:
    """构造平铺会话列表分页结果。"""
    return {
        "conversations": rows[:page_size],
        "page": page,
        "page_size": page_size,
        "has_more": len(rows) > page_size,
    }


def _parse_requested_agent_ids(agent_ids: str) -> list[str]:
    """解析逗号分隔的 agent_id 列表。"""
    return [item.strip() for item in agent_ids.split(",") if item.strip()]


def _unknown_agent_ids(requested_agent_ids: list[str]) -> list[str]:
    """筛选配置中不存在的 agent_id。"""
    return [item for item in requested_agent_ids if not get_agent_config(item)]


async def _list_grouped_conversations_response(
    agent_id: str | None,
    agent_ids: str | None,
    user_id: str,
    page: int,
    page_size: int,
    group_key: str | None,
    cursor: str | None,
) -> JSONResponse:
    """分组视图会话查询响应。"""
    if agent_ids or not agent_id:
        return business_response(
            msg="分组会话查询必须指定单个 agent_id", code=ErrorCode.CHATDATA_BAD_REQUEST, status="error"
        )
    config = get_agent_config(agent_id)
    if not config:
        return business_response(
            msg=f"未知的 agent_id: {agent_id}", code=ErrorCode.CHATDATA_UNKNOWN_AGENT, status="error"
        )
    try:
        result = await conversation.list_grouped(
            agent_id,
            user_id,
            page_size,
            group_key=group_key,
            page=page,
            cursor=cursor,
        )
    except ValueError as exc:
        return business_response(msg=str(exc), code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")
    return business_response(data=result, msg="获取分组对话列表成功")


@router.get("")
async def list_conversations(
    req: Request,
    agent_id: str = Query(default=None),
    agent_ids: str = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    view: Literal["flat", "grouped"] = Query(default="flat"),
    group_key: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
) -> JSONResponse:
    """
    获取会话列表

    GET /api/chatdata/conversations?agent_id=xxx&page=1&page_size=20

    参数：
    - agent_id: 可选，指定则只返回该智能体的会话，不指定则返回所有会话
    - agent_ids: 可选，逗号分隔，指定则返回这些智能体合并后的会话
    - page: 平铺模式页码；分组模式仅作为前端展示页码
    - page_size: 每页数量
    - view: flat 为平铺列表，grouped 为按置顶/数据源分组
    - group_key: grouped 模式下指定分组时，仅查询该分组下一页
    - cursor: grouped 分组翻页游标，使用上一页返回的 next_cursor

    返回：
    {
        "status": "success",
        "data": {"conversations": [...], "page": 1, "page_size": 20, "has_more": false}
    }

    grouped 首屏返回全部分组的第一页；每个分组包含 has_more 和 next_cursor。
    """
    try:
        user_id, username = _get_current_user_identity(req)

        if view == "grouped":
            return await _list_grouped_conversations_response(
                agent_id, agent_ids, user_id, page, page_size, group_key, cursor
            )

        offset = (page - 1) * page_size
        if agent_ids:
            requested_agent_ids = _parse_requested_agent_ids(agent_ids)
            unknown_agent_ids = _unknown_agent_ids(requested_agent_ids)
            if unknown_agent_ids:
                return business_response(
                    msg=f"未知的 agent_id: {','.join(unknown_agent_ids)}",
                    code=ErrorCode.CHATDATA_UNKNOWN_AGENT,
                    status="error",
                )
            rows = await conversation.list_by_agent_ids(requested_agent_ids, user_id, page_size + 1, offset)
            result: dict[str, Any] | list[dict[str, Any]] = _flat_conversation_page_result(rows, page, page_size)
        elif agent_id:
            # 指定 agent_id，使用该智能体的数据库
            config = get_agent_config(agent_id)
            if not config:
                return business_response(
                    msg=f"未知的 agent_id: {agent_id}", code=ErrorCode.CHATDATA_UNKNOWN_AGENT, status="error"
                )
            rows = await conversation.list_conversations(agent_id, user_id, page_size + 1, offset)
            result = _flat_conversation_page_result(rows, page, page_size)
        else:
            # 不指定 agent_id，查询所有智能体的会话
            result = await conversation.list_all(_agent_configs, user_id, page_size)
        return business_response(data=result, msg="获取对话列表成功")
    except AuthenticationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except Exception as e:
        logger.error(f"获取对话列表失败: {e}", exc_info=True)
        return business_response(
            msg="获取对话列表失败，请稍后重试", code=ErrorCode.CHATDATA_CONVERSATION_LIST_FAILED, status="error"
        )


@router.get("/{conversation_id}/token-usage")
async def get_conversation_token_usage(conversation_id: str, req: Request) -> JSONResponse:
    """按需读取会话完整上下文用量明细，避免随每次 history timeline 重复传输。"""
    try:
        user_id = _get_user_id(req)
        config = await get_agent_config_by_conversation(conversation_id, user_id)
        if not config:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")
        detail = await conversation_event_service.get_latest_token_usage_detail(
            conversation_id=conversation_id,
            user_id=user_id,
        )
        return business_response(
            data=strip_local_resolvable_usage_content(detail),
            msg="获取上下文用量成功",
        )
    except AuthenticationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except Exception:
        logger.exception("获取上下文用量失败: conversation_id=%s", conversation_id)
        return business_response(
            msg="获取上下文用量失败，请稍后重试",
            code=ErrorCode.CHATDATA_CONVERSATION_DETAIL_FAILED,
            status="error",
        )


@router.get("/{conversation_id}/history")
async def get_conversation_history(
    conversation_id: str,
    req: Request,
    cursor: str | None = Query(default=None, max_length=512, description="不透明游标：回传上一页的 next_cursor"),
) -> JSONResponse:
    """读取主对话历史；与子智能体共用一套游标分页与响应结构。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        data = await session_history_service.get_page(
            kind="main",
            conversation_id=conversation_id,
            session_id=conversation_id,
            user_id=user_id,
            cursor=cursor,
        )
        return business_response(data=data, msg="获取会话历史成功")
    except SessionHistoryCursorError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_400_BAD_REQUEST,
        )
    except SessionHistoryNotFoundError:
        return business_response(
            msg="对话不存在",
            code=ErrorCode.CHATDATA_NOT_FOUND,
            status="error",
            http_status_code=http_status.HTTP_404_NOT_FOUND,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("读取会话历史失败: conversation_id=%s", conversation_id, exc_info=True)
        return business_response(
            msg="获取会话历史失败，请稍后重试",
            code=ErrorCode.CHATDATA_CONVERSATION_DETAIL_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}/subagents/{session_id}/history")
async def get_subagent_session_history(
    conversation_id: str,
    session_id: str,
    req: Request,
    cursor: str | None = Query(default=None, max_length=512, description="不透明游标：回传上一页的 next_cursor"),
) -> JSONResponse:
    """读取子智能体会话历史；分页、游标与主对话完全一致。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        data = await session_history_service.get_page(
            kind="subagent",
            conversation_id=conversation_id,
            session_id=session_id,
            user_id=user_id,
            cursor=cursor,
        )
        return business_response(data=data, msg="获取子智能体会话历史成功")
    except SessionHistoryCursorError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_400_BAD_REQUEST,
        )
    except SessionHistoryNotFoundError:
        return business_response(
            msg="子智能体会话不存在",
            code=ErrorCode.CHATDATA_NOT_FOUND,
            status="error",
            http_status_code=http_status.HTTP_404_NOT_FOUND,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error(
            "读取子智能体会话历史失败: conversation_id=%s session_id=%s",
            conversation_id,
            session_id,
            exc_info=True,
        )
        return business_response(
            msg="获取子智能体会话历史失败，请稍后重试",
            code=ErrorCode.CHATDATA_CONVERSATION_DETAIL_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}")
async def get_conversation_detail(
    conversation_id: str,
    req: Request,
    view: Literal["full", "timeline"] = "full",
    limit: int | None = Query(default=None, ge=1, le=600, description="仅返回最近 limit 条历史事件，用于长会话分页"),
    before_sequence: int | None = Query(
        default=None, ge=0, description="翻页游标：只返回 sequence_no 小于该值的历史事件"
    ),
    limit_turns: int | None = Query(default=None, ge=1, le=50, description="按完整轮次分页：返回最近 limit_turns 轮"),
    before_turn_sequence: int | None = Query(default=None, ge=0, description="按轮次翻页游标：只返回该序号之前的轮次"),
) -> JSONResponse:
    """
    获取会话详情

    GET /api/chatdata/conversations/{id}

    返回：
    {
        "status": "success",
        "data": {"id": "...", "title": "...", "messages": [...], "is_favorited": bool}
    }

    limit 省略时返回全量历史（兼容旧行为）；指定后返回尾部窗口：以「轮次闭包」起点收尾的
    连续 sequence_no 区间（并发 run 会让同一轮次的事件在序号上不连续，窗口起点会向下收敛，
    保证页内不出现被切断的轮次，首屏不会渲染出没有提问的回答），
    并附带 has_more / earliest_sequence_no 供向上翻页。
    """
    try:
        if not conversation_id:
            return business_response(msg="对话ID不能为空", code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")

        user_id = _get_user_id(req)
        config = await get_agent_config_by_conversation(conversation_id, user_id)
        if not config:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")

        result = await conversation.get_detail(
            conversation_id,
            user_id,
            include_derived_history=view == "full",
            limit=limit,
            before_sequence=before_sequence,
            limit_turns=limit_turns,
            before_turn_sequence=before_turn_sequence,
        )
        if not result:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")

        if view == "timeline":
            result.pop("messages", None)
            result.pop("reasoning_segments", None)
            result["token_usage"] = strip_context_usage_content_for_history(result.get("token_usage"))
        return business_response(data=result, msg="获取对话详情成功")
    except AuthenticationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except Exception as e:
        logger.error(f"获取对话详情失败: {e}", exc_info=True)
        return business_response(
            msg="获取对话详情失败，请稍后重试", code=ErrorCode.CHATDATA_CONVERSATION_DETAIL_FAILED, status="error"
        )


@router.put("/{conversation_id}/title")
async def update_conversation_title(conversation_id: str, request: UpdateTitleRequest, req: Request) -> JSONResponse:
    """
    修改会话标题

    PUT /api/chatdata/conversations/{id}/title
    Body: {"title": "新标题"}

    返回：
    {
        "status": "success",
        "data": {"id": "...", "title": "..."}
    }
    """
    try:
        if not conversation_id:
            return business_response(msg="对话ID不能为空", code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")

        user_id = _get_user_id(req)
        config = await get_agent_config_by_conversation(conversation_id, user_id)
        if not config:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")

        title = request.title.strip()[:20]
        if not title:
            return business_response(msg="标题不能为空", code=ErrorCode.CHATDATA_REQUIRED_FIELD, status="error")

        success = await conversation.update_title(conversation_id, title, user_id)
        if not success:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")

        return business_response(data={"id": conversation_id, "title": title}, msg="标题更新成功")
    except AuthenticationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except Exception as e:
        logger.error(f"更新标题失败: {e}", exc_info=True)
        return business_response(
            msg="更新标题失败，请稍后重试", code=ErrorCode.CHATDATA_CONVERSATION_TITLE_UPDATE_FAILED, status="error"
        )


@router.post("/{conversation_id}/title")
async def generate_conversation_title(
    conversation_id: str, req: Request, body: GenerateTitleRequest | None = None
) -> JSONResponse:
    """
    自动生成会话标题

    POST /api/chatdata/conversations/{id}/title

    返回：
    {
        "status": "success",
        "data": {"id": "...", "title": "..."}
    }
    """
    try:
        if not conversation_id:
            return business_response(msg="对话ID不能为空", code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")

        user_id = _get_user_id(req)
        config = await get_agent_config_by_conversation(conversation_id, user_id)
        if not config:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")

        title = await conversation.generate_title(conversation_id, user_id, (body.model_id if body else None))
        if not title:
            return business_response(
                msg="无法生成标题，对话不存在或无消息", code=ErrorCode.CHATDATA_NOT_FOUND, status="error"
            )

        return business_response(data={"id": conversation_id, "title": title}, msg="标题生成成功")
    except AuthenticationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except Exception as e:
        logger.error(f"生成标题失败: {e}", exc_info=True)
        return business_response(
            msg="生成标题失败，请稍后重试", code=ErrorCode.CHATDATA_CONVERSATION_TITLE_GENERATE_FAILED, status="error"
        )


@router.post("/{conversation_id}/favorite")
async def toggle_conversation_favorite(conversation_id: str, req: Request) -> JSONResponse:
    """
    切换会话收藏状态

    POST /api/chatdata/conversations/{id}/favorite

    返回：
    {
        "status": "success",
        "data": {"id": "...", "is_favorited": true/false}
    }
    """
    try:
        if not conversation_id:
            return business_response(msg="对话ID不能为空", code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")

        user_id = _get_user_id(req)
        config = await get_agent_config_by_conversation(conversation_id, user_id)
        if not config:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")

        is_favorited = await conversation.toggle_favorite(conversation_id, user_id)
        if is_favorited is None:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")

        return business_response(
            data={"id": conversation_id, "is_favorited": is_favorited},
            msg="收藏成功" if is_favorited else "取消收藏成功",
        )
    except AuthenticationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except Exception as e:
        logger.error(f"切换收藏状态失败: {e}", exc_info=True)
        return business_response(
            msg="切换收藏状态失败，请稍后重试", code=ErrorCode.CHATDATA_CONVERSATION_FAVORITE_FAILED, status="error"
        )


def _validate_completion_request(conversation_id: str, request: StartRunRequest) -> JSONResponse | None:
    """校验创建运行请求基础参数；非法时返回错误响应。"""
    if not conversation_id:
        return business_response(msg="对话ID不能为空", code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")
    if not request.query and not request.queued_message_id:
        return business_response(msg="消息不能为空", code=ErrorCode.CHATDATA_REQUIRED_FIELD, status="error")
    return None


async def _conversation_project_permission_response(
    conversation_id: str,
    user_id: str,
    user_name: str,
    *,
    reject_unavailable_context: bool = False,
) -> JSONResponse | None:
    """项目型历史会话：权限被回收后仍可查看历史，但不能开新运行。

    ``reject_unavailable_context`` 用于 chat_data 的归档只读口径：绑定值不是
    当前可用的项目（旧数据源组、失效项目、未知上下文）也返回 403。
    """
    binding_id = await conversation.get_datasource_id(conversation_id, user_id)
    if not binding_id:
        return None
    try:
        await project_service.get_runtime_context(binding_id, user_name=user_name)
    except project_service.ProjectNotFoundError:
        # 兼容仍以 datasource_id 承载的数据源组会话。
        if reject_unavailable_context:
            return business_response(
                msg="该历史会话已归档，仅可查看，不能继续对话",
                code=ErrorCode.CHATDATA_PERMISSION_DENIED,
                status="error",
                http_status_code=http_status.HTTP_403_FORBIDDEN,
            )
        return None
    except project_service.ProjectPermissionError:
        return business_response(
            msg="项目权限已失效，该历史会话仅可查看，不能继续对话",
            code=ErrorCode.CHATDATA_PERMISSION_DENIED,
            status="error",
            http_status_code=http_status.HTTP_403_FORBIDDEN,
        )
    return None


async def _apply_completion_datasource_binding(
    conversation_id: str, user_id: str, options: dict[str, Any]
) -> JSONResponse | None:
    """校验请求数据源与会话已有绑定是否冲突；冲突时返回错误响应。"""
    requested_datasource_id = str(options.get("datasource_id") or "").strip()
    _, datasource_binding_response = await _completion_datasource_binding_response(
        conversation_id,
        user_id,
        requested_datasource_id,
    )
    return datasource_binding_response


@router.post("/{conversation_id}/runs")
async def create_run(conversation_id: str, request: StartRunRequest, req: Request) -> JSONResponse:
    """在会话内创建一次运行：提交本轮用户消息并启动执行，返回 run 对象。"""
    try:
        invalid_request_response = _validate_completion_request(conversation_id, request)
        if invalid_request_response:
            return invalid_request_response

        user_id, username = _get_current_user_identity(req)
        existing_agent_id = await _get_existing_agent_for_completion(conversation_id, request.agent_id, user_id)
        if existing_agent_id is None:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")

        project_permission_response = await _conversation_project_permission_response(
            conversation_id,
            user_id,
            username,
            reject_unavailable_context=request.agent_id == get_default_agent_id(),
        )
        if project_permission_response is not None:
            return project_permission_response

        handler = _completion_handlers.get(request.agent_id)
        if not handler:
            return business_response(
                msg=f"未知的 agent_id: {request.agent_id}", code=ErrorCode.CHATDATA_UNKNOWN_AGENT, status="error"
            )
        if not existing_agent_id:
            await conversation.get_or_create_conversation(request.agent_id, conversation_id, user_id)
        options = dict(request.options or {})
        binding_response = await _apply_completion_datasource_binding(conversation_id, user_id, options)
        if binding_response:
            return binding_response

        kwargs = _build_completion_handler_kwargs(handler, conversation_id, request, options, req, user_id, username)
        run_id = str(await handler(**kwargs) or "").strip()
        run_view = await agent_inbox_service.get_run_view(conversation_id, user_id, run_id) if run_id else None
        if run_view is None:
            return business_response(
                msg="运行不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        return business_response(data=run_view, msg="运行已创建")
    except AgentRunConflictError as e:
        return business_response(
            msg=str(e),
            code=ErrorCode.CHATDATA_AGENT_RUN_ACTIVE,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except SteerMessageNotFoundError as e:
        return business_response(
            msg=str(e),
            code=ErrorCode.CHATDATA_STEER_MESSAGE_NOT_FOUND,
            status="error",
            http_status_code=http_status.HTTP_404_NOT_FOUND,
        )
    except SteerMessageNotPendingError as e:
        return business_response(
            msg=str(e),
            code=ErrorCode.CHATDATA_STEER_MESSAGE_NOT_PENDING,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except AuthenticationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except Exception as e:
        logger.error(f"创建运行失败: {e}", exc_info=True)
        return business_response(
            msg="创建运行失败，请稍后重试", code=ErrorCode.CHATDATA_CONVERSATION_COMPLETION_FAILED, status="error"
        )


@router.get("/{conversation_id}/runs")
async def list_runs(
    conversation_id: str,
    req: Request,
    limit: int = Query(default=10, ge=1, le=50),
) -> JSONResponse:
    """列出会话最近的运行（最新在前），供客户端恢复与查看。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        if not await conversation.get_agent_id(conversation_id, user_id):
            return business_response(
                msg="对话不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        runs = await agent_inbox_service.list_runs(conversation_id, user_id, limit=limit)
        return business_response(data={"runs": runs}, msg="获取成功")
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("读取运行列表失败: conversation_id=%s", conversation_id, exc_info=True)
        return business_response(
            msg="读取运行列表失败，请稍后重试",
            code=ErrorCode.CHATDATA_STEER_LIST_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}/runs/{run_id}")
async def get_run(conversation_id: str, run_id: str, req: Request) -> JSONResponse:
    """读取单个运行的状态与恢复信息。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        run_view = await agent_inbox_service.get_run_view(conversation_id, user_id, run_id)
        if run_view is None:
            return business_response(
                msg="运行不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        return business_response(data=run_view, msg="获取成功")
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("读取运行失败: conversation_id=%s run_id=%s", conversation_id, run_id, exc_info=True)
        return business_response(
            msg="读取运行失败，请稍后重试",
            code=ErrorCode.CHATDATA_CONVERSATION_DETAIL_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.post("/{conversation_id}/runs/{run_id}/cancel")
async def cancel_run(conversation_id: str, run_id: str, req: Request) -> JSONResponse:
    """取消运行；未消费的排队输入保留给下一次运行接管。"""
    try:
        user_id, username = _get_current_user_identity(req)
        expected_agent_id = get_default_agent_id() or ""
        existing_agent_id = await _get_existing_agent_for_completion(conversation_id, expected_agent_id, user_id)
        if not expected_agent_id or existing_agent_id != expected_agent_id:
            return business_response(
                msg="对话不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        run_view = await agent_inbox_service.get_run_view(conversation_id, user_id, run_id)
        if run_view is None:
            return business_response(
                msg="运行不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        cancelled = await agent_run_runtime.cancel_run(
            run_id=run_id,
            conversation_id=conversation_id,
            user_id=user_id,
            operator_name=username,
        )
        current = await agent_inbox_service.get_run_view(conversation_id, user_id, run_id)
        return business_response(
            data=current or run_view,
            msg="已停止" if cancelled else "当前没有运行中的任务",
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("停止 Agent 运行失败: conversation_id=%s run_id=%s", conversation_id, run_id, exc_info=True)
        return business_response(
            msg="停止运行失败，请稍后重试",
            code=ErrorCode.CHATDATA_AGENT_RUN_CANCEL_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.post("/{conversation_id}/runs/{run_id}/inputs")
async def create_run_input(
    conversation_id: str,
    run_id: str,
    request: RunInputCreateRequest,
    req: Request,
) -> JSONResponse:
    """向运行中追加一条输入（运行中追加消息/续跑指令）。"""
    content = request.query.strip()
    if not content:
        return business_response(
            msg="消息不能为空",
            code=ErrorCode.CHATDATA_REQUIRED_FIELD,
            status="error",
            http_status_code=http_status.HTTP_400_BAD_REQUEST,
        )
    try:
        user_id, username = _get_current_user_identity(req)
        expected_agent_id = get_default_agent_id() or ""
        existing_agent_id = await _get_existing_agent_for_completion(conversation_id, expected_agent_id, user_id)
        if not expected_agent_id or existing_agent_id != expected_agent_id:
            return business_response(
                msg="对话不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        project_permission_response = await _conversation_project_permission_response(
            conversation_id,
            user_id,
            username,
            reject_unavailable_context=True,
        )
        if project_permission_response is not None:
            return project_permission_response
        if await agent_inbox_service.get_run_view(conversation_id, user_id, run_id) is None:
            return business_response(
                msg="运行不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        message_id = await agent_inbox_service.enqueue_message(
            conversation_id,
            user_id,
            username,
            content,
            queue_type=request.queue_type or "next-turn",
            meta=_normalize_steer_meta(request),
            run_id=run_id,
        )
        input_view = await agent_inbox_service.get_run_input(conversation_id, user_id, run_id, message_id)
        return business_response(data=input_view, msg="消息已发送")
    except AgentRunNotActiveError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_AGENT_RUN_NOT_ACTIVE,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("运行中追加消息失败: conversation_id=%s run_id=%s", conversation_id, run_id, exc_info=True)
        return business_response(
            msg="运行中追加消息失败，请稍后重试",
            code=ErrorCode.CHATDATA_STEER_ENQUEUE_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}/runs/{run_id}/inputs")
async def list_run_inputs(conversation_id: str, run_id: str, req: Request) -> JSONResponse:
    """列出某个运行排队的输入。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        inputs = await agent_inbox_service.list_run_inputs(conversation_id, user_id, run_id)
        if inputs is None:
            return business_response(
                msg="运行不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        return business_response(data={"inputs": inputs}, msg="获取成功")
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("读取运行输入失败: conversation_id=%s run_id=%s", conversation_id, run_id, exc_info=True)
        return business_response(
            msg="读取运行输入失败，请稍后重试",
            code=ErrorCode.CHATDATA_STEER_LIST_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.patch("/{conversation_id}/runs/{run_id}/inputs/{input_id}")
async def update_run_input(
    conversation_id: str,
    run_id: str,
    input_id: str,
    request: RunInputUpdateRequest,
    req: Request,
) -> JSONResponse:
    """编辑排队中的运行输入内容或队列类型。"""
    if request.query is None and request.queue_type is None:
        return business_response(
            msg="请提供要修改的内容或队列类型",
            code=ErrorCode.CHATDATA_REQUIRED_FIELD,
            status="error",
            http_status_code=http_status.HTTP_400_BAD_REQUEST,
        )
    if request.query is not None and not request.query.strip():
        return business_response(
            msg="消息不能为空",
            code=ErrorCode.CHATDATA_REQUIRED_FIELD,
            status="error",
            http_status_code=http_status.HTTP_400_BAD_REQUEST,
        )
    try:
        user_id, username = _get_current_user_identity(req)
        await agent_inbox_service.update_pending_message(
            conversation_id,
            user_id,
            username,
            input_id,
            content=request.query,
            queue_type=request.queue_type,
            run_id=run_id,
        )
        input_view = await agent_inbox_service.get_run_input(conversation_id, user_id, run_id, input_id)
        if input_view is None:
            return business_response(
                msg="队列消息不存在",
                code=ErrorCode.CHATDATA_STEER_MESSAGE_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        return business_response(data=input_view, msg="消息已更新")
    except SteerMessageNotFoundError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_STEER_MESSAGE_NOT_FOUND,
            status="error",
            http_status_code=http_status.HTTP_404_NOT_FOUND,
        )
    except SteerMessageNotPendingError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_STEER_MESSAGE_NOT_PENDING,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except AgentRunNotActiveError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_AGENT_RUN_NOT_ACTIVE,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("编辑队列消息失败: conversation_id=%s input_id=%s", conversation_id, input_id, exc_info=True)
        return business_response(
            msg="编辑队列消息失败，请稍后重试",
            code=ErrorCode.CHATDATA_STEER_UPDATE_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.delete("/{conversation_id}/runs/{run_id}/inputs/{input_id}")
async def delete_run_input(conversation_id: str, run_id: str, input_id: str, req: Request) -> JSONResponse:
    """删除仍在排队等待注入的运行输入。"""
    try:
        user_id, username = _get_current_user_identity(req)
        await agent_inbox_service.cancel_pending_message(
            conversation_id,
            user_id,
            username,
            input_id,
            run_id=run_id,
        )
        return business_response(data={"id": input_id}, msg="消息已移除")
    except SteerMessageNotFoundError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_STEER_MESSAGE_NOT_FOUND,
            status="error",
            http_status_code=http_status.HTTP_404_NOT_FOUND,
        )
    except SteerMessageNotPendingError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_STEER_MESSAGE_NOT_PENDING,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except AgentRunNotActiveError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_AGENT_RUN_NOT_ACTIVE,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("删除队列消息失败: conversation_id=%s input_id=%s", conversation_id, input_id, exc_info=True)
        return business_response(
            msg="删除队列消息失败，请稍后重试",
            code=ErrorCode.CHATDATA_STEER_CANCEL_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


async def _submit_question_answer(
    conversation_id: str,
    run_id: str,
    question_id: str,
    answer: dict[str, Any],
    req: Request,
) -> JSONResponse:
    """领取待答问题、恢复原运行并返回 run 对象；事件由客户端重新订阅。"""
    user_id, username = _get_current_user_identity(req)
    expected_agent_id = get_default_agent_id() or ""
    existing_agent_id = await _get_existing_agent_for_completion(conversation_id, expected_agent_id, user_id)
    if not expected_agent_id or existing_agent_id != expected_agent_id:
        raise AgentQuestionNotFoundError("待回答问题不存在")
    pending = await agent_inbox_service.get_pending_question(conversation_id, user_id)
    pending_run_id = str((pending or {}).get("run_id") or "")
    if not pending_run_id or pending_run_id != run_id:
        raise AgentQuestionNotFoundError("待回答问题不存在")
    # The interrupt status is written before question_requested/done are
    # published. Wait for the old segment's done event so a different worker
    # cannot start the resume subscription from inside the old segment.
    if not await agent_run_event_service.wait_for_done(pending_run_id):
        raise AgentQuestionNotWaitingError("当前回答仍在收口，请稍后重试")
    resume_event_id = await agent_run_event_service.latest_event_id(pending_run_id)
    claimed_run_id, _runtime_context = await agent_inbox_service.claim_question_answer(
        conversation_id,
        user_id,
        username,
        question_id,
        answer,
        expected_run_id=run_id,
    )
    agent_run_runtime.submit(
        run_id=claimed_run_id,
        conversation_id=conversation_id,
        user_id=user_id,
        operator_name=username,
    )
    run_view = await agent_inbox_service.get_run_view(conversation_id, user_id, claimed_run_id)
    if run_view is None:
        raise AgentQuestionNotFoundError("待回答问题不存在")
    response = business_response(data=run_view, msg="问题已提交")
    # 旧段已发布 done；客户端据此游标继续订阅同一 Run，避免重放旧段事件。
    response.headers["X-ChatData-Resume-Event-Id"] = resume_event_id
    return response


@router.post("/{conversation_id}/runs/{run_id}/questions/{question_id}/answers")
async def answer_question(
    conversation_id: str,
    run_id: str,
    question_id: str,
    request: QuestionAnswerRequest,
    req: Request,
) -> JSONResponse:
    """原子领取待回答问题并恢复原运行（返回 run 对象，客户端继续订阅事件流）。"""
    try:
        user_id, username = _get_current_user_identity(req)
        project_permission_response = await _conversation_project_permission_response(
            conversation_id,
            user_id,
            username,
            reject_unavailable_context=True,
        )
        if project_permission_response is not None:
            return project_permission_response
        return await _submit_question_answer(
            conversation_id,
            run_id,
            question_id,
            {"answers": [item.model_dump() for item in request.answers]},
            req,
        )
    except ValueError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_400_BAD_REQUEST,
        )
    except AgentQuestionNotFoundError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_QUESTION_NOT_FOUND,
            status="error",
            http_status_code=http_status.HTTP_404_NOT_FOUND,
        )
    except AgentQuestionNotWaitingError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_QUESTION_NOT_WAITING,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("提交问题回答失败: conversation_id=%s run_id=%s", conversation_id, run_id, exc_info=True)
        return business_response(
            msg="提交回答失败，请稍后重试",
            code=ErrorCode.CHATDATA_QUESTION_ANSWER_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.post("/{conversation_id}/runs/{run_id}/questions/{question_id}/cancel")
async def cancel_question(conversation_id: str, run_id: str, question_id: str, req: Request) -> JSONResponse:
    """取消当前问题并让 Agent 自行决定如何收尾（返回 run 对象）。"""
    try:
        return await _submit_question_answer(
            conversation_id,
            run_id,
            question_id,
            {"cancelled": True, "answers": []},
            req,
        )
    except AgentQuestionNotFoundError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_QUESTION_NOT_FOUND,
            status="error",
            http_status_code=http_status.HTTP_404_NOT_FOUND,
        )
    except AgentQuestionNotWaitingError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_QUESTION_NOT_WAITING,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("取消待回答问题失败: conversation_id=%s run_id=%s", conversation_id, run_id, exc_info=True)
        return business_response(
            msg="取消问题失败，请稍后重试",
            code=ErrorCode.CHATDATA_QUESTION_ANSWER_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}/subagent-tasks")
async def list_subagent_tasks(
    conversation_id: str,
    req: Request,
    status_filter: str | None = Query(default=None, alias="status", max_length=64),
    limit: int = Query(default=20, ge=1, le=100),
    include_active: bool = False,
) -> JSONResponse:
    """列出当前会话的后台子智能体任务；刷新/重连后仍可恢复任务卡。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        requested_statuses = parse_task_status_filter(status_filter)
        records = await subagent_task_service.list_tasks(
            conversation_id,
            user_id,
            statuses=requested_statuses,
            limit=limit,
        )
        if include_active and requested_statuses is None:
            active_records = await subagent_task_service.list_tasks(
                conversation_id,
                user_id,
                statuses=set(ACTIVE_TASK_STATUSES),
                limit=_SUBAGENT_ACTIVE_TASK_LIMIT,
            )
            seen = {record.task_id for record in records}
            records.extend(record for record in active_records if record.task_id not in seen)
        states = await subagent_task_service.list_session_states(
            [getattr(record, "agent_session_id", "") or record.task_id for record in records],
            conversation_id=conversation_id,
            user_id=user_id,
        )
        tasks_payload = []
        for record in records:
            payload = record.as_dict(include_report=False)
            state = states.get(getattr(record, "agent_session_id", "") or record.task_id)
            payload["session_status"] = state.status if state else "open"
            payload["session_closed_at"] = state.closed_at.isoformat() if state and state.closed_at else None
            tasks_payload.append(payload)
        return business_response(
            data={"tasks": tasks_payload, "count": len(records)},
            msg="ok",
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("读取后台子智能体任务失败: conversation_id=%s", conversation_id, exc_info=True)
        return business_response(
            msg="读取后台任务失败，请稍后重试",
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}/subagent-tasks/{task_id}")
async def get_subagent_task(
    conversation_id: str,
    task_id: str,
    req: Request,
    view: Literal["full", "history"] = "full",
) -> JSONResponse:
    """读取单个后台任务详情；view=history 省略过程正文与用量明细，分别由子会话历史、用量接口提供。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        record = await subagent_task_service.get_task(
            task_id,
            conversation_id=conversation_id,
            user_id=user_id,
        )
        if record is None:
            return business_response(
                msg="后台任务不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        state = await subagent_task_service.get_session_state(
            getattr(record, "agent_session_id", "") or record.task_id,
            conversation_id=conversation_id,
            user_id=user_id,
        )
        payload = record.as_dict(history=view == "history")
        payload["session_status"] = state.status if state else "open"
        payload["session_closed_at"] = state.closed_at.isoformat() if state and state.closed_at else None
        return business_response(data=payload, msg="ok")
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error(
            "读取后台子智能体任务详情失败: conversation_id=%s task_id=%s", conversation_id, task_id, exc_info=True
        )
        return business_response(
            msg="读取后台任务详情失败，请稍后重试",
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.post("/{conversation_id}/subagent-tasks/{task_id}/cancel")
async def cancel_subagent_task(conversation_id: str, task_id: str, req: Request) -> JSONResponse:
    """用户手动取消后台子智能体任务；执行节点下一次心跳停止协程。"""
    try:
        user_id, username = _get_current_user_identity(req)
        record = await subagent_task_service.cancel_task(
            conversation_id, user_id, task_id, username, origin=CANCEL_ORIGIN_USER
        )
        if record is None:
            return business_response(
                msg="后台任务不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        terminal = record.status in TERMINAL_TASK_STATUSES
        return business_response(
            data=record.as_dict(),
            msg=(f"任务已是{TASK_STATUS_LABELS.get(record.status, record.status)}" if terminal else "已提交取消请求"),
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("取消后台子智能体任务失败: conversation_id=%s task_id=%s", conversation_id, task_id, exc_info=True)
        return business_response(
            msg="取消后台任务失败，请稍后重试",
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.post("/{conversation_id}/subagent-tasks/{task_id}/close-session")
async def close_subagent_session(conversation_id: str, task_id: str, req: Request) -> JSONResponse:
    """用户关闭终态子智能体会话，释放当前主对话的子智能体额度；历史仍可查看。"""
    try:
        user_id, username = _get_current_user_identity(req)
        state = await subagent_task_service.close_session(
            task_id,
            conversation_id=conversation_id,
            user_id=user_id,
            operator_name=username,
        )
        if state is None:
            return business_response(
                msg="子智能体任务不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        return business_response(
            data={
                "task_id": task_id,
                "session_id": state.session_id,
                "session_status": state.status,
                "session_closed_at": state.closed_at.isoformat() if state.closed_at else None,
            },
            msg="子智能体会话已关闭，额度已释放",
        )
    except SubagentSessionActiveError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_409_CONFLICT,
        )
    except AgentRunNotActiveError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_NOT_FOUND,
            status="error",
            http_status_code=http_status.HTTP_404_NOT_FOUND,
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error(
            "关闭子智能体会话失败: conversation_id=%s task_id=%s",
            conversation_id,
            task_id,
            exc_info=True,
        )
        return business_response(
            msg="关闭子智能体失败，请稍后重试",
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}/subagent-tasks/{task_id}/trail")
async def get_subagent_task_trail(conversation_id: str, task_id: str, req: Request) -> JSONResponse:
    """返回任务过程：运行中取检查点快照与续传游标，终态取持久化过程快照。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        record = await subagent_task_service.get_task(
            task_id,
            conversation_id=conversation_id,
            user_id=user_id,
        )
        if record is None:
            return business_response(
                msg="后台任务不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        if record.is_terminal:
            return business_response(data=record.trail_payload(), msg="ok")
        # 先取游标再读快照：快照来自检查点、游标来自 Redis 事件流，两者异步推进。
        # 若先读快照后取游标，两步之间写入的完成帧会落在游标之前，续传时被跳过，
        # 快照里的 running 工具就会一直转圈。游标前置可保证「游标之后」的事件
        # 至少和快照同时或更新，前端只补放快照之后发生的变化。
        cursor = await subagent_task_event_service.latest_event_id(record.task_id)
        snapshot = await load_live_trail_snapshot(
            task_id=record.task_id,
            agent_session_id=record.agent_session_id,
        )
        if snapshot is None or not cursor:
            return business_response(data={"available": False}, msg="ok")
        return business_response(
            data={
                "available": True,
                "trail": snapshot["trail"],
                "compactions": snapshot["compactions"],
                "cursor": cursor,
            },
            msg="ok",
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error(
            "读取后台子智能体任务过程快照失败: conversation_id=%s task_id=%s",
            conversation_id,
            task_id,
            exc_info=True,
        )
        return business_response(data={"available": False}, msg="ok")


@router.get("/{conversation_id}/subagent-tasks/{task_id}/token-usage")
async def get_subagent_task_token_usage(conversation_id: str, task_id: str, req: Request) -> JSONResponse:
    """按需读取子任务完整用量明细，历史详情只携带摘要。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        record = await subagent_task_service.get_task(
            task_id,
            conversation_id=conversation_id,
            user_id=user_id,
        )
        if record is None:
            return business_response(
                msg="后台任务不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        detail = record.usage_detail()
        detail["subagent_token_usage_detail"] = strip_local_resolvable_usage_content(
            detail.get("subagent_token_usage_detail")
        )
        return business_response(data=detail, msg="ok")
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error(
            "读取后台子智能体任务用量明细失败: conversation_id=%s task_id=%s",
            conversation_id,
            task_id,
            exc_info=True,
        )
        return business_response(
            msg="读取子智能体用量明细失败，请稍后重试",
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}/subagent-tasks/{task_id}/events", responses=SSE_RESPONSES)
async def stream_subagent_task_events(conversation_id: str, task_id: str, req: Request) -> Response:
    """订阅后台子智能体的过程消息；父 Run 结束后仍可实时查看。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        record = await subagent_task_service.get_task(
            task_id,
            conversation_id=conversation_id,
            user_id=user_id,
        )
        if record is None:
            return business_response(
                msg="后台任务不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )
        last_event_id = req.headers.get("Last-Event-ID") or "0-0"

        async def is_terminal() -> bool:
            current = await subagent_task_service.get_task(
                task_id,
                conversation_id=conversation_id,
                user_id=user_id,
            )
            return current is None or current.is_terminal

        async def event_stream() -> AsyncIterator[str]:
            from apps.agent_app.agent_service.run.sse_heartbeat import stream_sse_with_heartbeat

            async for frame in stream_sse_with_heartbeat(
                subagent_task_event_service.stream(
                    task_id=task_id,
                    last_event_id=last_event_id,
                    is_terminal=is_terminal,
                    is_disconnected=req.is_disconnected,
                ),
                is_disconnected=req.is_disconnected,
            ):
                yield frame

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
                "X-ChatData-Subagent-Task-Id": task_id,
            },
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error(
            "订阅后台子智能体事件失败: conversation_id=%s task_id=%s",
            conversation_id,
            task_id,
            exc_info=True,
        )
        return business_response(
            msg="订阅后台任务事件失败，请稍后重试",
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}/runs/{run_id}/events", responses=SSE_RESPONSES)
async def stream_run_events(
    conversation_id: str,
    run_id: str,
    req: Request,
) -> Response:
    """重新订阅后台 Run 的可重放 SSE 事件。"""
    try:
        user_id, _username = _get_current_user_identity(req)
        snapshot = await agent_inbox_service.get_run_snapshot(conversation_id, user_id, run_id)
        if snapshot is None:
            return business_response(
                msg="运行不存在",
                code=ErrorCode.CHATDATA_NOT_FOUND,
                status="error",
                http_status_code=http_status.HTTP_404_NOT_FOUND,
            )

        last_event_id = req.headers.get("Last-Event-ID") or "0-0"

        async def event_stream() -> AsyncIterator[str]:
            from apps.agent_app.agent_service.run.sse_heartbeat import stream_sse_with_heartbeat

            async for frame in stream_sse_with_heartbeat(
                agent_run_event_service.stream(
                    run_id=run_id,
                    last_event_id=last_event_id,
                    is_disconnected=req.is_disconnected,
                ),
                is_disconnected=req.is_disconnected,
            ):
                yield frame

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception:
        logger.error("订阅 Run 事件失败: conversation_id=%s run_id=%s", conversation_id, run_id, exc_info=True)
        return business_response(
            msg="订阅运行事件失败，请稍后重试",
            code=ErrorCode.CHATDATA_STEER_LIST_FAILED,
            status="error",
            http_status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{conversation_id}/context")
async def get_conversation_context(conversation_id: str, req: Request) -> JSONResponse:
    """读取历史会话的轻量上下文。"""
    try:
        if not conversation_id:
            return business_response(msg="对话ID不能为空", code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")

        user_id, user_name = _get_current_user_identity(req)
        config = await get_agent_config_by_conversation(conversation_id, user_id)
        if not config:
            return business_response(msg="对话不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")

        binding_id = await conversation.get_project_binding(conversation_id, user_id)
        datasource_id = binding_id
        project_id = None
        project_name = None
        if binding_id:
            try:
                project_context = await project_service.get_runtime_context(binding_id, user_name=user_name)
            except project_service.ProjectNotFoundError:
                project_context = None
            except project_service.ProjectPermissionError:
                project_context = None
                project_id = binding_id
                datasource_id = None
            if project_context is not None:
                datasource_id = None
                project_id = project_context.project_id
                project_name = project_context.project_name
        try:
            model_id = await conversation_event_service.get_latest_model_id(
                conversation_id=conversation_id,
                user_id=user_id,
            )
        except Exception:
            # 模型名只是选择器展示信息，读取失败不能阻断历史会话打开。
            logger.warning("读取会话最近模型失败: conversation_id=%s", conversation_id, exc_info=True)
            model_id = ""
        return business_response(
            data={
                "conversation_id": conversation_id,
                "datasource_id": datasource_id,
                "project_id": project_id,
                "project_name": project_name,
                "model_id": model_id or None,
            },
            msg="获取成功",
        )
    except AuthenticationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except Exception as e:
        logger.error(f"获取对话上下文失败: {e}", exc_info=True)
        return business_response(
            msg="获取对话上下文失败，请稍后重试", code=ErrorCode.CHATDATA_CONVERSATION_DETAIL_FAILED, status="error"
        )
