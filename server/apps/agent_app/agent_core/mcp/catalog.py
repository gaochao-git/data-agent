"""MCP 工具目录与按需加载：两级加载的第二级（目录 + 按需加载）。

插件/MCP server 数量增长后，把几十上百个工具 schema 全量挂进每次模型请求
会造成 token 风暴与工具选择噪声。装配时把可用工具名全量写入系统提示词，
模型再按完整工具名按需加载工具定义：

- ``MCPCatalog``：按完整工具名索引工具条目，内容指纹未变化时不重建。
- ``MCPToolLoadService``：目录的会话内持有者，负责从 manager 同步枚举
  结果（TTL 缓存复用，不新增失效机制）并产出模型可读的加载结果 JSON。
- ``mcp_tool_load`` / ``mcp_tool_call`` 网关：模型先加载 schema，再通过代理调用；
  加载结果由 ``agent_app/agent_core/middleware/mcp_tool_load.py`` 并入 state，
  作为代理调用的门禁（实体 MCP 工具不进入模型请求工具列表）。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Annotated, Any

from langchain_core.tools import StructuredTool, ToolException
from langchain_core.tools import tool as create_tool
from langgraph.prebuilt import InjectedState
from pydantic import BaseModel, Field, create_model

from utils.logger import get_logger

from ..contracts.mcp_tools import MCP_TOOL_CALL_TOOL_NAME, MCP_TOOL_LOAD_TOOL_NAME
from .manager import MCPToolInfo, MCPToolManager

logger = get_logger(__name__)

MCP_TOOL_DESCRIPTION_WARN_CHARS = 500

_RESULT_DESCRIPTION_MAX_CHARS = 200


def parse_mcp_load_query_names(query: Any) -> list[str]:
    """解析 mcp_tool_load 的 query：可带 ``select:`` 前缀，多个完整工具名用 ``|`` 分隔。"""
    raw = str(query or "").strip()
    if raw.lower().startswith("select:"):
        raw = raw.split(":", 1)[1]
    if not raw:
        return []
    return [name.strip() for name in raw.split("|") if name.strip()]


@dataclass(frozen=True)
class ToolCatalogEntry:
    """目录里的一个可加载工具条目。"""

    name: str  # MCP server 定义的完整工具名（mcp_...）
    server_id: str
    description: str
    input_schema: dict[str, Any]
    label: str = ""  # 用户可见友好名（tools.<name>.label 配置），随加载摘要下发
    required_skills: tuple[str, ...] = ()

    def summary(self) -> dict[str, Any]:
        """加载结果里给模型看的单条摘要。"""
        summary: dict[str, Any] = {
            "name": self.name,
            "server_id": self.server_id,
            "description": self.description[:_RESULT_DESCRIPTION_MAX_CHARS],
        }
        summary["input_schema"] = self.input_schema
        if self.label:
            summary["display_name"] = self.label
        if self.required_skills:
            summary["required_skills"] = list(self.required_skills)
        return summary


def _catalog_fingerprint(tools_info: list[MCPToolInfo]) -> str:
    """工具清单内容指纹：完整名 + 描述 + 入参 schema + 展示名任一变化即失效。"""
    digest = hashlib.sha1()
    for info in tools_info:
        digest.update(info.name.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(info.description.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(json.dumps(info.input_schema, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
        digest.update(b"\x00")
        digest.update(info.label.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(json.dumps(info.required_skills, ensure_ascii=False).encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()


class MCPCatalog:
    """MCP 工具目录：按完整工具名索引工具条目 + 指纹失效。"""

    def __init__(self) -> None:
        self._entries_by_name: dict[str, ToolCatalogEntry] = {}
        self._fingerprint = ""

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    def entry(self, tool_name: str) -> ToolCatalogEntry | None:
        return self._entries_by_name.get(tool_name)

    def sync(self, tools_info: list[MCPToolInfo]) -> bool:
        """按枚举结果同步目录；指纹变化才重建条目表。返回是否发生重建。"""
        fingerprint = _catalog_fingerprint(tools_info)
        if fingerprint == self._fingerprint:
            return False
        entries = [
            ToolCatalogEntry(
                name=info.name,
                server_id=info.server_id,
                description=info.description or info.name,
                input_schema=info.input_schema,
                label=info.label,
                required_skills=info.required_skills,
            )
            for info in tools_info
        ]
        self._entries_by_name = {entry.name: entry for entry in entries}
        self._fingerprint = fingerprint
        return True


class MCPToolLoadService:
    """工具目录的会话内持有者：从 manager 同步枚举结果并产出模型可读的加载结果文本。

    manager 的 TTL 缓存与插件变更 reset 机制直接复用，本服务不新增缓存。
    """

    def __init__(
        self,
        manager: MCPToolManager,
        *,
        username: str = "",
        user_id: str = "",
        project_id: str = "",
        conversation_id: str = "",
        server_ids: frozenset[str] | None = None,
        excluded_names: frozenset[str] | set[str] = frozenset(),
    ) -> None:
        self._manager = manager
        self._catalog = MCPCatalog()
        self._username = username
        self._user_id = user_id
        self._project_id = project_id
        self._conversation_id = conversation_id
        self._server_ids = server_ids
        self._excluded_names = frozenset(excluded_names)

    @property
    def catalog(self) -> MCPCatalog:
        return self._catalog

    async def ensure_catalog(self) -> MCPCatalog:
        """取最新枚举（TTL 缓存内零开销）并同步目录。"""
        tools_info = await self._manager.list_tools_async(
            username=self._username,
            user_id=self._user_id,
            user_name=self._username,
            project_id=self._project_id,
            conversation_id=self._conversation_id,
        )
        if self._server_ids is not None:
            tools_info = [info for info in tools_info if info.server_id in self._server_ids]
        self._catalog.sync(tools_info)
        return self._catalog

    async def lookup_text(
        self,
        names: list[str],
        *,
        excluded_names: frozenset[str] | set[str] = frozenset(),
        allowed_names: frozenset[str] | set[str] | None = None,
    ) -> str:
        """按完整工具名直接取工具定义与 schema。

        ``allowed_names`` 是该网关装配时冻结的允许工具集；运行中目录刷新出的新工具
        不能绕过装配期审批边界，未在集合内的条目按缺失处理。
        """
        catalog = await self.ensure_catalog()
        blocked = self._excluded_names | frozenset(excluded_names)
        allowed = None if allowed_names is None else frozenset(allowed_names)
        found: list[ToolCatalogEntry] = []
        missing: list[str] = []
        for raw_name in names:
            name = raw_name.strip()
            if not name:
                continue
            entry = catalog.entry(name)
            if entry is None or entry.name in blocked or (allowed is not None and entry.name not in allowed):
                missing.append(name)
            elif entry not in found:
                found.append(entry)
        if not found:
            return json.dumps(
                {
                    "count": 0,
                    "missing": missing,
                    "guidance": "未找到完整工具名；请核对系统提示词中可用的 MCP 工具名（多个用 | 分隔）。",
                },
                ensure_ascii=False,
            )
        payload: dict[str, Any] = {
            "count": len(found),
            "results": [entry.summary() for entry in found],
            "guidance": (
                "按 results[].input_schema 构造 input，调用 mcp_tool_call({name,input})；不要直接调用目标工具名。"
            ),
        }
        if missing:
            payload["missing"] = missing
        return json.dumps(payload, ensure_ascii=False)


def create_mcp_tool_load_tool(
    service: MCPToolLoadService,
    *,
    excluded_names: frozenset[str] | set[str] = frozenset(),
    allowed_names: frozenset[str] | set[str] | None = None,
) -> StructuredTool:
    """构建 ``mcp_tool_load``：query 按完整工具名加载工具定义与 input_schema。"""
    excluded = frozenset(excluded_names)
    allowed = None if allowed_names is None else frozenset(allowed_names)

    async def _load(
        query: str = "",
        intent: str = "",
    ) -> str:
        names = parse_mcp_load_query_names(query)
        return await service.lookup_text(names, excluded_names=excluded, allowed_names=allowed)

    args_model = create_model(
        f"{MCP_TOOL_LOAD_TOOL_NAME}_args",
        query=(
            str,
            Field(
                default="",
                description="完整工具名，直接返回对应 input_schema；多个工具名用 | 分隔。",
            ),
        ),
        intent=(
            str,
            Field(default="", description="一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。"),
        ),
    )
    return StructuredTool(
        name=MCP_TOOL_LOAD_TOOL_NAME,
        description=(
            "加载 MCP 工具定义：query 传完整工具名（多个用 | 分隔）→ 返回对应 description 与 input_schema；"
            "拿到 schema 后再通过 mcp_tool_call({name,input}) 执行。"
        ),
        args_schema=args_model,
        coroutine=_load,
    )


def create_mcp_tool_call_tool(tools_by_name: dict[str, Any]) -> Any:
    """构建通用代理：mcp_tool_load 返回 schema 后，用 mcp_tool_call(name, input) 执行目标工具。

    加载门禁读取 checkpoint 的 ``loaded_tool_names``，审批 resume 重建 graph 后仍有效。
    """

    class MCPToolCallArgs(BaseModel):
        name: str = Field(description="mcp_tool_load 返回的目标工具完整名称")
        input: dict[str, Any] = Field(default_factory=dict, description="目标工具参数对象")
        intent: str = Field(default="", description="一句中文说明本次调用目的，仅供审批展示")

    @create_tool(MCP_TOOL_CALL_TOOL_NAME, args_schema=MCPToolCallArgs)
    async def _call(
        name: str,
        input: dict[str, Any],
        intent: str = "",
        state: Annotated[dict | None, InjectedState] = None,
    ) -> str:
        """执行 mcp_tool_load 加载的 MCP 工具。先用 mcp_tool_load 获取工具名和 input_schema，再传入 name 与 input。"""
        target = tools_by_name.get(str(name or "").strip())
        if target is None:
            raise ToolException(f"未找到 MCP 工具: {name}；请先 mcp_tool_load 加载")
        if str(name) in {MCP_TOOL_LOAD_TOOL_NAME, MCP_TOOL_CALL_TOOL_NAME}:
            raise ToolException("控制工具不能通过代理调用")
        loaded = set((state or {}).get("loaded_tool_names") or [])
        if str(name) not in loaded:
            raise ToolException(f"目标工具 {name} 尚未加载；请先 mcp_tool_load 加载 schema")
        try:
            result = await target.ainvoke(input or {})
        except Exception as exc:  # noqa: BLE001 - 代理边界统一转成模型可读错误
            logger.warning("MCP 代理调用失败: tool=%s error=%s", name, exc)
            raise ToolException(f"MCP 工具执行失败: {exc}") from exc
        if isinstance(result, str):
            return result
        return json.dumps(result, ensure_ascii=False, default=str)

    return _call


def create_mcp_control_tools(
    *,
    tools_by_name: dict[str, Any],
    load_service: MCPToolLoadService,
    excluded_names: frozenset[str] | set[str] = frozenset(),
) -> list[Any]:
    """构造 MCP 按需加载网关（mcp_tool_load + mcp_tool_call）；调用目标只能是 ``tools_by_name`` 里的实体工具。"""
    allowed_names = frozenset(tools_by_name)
    return [
        create_mcp_tool_load_tool(
            load_service,
            excluded_names=excluded_names,
            allowed_names=allowed_names,
        ),
        create_mcp_tool_call_tool(dict(tools_by_name)),
    ]


def warn_long_mcp_descriptions(tools: list) -> None:
    """装配期告警：MCP 工具描述超长会放大 schema token 成本，提示插件作者精简。"""
    for tool in tools:
        description = str(getattr(tool, "description", "") or "")
        if len(description) > MCP_TOOL_DESCRIPTION_WARN_CHARS:
            logger.warning(
                "MCP 工具描述超过 %d 字符，建议插件作者精简以降低 token 成本: tool=%s length=%d",
                MCP_TOOL_DESCRIPTION_WARN_CHARS,
                getattr(tool, "name", "") or "",
                len(description),
            )


__all__ = [
    "MCP_TOOL_DESCRIPTION_WARN_CHARS",
    "MCP_TOOL_LOAD_TOOL_NAME",
    "MCPCatalog",
    "MCPToolLoadService",
    "ToolCatalogEntry",
    "create_mcp_control_tools",
    "create_mcp_tool_load_tool",
    "parse_mcp_load_query_names",
    "warn_long_mcp_descriptions",
]
