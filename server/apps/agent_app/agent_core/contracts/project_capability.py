"""项目业务能力端口：绑定业务的项目在运行期追加专属工具与技能。

通用内核只保留「有没有」这一层语义：工具在 ``tools/registry.py`` 固定占一个构建槽位，
工具名与审批/风险/展示名由端口在 ``tool_specs`` 里声明；技能在技能快照构建时按
``project_id`` 询问一次。具体是哪个业务、绑定条件是什么、提供哪些工具与技能，全部由
业务域实现决定——内核不出现业务词汇，也不开业务分支。
未装配实现或项目未绑定业务能力时统一返回空，等价于「通用智能体」形态。

``tool_specs`` 返回纯映射而不是本模块的 dataclass：业务域生产代码不得 import 内核
（由 ``tests/unit/test_agent_boundary.py`` 守护），跨边界的只有字典与标量。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class ProjectToolSpec:
    """归一化后的项目工具声明：工具名 + 管理元数据。

    字段与 ``tools.registry.ToolDefinition`` 同名同义，由注册表转成同名声明，
    使项目工具与内置工具走同一套审批/风险/展示名/交互需求解析。

    ``requires_user_interaction`` 缺失即 False：无人值守轮次（定时轮、后台子智能体）
    只剔除显式标记的工具，端口漏标会让一个会 ``interrupt`` 等真人的工具留在
    定时轮里悬挂，所以需要交互的工具必须在这里标出来。
    """

    name: str
    approval: str = "allow"
    risk: str = "medium"
    display_name: str = ""
    description: str = ""
    enabled: bool = True
    requires_user_interaction: bool = False


class ProjectToolPort(Protocol):
    """按一次装配上下文构建项目专属工具。"""

    def tool_specs(self) -> Sequence[Mapping[str, Any]]:
        """声明本实现可能构建的全部项目工具及其管理元数据。

        必填 ``name``，可选 ``approval`` / ``risk`` / ``display_name`` /
        ``description`` / ``enabled`` / ``requires_user_interaction``。内核据此把工具名
        登记进注册表；**未声明的工具名在装配时会被过滤掉并留 warning**（工具不会挂到
        模型工具面，但不静默）。

        会暂停等用户应答的工具必须声明 ``requires_user_interaction=True``：无人值守
        轮次（定时轮、后台子智能体）据此在装配期剔除它，否则任务会停在 ``interrupt``
        上等一个永远不来的回答。

        必须廉价、幂等、无 I/O 且不随调用变化：装配期按工具逐个查询声明，
        工具目录、审批集合等查询也会各调一次，单次装配可能命中数十次。
        """
        ...

    def build_tools(self, context: Any) -> Sequence[Any]:
        """返回本次装配可用的项目工具；项目未绑定业务能力时返回空序列。

        ``context`` 为 ``tools.registry.ToolBuildContext``；契约层不 import
        harness 实现包（由 layering 棘轮约束），实现方自行标注具体类型。
        """
        ...


class ProjectSkillPort(Protocol):
    """项目专属技能源。"""

    def project_skill_names(self) -> tuple[str, ...]:
        """返回项目专属技能可能占用的全部名称（与当前绑定无关）。

        这些名称不是普通用户技能，但运行期快照使用扁平的 ``/mnt/skills/<name>``，
        因此创建/安装其他来源的技能时必须把它们视为全局已占用。
        """
        ...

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


def _normalize_tool_specs(raw: Sequence[Mapping[str, Any]]) -> tuple[ProjectToolSpec, ...]:
    """把端口声明的映射归一化为 ``ProjectToolSpec``；缺工具名的条目丢弃并告警。

    这是端口边界（第三方实现输入），因此做形状校验。端口内同名声明按后者覆盖，
    只保留一条；与内核内置工具重名时由注册表按内置声明优先处理，不在此处拦。
    """
    specs: dict[str, ProjectToolSpec] = {}
    for item in raw:
        name = str(item.get("name") or "").strip()
        if not name:
            logger.warning("项目工具声明缺少 name，已跳过: %r", item)
            continue
        specs[name] = ProjectToolSpec(
            name=name,
            approval=str(item.get("approval") or "allow").strip() or "allow",
            risk=str(item.get("risk") or "medium").strip() or "medium",
            display_name=str(item.get("display_name") or "").strip(),
            description=str(item.get("description") or "").strip(),
            enabled=bool(item.get("enabled", True)),
            requires_user_interaction=bool(item.get("requires_user_interaction", False)),
        )
    return tuple(specs.values())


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


def project_tool_specs() -> tuple[ProjectToolSpec, ...]:
    """当前注册实现声明的项目工具声明；未装配实现时返回空元组。

    声明缺失只降级为「没有项目工具」，不抛错：本函数在装配期被逐个工具调用，
    让元数据缺口把整个会话打成 500 不成比例。缺少 ``tool_specs`` 的实现（按旧
    契约只实现 ``build_tools``）据此退化为不挂载，并留 warning 指向契约变更。
    """
    provider = _tool_provider
    if provider is None:
        return ()
    declare = getattr(provider, "tool_specs", None)
    if declare is None:
        logger.warning(
            "项目工具端口未实现 tool_specs，其工具将不会挂载: %s",
            type(provider).__name__,
        )
        return ()
    return _normalize_tool_specs(declare())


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


def project_skill_names() -> tuple[str, ...]:
    """返回已注册实现声明的全部项目技能名；兼容未实现该目录方法的旧端口。"""
    provider = _skill_provider
    if provider is None:
        return ()
    declare = getattr(provider, "project_skill_names", None)
    if declare is None:
        return ()
    names: list[str] = []
    for name in declare():
        normalized = str(name or "").strip()
        if normalized:
            names.append(normalized)
    return tuple(names)


__all__ = [
    "ProjectSkillPort",
    "ProjectToolPort",
    "ProjectToolSpec",
    "build_project_tools",
    "project_skill_names",
    "project_skill_sources_async",
    "project_tool_specs",
    "register_project_skills",
    "register_project_tools",
]
