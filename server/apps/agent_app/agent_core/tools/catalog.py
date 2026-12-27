"""工具能力目录：内置、中间件、MCP 工具的统一元数据视图。

目录只描述“工具是什么、来自哪里、风险/审批/启停如何”，不负责构造工具；
``assemble_tools``、审批策略、装配诊断和管理端都从这里读取同一份元数据，
避免再维护多张分散的 name map。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from utils.logger import get_logger

from ..contracts.project_capability import project_tool_specs
from .registry import (
    MIDDLEWARE_INJECTED_APPROVAL_TOOLS,
    TOOL_BUILD_GROUPS,
    TOOL_DEFINITIONS,
    system_tool_approval,
    tool_risk,
)

logger = get_logger(__name__)

ToolSource = Literal["builtin", "middleware", "mcp", "runtime"]
ToolRisk = Literal["low", "medium", "high"]
ToolApproval = Literal["allow", "ask", "deny"]

DEFAULT_TOOL_APPROVAL: ToolApproval = "ask"
VALID_TOOL_APPROVALS = frozenset({"allow", "ask", "deny"})


def normalize_tool_approval(value: Any, *, default: ToolApproval = DEFAULT_TOOL_APPROVAL) -> ToolApproval:
    """归一化 allow/ask/deny；未知值 fail-closed 回落默认值。"""
    normalized = str(value or "").strip().lower()
    return normalized if normalized in VALID_TOOL_APPROVALS else default  # type: ignore[return-value]


@dataclass(frozen=True)
class ToolDescriptor:
    """单个工具的管理元数据。"""

    name: str
    source: ToolSource
    risk: ToolRisk
    # reserved：预留给后续 PDP/审计；当前只输出，不参与任何鉴权控制。
    permission: str
    owner: str
    approval: ToolApproval
    display_name: str = ""
    description: str = ""
    enabled: bool = True
    # 当前实际装配中是否可用；None 表示只取静态元数据，未传入实际工具集
    available: bool | None = None
    required_skills: tuple[str, ...] = ()
    requires_user_interaction: bool = False
    searchable: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "risk": self.risk,
            "permission": self.permission,
            "owner": self.owner,
            "approval": self.approval,
            "display_name": self.display_name,
            "description": self.description,
            "enabled": self.enabled,
            "available": self.available,
            "required_skills": list(self.required_skills),
            "requires_user_interaction": self.requires_user_interaction,
            "searchable": self.searchable,
        }


@dataclass(frozen=True)
class ToolCatalog:
    """一次装配的工具目录；同名工具以先登记/后动态覆盖为准。"""

    descriptors: tuple[ToolDescriptor, ...]

    @property
    def by_name(self) -> dict[str, ToolDescriptor]:
        return {descriptor.name: descriptor for descriptor in self.descriptors}

    def names(self) -> tuple[str, ...]:
        return tuple(descriptor.name for descriptor in self.descriptors)

    def approval_policies(self) -> dict[str, str]:
        return {descriptor.name: descriptor.approval for descriptor in self.descriptors}

    def to_dicts(self) -> list[dict[str, Any]]:
        return [descriptor.to_dict() for descriptor in self.descriptors]


def _metadata(tool: Any) -> Mapping[str, Any]:
    metadata = getattr(tool, "metadata", None)
    return metadata if isinstance(metadata, Mapping) else {}


def _is_mcp_tool(name: str, metadata: Mapping[str, Any]) -> bool:
    return str(metadata.get("origin") or "") == "mcp" or name.startswith("mcp_")


def _dynamic_availability(name: str, active_tool_names: frozenset[str] | None) -> bool | None:
    declaration = TOOL_DEFINITIONS.get(name)
    if active_tool_names is None or declaration is None or declaration.availability is None:
        return None
    return name in active_tool_names


def _builtin_descriptors(active_tool_names: frozenset[str] | None = None) -> list[ToolDescriptor]:
    descriptors: list[ToolDescriptor] = []
    for spec in TOOL_BUILD_GROUPS:
        for name in spec.provides:
            descriptors.append(
                ToolDescriptor(
                    name=name,
                    source="builtin",
                    risk=tool_risk(name),  # type: ignore[arg-type]
                    permission=f"tool:{name}",
                    owner="platform",
                    approval=normalize_tool_approval(system_tool_approval(name)),
                    display_name=TOOL_DEFINITIONS[name].display_name,
                    description=spec.note,
                    enabled=TOOL_DEFINITIONS[name].enabled,
                    available=_dynamic_availability(name, active_tool_names),
                    required_skills=TOOL_DEFINITIONS[name].required_skills,
                    requires_user_interaction=TOOL_DEFINITIONS[name].requires_user_interaction,
                )
            )
    for name in MIDDLEWARE_INJECTED_APPROVAL_TOOLS:
        descriptors.append(
            ToolDescriptor(
                name=name,
                source="middleware",
                risk=tool_risk(name),  # type: ignore[arg-type]
                permission=f"tool:{name}",
                owner="platform",
                approval=normalize_tool_approval(system_tool_approval(name)),
                display_name=TOOL_DEFINITIONS[name].display_name,
                description="middleware injected",
                enabled=TOOL_DEFINITIONS[name].enabled,
                available=_dynamic_availability(name, active_tool_names),
                required_skills=TOOL_DEFINITIONS[name].required_skills,
                requires_user_interaction=TOOL_DEFINITIONS[name].requires_user_interaction,
            )
        )
    # 项目工具由业务端口在运行期声明，静态声明面里只有槽位；未装配实现时为空。
    # 与内置工具重名时按内置声明处理（与 ``tool_declaration`` 的优先级一致），
    # 否则目录里会出现同一工具的两份元数据。
    known = {descriptor.name for descriptor in descriptors}
    for project_spec in project_tool_specs():
        if project_spec.name in known:
            logger.warning("[tool_catalog] 项目工具与内置工具重名，按内置声明处理: %s", project_spec.name)
            continue
        descriptors.append(
            ToolDescriptor(
                name=project_spec.name,
                source="builtin",
                risk=project_spec.risk,  # type: ignore[arg-type]
                permission=f"tool:{project_spec.name}",
                owner="platform",
                approval=normalize_tool_approval(project_spec.approval),
                display_name=project_spec.display_name,
                description=project_spec.description,
                enabled=project_spec.enabled,
                requires_user_interaction=project_spec.requires_user_interaction,
            )
        )
        known.add(project_spec.name)
    return descriptors


def _runtime_descriptor(name: str, tool: Any, metadata: Mapping[str, Any]) -> ToolDescriptor:
    declaration = TOOL_DEFINITIONS.get(name)
    return ToolDescriptor(
        name=name,
        source="runtime",
        risk="medium",
        permission=f"tool:{name}",
        owner="platform",
        approval=normalize_tool_approval(system_tool_approval(name)),
        display_name=str(metadata.get("display_name") or getattr(tool, "name", "") or ""),
        description=str(getattr(tool, "description", "") or ""),
        enabled=declaration.enabled if declaration else True,
        required_skills=declaration.required_skills if declaration else (),
        requires_user_interaction=declaration.requires_user_interaction if declaration else False,
    )


def _mcp_descriptor(name: str, tool: Any, metadata: Mapping[str, Any]) -> ToolDescriptor:
    raw_approval = metadata.get("approval") or DEFAULT_TOOL_APPROVAL
    approval = normalize_tool_approval(raw_approval)
    if approval != str(raw_approval).strip().lower():
        logger.warning("[tool_catalog] 非法 MCP 审批档位，按 ask 处理: tool=%s value=%r", name, raw_approval)
    return ToolDescriptor(
        name=name,
        source="mcp",
        risk="high" if approval == "ask" else "medium",
        permission=f"tool:{name}",
        owner=str(metadata.get("mcp_server_id") or ""),
        approval=approval,
        display_name=str(metadata.get("display_name") or name),
        description=str(getattr(tool, "description", "") or ""),
        searchable=True,
    )


def _dynamic_descriptor(tool: Any) -> ToolDescriptor | None:
    name = str(getattr(tool, "name", "") or "").strip()
    if not name:
        return None
    metadata = _metadata(tool)
    if not _is_mcp_tool(name, metadata):
        return _runtime_descriptor(name, tool, metadata)
    return _mcp_descriptor(name, tool, metadata)


def build_tool_catalog(tools: Iterable[Any] | None = None) -> ToolCatalog:
    """合并内置/中间件/动态工具，返回统一目录。

    ``tools`` 传本次实际挂载的工具（含 MCP）；不在注册表里的普通工具按 runtime
    处理，保持与旧审批策略一致的 fail-closed 行为。
    """
    tool_list = list(tools) if tools is not None else []
    active_tool_names = (
        frozenset(name for tool in tool_list if (name := str(getattr(tool, "name", "") or "")))
        if tools is not None
        else None
    )
    descriptors = _builtin_descriptors(active_tool_names)
    known = {descriptor.name for descriptor in descriptors}
    for tool in tool_list:
        descriptor = _dynamic_descriptor(tool)
        if descriptor is None or descriptor.name in known:
            continue
        descriptors.append(descriptor)
        known.add(descriptor.name)
    return ToolCatalog(tuple(descriptors))


__all__ = [
    "DEFAULT_TOOL_APPROVAL",
    "ToolApproval",
    "ToolCatalog",
    "ToolDescriptor",
    "ToolRisk",
    "ToolSource",
    "VALID_TOOL_APPROVALS",
    "build_tool_catalog",
    "normalize_tool_approval",
]
