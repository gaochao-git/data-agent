"""项目业务能力端口：绑定业务的项目在运行期追加专属工具与技能。

通用内核只保留「有没有」这一层语义：工具在 ``tools/registry.py`` 固定占一个构建槽位，
技能在技能快照构建时按 ``project_id`` 询问一次。具体是哪个业务、绑定条件是什么、
提供哪些工具与技能，全部由业务域实现决定——内核不出现业务词汇，也不开业务分支。
未装配实现或项目未绑定业务能力时统一返回空，等价于「通用智能体」形态。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol


class ProjectToolPort(Protocol):
    """按一次装配上下文构建项目专属工具。"""

    def build_tools(self, context: Any) -> Sequence[Any]:
        """返回本次装配可用的项目工具；项目未绑定业务能力时返回空序列。

        ``context`` 为 ``tools.registry.ToolBuildContext``；契约层不 import
        harness 实现包（由 layering 棘轮约束），实现方自行标注具体类型。
        """
        ...


class ProjectSkillPort(Protocol):
    """项目专属技能源。"""

    async def project_skill_sources_async(
        self,
        *,
        user_id: str = "",
        project_id: str = "",
        bindings: Mapping[str, str] | None = None,
    ) -> list[tuple[str, Path]]:
        """返回该项目本轮可见的专属技能 ``(技能名, 技能目录)``；无则返回空列表。

        ``bindings`` 是项目绑定的业务资源键值（空映射表示未绑定）；内核只透传不解读，
        实现方按自己声明的键判断是否提供技能。
        """
        ...


_tool_provider: ProjectToolPort | None = None
_skill_provider: ProjectSkillPort | None = None


def register_project_tools(provider: ProjectToolPort) -> None:
    """由 composition root 注册项目工具实现；重复注册以最后一次为准。"""
    global _tool_provider
    _tool_provider = provider


def register_project_skills(provider: ProjectSkillPort) -> None:
    """由 composition root 注册项目技能实现；重复注册以最后一次为准。"""
    global _skill_provider
    _skill_provider = provider


def build_project_tools(context: Any) -> list[Any]:
    """装配项目专属工具；未装配实现时返回空列表。"""
    provider = _tool_provider
    return list(provider.build_tools(context)) if provider is not None else []


async def project_skill_sources_async(
    *,
    user_id: str = "",
    project_id: str = "",
    bindings: Mapping[str, str] | None = None,
) -> list[tuple[str, Path]]:
    """解析项目专属技能源；无项目或未装配实现时返回空列表。"""
    provider = _skill_provider
    if provider is None or not str(project_id or "").strip():
        return []
    return await provider.project_skill_sources_async(
        user_id=user_id,
        project_id=project_id,
        bindings=bindings,
    )


__all__ = [
    "ProjectSkillPort",
    "ProjectToolPort",
    "build_project_tools",
    "project_skill_sources_async",
    "register_project_skills",
    "register_project_tools",
]
