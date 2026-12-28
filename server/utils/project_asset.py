"""项目来源声明与资产物化端口。

实现方在业务域，智能体后台只通过本端口编排项目创建与资产刷新：内核不认识具体
业务来源，只按端口声明的 ``ProjectSourceSpec`` 执行通用约束（独占、不可变、资产
子目录），并调用端口渲染资产。端口放在公共目录，避免 ``agent_app`` 与
``chat_data_app`` 互相依赖。
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field


def parse_binding_values(value: str) -> list[str]:
    """解析项目绑定值：绑定值统一存 JSON 数组字符串，单值也是数组。

    绑定值存在 ``bindings_json`` 里、内核契约是 ``Mapping[str, str]``，因此多值
    只能编码在字符串里。解析规则属于存储契约，两侧 app 都不能各写一份。
    """
    text = str(value or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return _dedupe(str(item).strip() for item in data)


def dump_binding_values(values: Iterable[str]) -> str:
    """序列化绑定值：统一存 JSON 数组字符串（单值也是数组），空列表存空串。"""
    items = _dedupe(str(item).strip() for item in values)
    return json.dumps(items, ensure_ascii=False) if items else ""


def _dedupe(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


class ProjectAssetError(ValueError):
    """资产无法物化：来源不可用、没有可渲染内容等可预期原因。"""


@dataclass(frozen=True)
class ProjectSourceSpec:
    """一种项目来源的声明：绑定键 + 内核需要执行的通用约束。

    内核只按 ``exclusive`` 执行通用规则，不理解 ``binding_key`` 的业务含义；
    「绑定创建后不可变更」是内核保证的存储契约，不在此声明。
    """

    binding_key: str
    # 资产落项目根下的哪个子目录。资产刷新会删除该目录下渲染结果中不存在的文件，
    # 不要指向用户可写目录。
    asset_scope_dir: str
    label: str = ""
    # 该键的每个值在未删除项目内唯一（一个来源值只允许一个项目）。
    exclusive: bool = True


@dataclass(frozen=True)
class ProjectSourceCandidate:
    """来源候选，供后台创建项目时选择。"""

    value: str
    label: str = ""


@dataclass(frozen=True)
class ProjectAssetBundle:
    """一次资产渲染结果。

    ``directory_name`` 决定项目物理目录名（内容放在其下，后续可直接追加其它
    文件）；``files`` 为项目根内相对路径到文本内容的映射。
    """

    directory_name: str
    files: dict[str, str] = field(default_factory=dict)


class ProjectAssetPort(ABC):
    """项目来源声明与资产渲染端口。"""

    @abstractmethod
    def source_specs(self) -> tuple[ProjectSourceSpec, ...]:
        """声明本业务域支持的项目来源；空元组表示只支持目录型项目。

        内核当前限制一个项目最多绑定一个来源键，但同一个键可以绑定多个值（值存
        JSON 数组字符串）；``exclusive`` 按值的集合不相交判断。
        """

    @abstractmethod
    async def list_source_candidates(self, binding_key: str) -> tuple[ProjectSourceCandidate, ...]:
        """来源候选列表；未声明的绑定键返回空元组。"""

    @abstractmethod
    async def render_assets(
        self,
        binding_key: str,
        binding_value: str,
        *,
        user_id: str = "",
        operator_name: str = "",
    ) -> ProjectAssetBundle:
        """按绑定键值渲染资产；失败直接抛 ``ProjectAssetError``。"""


_provider: ProjectAssetPort | None = None


def register_project_assets(provider: ProjectAssetPort) -> None:
    global _provider
    _provider = provider


def _require_provider() -> ProjectAssetPort:
    """取已装配的实现；未装配直接报错，不做静默空实现。"""
    if _provider is None:
        raise RuntimeError("项目资产物化尚未装配")
    return _provider


def project_source_specs() -> tuple[ProjectSourceSpec, ...]:
    """来源声明。"""
    return _require_provider().source_specs()


async def list_project_source_candidates(binding_key: str) -> tuple[ProjectSourceCandidate, ...]:
    """来源候选列表。"""
    return await _require_provider().list_source_candidates(binding_key)


async def render_project_assets(
    binding_key: str,
    binding_value: str,
    *,
    user_id: str = "",
    operator_name: str = "",
) -> ProjectAssetBundle:
    """渲染项目资产。"""
    return await _require_provider().render_assets(
        binding_key,
        binding_value,
        user_id=user_id,
        operator_name=operator_name,
    )


__all__ = [
    "ProjectAssetBundle",
    "ProjectAssetError",
    "ProjectAssetPort",
    "ProjectSourceCandidate",
    "ProjectSourceSpec",
    "dump_binding_values",
    "list_project_source_candidates",
    "parse_binding_values",
    "project_source_specs",
    "register_project_assets",
    "render_project_assets",
]
