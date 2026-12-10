"""ChatData 项目权限适配器。"""

from __future__ import annotations

from apps.agent_app.agent_admin.services import project_service
from apps.agent_app.agent_core.contracts.project_access import ProjectAccessPort


class ChatDataProjectAccess(ProjectAccessPort):
    async def authorize_tool_call(self, project_id: str, *, user_name: str) -> None:
        await project_service.authorize_tool_call(project_id, user_name=user_name)


__all__ = ["ChatDataProjectAccess"]
