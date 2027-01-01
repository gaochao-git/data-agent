"""项目运行权限守卫：每次真实工具调用前由服务端重新校验。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest, wrap_tool_call
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from apps.agent_app.agent_core.contracts.project_access import ProjectAccessDeniedError
from apps.agent_app.agent_core.project_access import authorize_tool_call
from apps.agent_app.agent_core.workspace.workspace_path_policy import WORKSPACE_PATH_POLICY

_PROJECT_PATH_WRITE_TOOLS = frozenset(
    {
        "file_edit",
        "file_write",
        "file_mkdir",
        "file_transfer",
        "file_delete",
    }
)


def _deny_message(request: ToolCallRequest, reason: str) -> ToolMessage:
    tool_call = request.tool_call if isinstance(request.tool_call, dict) else {}
    return ToolMessage(
        content=reason,
        tool_call_id=str(tool_call.get("id") or ""),
        name=str(tool_call.get("name") or ""),
        status="error",
    )


def _touches_project_files(tool_name: str, args: Any, project_name: str) -> bool:
    if tool_name not in _PROJECT_PATH_WRITE_TOOLS or not isinstance(args, dict):
        return False
    for key in ("file_path", "path", "source_path", "destination_path"):
        value = str(args.get(key) or "").strip()
        if not value:
            continue
        try:
            if WORKSPACE_PATH_POLICY.parse(value).is_project:
                return True
        except ValueError:
            continue
    return False


def create_project_permission_middleware() -> AgentMiddleware:
    """创建工具调用权限中间件；无项目上下文时保持原链路行为。"""

    @wrap_tool_call(name="ProjectPermissionMiddleware")
    async def project_permission(
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        runtime = getattr(request, "runtime", None)
        context = getattr(runtime, "context", None)
        if not isinstance(context, dict):
            return await handler(request)
        project_id = str(context.get("project_id") or "").strip()
        if not project_id:
            return await handler(request)
        project_name = str(context.get("project_name") or "").strip()
        tool_call = request.tool_call if isinstance(request.tool_call, dict) else {}
        tool_name = str(tool_call.get("name") or "").strip()
        args = tool_call.get("args") or {}
        if _touches_project_files(tool_name, args, project_name):
            return _deny_message(request, "项目文件是只读上下文，不能在会话内修改")
        try:
            await authorize_tool_call(
                project_id,
                user_name=str(context.get("operator_name") or "").strip(),
            )
        except ProjectAccessDeniedError as exc:
            return _deny_message(request, str(exc))
        return await handler(request)

    return project_permission


__all__ = ["create_project_permission_middleware"]
