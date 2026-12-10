"""Agent 项目权限访问入口。"""

from __future__ import annotations

from .contracts.project_access import ProjectAccessDeniedError, ProjectAccessPort

_provider: ProjectAccessPort | None = None


def register_project_access(provider: ProjectAccessPort) -> None:
    global _provider
    _provider = provider


async def authorize_tool_call(project_id: str, *, user_name: str) -> None:
    if _provider is None:
        raise RuntimeError("Agent 项目权限尚未装配")
    try:
        await _provider.authorize_tool_call(project_id, user_name=user_name)
    except ProjectAccessDeniedError:
        raise
    except Exception as exc:
        raise ProjectAccessDeniedError(str(exc)) from exc


__all__ = ["authorize_tool_call", "register_project_access"]
