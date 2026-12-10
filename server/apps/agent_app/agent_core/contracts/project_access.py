"""项目工具权限端口。"""

from __future__ import annotations

from typing import Protocol


class ProjectAccessDeniedError(RuntimeError):
    """当前用户无权使用项目或执行项目内工具。"""


class ProjectAccessPort(Protocol):
    async def authorize_tool_call(self, project_id: str, *, user_name: str) -> None: ...


__all__ = ["ProjectAccessDeniedError", "ProjectAccessPort"]
