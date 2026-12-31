"""技能服务消费的插件技能源契约。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol


class SkillSourcePort(Protocol):
    """插件技能源：运行期启用视图 + 全局名称校验所需的已安装目录。"""

    def installed_plugin_skill_owners(self) -> dict[str, str]:
        """返回所有已安装插件（含禁用）声明的技能名 → 插件名。"""
        ...

    def enabled_plugin_skill_sources(
        self,
        username: str = "",
        plugin_names: tuple[str, ...] | None = None,
    ) -> list[tuple[str, Path]]: ...

    def enabled_plugin_skill_sources_for_admin(self) -> list[tuple[str, Path]]: ...

    async def refresh_plugin_state(self) -> None: ...


_source: SkillSourcePort | None = None


def register_skill_source(source: SkillSourcePort) -> None:
    """由装配/插件层注册实现；重复注册以最后一次为准。"""
    global _source
    _source = source


def get_skill_source() -> SkillSourcePort | None:
    return _source


def installed_plugin_skill_owners() -> dict[str, str]:
    """返回已安装插件的技能归属，供全局名称唯一性校验。

    包含禁用插件：启用开关随时可能打开，不能在禁用期间把其技能名释放给用户技能。
    旧实现未提供该方法时按空集合降级。
    """
    source = _source
    if source is None:
        return {}
    declare = getattr(source, "installed_plugin_skill_owners", None)
    if declare is None:
        return {}
    owners: dict[str, str] = {}
    for raw_name, raw_plugin in declare().items():
        name = str(raw_name or "").strip()
        plugin_name = str(raw_plugin or "").strip()
        if name and plugin_name:
            owners[name] = plugin_name
    return owners


__all__ = [
    "SkillSourcePort",
    "get_skill_source",
    "installed_plugin_skill_owners",
    "register_skill_source",
]


class SkillSnapshotPort(Protocol):
    """workspace 构建会话技能快照所需的技能源。"""

    async def list_runtime_skill_sources_async(
        self,
        user_id: str,
        username: str = "",
        plugin_names: tuple[str, ...] | None = None,
        project_id: str = "",
        project_bindings: Mapping[str, str] | None = None,
    ) -> list[tuple[str, Path]]: ...


_snapshot_source: SkillSnapshotPort | None = None


def register_skill_snapshot_source(source: SkillSnapshotPort) -> None:
    global _snapshot_source
    _snapshot_source = source


def get_skill_snapshot_source() -> SkillSnapshotPort | None:
    return _snapshot_source


__all__ += ["SkillSnapshotPort", "get_skill_snapshot_source", "register_skill_snapshot_source"]
