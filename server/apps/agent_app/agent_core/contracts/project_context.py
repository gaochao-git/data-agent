"""通用智能体项目的运行上下文契约。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ProjectRuntimeContext:
    """一次 run 使用的当前项目配置与成员授权快照。"""

    project_id: str
    project_name: str
    owner_user_id: str
    project_root: str = ""
    # 智能体可见的项目目录名：优先取项目内唯一的原始目录名，否则退回项目名。
    project_directory_name: str = ""
    plugin_names: tuple[str, ...] = ()
    # 项目绑定的业务资源键值：内核只透传不解读，键名由业务侧共享常量定义。
    bindings: Mapping[str, str] = field(default_factory=dict)

    def to_run_context(self) -> dict[str, Any]:
        """转换为 LangGraph 可信运行上下文；不包含文件正文等大对象。"""
        return {
            "project_id": self.project_id,
            "project_name": self.project_name,
        }


__all__ = [
    "ProjectRuntimeContext",
]
