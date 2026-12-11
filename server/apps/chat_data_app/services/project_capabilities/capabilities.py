"""项目业务能力实现：绑定业务资源的项目在运行期追加语义查询工具与技能。

对齐「内置工具 + 内置技能」形态：项目上下文带数据源组绑定时装配
``semantic_query_tool`` 并纳入 ``semantic-query`` 技能；未绑定的项目两者都不出现，
通用智能体保持原样。绑定键由 ``utils.project_binding`` 统一声明，本模块只读不解析项目存储。
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from utils.logger import get_logger
from utils.project_binding import DATASOURCE_GROUP_BINDING

from .semantic_query_tool import create_semantic_query_tool

logger = get_logger(__name__)

# 业务专属内置技能：放在业务包内，不进智能体内核的系统技能目录，
# 因为它的可见性由项目绑定决定，而不是对所有会话可见。
SEMANTIC_QUERY_SKILL = "semantic-query"
PROJECT_SKILLS_ROOT = Path(__file__).resolve().parents[2] / "skills"


def _bound_datasource_group_id(bindings: Mapping[str, str] | None) -> str:
    """读取项目绑定的数据源组标识；未绑定返回空串。"""
    return str((bindings or {}).get(DATASOURCE_GROUP_BINDING) or "").strip()


def _workspace_conversation_id(workspace_root: str) -> str:
    """工作区路径为 ``.../<uid>/<date>/<cid>/user-data``，会话 ID 取父目录名。"""
    try:
        return Path(workspace_root).resolve().parent.name
    except (OSError, ValueError):
        return ""


class ChatDataProjectTools:
    """``ProjectToolPort`` 实现：按项目绑定装配数据查询工具。"""

    def build_tools(self, context: Any) -> list[Any]:
        project = context.business.get("project")
        datasource_group_id = _bound_datasource_group_id(getattr(project, "bindings", None))
        if not datasource_group_id:
            return []
        return [
            create_semantic_query_tool(
                datasource_id=datasource_group_id,
                user_id=context.identity.user_id or "",
                operator_name=context.identity.operator_name or "",
                conversation_id=_workspace_conversation_id(context.workspace_runtime.workspace_root),
                query_text=str(context.business.get("query_text") or ""),
            )
        ]


class ChatDataProjectSkills:
    """``ProjectSkillPort`` 实现：按项目绑定返回数据查询技能。"""

    async def project_skill_sources_async(
        self,
        *,
        user_id: str = "",
        project_id: str = "",
        bindings: Mapping[str, str] | None = None,
    ) -> list[tuple[str, Path]]:
        # 绑定键由调用方的项目上下文透传；用户可见性已由项目权限在入口处校验。
        del user_id, project_id
        if not _bound_datasource_group_id(bindings):
            return []
        skill_dir = PROJECT_SKILLS_ROOT / SEMANTIC_QUERY_SKILL
        if not (skill_dir / "SKILL.md").is_file():
            logger.warning("项目专属技能目录缺失，跳过装配: %s", skill_dir)
            return []
        return [(SEMANTIC_QUERY_SKILL, skill_dir)]


__all__ = [
    "SEMANTIC_QUERY_SKILL",
    "ChatDataProjectSkills",
    "ChatDataProjectTools",
]
