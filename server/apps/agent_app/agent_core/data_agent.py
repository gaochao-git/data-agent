"""智能体构建与工具装配的通用内核。

装配以 ``AgentAssemblySpec`` 声明式规格驱动：内置工具按 ``tools/registry.py``
注册表装配后按规格做工具名级筛选，system prompt 与 LangGraph agent 名由规格
提供。内核默认规格（``build_default_agent_spec``）只接收智能体标识，业务层
不参与工具、prompt 与中间件决策。
"""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from apps.agent_app.agent_core.contracts.project_context import ProjectRuntimeContext
from apps.agent_app.agent_core.memory_runtime import schedule_memory_extraction_now
from utils.logger import get_logger
from utils.model_runtime import create_llm, get_default_model, get_model_config

from .agent_runtime import (
    build_standard_agent_middleware,
    create_streaming_chat_model,
)
from .agent_state import ChatDataAgentState, ChatDataRunContext
from .approval_policy import ask_tool_names, resolve_approval_policies
from .context.context_budget import count_tools_tokens
from .context.runtime import ContextRuntime
from .contracts.business_context import BusinessContext
from .contracts.mcp_tools import is_mcp_entity_tool
from .mcp.access import MCPAccessView
from .middleware.after_model_history import create_after_model_history_middleware
from .middleware.context_compression import create_context_compression_middleware
from .middleware.context_usage import create_request_context_usage_middleware
from .middleware.image_injection import create_image_injection_middleware
from .middleware.mcp_tool_load import MCPToolLoadMiddleware, mcp_entity_tool_names, model_visible_tools
from .middleware.steering import create_steering_middleware
from .middleware.subagents import SubagentMiddleware, SubagentSpec
from .middleware.tool_approval import create_tool_approval_middleware
from .middleware.tool_call_history_repair import create_tool_call_history_repair_middleware
from .middleware.tool_execution_fence import create_tool_execution_fence_middleware
from .middleware.tool_result import create_tool_result_middleware
from .prompts.agent_prompt import (
    EXPLORE_SUBAGENT_PROMPT,
    GENERAL_SUBAGENT_PROMPT,
    build_unified_system_prompt,
)
from .runtime_options import AgentRuntimeOptions, get_chat_data_default_runtime_options
from .tools.catalog import build_tool_catalog
from .tools.registry import (
    TOOL_BUILD_GROUPS,
    ToolBuildContext,
    ToolBuildGroup,
    tool_available,
    tool_declaration,
    tool_requires_user_interaction,
)
from .workspace.runtime import ConversationWorkspaceRuntime, ensure_conversation_workspace

if TYPE_CHECKING:
    from .mcp.catalog import MCPToolLoadService

logger = get_logger(__name__)


@dataclass(frozen=True)
class AgentRunControls:
    """一次 agent run 的控制面对象。

    工具租约围栏（tool_execution_fence）与 steering 注入总是成组出现：
    五个字段全部非空才启用，缺任何一个都视为本次运行不支持中断续跑，
    静默降级为无围栏、无 steering 的普通运行。

    ``disable_user_interaction``：无人值守时不装配审批中间件；系统工具
    ``system_tool_approval=ask``（内置声明或业务端口声明）与 MCP
    ``tools.<name>.approval=ask`` 工具在装配层 fail-closed 剔除，不向模型暴露。
    """

    run_id: str | None = None
    owner_token: str | None = None
    inbox_service: Any = None
    admit_inbox_messages: Any = None
    steering_tracker: Any = None
    disable_user_interaction: bool = False

    def is_complete(self) -> bool:
        return bool(
            self.run_id
            and self.owner_token
            and self.inbox_service is not None
            and self.admit_inbox_messages is not None
            and self.steering_tracker is not None
        )


@dataclass(frozen=True)
class IdentityContext:
    """谁在问——来自认证层，一次登录内不变。"""

    user_id: str | None = None
    operator_name: str | None = None


@dataclass(frozen=True)
class ModelInvocationConfig:
    """模型怎么调——与业务无关的 LLM 调用参数。"""

    system_prompt: str | None = None
    model_id: str | None = None
    enable_thinking: bool | None = None
    thinking_effort: str | None = None
    # 会话技能清单（<available_skills> XML，agent_stream 每轮构建）。
    # 归「模型怎么调」组：目录本是系统提示的一部分，子智能体与主智能体一致继承。
    available_skills_xml: str | None = None
    # 与 available_skills_xml 同源的技能名列表；历史恢复/门禁优先消费此结构化值。
    available_skill_names: frozenset[str] | None = None
    # 会话记忆内容段（conversation_memory_service.render_session_memory_block 产物）。
    # 主图 system prompt 由 agent_stream 预先拼好（本字段已并入其中），此处仅供
    # 子图 spec 注入只读记忆段；空串时子图不注入。
    memory_block: str = ""


@dataclass(frozen=True)
class AgentAssemblySpec:
    """一个可装配 Agent 的声明式规格：工具选择 + prompt + 运行选项边界。

    - ``tool_includes`` / ``tool_excludes``：对 ``tools/registry.py`` 内置注册表
      的工具名级筛选；``tool_includes=None`` 表示全部内置工具，``tool_excludes``
      优先级更高。explore 子智能体只继承只读内置工具；general 默认继承内置与
      MCP 工具（含按需加载网关，统一走 load → call）。
    - ``enable_mcp_tools``：是否在装配时枚举 MCP/插件声明的动态工具
      （见 ``agent/mcp/manager.py``）；未配置任何 MCP server 时为空、零开销。
    - ``mcp_server_ids``：MCP server 白名单（``None`` 表示全部允许）；在
      插件人员授权之后按 server_id 精确过滤，白名单外的 server 不暴露。
    - MCP 工具固定按需加载：目标工具全部隐藏，模型统一先 ``mcp_tool_load``、
      再通过 ``mcp_tool_call`` 代理执行。
    - ``build_system_prompt``：``(runtime_options, workspace_root, memory_block="") -> prompt``，
      每次装配都会调用，prompt 必须由规格自身决定。
    """

    agent_id: str
    agent_name: str
    build_system_prompt: Callable[..., str]
    tool_includes: frozenset[str] | None = None
    tool_excludes: frozenset[str] = frozenset()
    enable_mcp_tools: bool = True
    mcp_server_ids: frozenset[str] | None = None


def validate_agent_assembly_spec(spec: AgentAssemblySpec) -> None:
    """规格声明的工具名必须都已登记注册表，include/exclude 不得冲突，MCP 选项合法。"""
    from .tools.registry import provided_tool_names

    registered = provided_tool_names()
    unknown_includes = set(spec.tool_includes or ()) - registered
    if unknown_includes:
        raise ValueError(
            f"Agent 装配规格 {spec.agent_id} 的 tool_includes 引用了未注册工具: {sorted(unknown_includes)}"
        )
    unknown_excludes = set(spec.tool_excludes) - registered
    if unknown_excludes:
        raise ValueError(
            f"Agent 装配规格 {spec.agent_id} 的 tool_excludes 引用了未注册工具: {sorted(unknown_excludes)}"
        )
    if spec.tool_includes is not None:
        conflict = spec.tool_includes & spec.tool_excludes
        if conflict:
            raise ValueError(f"Agent 装配规格 {spec.agent_id} 的工具同时出现在 includes/excludes: {sorted(conflict)}")
    invalid_server_ids = {server_id for server_id in (spec.mcp_server_ids or ()) if not str(server_id or "").strip()}
    if invalid_server_ids:
        raise ValueError(f"Agent 装配规格 {spec.agent_id} 的 mcp_server_ids 含空项: {sorted(invalid_server_ids)}")


def _filter_tools_by_spec(tools: list, spec: AgentAssemblySpec) -> list:
    """按规格对内置工具做工具名级筛选；excludes 优先于 includes。"""
    return [
        tool
        for tool in tools
        if str(getattr(tool, "name", "") or "") not in spec.tool_excludes
        and (spec.tool_includes is None or str(getattr(tool, "name", "") or "") in spec.tool_includes)
    ]


def _filter_tools_for_unattended(
    builtin_tools: list,
    mcp_tools: list,
    approval_policies: dict[str, str] | None = None,
) -> tuple[list, list, frozenset[str]]:
    """无人值守 fail-closed：按统一审批策略剔除 ask 工具。"""
    policies = approval_policies or resolve_approval_policies([*builtin_tools, *mcp_tools])
    ask_names = ask_tool_names(policies)
    excluded_mcp_names = frozenset(str(tool.name) for tool in mcp_tools if str(tool.name) in ask_names)
    kept_mcp = [tool for tool in mcp_tools if str(tool.name) not in excluded_mcp_names]
    kept_builtin = [tool for tool in builtin_tools if str(getattr(tool, "name", "") or "") not in ask_names]
    return kept_builtin, kept_mcp, excluded_mcp_names


def _build_tool_approval_middleware(
    run_controls: "AgentRunControls | None",
    tools: list | None = None,
    approval_policies: dict[str, str] | None = None,
) -> Any:
    """审批中间件：无人值守不装配；策略由统一解析入口传入。"""
    if run_controls is None or run_controls.disable_user_interaction:
        return None
    return create_tool_approval_middleware(
        tools,
        run_id=run_controls.run_id,
        approval_policies=approval_policies,
    )


def assemble_tools(
    runtime_options: AgentRuntimeOptions,
    workspace_runtime: ConversationWorkspaceRuntime,
    *,
    identity_context: IdentityContext | None = None,
    business_context: BusinessContext | None = None,
    model_invocation: ModelInvocationConfig | None = None,
    spec: AgentAssemblySpec | None = None,
    run_controls: "AgentRunControls | None" = None,
) -> list:
    """按 ``tools/registry.py`` 注册表装配工具集，只有 Bash 受运行选项控制。

    传入 ``spec`` 时在注册表装配结果上再按规格做工具名级筛选（内置工具）。
    ``run_controls.disable_user_interaction``（无人值守，定时轮派发）时跳过
    ``requires_user_interaction`` 的注册条目（ask_user_question）：模型看不到
    也执行不了，提问入口从装配层关闭。
    """
    context = ToolBuildContext(
        runtime_options=runtime_options,
        workspace_runtime=workspace_runtime,
        identity=identity_context or IdentityContext(),
        business=business_context or BusinessContext(),
        model_invocation=model_invocation or ModelInvocationConfig(),
    )
    skip_user_interaction = bool(run_controls and run_controls.disable_user_interaction)
    tools = _build_enabled_tools(context, skip_user_interaction=skip_user_interaction)
    if spec is not None:
        validate_agent_assembly_spec(spec)
        tools = _filter_tools_by_spec(tools, spec)
    return tools


def _group_unavailable(tool_spec: ToolBuildGroup, context: ToolBuildContext) -> bool:
    """当前上下文下整组都不可用；provides_from_port 的槽位不预判。"""
    return bool(tool_spec.provides) and all(not tool_available(name, context) for name in tool_spec.provides)


def _should_attach_tool(tool: Any, context: ToolBuildContext, *, skip_user_interaction: bool) -> bool:
    """单工具装配过滤；注册表缺失的工具留痕后跳过。"""
    name = str(getattr(tool, "name", "") or "")
    if skip_user_interaction and tool_requires_user_interaction(name):
        return False
    if tool_declaration(name) is None:
        # 构建了但注册表没有它（典型：项目端口漏写 tool_specs）→ 静默消失，必须留痕。
        logger.warning("工具已构建但未在注册表声明，跳过装配: %s", name)
        return False
    return tool_available(name, context)


def _build_enabled_tools(context: ToolBuildContext, *, skip_user_interaction: bool) -> list:
    """按构建组装配并按单工具定义过滤；禁用/当前不可用/交互工具不会进入模型工具面。"""
    tools: list = []
    for tool_spec in TOOL_BUILD_GROUPS:
        if _group_unavailable(tool_spec, context):
            continue
        for tool in tool_spec.build(context):
            if _should_attach_tool(tool, context, skip_user_interaction=skip_user_interaction):
                tools.append(tool)
    return tools


EXPLORE_SUBAGENT_NAME = "explore"
EXPLORE_SUBAGENT_DESCRIPTION = (
    "只读事实收集：跨多数据源/多表盘点与口径核对，只回传事实清单，不写文件、不下结论，不能调用 MCP 工具。"
)

GENERAL_SUBAGENT_NAME = "general"
GENERAL_SUBAGENT_DESCRIPTION = (
    "通用执行：读写文件、查数分析、用技能产出文档/报告，并回传结论与产出路径；"
    "继承主智能体工具，可调用已接入的 MCP 实体工具，适合需落盘或依赖 MCP 的任务。"
)

# explore 是只读子智能体，必须 fail-closed：白名单固定只读工具，新增工具不会
# 自动获得写权限。general 是通用执行体，默认继承主图可用工具（含 MCP 实体工具），
# 只显式剔除子图无法安全承载的工具，新增能力无需同步维护清单。
SUBAGENT_TOOL_ALLOWLISTS: dict[str, frozenset[str]] = {
    EXPLORE_SUBAGENT_NAME: frozenset(
        {
            "file_read",
            "file_glob",
            "file_grep",
            "file_diff",
            "file_list",
            "file_parse",
            "file_image_read",
            "get_current_time",
            "load_skill",
            "calculator_tool",
        }
    ),
}
SUBAGENT_TOOL_DENYLISTS: dict[str, frozenset[str]] = {
    GENERAL_SUBAGENT_NAME: frozenset(
        {
            # 子图不支持人工中断：询问/审批类工具必须剔除，避免委派绕过审批。
            "ask_user_question",
            # 产物展示与任务计划由主智能体负责，子智能体只回传结论与路径。
            "present_artifacts",
            "write_todos",
            # 禁止嵌套派发子智能体。
            "subagent",
        }
    ),
}


def _select_subagent_tools(
    tools: list,
    *,
    allowed: frozenset[str] | None,
    denied: frozenset[str] = frozenset(),
    approval_excluded: frozenset[str] = frozenset(),
) -> list:
    """按白名单或剔除集选择子智能体工具。

    ``allowed`` 为 None 表示默认继承全部可用工具，再用 ``denied`` 显式剔除；
    ``approval_excluded`` 始终生效（ask 档工具在子图不可交互）。
    """
    selected: list = []
    for tool in tools:
        name = str(getattr(tool, "name", "") or "")
        if not name or name in denied or name in approval_excluded:
            continue
        if allowed is not None and name not in allowed:
            continue
        selected.append(tool)
    return selected


def _subagent_approval_exclusions(approval_policies: dict[str, str] | None = None) -> frozenset[str]:
    """子智能体不挂 ask 工具：子图不支持人工中断，避免委派绕过审批。"""
    return ask_tool_names(approval_policies or resolve_approval_policies([]))


def _attach_general_mcp_gateway(
    tools: list,
    *,
    allowed_mcp_tools: list,
    all_mcp_tools: list,
    mcp_load_service: "MCPToolLoadService | None",
) -> list:
    """为 general 构造按审批边界裁剪后的 MCP 按需加载网关。

    不能复用主图的 ``mcp_tool_call`` 闭包：它持有完整 MCP 工具表，会把子图已剔除的
    ``ask`` 档实体工具重新暴露给没有审批中间件的前台子图。
    """
    from .mcp.catalog import (
        MCP_TOOL_CALL_TOOL_NAME,
        MCP_TOOL_LOAD_TOOL_NAME,
        create_mcp_control_tools,
    )

    gateway_names = {MCP_TOOL_LOAD_TOOL_NAME, MCP_TOOL_CALL_TOOL_NAME}
    direct_tools = [tool for tool in tools if str(getattr(tool, "name", "") or "") not in gateway_names]
    if mcp_load_service is None or not allowed_mcp_tools:
        return direct_tools
    allowed_names = {str(getattr(tool, "name", "") or "") for tool in allowed_mcp_tools}
    blocked_names = frozenset(
        str(getattr(tool, "name", "") or "")
        for tool in all_mcp_tools
        if str(getattr(tool, "name", "") or "") not in allowed_names
    )
    direct_tools.extend(
        create_mcp_control_tools(
            tools_by_name={str(getattr(tool, "name", "") or ""): tool for tool in allowed_mcp_tools},
            load_service=mcp_load_service,
            excluded_names=blocked_names,
        )
    )
    return direct_tools


def build_subagent_middleware(
    runtime_options: AgentRuntimeOptions,
    tools: list,
    *,
    model: BaseChatModel,
    model_id: str | None = None,
    run_controls: "AgentRunControls | None" = None,
    available_skills_xml: str | None = None,
    available_skill_names: Iterable[str] | None = None,
    memory_block: str | None = None,
    approval_policies: dict[str, str] | None = None,
    mcp_load_service: "MCPToolLoadService | None" = None,
    mcp_tools: list | None = None,
) -> SubagentMiddleware | None:
    """按运行选项构建子智能体中间件；没有任何子智能体启用时返回 None。

    子智能体使用与主智能体相同的模型，运行在隔离上下文中：explore 按只读白名单
    fail-closed；general 默认继承主图可用工具（含 MCP 按需加载网关与实体工具），仅按
    ``SUBAGENT_TOOL_DENYLISTS`` 剔除不可安全承载的工具。MCP 按需加载模式下 general
    子图同样挂 MCP 加载中间件：目标实体工具不直接暴露，模型须先
    ``mcp_tool_load`` 再通过 ``mcp_tool_call`` 代理调用。
    ``model_id`` 与主图同源传入：子图据此取同一 ContextBudget 的压缩触发阈值，
    保证压缩与用量展示口径和主图一致。
    ``available_skills_xml`` 与主智能体同一会话技能清单（一致继承）：子图
    system prompt 由此注入目录段，正文仍按需 file_read；未传或为空则不注入。
    ``memory_block`` 与主智能体同一份会话记忆条目（一致继承）：子图 system
    prompt 由此注入只读记忆段；未传或为空则不注入。
    """
    approval_excluded = _subagent_approval_exclusions(approval_policies)
    structured_skill_names = frozenset(available_skill_names) if available_skill_names is not None else None
    specs: list[SubagentSpec] = []
    if runtime_options.explore_subagent_enabled:
        specs.append(
            SubagentSpec(
                name=EXPLORE_SUBAGENT_NAME,
                description=EXPLORE_SUBAGENT_DESCRIPTION,
                system_prompt=EXPLORE_SUBAGENT_PROMPT,
                tools=_select_subagent_tools(
                    tools,
                    allowed=SUBAGENT_TOOL_ALLOWLISTS[EXPLORE_SUBAGENT_NAME],
                    approval_excluded=approval_excluded,
                ),
                model=model,
                model_id=model_id,
                available_skills_xml=available_skills_xml or "",
                available_skill_names=structured_skill_names,
                memory_block=memory_block or "",
            )
        )
    if runtime_options.general_subagent_enabled:
        general_tools = _select_subagent_tools(
            tools,
            allowed=None,
            denied=SUBAGENT_TOOL_DENYLISTS[GENERAL_SUBAGENT_NAME],
            approval_excluded=approval_excluded,
        )
        all_mcp_tools = list(mcp_tools or [])
        general_tool_names = {str(getattr(tool, "name", "") or "") for tool in general_tools}
        allowed_mcp_tools = [
            tool for tool in all_mcp_tools if str(getattr(tool, "name", "") or "") in general_tool_names
        ]
        general_tools = _attach_general_mcp_gateway(
            general_tools,
            allowed_mcp_tools=allowed_mcp_tools,
            all_mcp_tools=all_mcp_tools,
            mcp_load_service=mcp_load_service,
        )
        mcp_load_active = bool(allowed_mcp_tools)
        general_mcp_access = MCPAccessView.from_tools(general_tools) if mcp_load_active else None
        general_prompt = GENERAL_SUBAGENT_PROMPT
        if mcp_load_active:
            general_prompt = _system_prompt_with_mcp_tools(
                general_prompt,
                load_active=True,
                mcp_tools=allowed_mcp_tools,
            )
        specs.append(
            SubagentSpec(
                name=GENERAL_SUBAGENT_NAME,
                description=GENERAL_SUBAGENT_DESCRIPTION,
                system_prompt=general_prompt,
                tools=general_tools,
                model=model,
                model_id=model_id,
                available_skills_xml=available_skills_xml or "",
                available_skill_names=structured_skill_names,
                memory_block=memory_block or "",
                mcp_load_active=mcp_load_active,
                mcp_access=general_mcp_access,
            )
        )
    if not specs:
        return None
    return SubagentMiddleware(specs, run_controls=run_controls)


def build_default_agent_spec(agent_id: str, agent_name: str = "") -> AgentAssemblySpec:
    """按内核默认规格装配：调用方只给标识，不参与工具/prompt/中间件决策。"""
    return AgentAssemblySpec(
        agent_id=agent_id,
        agent_name=agent_name or agent_id,
        build_system_prompt=build_unified_system_prompt,
    )


def _system_prompt_with_mcp_tools(
    system_prompt: str,
    *,
    load_active: bool,
    mcp_tools: list,
) -> str:
    """按需加载模式下把 MCP 能力摘要追加到系统提示；独立函数控制装配函数复杂度。"""
    if not load_active:
        return system_prompt
    reminder = _mcp_tool_reminder(mcp_tools)
    return f"{system_prompt.rstrip()}\n\n{reminder}" if reminder else system_prompt


def _mcp_tool_reminder(mcp_tools: list) -> str:
    """按需加载模式下把全部 MCP 工具 canonical 名注入 system prompt；不列 schema。"""
    names = sorted({str(getattr(tool, "name", "") or "") for tool in mcp_tools})
    names = [name for name in names if name]
    if not names:
        return ""
    listed = "\n".join(f"- {name}" for name in names)
    return (
        "<system-reminder>\n"
        "以下 MCP 工具可用（schema 未加载）：先 mcp_tool_load 取 input_schema，"
        "再通过 mcp_tool_call({name,input}) 调用，不要直接调用目标工具名。\n"
        f"{listed}\n"
        "</system-reminder>"
    )


def _project_mcp_server_ids(
    project: ProjectRuntimeContext | None,
    *,
    username: str,
    spec_server_ids: frozenset[str] | None,
) -> frozenset[str] | None:
    """按项目插件绑定收敛 MCP server 白名单；空绑定表示项目不开放 MCP。"""
    if project is None:
        # 普通对话没有项目插件边界：未显式声明系统 MCP 时不枚举用户全部插件。
        return frozenset() if spec_server_ids is None else spec_server_ids
    from .contracts.mcp_server_source import get_mcp_server_source

    source = get_mcp_server_source()
    if source is None:
        raise RuntimeError("MCP server source 尚未装配")
    entries = source.enabled_plugin_mcp_servers(username=username, plugin_names=project.plugin_names)
    project_server_ids = frozenset(
        str(entry.get("id") or entry.get("server_id") or "").strip()
        for entry in entries
        if str(entry.get("id") or entry.get("server_id") or "").strip()
    )
    if spec_server_ids is None:
        return project_server_ids
    return spec_server_ids & project_server_ids


def _load_spec_mcp_tools(
    spec: AgentAssemblySpec,
    *,
    username: str = "",
    user_id: str = "",
    server_ids: frozenset[str] | None = None,
    conversation_id: str | None = None,
    query_text: str | None = None,
    project_id: str | None = None,
) -> list:
    """装配规格允许时枚举 MCP/插件工具；单个 MCP 失败只降级为无该 server 工具。"""
    if not spec.enable_mcp_tools:
        return []

    effective_server_ids = spec.mcp_server_ids if server_ids is None else server_ids
    try:
        from .mcp.catalog import warn_long_mcp_descriptions
        from .mcp.manager import load_mcp_tools

        tools = list(
            load_mcp_tools(
                server_ids=effective_server_ids,
                username=username,
                user_id=user_id,
                conversation_id=conversation_id,
                query_text=query_text,
                project_id=project_id,
            )
        )
        warn_long_mcp_descriptions(tools)
        return tools

    except Exception as err:
        logger.warning("[data_agent] MCP 工具加载失败，跳过 MCP 能力并继续基础问答: %s", err)
        return []


def _resolve_mcp_tool_load_service(
    tool_tokens: int,
    *,
    username: str = "",
    user_id: str = "",
    project_id: str = "",
    conversation_id: str = "",
    server_ids: frozenset[str] | None = None,
    excluded_names: frozenset[str] = frozenset(),
) -> "MCPToolLoadService | None":
    """MCP 工具固定按需加载：存在动态工具时启用，否则返回 ``None``。"""
    if not tool_tokens:
        return None
    from .mcp.catalog import MCPToolLoadService
    from .mcp.manager import get_mcp_tool_manager

    logger.info(
        "[data_agent] 启用 MCP 工具按需加载模式: tool_tokens=%d",
        tool_tokens,
    )
    return MCPToolLoadService(
        get_mcp_tool_manager(),
        username=username,
        user_id=user_id,
        project_id=project_id,
        conversation_id=conversation_id,
        server_ids=server_ids,
        excluded_names=excluded_names,
    )


def _build_memory_compression_hook(
    conversation_id: str | None,
    *,
    workspace_root: str,
    user_id: str | None,
    username: str | None,
    model_id: str | None,
) -> Callable[[list[Any]], None] | None:
    """构造压缩丢弃消息时的会话记忆立即抽取回调；无会话标识时返回 None。

    仅闭包绑定定位记忆文件所需的最小上下文，调度侧的开关与空快照守卫在
    ``schedule_memory_extraction_now`` 内统一执行。
    """
    normalized_conversation_id = str(conversation_id or "").strip()
    if not normalized_conversation_id:
        return None

    def _on_dropped_messages(dropped: list[Any]) -> None:
        schedule_memory_extraction_now(
            conversation_id=normalized_conversation_id,
            workspace_root=workspace_root,
            model_id=model_id,
            messages=dropped,
        )

    return _on_dropped_messages


def _normalize_model_id(model_id: str | None) -> str | None:
    """历史会话可能携带已删除/停用的 model_id：降级到当前默认模型，避免整轮对话报错。

    注册表是动态数据（管理页随时增删改），请求里的 model_id 只是当时的快照；
    未命中时 fail-fast 会把整轮对话卡死在「模型不存在」，降级为默认模型并告警
    是唯一可用的兜底。显式传 None（未选模型）不在此处理，由下游取默认。
    """
    if model_id is None:
        return None
    try:
        get_model_config(model_id)
        return model_id
    except ValueError:
        fallback = get_default_model()
        logger.warning("请求模型 %r 不在模型注册表中（已删除或停用），降级为默认模型 %r", model_id, fallback)
        return fallback


def _resolve_workspace_runtime(
    runtime: ConversationWorkspaceRuntime | None,
    options: AgentRuntimeOptions,
    user_id: str | None,
    username: str | None,
) -> ConversationWorkspaceRuntime:
    """未显式传入时构造历史回放工作区；独立函数控制装配函数复杂度。"""
    if runtime is not None:
        return runtime
    workspace_paths = ensure_conversation_workspace("_history_reader", user_id or "system")
    return ConversationWorkspaceRuntime(
        workspace_root=workspace_paths["root"],
        user_id=user_id or "system",
        backend=options.workspace_backend,
        username=str(username or "").strip(),
    )


def _with_mcp_control_tools(tools: list, mcp_tools: list, load_service: Any) -> list:
    """按需加载模式追加 load + proxy；独立函数控制装配函数复杂度。"""
    if load_service is None:
        return tools
    from .mcp.catalog import create_mcp_control_tools

    mcp_tools_by_name = {str(tool.name): tool for tool in mcp_tools}
    return [*tools, *create_mcp_control_tools(tools_by_name=mcp_tools_by_name, load_service=load_service)]


@dataclass(frozen=True)
class _AgentAssemblyInputs:
    """一次装配解析后的稳定输入，供各 builder 共享。"""

    spec: AgentAssemblySpec
    options: AgentRuntimeOptions
    identity: IdentityContext
    business: BusinessContext
    invocation: ModelInvocationConfig
    model_id: str | None
    runtime: ConversationWorkspaceRuntime
    checkpointer: BaseCheckpointSaver | None
    conversation_id: str | None
    run_controls: AgentRunControls | None
    persist_model_snapshot: Callable[[dict[str, Any]], Awaitable[None]] | None


@dataclass(frozen=True)
class _AssembledTools:
    """工具装配结果；builtin/mcp 保留原始集合，tools 为最终挂载集合。"""

    builtin_tools: list[Any]
    mcp_tools: list[Any]
    tools: list[Any]
    approval_policies: dict[str, Any]
    load_service: Any | None
    mcp_access: MCPAccessView | None = None


def _resolve_assembly_inputs(
    spec: AgentAssemblySpec,
    runtime_options: AgentRuntimeOptions | None,
    *,
    checkpointer: BaseCheckpointSaver | None,
    conversation_id: str | None,
    identity_context: IdentityContext | None,
    business_context: BusinessContext | None,
    model_invocation: ModelInvocationConfig | None,
    workspace_runtime: ConversationWorkspaceRuntime | None,
    run_controls: AgentRunControls | None,
    persist_model_snapshot: Callable[[dict[str, Any]], Awaitable[None]] | None,
) -> _AgentAssemblyInputs:
    options = runtime_options or get_chat_data_default_runtime_options()
    identity = identity_context or IdentityContext()
    business = business_context or BusinessContext()
    validate_agent_assembly_spec(spec)
    invocation = model_invocation or ModelInvocationConfig()
    model_id = _normalize_model_id(invocation.model_id)
    runtime = _resolve_workspace_runtime(
        workspace_runtime,
        options,
        identity.user_id,
        identity.operator_name,
    )
    return _AgentAssemblyInputs(
        spec=spec,
        options=options,
        identity=identity,
        business=business,
        invocation=invocation,
        model_id=model_id,
        runtime=runtime,
        checkpointer=checkpointer,
        conversation_id=conversation_id,
        run_controls=run_controls,
        persist_model_snapshot=persist_model_snapshot,
    )


def _validate_mcp_tool_origins(mcp_tools: list[Any]) -> None:
    """MCP 工具必须自带显式来源标记，避免漏标后绕过按需加载门禁。"""
    missing = [str(getattr(tool, "name", "") or "") for tool in mcp_tools if not is_mcp_entity_tool(tool)]
    if missing:
        raise RuntimeError(f"MCP 工具缺少 origin=mcp 标记: {missing}")


def _assemble_tools(inputs: _AgentAssemblyInputs) -> _AssembledTools:
    builtin_tools = assemble_tools(
        inputs.options,
        inputs.runtime,
        identity_context=inputs.identity,
        business_context=inputs.business,
        model_invocation=inputs.invocation,
        spec=inputs.spec,
        run_controls=inputs.run_controls,
    )
    username = str(inputs.identity.operator_name or "").strip()
    project = inputs.business.get("project")
    project = project if isinstance(project, ProjectRuntimeContext) else None
    mcp_server_ids = _project_mcp_server_ids(
        project,
        username=username,
        spec_server_ids=inputs.spec.mcp_server_ids,
    )
    mcp_tools = _load_spec_mcp_tools(
        inputs.spec,
        username=username,
        user_id=str(inputs.identity.user_id or "").strip(),
        server_ids=mcp_server_ids,
        conversation_id=inputs.conversation_id,
        query_text=str(inputs.business.get("query_text") or "").strip() or None,
        project_id=project.project_id if project is not None else None,
    )
    _validate_mcp_tool_origins(mcp_tools)
    approval_policies = resolve_approval_policies([*builtin_tools, *mcp_tools])
    excluded_mcp_names: frozenset[str] = frozenset()
    if inputs.run_controls is not None and inputs.run_controls.disable_user_interaction:
        # 无人值守不装配审批中间件：ask 工具无人应答会悬挂，在装配层剔除（模型不可见且不可加载），
        # fail-closed；allow 工具无需审批，可以继续使用。
        builtin_tools, mcp_tools, excluded_mcp_names = _filter_tools_for_unattended(
            builtin_tools, mcp_tools, approval_policies
        )
    tool_tokens = count_tools_tokens([*builtin_tools, *mcp_tools]) if mcp_tools else 0
    load_service = (
        _resolve_mcp_tool_load_service(
            tool_tokens,
            username=username,
            user_id=str(inputs.identity.user_id or "").strip(),
            project_id=project.project_id if project is not None else "",
            conversation_id=inputs.conversation_id or "",
            server_ids=mcp_server_ids,
            excluded_names=excluded_mcp_names,
        )
        if mcp_tools
        else None
    )
    tools = _with_mcp_control_tools([*builtin_tools, *mcp_tools], mcp_tools, load_service)
    mcp_access = MCPAccessView.from_tools(mcp_tools)
    logger.info(
        "[data_agent] 工具装配完成: agent=%s builtin=%d mcp=%d load_tool=%s total=%d tool_tokens=%d",
        inputs.spec.agent_id,
        len(builtin_tools),
        len(mcp_tools),
        load_service is not None,
        len(tools),
        tool_tokens,
    )
    return _AssembledTools(
        builtin_tools=builtin_tools,
        mcp_tools=mcp_tools,
        tools=tools,
        approval_policies=approval_policies,
        load_service=load_service,
        mcp_access=mcp_access,
    )


def _assemble_system_prompt(inputs: _AgentAssemblyInputs, assembled: _AssembledTools) -> str:
    prompt = inputs.invocation.system_prompt or inputs.spec.build_system_prompt(
        inputs.options,
        workspace_root=inputs.runtime.workspace_root,
        memory_block=inputs.invocation.memory_block,
    )
    prompt = _system_prompt_with_mcp_tools(
        prompt,
        load_active=assembled.load_service is not None,
        mcp_tools=assembled.mcp_tools,
    )
    if inputs.run_controls is not None and inputs.run_controls.disable_user_interaction:
        prompt += (
            "\n\n## 无人值守能力边界\n"
            "- 本次运行无人实时应答，需要人工审批的工具（例如 MCP 插件中 ask 档位的工具）不会挂载。\n"
            "- 不要尝试调用这些工具；如任务必须使用，请明确说明能力受限并给出替代方案。"
        )
    return prompt


def _assemble_context_runtime(
    inputs: _AgentAssemblyInputs,
    system_prompt: str,
    tools: list[Any],
) -> ContextRuntime:
    context_runtime = ContextRuntime.create(
        model_id=inputs.model_id,
        system_prompt=system_prompt,
        tools=tools,
    )
    context_runtime.request_budget.validate_static_input()
    return context_runtime


def _model_visible_assembled_tools(assembled: _AssembledTools) -> list[Any]:
    """返回按需加载下模型实际可见的主图工具，复用装配期视图。"""
    load_active = assembled.load_service is not None
    if not load_active:
        return list(assembled.tools)
    if assembled.mcp_access is not None:
        return assembled.mcp_access.visible_tools(assembled.tools)
    # 直接构造 _AssembledTools 的测试/旧调用方没有视图，按工具显式 origin 重新推导。
    return model_visible_tools(assembled.tools, load_active=True)


def _assemble_model(inputs: _AgentAssemblyInputs) -> BaseChatModel:
    return create_streaming_chat_model(
        model_id=inputs.model_id,
        enable_thinking=inputs.invocation.enable_thinking,
        thinking_effort=inputs.invocation.thinking_effort,
        stream_usage=True,
        llm_factory=create_llm,
    )


def _assemble_middleware(
    inputs: _AgentAssemblyInputs,
    assembled: _AssembledTools,
    system_prompt: str,
    context_runtime: ContextRuntime,
    model: BaseChatModel,
) -> list[Any]:
    subagent_middleware = build_subagent_middleware(
        inputs.options,
        assembled.tools,
        model=model,
        model_id=inputs.model_id,
        run_controls=inputs.run_controls,
        available_skills_xml=inputs.invocation.available_skills_xml,
        available_skill_names=inputs.invocation.available_skill_names,
        memory_block=inputs.invocation.memory_block,
        approval_policies=assembled.approval_policies,
        mcp_load_service=assembled.load_service,
        mcp_tools=assembled.mcp_tools,
    )
    context_usage_middleware = create_request_context_usage_middleware(
        inputs.model_id,
        tools=list(context_runtime.tools),
        context_runtime=context_runtime,
        state_schema=ChatDataAgentState,
    )
    context_compression_middleware = create_context_compression_middleware(
        system_prompt=system_prompt,
        tools=list(context_runtime.tools),
        model_id=inputs.model_id,
        context_runtime=context_runtime,
        state_schema=ChatDataAgentState,
        on_dropped_messages=_build_memory_compression_hook(
            inputs.conversation_id,
            workspace_root=inputs.runtime.workspace_root,
            user_id=inputs.identity.user_id,
            username=inputs.identity.operator_name,
            model_id=inputs.model_id,
        ),
    )
    tool_result_middleware = create_tool_result_middleware()
    image_injection_middleware = create_image_injection_middleware(
        inputs.model_id,
        state_schema=ChatDataAgentState,
    )
    tool_call_history_repair_middleware = create_tool_call_history_repair_middleware(
        state_schema=ChatDataAgentState,
    )
    steering_middleware = None
    tool_execution_fence_middleware = None
    run_controls = inputs.run_controls
    if run_controls is not None and run_controls.run_id and run_controls.owner_token and run_controls.is_complete():
        tool_execution_fence_middleware = create_tool_execution_fence_middleware(
            run_id=run_controls.run_id,
            owner_token=run_controls.owner_token,
            inbox_service=run_controls.inbox_service,
        )
        steering_middleware = create_steering_middleware(
            run_id=run_controls.run_id,
            owner_token=run_controls.owner_token,
            inbox_service=run_controls.inbox_service,
            admit_messages=run_controls.admit_inbox_messages,
            tracker=run_controls.steering_tracker,
            state_schema=ChatDataAgentState,
        )
    # 交互会话始终装配工具审批；无人值守不装配（ask 工具已 fail-closed 剔除）
    tool_approval_middleware = _build_tool_approval_middleware(
        run_controls,
        assembled.tools,
        assembled.approval_policies,
    )
    after_model_history_middleware = None
    if inputs.persist_model_snapshot is not None:
        after_model_history_middleware = create_after_model_history_middleware(
            inputs.persist_model_snapshot,
            state_schema=ChatDataAgentState,
        )
    return build_standard_agent_middleware(
        assembled.tools,
        tool_execution_fence_middleware=tool_execution_fence_middleware,
        tool_approval_middleware=tool_approval_middleware,
        image_injection_middleware=image_injection_middleware,
        mcp_tool_load_middleware=(
            MCPToolLoadMiddleware(
                load_active=True,
                access_view=assembled.mcp_access,
                allowed_names=(
                    assembled.mcp_access.entity_names
                    if assembled.mcp_access is not None
                    else mcp_entity_tool_names(assembled.mcp_tools)
                ),
            )
            if assembled.load_service is not None
            else None
        ),
        tool_call_history_repair_middleware=tool_call_history_repair_middleware,
        steering_middleware=steering_middleware,
        subagent_middleware=subagent_middleware,
        context_compression_middleware=context_compression_middleware,
        context_usage_middleware=context_usage_middleware,
        tool_result_middleware=tool_result_middleware,
        after_model_history_middleware=after_model_history_middleware,
        include_flags=frozenset({"response_timestamp", "tool_call_normalizer"}),
    )


def create_agent_from_spec(
    spec: AgentAssemblySpec,
    runtime_options: AgentRuntimeOptions | None = None,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
    conversation_id: str | None = None,
    identity_context: IdentityContext | None = None,
    business_context: BusinessContext | None = None,
    model_invocation: ModelInvocationConfig | None = None,
    workspace_runtime: ConversationWorkspaceRuntime | None = None,
    run_controls: AgentRunControls | None = None,
    persist_model_snapshot: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> CompiledStateGraph:
    """按声明式规格装配一个 LangGraph agent。

    参数按关注点分组：``identity_context``（谁在问）、``business_context``
    （业务域上下文，内核不解释其含义）、``model_invocation``（模型怎么调）、``run_controls``
    （run 怎么管）；新增参数必须先归入其中一组或说明为何单列。
    explore 只使用只读白名单；general 默认继承主图可用工具（含 MCP 实体工具），
    再由 ``SUBAGENT_TOOL_DENYLISTS`` 剔除不可安全承载的工具。

    ``conversation_id`` 单列：不参与 Agent 构建，仅供会话记忆压缩回调定位
    记忆文件（无会话标识的历史回放等调用方不传即关闭该回调）。
    """
    inputs = _resolve_assembly_inputs(
        spec,
        runtime_options,
        checkpointer=checkpointer,
        conversation_id=conversation_id,
        identity_context=identity_context,
        business_context=business_context,
        model_invocation=model_invocation,
        workspace_runtime=workspace_runtime,
        run_controls=run_controls,
        persist_model_snapshot=persist_model_snapshot,
    )
    assembled = _assemble_tools(inputs)
    system_prompt = _assemble_system_prompt(inputs, assembled)
    context_tools = _model_visible_assembled_tools(assembled)
    context_runtime = _assemble_context_runtime(inputs, system_prompt, context_tools)
    model = _assemble_model(inputs)
    middleware = _assemble_middleware(inputs, assembled, system_prompt, context_runtime, model)
    # 不传 name：LangChain 1.x 会把 name 写到每条 AIMessage 上，langchain-openai
    # 又原样序列化进 OpenAI 请求体；严格校验的兼容模板（如 sensenova/mlx）要求
    # assistant 的 name 等于其 tool call 名，多出的 agent 名会让工具调用后的续请求
    # 直接 400。我们不接 LangSmith，这个名字只剩副作用。
    return create_agent(
        model=model,
        tools=assembled.tools,
        system_prompt=system_prompt,
        middleware=middleware,
        state_schema=ChatDataAgentState,
        context_schema=ChatDataRunContext,
        checkpointer=inputs.checkpointer,
    )


def describe_agent_assembly(
    spec: AgentAssemblySpec,
    runtime_options: AgentRuntimeOptions | None = None,
    *,
    conversation_id: str | None = None,
    identity_context: IdentityContext | None = None,
    business_context: BusinessContext | None = None,
    model_invocation: ModelInvocationConfig | None = None,
    workspace_runtime: ConversationWorkspaceRuntime | None = None,
    run_controls: AgentRunControls | None = None,
    persist_model_snapshot: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """返回本次装配的可读快照，用于日志/测试排查，不创建 graph。

    工具枚举、prompt、ContextRuntime 和 middleware 都复用真实 builder；
    仅供诊断，不应在热路径每轮调用。
    """
    inputs = _resolve_assembly_inputs(
        spec,
        runtime_options,
        checkpointer=None,
        conversation_id=conversation_id,
        identity_context=identity_context,
        business_context=business_context,
        model_invocation=model_invocation,
        workspace_runtime=workspace_runtime,
        run_controls=run_controls,
        persist_model_snapshot=persist_model_snapshot,
    )
    assembled = _assemble_tools(inputs)
    system_prompt = _assemble_system_prompt(inputs, assembled)
    context_tools = _model_visible_assembled_tools(assembled)
    context_runtime = _assemble_context_runtime(inputs, system_prompt, context_tools)
    model = _assemble_model(inputs)
    middleware = _assemble_middleware(inputs, assembled, system_prompt, context_runtime, model)
    budget = context_runtime.budget
    return {
        "agent_id": spec.agent_id,
        "agent_name": spec.agent_name,
        "model_id": inputs.model_id,
        "builtin_tools": [tool.name for tool in assembled.builtin_tools],
        "mcp_tools": [tool.name for tool in assembled.mcp_tools],
        "tools": [tool.name for tool in assembled.tools],
        "tool_catalog": build_tool_catalog(assembled.tools).to_dicts(),
        "middleware": [getattr(item, "name", type(item).__name__) for item in middleware],
        "system_prompt_chars": len(system_prompt),
        "context": {
            "context_window": getattr(budget, "context_window", None),
            "compression_trigger_tokens": getattr(budget, "compression_trigger_tokens", None),
            "compression_target_tokens": getattr(budget, "compression_target_tokens", None),
            "hard_input_limit_tokens": getattr(budget, "hard_input_limit_tokens", None),
        },
        "unattended": bool(run_controls is not None and run_controls.disable_user_interaction),
    }


def create_default_agent(
    runtime_options: AgentRuntimeOptions | None = None,
    *,
    agent_id: str,
    agent_name: str = "",
    checkpointer: BaseCheckpointSaver | None = None,
    **kwargs: Any,
) -> CompiledStateGraph:
    """按内核默认规格装配 Agent；调用方只给标识，不参与装配决策。"""
    return create_agent_from_spec(
        build_default_agent_spec(agent_id, agent_name),
        runtime_options,
        checkpointer=checkpointer,
        **kwargs,
    )
