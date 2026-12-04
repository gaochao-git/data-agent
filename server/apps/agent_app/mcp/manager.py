"""MCP client 管理器：连接管理、工具枚举缓存与健康检查。

设计口径（v2，对齐 MCP 规范 2026-07-28 / SDK 2.x）：
- 连接走 SDK 2.x ``Client`` 门面（``mode=auto``）：新协议 server 经
  ``server/discover`` 直接采用新式按请求模型，旧协议 server 回退 initialize
  握手——对现有 1.x server 与 2026-07-28 server 同时兼容。
- 每次枚举/调用按需建连、用完即关，不做常驻连接池；只读场景开销可控。
  （只支持 streamable_http，传输趋于无状态，该取舍与新协议方向一致。）
- 工具枚举结果按 TTL + 配置指纹缓存（``CHAT_DATA_MCP_TOOLS_CACHE_TTL_SECONDS``），
  装配 agent 时同步读取缓存，未命中才真正连接；manifest/工具策略一变即失效，
  不需要重启，也不依赖跨 worker 广播。
- 插件声明的必需 MCP 枚举失败必须中断装配；可选 MCP 仍按单 server 隔离并跳过。
- 挂到 LangChain 的工具名统一加 ``mcp_`` 前缀并拼接 server id
  （``mcp_<server_id>_<tool>``），与内置注册表名空间隔离，杜绝撞名。
- ``ping`` 已随 2026-07-28 移除：健康检查改为 initialize/discover + 一次
  ``tools/list`` 探针（新旧 server 通吃）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any, cast

from langchain_core.tools import StructuredTool
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import RequestParamsMeta
from pydantic import BaseModel, Field, create_model

from apps.agent_app.contracts.mcp_identity import McpAccessToken, McpIdentityPort, McpIdentityRequest
from apps.agent_app.mcp_identity import issue_mcp_access_token
from apps.agent_app.runtime_config import read_positive_int_env
from utils.logger import get_logger

from .admission import MCPAdmissionError, max_tool_description_chars, validate_mcp_server_tools
from .config import (
    MCPServerConfig,
    default_mcp_connect_timeout_seconds,
    default_mcp_tool_timeout_ms,
    load_mcp_server_configs,
)

logger = get_logger(__name__)

MCP_TOOL_NAME_PREFIX = "mcp_"
MCP_TOOL_NAME_MAX_LENGTH = 64

_MCP_TOOLS_CACHE_TTL_ENV = "CHAT_DATA_MCP_TOOLS_CACHE_TTL_SECONDS"
MCP_REQUEST_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

# MCP 工具入参 JSON schema type 到 Python 类型的映射，未知类型一律 Any。
_JSON_TYPE_MAP: dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}


class MCPRequiredServerError(RuntimeError):
    """插件声明为必需的 MCP server 在运行期不可用。"""


def _contains_timeout_error(error: BaseException) -> bool:
    """AnyIO TaskGroup 会把 wait_for 的 TimeoutError 包进 ExceptionGroup，递归识别。"""
    if isinstance(error, TimeoutError):
        return True
    if isinstance(error, BaseExceptionGroup):
        return any(_contains_timeout_error(child) for child in error.exceptions)
    return False


def build_mcp_caller_meta(
    *,
    request_time: str | None = None,
    conversation_id: str | None = None,
    query_text: str | None = None,
) -> RequestParamsMeta | None:
    """构造 tools/call 的非身份请求元数据；身份只进入 JWT claims。"""
    meta: dict[str, str] = {}
    for key, value in {
        "conversation_id": conversation_id,
        "query_text": query_text,
    }.items():
        normalized = str(value or "").strip()
        if normalized:
            meta[key] = normalized
    if not meta:
        return None
    meta["request_time"] = request_time or datetime.now().strftime(MCP_REQUEST_TIME_FORMAT)
    return cast(RequestParamsMeta, meta)


@dataclass(frozen=True)
class MCPToolInfo:
    """枚举得到的一个 MCP 工具描述。"""

    server_id: str
    name: str  # MCP server 声明的原始工具名
    qualified_name: str  # 挂到 LangChain 的工具名（mcp_<server>_<tool>）
    description: str
    input_schema: dict[str, Any]
    label: str = ""  # 用户可见友好名（plugin.json tools.<name>.label，缺省回退原始工具名）
    approval: str = "ask"  # 审批档位（plugin.json tools.<name>.approval：ask/allow）
    timeout_ms: int = 0  # 最终生效超时（ms）
    configured: bool = False  # 是否在 plugin.json 的 tools 中显式配置
    required_skills: tuple[str, ...] = ()  # 调用该工具前必须已加载的技能


@asynccontextmanager
async def open_mcp_session(
    config: MCPServerConfig,
    *,
    timeout_seconds: int = 60,
    connect_timeout_seconds: int | None = None,
) -> AsyncIterator[Client]:
    """按传输类型打开一个已连接的 2.x ``Client`` 门面。

    ``timeout_seconds`` 是握手后的请求 read timeout；``connect_timeout_seconds``
    只约束 initialize/discover 握手，避免某个长工具超时把不可达 server 的失败
    拖到几分钟。``mode=auto``：新协议走 ``server/discover``，旧协议回退
    initialize；streamable_http 的自定义 headers 经 httpx2 注入。
    """
    if config.transport != "streamable_http":
        raise ValueError(f"只支持 streamable_http，当前: {config.transport}")

    connect_timeout = (
        connect_timeout_seconds if connect_timeout_seconds is not None else default_mcp_connect_timeout_seconds()
    )
    # 2.x 的 streamable_http_client 不再接受 headers 参数。始终注入自己的
    # httpx2 客户端，既承载插件 headers，也让传输层 read timeout 与工具级超时一致；
    # SDK 内部的默认客户端只有 5 秒，会提前截断正常的长查询。
    import httpx2

    http_client = httpx2.AsyncClient(
        headers=dict(config.headers),
        timeout=httpx2.Timeout(timeout_seconds, connect=connect_timeout),
    )
    server: Any = streamable_http_client(config.url, http_client=http_client)
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(http_client)
        client = Client(server, mode="auto", read_timeout_seconds=float(timeout_seconds))
        # 只把握手包在 connect timeout 内；进入后仍用工具级 read timeout。
        async with asyncio.timeout(connect_timeout):
            await stack.enter_async_context(client)
        yield client


def sanitize_mcp_tool_name(server_id: str, tool_name: str) -> str:
    """生成 LangChain 可用的限定工具名（``mcp_<server>_<tool>``）。"""
    raw = f"{MCP_TOOL_NAME_PREFIX}{server_id}_{str(tool_name or 'tool').strip()}"
    return re.sub(r"[^A-Za-z0-9_-]", "_", raw)[:MCP_TOOL_NAME_MAX_LENGTH]


def _dedupe_qualified_names(tools: list[MCPToolInfo]) -> list[MCPToolInfo]:
    """限定名超长截断后可能撞名，后到者追加序号保证唯一。"""
    seen: dict[str, int] = {}
    out: list[MCPToolInfo] = []
    for info in tools:
        count = seen.get(info.qualified_name, 0)
        seen[info.qualified_name] = count + 1
        if count:
            suffix = f"_{count}"
            info = MCPToolInfo(
                server_id=info.server_id,
                name=info.name,
                qualified_name=f"{info.qualified_name[: MCP_TOOL_NAME_MAX_LENGTH - len(suffix)]}{suffix}",
                description=info.description,
                input_schema=info.input_schema,
                label=info.label,
                approval=info.approval,
                timeout_ms=info.timeout_ms,
                configured=info.configured,
                required_skills=info.required_skills,
            )
        out.append(info)
    return out


def _schema_to_args_model(qualified_name: str, schema: dict[str, Any]) -> type[BaseModel]:
    """把 MCP 工具的 JSON Schema 转成 pydantic 模型作为 LangChain args_schema。"""
    properties = schema.get("properties") if isinstance(schema, dict) else None
    required = set(schema.get("required") or []) if isinstance(schema, dict) else set()
    fields: dict[str, Any] = {}
    for prop_name, prop in (properties or {}).items():
        if not isinstance(prop, dict):
            prop = {}
        annotation = _JSON_TYPE_MAP.get(str(prop.get("type") or ""), Any)
        description = str(prop.get("description") or "") or None
        if prop_name in required:
            fields[prop_name] = (annotation, Field(description=description))
        else:
            fields[prop_name] = (annotation | None, Field(default=None, description=description))
    safe_model_name = re.sub(r"[^A-Za-z0-9_]", "_", qualified_name)
    return create_model(f"{safe_model_name}_args", **fields)


def _extract_call_result_text(result: Any) -> str:
    """把 MCP CallToolResult 转成模型可读文本；错误结果带显式前缀。"""
    parts: list[str] = []
    for block in list(getattr(result, "content", None) or []):
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
    structured = getattr(result, "structuredContent", None)
    if not parts and structured is not None:
        try:
            parts.append(json.dumps(structured, ensure_ascii=False))
        except (TypeError, ValueError):
            parts.append(str(structured))
    text = "\n".join(parts)
    if getattr(result, "isError", False):
        return f"[mcp tool error] {text}"
    # MRTR（SEP-2322）：input_required 是多轮往返的中间结果，不是最终答案；
    # 缺省 resultType 的旧 server 结果按 complete 处理（规范要求的兼容行为）。
    if str(getattr(result, "resultType", "") or "") == "input_required":
        return f"[mcp tool input_required] 服务端需要补充输入，本次结果不是最终结论: {text}"
    return text


def _configs_signature(configs: list[MCPServerConfig]) -> str:
    """配置指纹：server 增删或工具策略（label/approval/timeout）变化都会换签名。

    枚举结果真正昂贵的是连接 server，配置解析本身很便宜；因此每轮都取一次
    配置并比对指纹，比在进程间广播失效通知可靠，也能覆盖原地修改 ``plugin.json``。
    """
    payload = json.dumps(
        [asdict(config) for config in configs],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.blake2s(payload.encode("utf-8"), digest_size=16).hexdigest()


def _tools_cache_signature(
    configs: list[MCPServerConfig],
    *,
    user_id: str,
    user_name: str,
    project_id: str,
    conversation_id: str,
) -> str:
    """配置与调用者上下文共同决定工具清单缓存，避免跨用户复用。"""
    identity_payload = json.dumps(
        {
            "user_id": user_id,
            "user_name": user_name,
            "project_id": project_id,
            "conversation_id": conversation_id,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.blake2s(
        f"{_configs_signature(configs)}:{identity_payload}".encode(),
        digest_size=16,
    ).hexdigest()


def authorize_mcp_server_config(
    config: MCPServerConfig,
    *,
    user_id: str | None,
    user_name: str | None = None,
    project_id: str | None = None,
    conversation_id: str | None = None,
    identity_provider: McpIdentityPort | None = None,
) -> tuple[MCPServerConfig, McpAccessToken]:
    """为一次 MCP 连接签发 JWT，并覆盖 Authorization header。"""
    normalized_user_id = str(user_id or "").strip()
    if not normalized_user_id:
        raise RuntimeError("JWT identity mode requires user_id")
    request = McpIdentityRequest(
        user_id=normalized_user_id,
        user_name=str(user_name or "").strip(),
        audience=config.identity.audience,
        scope=config.identity.scope,
        project_id=str(project_id or "").strip(),
        conversation_id=str(conversation_id or "").strip(),
    )
    issued = (
        identity_provider.issue_access_token(request)
        if identity_provider is not None
        else issue_mcp_access_token(request)
    )
    if not issued.token or issued.expires_at <= int(time.time()):
        raise RuntimeError("MCP identity returned an invalid or expired access token")
    headers = {name: value for name, value in config.headers.items() if name.lower() != "authorization"}
    headers["Authorization"] = f"Bearer {issued.token}"
    return replace(config, headers=headers), issued


class MCPToolManager:
    """MCP 工具枚举/调用/健康检查的统一入口。"""

    def __init__(
        self,
        *,
        tool_timeout_seconds: int | None = None,
        connect_timeout_seconds: int | None = None,
        cache_ttl_seconds: int | None = None,
        session_factory: Callable | None = None,
        config_loader: Callable[[str | None], list[MCPServerConfig]] | None = None,
        identity_provider: McpIdentityPort | None = None,
    ) -> None:
        self._tool_timeout = (
            tool_timeout_seconds if tool_timeout_seconds is not None else default_mcp_tool_timeout_ms() // 1_000
        )
        self._connect_timeout = (
            connect_timeout_seconds if connect_timeout_seconds is not None else default_mcp_connect_timeout_seconds()
        )
        self._cache_ttl = (
            cache_ttl_seconds if cache_ttl_seconds is not None else read_positive_int_env(_MCP_TOOLS_CACHE_TTL_ENV, 300)
        )
        self._session_factory = session_factory or (
            lambda config: open_mcp_session(
                config,
                timeout_seconds=self._session_timeout_seconds(config),
                connect_timeout_seconds=self._connect_timeout,
            )
        )
        self._config_loader = config_loader or load_mcp_server_configs
        self._identity_provider = identity_provider
        self._tools_cache: list[MCPToolInfo] | None = None
        self._cache_time = 0.0
        self._cache_signature: str | None = None
        self._effective_cache_ttl = self._cache_ttl

    # ---- 枚举 ----

    def _session_timeout_seconds(self, config: MCPServerConfig) -> int:
        """session read timeout 必须覆盖该 server 最长的工具超时。"""
        max_ms = config.max_tool_timeout_ms(self._tool_timeout * 1_000)
        return max(self._tool_timeout, (max_ms + 999) // 1_000)

    def _cache_fresh(self) -> bool:
        return self._tools_cache is not None and (time.monotonic() - self._cache_time) < self._effective_cache_ttl

    async def list_tools_async(
        self,
        *,
        username: str | None = None,
        user_id: str | None = None,
        user_name: str | None = None,
        project_id: str | None = None,
        conversation_id: str | None = None,
        force_refresh: bool = False,
    ) -> list[MCPToolInfo]:
        """枚举当前授权范围可见的 MCP server 工具（TTL + 配置指纹缓存）。

        每个 server 的 ``tools/list`` 都使用当前调用者 JWT。缓存键同时包含
        调用者与项目上下文，禁止把某个用户枚举出的工具清单复用于其他用户。
        """
        configs = self._config_loader(username)
        normalized_user_id = str(user_id or "").strip()
        normalized_user_name = str(user_name or username or "").strip() or normalized_user_id
        normalized_project_id = str(project_id or "").strip()
        normalized_conversation_id = str(conversation_id or "").strip()
        signature = _tools_cache_signature(
            configs,
            user_id=normalized_user_id,
            user_name=normalized_user_name,
            project_id=normalized_project_id,
            conversation_id=normalized_conversation_id,
        )
        # 配置指纹先于 TTL 判断：manifest 改了即使 TTL 未到也要重新枚举，
        # 否则跨 worker 场景会继续用旧 label/approval 最多一个 TTL 周期。
        if not force_refresh and self._cache_fresh() and self._cache_signature == signature:
            return list(self._tools_cache or [])
        if not configs:
            self._tools_cache = []
            self._cache_time = time.monotonic()
            self._cache_signature = signature
            return []
        if not normalized_user_id:
            raise RuntimeError("JWT identity mode requires user_id")
        tools: list[MCPToolInfo] = []
        server_ttls: list[int] = []
        for config in configs:
            try:
                effective_config, _issued = self._config_for_identity(
                    config,
                    user_id=normalized_user_id,
                    user_name=normalized_user_name,
                    project_id=normalized_project_id,
                    conversation_id=normalized_conversation_id,
                )
                server_tools, ttl_ms = await self._list_server_tools(effective_config)
                tools.extend(server_tools)
                if ttl_ms is not None:
                    server_ttls.append(ttl_ms)
            except Exception as err:
                if config.required:
                    logger.error(
                        "必需 MCP server 工具枚举失败: id=%s transport=%s err=%s",
                        config.server_id,
                        config.transport,
                        err,
                    )
                    raise MCPRequiredServerError(f"必需 MCP server {config.server_id} 工具枚举失败: {err}") from err
                logger.warning(
                    "MCP server 工具枚举失败（跳过该 server）: id=%s transport=%s err=%s",
                    config.server_id,
                    config.transport,
                    err,
                )
        tools = _dedupe_qualified_names(tools)
        self._tools_cache = tools
        self._cache_time = time.monotonic()
        self._cache_signature = signature
        # 服务端通过 CacheableResult.ttlMs 声明的缓存新鲜度提示（2026-07-28，毫秒）：
        # 取全部 server 提示的最小值换算为秒，仅用于缩短（不超过环境默认）且不
        # 永久改写基础配置，避免某 server 的提示拖累其他 server 的工具新鲜度。
        self._effective_cache_ttl = self._cache_ttl
        if server_ttls:
            hinted_seconds = max(1, min(server_ttls) // 1000)
            self._effective_cache_ttl = min(self._cache_ttl, hinted_seconds)
        return list(tools)

    async def _list_server_tools(self, config: MCPServerConfig) -> tuple[list[MCPToolInfo], int | None]:
        """枚举单个 server 的工具；返回 (工具清单, 服务端声明的缓存 ttlMs 或 None)。

        进入 ``Client`` 上下文时门面自动完成 discover/initialize（``mode=auto``），
        这里只做枚举探针——该探针同时是健康检查的实现（``ping`` 已随 2026-07-28 移除）。
        """
        async with self._session_factory(config) as client:
            result = await asyncio.wait_for(client.list_tools(), timeout=self._tool_timeout)
        ttl_ms = getattr(result, "ttlMs", None)
        tools: list[MCPToolInfo] = []
        for tool in list(getattr(result, "tools", None) or []):
            policy = config.resolve_tool(tool.name, self._tool_timeout * 1_000)
            tools.append(
                MCPToolInfo(
                    server_id=config.server_id,
                    name=tool.name,
                    qualified_name=sanitize_mcp_tool_name(config.server_id, tool.name),
                    description=str(getattr(tool, "description", None) or ""),
                    # mcp 2.x MCPTool 字段名为 input_schema（inputSchema 仅为序列化 alias），
                    # 误取 alias 会恒为 None，导致全部工具 schema 退化为空、模型入参被丢弃
                    input_schema=dict(getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {})
                    or {"type": "object", "properties": {}},
                    label=policy.label,
                    approval=policy.approval,
                    timeout_ms=policy.timeout_ms or 0,
                    configured=tool.name in config.tools,
                    required_skills=policy.required_skills,
                )
            )
        report = validate_mcp_server_tools(
            config.server_id,
            [{"name": info.name, "description": info.description, "input_schema": info.input_schema} for info in tools],
        )
        for issue in report.warnings:
            logger.warning("MCP server 准入告警: id=%s %s: %s", config.server_id, issue.code, issue.message)
        if not report.ok:
            raise MCPAdmissionError(f"MCP server {config.server_id} 未通过准入: {report.summary()}")
        # 先按完整描述做准入（超长会告警），再按同一上限截断模型可见描述；
        # 反过来先截断会让 tool_description_too_long 告警永远无法触发。
        max_description = max_tool_description_chars()
        tools = [
            replace(info, description=info.description[:max_description])
            if len(info.description) > max_description
            else info
            for info in tools
        ]
        return tools, ttl_ms if isinstance(ttl_ms, int) and ttl_ms > 0 else None

    def list_tools(
        self,
        *,
        username: str | None = None,
        user_id: str | None = None,
        user_name: str | None = None,
        project_id: str | None = None,
        conversation_id: str | None = None,
        force_refresh: bool = False,
    ) -> list[MCPToolInfo]:
        """同步入口：供 agent 装配（同步函数）读取 MCP 工具清单。"""
        return _run_coro_sync(
            self.list_tools_async(
                username=username,
                user_id=user_id,
                user_name=user_name,
                project_id=project_id,
                conversation_id=conversation_id,
                force_refresh=force_refresh,
            )
        )

    def get_display_name(self, qualified_name: str) -> str:
        """按限定名查展示名（只读 TTL 缓存，不触发网络枚举）；未命中返回空串。"""
        name = str(qualified_name or "").strip()
        if not name:
            return ""
        for info in self._tools_cache or []:
            if info.qualified_name == name:
                return info.label
        return ""

    # ---- 调用 ----

    def _config_for_identity(
        self,
        config: MCPServerConfig,
        *,
        user_id: str | None,
        user_name: str | None,
        project_id: str | None,
        conversation_id: str | None,
    ) -> tuple[MCPServerConfig, McpAccessToken]:
        """为本次连接签发 JWT，并覆盖 Authorization。"""
        return authorize_mcp_server_config(
            config,
            user_id=user_id,
            user_name=user_name,
            project_id=project_id,
            conversation_id=conversation_id,
            identity_provider=self._identity_provider,
        )

    async def call_tool_async(
        self,
        server_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None,
        *,
        username: str | None = None,
        user_id: str | None = None,
        user_name: str | None = None,
        request_time: str | None = None,
        conversation_id: str | None = None,
        query_text: str | None = None,
        project_id: str | None = None,
    ) -> str:
        """调用指定 server 的工具并返回文本结果。

        门面 ``call_tool`` 内建 MRTR（多轮往返请求，SEP-2322）重试循环：
        新协议 server 返回 ``input_required`` 时按 ``input_required_max_rounds``
        自动补参重试；旧协议 server 的结果缺省 ``resultType`` 按 complete 处理。

        普通运行必须传入可信 username；server 必须以该用户的可见配置重新解析，
        避免只靠装配阶段过滤而被历史工具对象或直接调用绕过。
        每次调用前签发短时 JWT；``_meta`` 只承载非身份请求上下文。
        """
        config = next((c for c in self._config_loader(username) if c.server_id == server_id), None)
        if config is None:
            raise ValueError(f"MCP server 未配置: {server_id}")
        normalized_user_id = str(user_id or "").strip()
        normalized_user_name = str(user_name or username or "").strip() or normalized_user_id
        effective_config, issued = self._config_for_identity(
            config,
            user_id=normalized_user_id,
            user_name=normalized_user_name,
            project_id=project_id,
            conversation_id=conversation_id,
        )
        timeout_ms = config.resolve_tool(tool_name, self._tool_timeout * 1_000).timeout_ms or 0
        timeout_seconds = max(timeout_ms / 1_000, 1.0)
        timeout_message = f"MCP tool {server_id}/{tool_name} timed out after {timeout_seconds:g}s"
        caller_meta = build_mcp_caller_meta(
            request_time=request_time,
            conversation_id=conversation_id,
            query_text=query_text,
        )
        call_kwargs: dict[str, Any] = {"meta": caller_meta} if caller_meta is not None else {}
        logger.info(
            "mcp_call user_id=%s user_name=%s tool=%s jti=%s",
            normalized_user_id or "-",
            normalized_user_name or "-",
            f"{server_id}/{tool_name}",
            issued.jti,
        )
        try:
            async with self._session_factory(effective_config) as client:
                result = await asyncio.wait_for(
                    client.call_tool(tool_name, arguments or {}, **call_kwargs),
                    timeout=timeout_seconds,
                )
        except TimeoutError as err:
            raise TimeoutError(timeout_message) from err
        except BaseExceptionGroup as group:
            if _contains_timeout_error(group):
                raise TimeoutError(timeout_message) from group
            raise
        return _extract_call_result_text(result)

    # ---- 健康检查 ----

    async def check_health_async(
        self,
        server_id: str,
        *,
        username: str | None = None,
        user_id: str | None = None,
        user_name: str | None = None,
        project_id: str | None = None,
        conversation_id: str | None = None,
    ) -> bool:
        """对单个 server 做健康检查（discover/initialize + 一次 ``tools/list`` 探针）。

        ``ping`` 已随 MCP 2026-07-28 移除，``tools/list`` 是新旧两代 server
        都支持的轻量探针；进入 ``Client`` 上下文本身即完成协议协商。JWT-only
        模式下没有可信调用者上下文时返回失败，不发起匿名探针。
        """
        config = next((c for c in self._config_loader(username) if c.server_id == server_id), None)
        if config is None:
            return False
        normalized_user_id = str(user_id or "").strip()
        if not normalized_user_id:
            logger.warning("MCP server 健康检查缺少用户身份: id=%s", server_id)
            return False
        try:
            effective_config, _issued = self._config_for_identity(
                config,
                user_id=normalized_user_id,
                user_name=str(user_name or username or "").strip() or normalized_user_id,
                project_id=project_id,
                conversation_id=conversation_id,
            )
            async with self._session_factory(effective_config) as client:
                await asyncio.wait_for(client.list_tools(), timeout=self._tool_timeout)
            return True
        except Exception as err:
            logger.warning("MCP server 健康检查失败: id=%s err=%s", server_id, err)
            return False


def _run_coro_sync(coro: Coroutine[Any, Any, Any]) -> Any:
    """在同步上下文执行协程：无事件循环直接 run；已在循环内则换线程新开循环。

    agent 装配是同步函数，调用点可能位于 FastAPI 事件循环内，不允许嵌套
    ``asyncio.run``，故在独立线程以独立事件循环执行（仅枚举路径走这里，
    工具调用本身仍是异步的）。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


_manager: MCPToolManager | None = None


def get_mcp_tool_manager() -> MCPToolManager:
    """进程级单例管理器；测试可通过 ``reset_mcp_tool_manager`` 重建。"""
    global _manager
    if _manager is None:
        _manager = MCPToolManager()
    return _manager


def reset_mcp_tool_manager(**kwargs: Any) -> MCPToolManager:
    """重建单例（测试/配置变更场景）。"""
    global _manager
    _manager = MCPToolManager(**kwargs)
    return _manager


def get_mcp_tool_display_name(qualified_name: str) -> str:
    """事件序列化用：按限定名解析用户可见展示名（只读进程级缓存，不触发枚举）。

    仅命中 MCP 工具时返回非空；内置工具/缓存未热时返回空串，由前端内置
    映射表与限定名兜底展示。
    """
    if _manager is None:
        return ""
    return _manager.get_display_name(qualified_name)


def build_langchain_tools(
    tools_info: list[MCPToolInfo],
    *,
    call_tool_async: Callable,
) -> list[StructuredTool]:
    """把枚举结果包装为 LangChain StructuredTool（仅异步调用）。"""
    wrapped: list[StructuredTool] = []
    for info in tools_info:

        async def _acall(
            _server_id: str = info.server_id,
            _tool_name: str = info.name,
            **kwargs: Any,
        ) -> str:
            # 可选参数显式 None 时省略：MCP 语义下缺省 = 服务端默认值，显式 null 通常不被服务端 schema 接受
            payload = {key: value for key, value in kwargs.items() if value is not None}
            return await call_tool_async(_server_id, _tool_name, payload)

        wrapped.append(
            StructuredTool(
                name=info.qualified_name,
                description=info.description or info.qualified_name,
                args_schema=_schema_to_args_model(info.qualified_name, info.input_schema),
                coroutine=_acall,
                # 展示名与来源随工具对象透传：审批卡据此展示 "MCP server / 工具"，
                # 而不是把 mcp_<server>_<tool> 原始名直接抛给用户；approval 供
                # 审批中间件区分 ask/allow 档位。
                metadata={
                    "origin": "mcp",
                    "mcp_server_id": info.server_id,
                    "mcp_tool_name": info.name,
                    **({"display_name": info.label} if info.label else {}),
                    **({"approval": info.approval} if info.approval != "ask" else {}),
                    **({"required_skills": info.required_skills} if info.required_skills else {}),
                },
            )
        )
    return wrapped


def load_mcp_tools(
    server_ids: frozenset[str] | None = None,
    *,
    username: str | None = None,
    user_id: str | None = None,
    conversation_id: str | None = None,
    query_text: str | None = None,
    project_id: str | None = None,
) -> list[StructuredTool]:
    """agent 装配入口：枚举 MCP 工具并包装为 LangChain 工具；未配置时零开销返回空。

    ``server_ids`` 为装配规格声明的 server 白名单（``None`` 表示全部允许）；
    过滤发生在 MCPToolInfo 层（server_id 精确匹配），不依赖限定名前缀。
    """
    if not load_mcp_server_configs(username):
        return []
    manager = get_mcp_tool_manager()
    tools_info = manager.list_tools(
        username=username,
        user_id=user_id,
        user_name=username,
        project_id=project_id,
        conversation_id=conversation_id,
    )
    if server_ids is not None:
        allowed = set(server_ids)
        tools_info = [info for info in tools_info if info.server_id in allowed]

    async def _call_as_user(server_id: str, tool_name: str, arguments: dict[str, Any]) -> str:
        return await manager.call_tool_async(
            server_id,
            tool_name,
            arguments,
            username=username,
            user_id=user_id,
            user_name=username,
            conversation_id=conversation_id,
            query_text=query_text,
            project_id=project_id,
        )

    return build_langchain_tools(tools_info, call_tool_async=_call_as_user)


__all__ = [
    "MCPRequiredServerError",
    "MCPToolInfo",
    "MCPToolManager",
    "authorize_mcp_server_config",
    "build_mcp_caller_meta",
    "build_langchain_tools",
    "get_mcp_tool_display_name",
    "get_mcp_tool_manager",
    "load_mcp_tools",
    "open_mcp_session",
    "reset_mcp_tool_manager",
    "sanitize_mcp_tool_name",
]
