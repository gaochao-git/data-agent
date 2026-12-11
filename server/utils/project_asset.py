"""项目资产物化端口：把数据源组的语义模型渲染成项目文件。

实现方在业务域（ChatData），智能体后台只通过本端口编排项目创建与资产刷新；
端口放在公共目录，避免 ``agent_app`` 与 ``chat_data_app`` 互相依赖。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class ProjectAssetError(ValueError):
    """资产无法物化：数据源组不可用、没有启用语义模型等可预期原因。"""


@dataclass(frozen=True)
class ProjectAssetBundle:
    """一次资产渲染结果。

    ``datasource_group_name`` 决定项目物理目录名（目录即数据源组，内容放在其下，
    后续可直接追加其它文件）；``files`` 为项目根内相对路径到文本内容的映射。
    """

    datasource_group_name: str
    files: dict[str, str] = field(default_factory=dict)


class ProjectAssetPort(ABC):
    """数据源组资产渲染端口。"""

    @abstractmethod
    async def render_assets(
        self,
        datasource_group_id: str,
        *,
        user_id: str = "",
        operator_name: str = "",
    ) -> ProjectAssetBundle:
        """按数据源组渲染资产；失败直接抛 ``ProjectAssetError``。"""


_provider: ProjectAssetPort | None = None


def register_project_assets(provider: ProjectAssetPort) -> None:
    global _provider
    _provider = provider


async def render_project_assets(
    datasource_group_id: str,
    *,
    user_id: str = "",
    operator_name: str = "",
) -> ProjectAssetBundle:
    """渲染项目资产；未装配实现时直接报错，不做静默空实现。"""
    if _provider is None:
        raise RuntimeError("项目资产物化尚未装配")
    return await _provider.render_assets(
        datasource_group_id,
        user_id=user_id,
        operator_name=operator_name,
    )


__all__ = [
    "ProjectAssetBundle",
    "ProjectAssetError",
    "ProjectAssetPort",
    "register_project_assets",
    "render_project_assets",
]
