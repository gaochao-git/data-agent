"""工具注册单一事实源（Single Source of Truth）。

工具清单、注册顺序与单工具策略此前散落在 ``data_agent.py`` 的装配函数与
多个硬编码集合：新增工具要同步改装配列表与策略，漏一处就是静默失效
（漏装配 = 模型看不到工具；漏白名单 = 子智能体工具面漂移）。现集中到本模块：

- ``TOOL_BUILD_GROUPS``：有哪些工具、按什么顺序注册（顺序即模型看到的工具顺序）、
  各自提供哪些工具名（``provides``，与 ``@tool`` 注册名一致，供权限排除匹配）；
- ``ToolBuildContext``：一次装配的上下文（运行选项、工作区运行时、身份与业务上下文）；
- 子智能体工具面：explore 由 ``data_agent.SUBAGENT_TOOL_ALLOWLISTS`` 只读白名单
  兜底；general 默认继承主图可用工具，由 ``SUBAGENT_TOOL_DENYLISTS`` 显式剔除。
  配套 ``provided_tool_names()`` 与 ``tests/unit/test_tools_registry.py`` 护栏。

与 ``utils/builtin_skills.py`` 的分工：那里登记技能名，这里登记工具名；
技能文档单向引用工具名，本模块不反向依赖技能。

项目专属工具（业务端口按项目绑定装配的那一类）不在本模块写死工具名：
``ToolBuildGroup.provides_from_port`` 标记的槽位由业务端口在 ``tool_specs`` 里声明
工具名与审批/风险/展示名，注册表在查询时合并——新增业务域不需要改内核。

2026-09-18：``semantic_search`` 工具与 ``semantic_model_search`` LLM 检索器整体下线
（不再通过大模型选模型，业务实体定位走物化 YAML + ``file_grep``/``file_read`` 自导航）。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from utils.builtin_skills import OFFICE_SKILL

from ..contracts.project_capability import build_project_tools, project_tool_specs
from .ask_user_question import ask_user_question_tool
from .bash_run import bash_run_available, create_bash_run_tool
from .calculator import calculator_tool
from .current_time import get_current_time_tool
from .data2image import create_data2image_tool
from .file_image_read import create_file_image_read_tool
from .file_parse import create_file_parse_tool
from .filesystem import create_filesystem_tools
from .officecli_run import create_officecli_run_tool
from .present_artifacts import create_present_artifacts_tool
from .skill import create_skill_tool

if TYPE_CHECKING:
    from ..contracts.business_context import BusinessContext
    from ..data_agent import IdentityContext, ModelInvocationConfig
    from ..runtime_options import AgentRuntimeOptions
    from ..workspace.runtime import ConversationWorkspaceRuntime


@dataclass(frozen=True)
class ToolBuildContext:
    """一次工具装配的上下文，由 ``data_agent.assemble_tools`` 解析后传入。

    身份/业务上下文/模型调用三个上下文类型分属 ``data_agent`` 与 ``contracts``，
    这里仅作类型标注引用，避免模块级循环导入。
    """

    runtime_options: AgentRuntimeOptions
    workspace_runtime: ConversationWorkspaceRuntime
    identity: IdentityContext
    business: BusinessContext
    model_invocation: ModelInvocationConfig


@dataclass(frozen=True)
class ToolBuildGroup:
    """构建组：哪些工具共享一次构建、如何构建、一句话职责。

    只负责“怎么构建”；审批/风险/展示名/技能前置/交互需求等单工具策略
    统一由 ``ToolDefinition`` 声明，避免组级配置混入不同工具语义。

    ``provides_from_port=True`` 表示工具名由业务端口在运行期声明（此时静态
    ``provides`` 为空），注册表在查询时合并，组本身仍是固定的装配顺序位。
    """

    provides: tuple[str, ...]
    build: Callable[[ToolBuildContext], Sequence[Any]]
    note: str = ""
    provides_from_port: bool = False


TOOL_BUILD_GROUPS: tuple[ToolBuildGroup, ...] = (
    ToolBuildGroup(
        provides=(
            "file_read",
            "file_edit",
            "file_write",
            "file_transfer",
            "file_delete",
            "file_glob",
            "file_grep",
            "file_diff",
            "file_mkdir",
            "file_list",
        ),
        build=lambda ctx: create_filesystem_tools(ctx.workspace_runtime),
        note="会话工作区文件读写、检索与目录操作",
    ),
    ToolBuildGroup(
        provides=("file_parse",),
        build=lambda ctx: create_file_parse_tool(ctx.workspace_runtime),
        note="解析 Office/PDF 等文档到工作区",
    ),
    ToolBuildGroup(
        provides=("file_image_read",),
        build=lambda ctx: create_file_image_read_tool(ctx.workspace_runtime),
        note="读取工作区图片供多模态模型查看",
    ),
    ToolBuildGroup(
        provides=("data2image",),
        build=lambda ctx: create_data2image_tool(ctx.workspace_runtime),
        note="结果文件转折线图 PNG 供视觉分析降上下文",
    ),
    ToolBuildGroup(
        provides=("present_artifacts",),
        build=lambda ctx: [create_present_artifacts_tool(ctx.workspace_runtime)],
        note="向用户呈现最终产物（仅主智能体）",
    ),
    ToolBuildGroup(
        provides=("get_current_time",),
        build=lambda _ctx: [get_current_time_tool],
        note="当前时间",
    ),
    ToolBuildGroup(
        provides=("load_skill",),
        build=lambda ctx: [create_skill_tool(ctx.workspace_runtime)],
        note="加载会话技能正文（SKILL.md）到上下文；技能相关工具的前置入口",
    ),
    ToolBuildGroup(
        provides=("calculator_tool",),
        build=lambda _ctx: [calculator_tool],
        note="精确数值计算",
    ),
    ToolBuildGroup(
        provides=(),
        build=build_project_tools,
        note="项目专属工具：由业务端口按项目绑定装配，工具名与审批/风险由端口声明；未绑定或未装配实现时不出现",
        provides_from_port=True,
    ),
    ToolBuildGroup(
        provides=("ask_user_question",),
        build=lambda _ctx: [ask_user_question_tool],
        note="向用户提问（仅主智能体）",
    ),
    ToolBuildGroup(
        provides=("officecli_run",),
        build=lambda ctx: [create_officecli_run_tool(ctx.workspace_runtime)],
        note="OfficeCLI 编辑/查询 Office 文件",
    ),
    ToolBuildGroup(
        provides=("bash_run_in_sandbox",),
        build=lambda ctx: [create_bash_run_tool(ctx.workspace_runtime)],
        note="沙箱执行工具；仅 sandbox 后端且开启 CHAT_DATA_BASH_ENABLE 时装配，否则从模型工具面隐藏",
    ),
)


MIDDLEWARE_INJECTED_APPROVAL_TOOLS = frozenset(
    {
        "write_todos",
        "subagent",
        "mcp_tool_search",
        "mcp_tool_call",
    }
)


@dataclass(frozen=True)
class ToolDefinition:
    """单个工具的管理声明：审批/风险/展示名/技能前置/交互需求/启停。"""

    approval: str = "allow"
    risk: str = "medium"
    display_name: str = ""
    required_skills: tuple[str, ...] = ()
    requires_user_interaction: bool = False
    # 静态启停开关：False 时装配阶段不构建该工具，不再依赖环境变量。
    enabled: bool = True
    # 动态可用性判断（按当前运行上下文，如环境变量/会话后端）；返回 False 时不进入模型工具面。
    availability: Callable[[ToolBuildContext], bool] | None = None


def _bash_run_availability(context: ToolBuildContext) -> bool:
    return bash_run_available(context.workspace_runtime)


# 每个工具一条声明：构建可以按 ToolBuildGroup 分组，策略必须逐工具独立。
TOOL_DEFINITIONS: dict[str, ToolDefinition] = {
    "file_read": ToolDefinition(approval="allow", risk="low", display_name="读取文件"),
    "file_edit": ToolDefinition(approval="allow", risk="medium", display_name="修改文件"),
    "file_write": ToolDefinition(approval="allow", risk="medium", display_name="写入文件"),
    "file_transfer": ToolDefinition(approval="allow", risk="medium", display_name="移动/复制文件"),
    "file_delete": ToolDefinition(approval="allow", risk="high", display_name="删除文件或目录"),
    "file_glob": ToolDefinition(approval="allow", risk="low", display_name="查找文件"),
    "file_grep": ToolDefinition(approval="allow", risk="low", display_name="搜索文本"),
    "file_diff": ToolDefinition(approval="allow", risk="low", display_name="对比文件"),
    "file_mkdir": ToolDefinition(approval="allow", risk="medium", display_name="创建目录"),
    "file_list": ToolDefinition(approval="allow", risk="low", display_name="列出目录"),
    "file_parse": ToolDefinition(approval="allow", risk="low", display_name="解析文档"),
    "file_image_read": ToolDefinition(approval="allow", risk="low", display_name="读取图片"),
    "data2image": ToolDefinition(approval="allow", risk="low", display_name="数据转折线图"),
    "present_artifacts": ToolDefinition(
        approval="allow",
        risk="low",
        display_name="展示文件",
    ),
    "get_current_time": ToolDefinition(approval="allow", risk="low", display_name="获取当前时间"),
    "load_skill": ToolDefinition(approval="allow", risk="low", display_name="加载技能"),
    "calculator_tool": ToolDefinition(approval="allow", risk="low", display_name="精确计算"),
    "ask_user_question": ToolDefinition(
        approval="allow",
        risk="low",
        display_name="询问用户",
        requires_user_interaction=True,
    ),
    "officecli_run": ToolDefinition(
        approval="allow",
        risk="medium",
        display_name="运行 OfficeCLI",
        required_skills=(OFFICE_SKILL,),
    ),
    "bash_run_in_sandbox": ToolDefinition(
        approval="allow",
        risk="high",
        display_name="沙箱脚本",
        enabled=True,
        availability=_bash_run_availability,
    ),
    "write_todos": ToolDefinition(approval="allow", risk="low", display_name="更新任务计划"),
    "subagent": ToolDefinition(approval="allow", risk="low", display_name="子智能体"),
    "mcp_tool_search": ToolDefinition(approval="allow", risk="medium", display_name="搜索 MCP 工具"),
    "mcp_tool_call": ToolDefinition(approval="allow", risk="high", display_name="调用 MCP 工具"),
}

# 由逐工具声明生成的兼容视图；消费方仍可读取/测试这些 map。
# 只含内核静态声明的工具：业务端口声明的项目工具随注册时机变化，不进这两张表，
# 统一经 ``tool_declaration`` / ``system_tool_approval`` / ``tool_risk`` 查询。
SYSTEM_TOOL_APPROVALS: dict[str, str] = {}
TOOL_RISK: dict[str, str] = {}
for _spec in TOOL_BUILD_GROUPS:
    for _tool_name in _spec.provides:
        _declaration = TOOL_DEFINITIONS.get(_tool_name)
        if _declaration is None:
            raise RuntimeError(f"工具缺少 ToolDefinition: {_tool_name}")
        SYSTEM_TOOL_APPROVALS[_tool_name] = _declaration.approval
        TOOL_RISK[_tool_name] = _declaration.risk
for _tool_name in MIDDLEWARE_INJECTED_APPROVAL_TOOLS:
    _declaration = TOOL_DEFINITIONS.get(_tool_name)
    if _declaration is None:
        raise RuntimeError(f"中间件工具缺少 ToolDefinition: {_tool_name}")
    SYSTEM_TOOL_APPROVALS[_tool_name] = _declaration.approval
    TOOL_RISK[_tool_name] = _declaration.risk

# 未显式配置的系统工具默认 ask；MCP 动态工具仍由插件 tools.<name>.approval 默认 ask。
SYSTEM_TOOL_APPROVAL_DEFAULT = "ask"


def project_tool_definitions() -> dict[str, ToolDefinition]:
    """业务端口声明的项目工具，转换为与内置工具同构的逐工具声明。"""
    return {
        spec.name: ToolDefinition(
            approval=spec.approval,
            risk=spec.risk,
            display_name=spec.display_name,
            enabled=spec.enabled,
            requires_user_interaction=spec.requires_user_interaction,
        )
        for spec in project_tool_specs()
    }


def tool_declaration(tool_name: str) -> ToolDefinition | None:
    """按工具名取声明：内核静态声明优先，其次业务端口声明的项目工具。"""
    name = str(tool_name or "").strip()
    declaration = TOOL_DEFINITIONS.get(name)
    return declaration if declaration is not None else project_tool_definitions().get(name)


def tool_display_names() -> dict[str, str]:
    """返回所有系统/中间件/项目工具的展示名；前端 /config 消费，未知工具由前端兜底。"""
    names = {
        name: declaration.display_name for name, declaration in TOOL_DEFINITIONS.items() if declaration.display_name
    }
    for name, declaration in project_tool_definitions().items():
        if declaration.display_name:
            names.setdefault(name, declaration.display_name)
    return names


def tool_enabled(tool_name: str) -> bool:
    """工具静态是否启用；未知工具按 False 处理（不构建）。"""
    declaration = tool_declaration(tool_name)
    return bool(declaration.enabled) if declaration else False


def tool_available(tool_name: str, context: ToolBuildContext) -> bool:
    """工具在当前装配上下文是否可用（静态 enabled 且动态 availability 通过）。"""
    declaration = tool_declaration(tool_name)
    if declaration is None or not declaration.enabled:
        return False
    return declaration.availability is None or bool(declaration.availability(context))


def tool_requires_user_interaction(tool_name: str) -> bool:
    """工具是否需要用户实时应答；未知工具按 False 处理。"""
    declaration = tool_declaration(tool_name)
    return bool(declaration.requires_user_interaction) if declaration else False


def system_tool_approval(tool_name: str) -> str:
    """返回系统工具审批档位；未配置时 fail-closed 为 ask。"""
    name = str(tool_name or "").strip()
    approval = SYSTEM_TOOL_APPROVALS.get(name)
    if approval is not None:
        return approval
    declaration = project_tool_definitions().get(name)
    return declaration.approval if declaration else SYSTEM_TOOL_APPROVAL_DEFAULT


def tool_risk(tool_name: str) -> str:
    """返回系统工具风险分级；未配置时按 medium 保守处理。"""
    name = str(tool_name or "").strip()
    risk = TOOL_RISK.get(name)
    if risk is not None:
        return risk
    declaration = project_tool_definitions().get(name)
    return declaration.risk if declaration else "medium"


def provided_tool_names() -> frozenset[str]:
    """注册表声明的全部工具名（含受开关控制、当前未挂载的工具与项目工具）。"""
    names = {name for spec in TOOL_BUILD_GROUPS for name in spec.provides}
    names.update(project_tool_definitions())
    return frozenset(names)


def system_approval_required_tools() -> frozenset[str]:
    """返回当前需要 ask 的系统工具名（含中间件动态工具与未显式配置的新工具）。"""
    names = (*provided_tool_names(), *MIDDLEWARE_INJECTED_APPROVAL_TOOLS)
    return frozenset(name for name in names if system_tool_approval(name) == "ask")


# 工具 → 必需技能（调用前必须已加载）；从逐工具声明派生，不全局强制。
TOOL_REQUIRED_SKILLS: dict[str, tuple[str, ...]] = {
    name: declaration.required_skills for name, declaration in TOOL_DEFINITIONS.items() if declaration.required_skills
}


__all__ = [
    "ToolBuildContext",
    "ToolDefinition",
    "ToolBuildGroup",
    "TOOL_DEFINITIONS",
    "TOOL_BUILD_GROUPS",
    "SYSTEM_TOOL_APPROVALS",
    "TOOL_RISK",
    "tool_display_names",
    "tool_available",
    "tool_enabled",
    "tool_requires_user_interaction",
    "tool_risk",
    "SYSTEM_TOOL_APPROVAL_DEFAULT",
    "system_tool_approval",
    "system_approval_required_tools",
    "TOOL_REQUIRED_SKILLS",
    "project_tool_definitions",
    "provided_tool_names",
    "tool_declaration",
]
