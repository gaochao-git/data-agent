"""ChatData 项目权限适配器。"""

from __future__ import annotations

from apps.agent_app.agent_admin.services import project_service
from apps.agent_app.agent_core.contracts.project_access import ProjectAccessPort


class ChatDataProjectAccess(ProjectAccessPort):
    async def authorize_tool_call(self, project_id: str, *, user_id: str) -> None:
        await project_service.authorize_tool_call(project_id, user_id=user_id)


__all__ = ["ChatDataProjectAccess"]
