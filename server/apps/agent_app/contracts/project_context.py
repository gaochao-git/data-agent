"""通用智能体项目的运行上下文契约。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PROJECT_ROLES = frozenset({"owner", "admin", "member", "viewer"})


@dataclass(frozen=True)
class ProjectRuntimeContext:
    """一次 run 使用的当前项目配置与成员授权快照。"""

    project_id: str
    project_name: str
    owner_user_id: str
    role: str
    project_root: str = ""
    plugin_names: tuple[str, ...] = ()

    def to_run_context(self) -> dict[str, Any]:
        """转换为 LangGraph 可信运行上下文；不包含文件正文等大对象。"""
        return {
            "project_id": self.project_id,
            "project_name": self.project_name,
            "project_role": self.role,
        }


__all__ = [
    "PROJECT_ROLES",
    "ProjectRuntimeContext",
]
