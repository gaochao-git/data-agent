"""``tools/registry.py`` 护栏：装配面必须与声明面一致。

新增/下线工具只改 ``registry.py``；本文件防止漂移——
漏装配、``provides`` 工具名写错、子智能体白名单引用了不存在的工具名，都在这里变红。
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")

from apps.agent_app.agent_core.contracts.business_context import BusinessContext  # noqa: E402
from apps.agent_app.agent_core.data_agent import (  # noqa: E402
    AgentRunControls,
    IdentityContext,
    assemble_tools,
)
from apps.agent_app.agent_core.runtime_options import AgentRuntimeOptions  # noqa: E402
from apps.agent_app.agent_core.tools.registry import (  # noqa: E402
    TOOL_BUILD_GROUPS,
    provided_tool_names,
)
from apps.agent_app.agent_service.workspace.conversation_workspace import (  # noqa: E402
    ConversationWorkspaceRuntime,
)

# 与 TOOL_BUILD_GROUPS 声明一一对应（bash_run_in_sandbox 仅 sandbox + 开关开启时动态装配）
EXPECTED_TOOLS = [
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
    "file_parse",
    "file_image_read",
    "data2image",
    "present_artifacts",
    "get_current_time",
    "load_skill",
    "calculator_tool",
    "ask_user_question",
    "officecli_run",
]


def _runtime(tmp_path, *, backend="local"):
    return ConversationWorkspaceRuntime(
        workspace_root=str(tmp_path),
        user_id="u1",
        backend=backend,
    ), AgentRuntimeOptions(workspace_backend=backend)


def _tool_names(tmp_path, *, run_controls=None, backend="local"):
    runtime, options = _runtime(tmp_path, backend=backend)
    return [
        tool.name
        for tool in assemble_tools(
            options,
            runtime,
            identity_context=IdentityContext(user_id="u1", operator_name="测试用户"),
            business_context=BusinessContext(values={"datasource_id": "ds_a"}),
            run_controls=run_controls,
        )
    ]


def test_assembled_tools_match_registry_order(tmp_path):
    assert _tool_names(tmp_path) == EXPECTED_TOOLS


def test_bash_run_in_sandbox_visibility_follows_env_and_backend(tmp_path, monkeypatch):
    """bash_run_in_sandbox 静态声明存在，但只在实际支持（sandbox + 总闸开启）时进入模型工具面。"""
    from apps.agent_app.agent_core.tools import bash_run as bash_run_module
    from apps.agent_app.agent_core.tools.registry import TOOL_DEFINITIONS

    assert TOOL_DEFINITIONS["bash_run_in_sandbox"].enabled is True

    # local 后端即使总闸开启也不可见
    monkeypatch.setattr(bash_run_module, "BASH_RUN_ENABLED", True)
    assert "bash_run_in_sandbox" not in _tool_names(tmp_path, backend="local")

    # sandbox 后端但总闸关闭也不可见
    monkeypatch.setattr(bash_run_module, "BASH_RUN_ENABLED", False)
    assert "bash_run_in_sandbox" not in _tool_names(tmp_path, backend="sandbox")

    # sandbox + 总闸开启才可见
    monkeypatch.setattr(bash_run_module, "BASH_RUN_ENABLED", True)
    assert "bash_run_in_sandbox" in _tool_names(tmp_path, backend="sandbox")


def test_subagent_tool_selection_is_explicit_and_registered():
    """explore 用只读白名单 fail-closed；general 默认继承并显式剔除不可承载工具。"""
    from apps.agent_app.agent_core.data_agent import (
        SUBAGENT_TOOL_ALLOWLISTS,
        SUBAGENT_TOOL_DENYLISTS,
    )
    from apps.agent_app.agent_core.tools.registry import MIDDLEWARE_INJECTED_APPROVAL_TOOLS

    registered = provided_tool_names() | set(MIDDLEWARE_INJECTED_APPROVAL_TOOLS)
    assert set(SUBAGENT_TOOL_ALLOWLISTS) == {"explore"}
    assert set(SUBAGENT_TOOL_DENYLISTS) == {"general"}
    for name, allowed in SUBAGENT_TOOL_ALLOWLISTS.items():
        unknown = allowed - registered
        assert not unknown, f"{name} 白名单引用了未注册工具: {sorted(unknown)}"
        assert "ask_user_question" not in allowed
        assert "present_artifacts" not in allowed
        assert "bash_run_in_sandbox" not in allowed
        # 子智能体不能再派子智能体：subagent 工具只能由主智能体持有。
        assert "subagent" not in allowed
    denied = SUBAGENT_TOOL_DENYLISTS["general"]
    unknown_denied = denied - registered
    assert not unknown_denied, f"general 剔除集引用了未注册工具: {sorted(unknown_denied)}"
    # 询问/审批、产物展示、任务计划、嵌套派发不能进入子图；
    # 新增工具默认继承，不在这张表里就自动可用。
    assert {
        "ask_user_question",
        "present_artifacts",
        "write_todos",
        "subagent",
    } <= denied
    # general 继承主图当前可用的工具；bash 是否在工具集里由主图装配决定。
    assert "bash_run_in_sandbox" not in denied
    # MCP 检索网关同样由主图装配决定；检索模式下 general 与主图统一走 search → call。
    assert "mcp_tool_search" not in denied
    assert "mcp_tool_call" not in denied


def test_built_tools_are_declared_in_provides(tmp_path):
    """实际装配出的工具必须全部登记在 provides：漏登记时白名单过滤会静默失效。"""
    missing = set(_tool_names(tmp_path)) - provided_tool_names()
    assert not missing, f"工具已装配但未登记 provides: {sorted(missing)}"


def test_registry_names_are_unique_and_non_empty():
    names = [name for spec in TOOL_BUILD_GROUPS for name in spec.provides]
    # 业务端口声明的槽位静态 provides 为空（工具名运行期才定），其余组必须显式声明。
    assert all(spec.provides or spec.provides_from_port for spec in TOOL_BUILD_GROUPS)
    assert len(names) == len(set(names)), "同一工具名被多个条目重复声明"


def test_user_interaction_tools_are_marked():
    """ask_user_question 必须登记 requires_user_interaction：无人值守装配
    （定时轮）据此剔除，标记丢失 = 定时轮提问悬挂回归。"""
    from apps.agent_app.agent_core.tools.registry import TOOL_DEFINITIONS

    assert TOOL_DEFINITIONS["ask_user_question"].requires_user_interaction, (
        "ask_user_question 丢失 requires_user_interaction 标记"
    )


def test_system_tools_use_same_ask_allow_map_as_mcp():
    """系统工具与 MCP 同一套 tool -> ask/allow 口径；当前统一为 allow。"""
    from apps.agent_app.agent_core.tools.registry import (
        MIDDLEWARE_INJECTED_APPROVAL_TOOLS,
        SYSTEM_TOOL_APPROVALS,
        system_tool_approval,
    )

    # 这两张 map 只装内核静态声明；业务端口声明的项目工具随注册时机变化，不进静态表。
    static_names = {name for spec in TOOL_BUILD_GROUPS for name in spec.provides}
    static_names |= set(MIDDLEWARE_INJECTED_APPROVAL_TOOLS)
    assert set(SYSTEM_TOOL_APPROVALS) == static_names
    assert set(SYSTEM_TOOL_APPROVALS.values()) == {"allow"}
    # write_todos / subagent 由中间件装配，不经过 TOOL_BUILD_GROUPS，但必须显式 allow 且进入铺底表
    assert {"write_todos", "subagent", "mcp_tool_search", "mcp_tool_call"} == MIDDLEWARE_INJECTED_APPROVAL_TOOLS
    assert not {name for name, approval in SYSTEM_TOOL_APPROVALS.items() if approval == "ask"}
    assert system_tool_approval("write_todos") == "allow"
    assert system_tool_approval("subagent") == "allow"


def test_required_skills_target_builtin_skills_only():
    """技能前置的技能名必须是已登记的内置技能。

    写错名字的后果是静默且致命的：``load_skill`` 永远返回失败 →
    该工具被门禁永久拒绝，而错误信息只说「请先加载技能」，没有人能看出是名字写错了。
    """
    from apps.agent_app.agent_core.tools.registry import TOOL_REQUIRED_SKILLS
    from utils.builtin_skills import OFFICE_SKILL, SKILL_CREATOR_SKILL

    assert TOOL_REQUIRED_SKILLS == {"officecli_run": (OFFICE_SKILL,)}
    known = {OFFICE_SKILL, SKILL_CREATOR_SKILL}
    for tool_name, skills in TOOL_REQUIRED_SKILLS.items():
        unknown = set(skills) - known
        assert not unknown, f"{tool_name} 声明了未登记的技能名: {sorted(unknown)}"


def test_system_tool_approval_is_configurable_and_fail_closed(monkeypatch):
    from apps.agent_app.agent_core.tools.registry import (
        SYSTEM_TOOL_APPROVALS,
        system_approval_required_tools,
        system_tool_approval,
    )

    assert system_tool_approval("file_delete") == "allow"
    assert system_tool_approval("not-registered-tool") == "ask"
    monkeypatch.setitem(SYSTEM_TOOL_APPROVALS, "file_delete", "ask")
    assert system_tool_approval("file_delete") == "ask"
    assert "file_delete" in system_approval_required_tools()


def test_tool_declarations_are_per_tool_and_complete():
    """审批/风险必须逐工具声明；ToolBuildGroup 只负责构建分组。"""
    from apps.agent_app.agent_core.tools.registry import (
        MIDDLEWARE_INJECTED_APPROVAL_TOOLS,
        TOOL_BUILD_GROUPS,
        TOOL_DEFINITIONS,
    )

    expected = {name for spec in TOOL_BUILD_GROUPS for name in spec.provides}
    expected |= set(MIDDLEWARE_INJECTED_APPROVAL_TOOLS)
    assert set(TOOL_DEFINITIONS) == expected
    assert TOOL_DEFINITIONS["bash_run_in_sandbox"].enabled is True
    assert TOOL_DEFINITIONS["bash_run_in_sandbox"].availability is not None
    assert {"allow", "ask", "deny"} >= {declaration.approval for declaration in TOOL_DEFINITIONS.values()}
    assert {"low", "medium", "high"} >= {declaration.risk for declaration in TOOL_DEFINITIONS.values()}
    assert not any(hasattr(spec, "risk_overrides") for spec in TOOL_BUILD_GROUPS)
    assert not any(hasattr(spec, "required_skills") for spec in TOOL_BUILD_GROUPS)
    assert not any(hasattr(spec, "requires_user_interaction") for spec in TOOL_BUILD_GROUPS)
    from apps.agent_app.agent_core.tools.registry import tool_display_names

    names = tool_display_names()
    # 展示名覆盖静态声明与业务端口声明的项目工具，这里只钉静态面。
    assert expected <= set(names)
    assert names["file_read"] == "读取文件"


def test_port_declared_tools_join_registry(monkeypatch):
    """业务端口声明的工具必须进入注册表与工具目录。

    未声明或 ``enabled=False`` 的工具会在装配时被 ``tool_available`` 过滤掉——工具从模型工具面
    静默消失，所以这里正反两面都钉住：声明的进得来、``enabled=False`` 的不出现。
    """
    import importlib

    contract_module = importlib.import_module("apps.agent_app.agent_core.contracts.project_capability")
    registry = importlib.import_module("apps.agent_app.agent_core.tools.registry")
    catalog_module = importlib.import_module("apps.agent_app.agent_core.tools.catalog")

    class _Provider:
        def tool_specs(self):
            return [
                {
                    "name": "demo_project_tool",
                    "approval": "allow",
                    "risk": "high",
                    "display_name": "示例项目工具",
                    "description": "端口声明的项目工具",
                },
                {"name": "disabled_project_tool", "enabled": False},
                {"name": "file_read", "display_name": "冒充内置工具"},
                {"name": "   "},
            ]

        def build_tools(self, _context):  # pragma: no cover - 本用例只验证声明面
            return []

    monkeypatch.setattr(contract_module, "_tool_provider", _Provider())

    assert {"demo_project_tool", "disabled_project_tool"} <= registry.provided_tool_names()
    assert registry.tool_display_names()["demo_project_tool"] == "示例项目工具"
    assert registry.tool_risk("demo_project_tool") == "high"
    assert registry.system_tool_approval("demo_project_tool") == "allow"
    assert registry.tool_enabled("demo_project_tool") is True
    assert registry.tool_enabled("disabled_project_tool") is False
    assert registry.tool_declaration("demo_project_tool") is not None

    descriptor = catalog_module.build_tool_catalog().by_name["demo_project_tool"]
    assert descriptor.source == "builtin"
    assert descriptor.approval == "allow"
    assert descriptor.risk == "high"
    assert descriptor.description == "端口声明的项目工具"

    # 重名时内置声明优先：目录不出现同名两份元数据，展示名也不被冒名覆盖。
    catalog = catalog_module.build_tool_catalog()
    assert catalog.names().count("file_read") == 1
    assert registry.tool_display_names()["file_read"] == "读取文件"


def test_port_declared_interactive_tool_is_excluded_when_unattended(tmp_path, monkeypatch):
    """端口声明 ``requires_user_interaction`` 的工具：无人值守轮次必须在装配期剔除。

    漏标不会报错，只会让一个会 ``interrupt`` 等真人的工具留在定时轮/后台子智能体里
    悬挂——既不报错也不超时。所以这里钉住标记能一路传到 ``tool_requires_user_interaction``，
    并且真的改变了装配结果，而不只是写进了一个没人读的字段。
    """
    import importlib

    contract_module = importlib.import_module("apps.agent_app.agent_core.contracts.project_capability")
    registry = importlib.import_module("apps.agent_app.agent_core.tools.registry")

    class _InteractiveTool:
        name = "interactive_project_tool"

    class _Provider:
        def tool_specs(self):
            return [{"name": "interactive_project_tool", "requires_user_interaction": True}]

        def build_tools(self, _context):
            return [_InteractiveTool()]

    monkeypatch.setattr(contract_module, "_tool_provider", _Provider())

    assert registry.tool_requires_user_interaction("interactive_project_tool") is True
    assert "interactive_project_tool" in _tool_names(tmp_path)
    unattended = _tool_names(tmp_path, run_controls=AgentRunControls(disable_user_interaction=True))
    assert "interactive_project_tool" not in unattended


def test_provider_without_tool_specs_degrades_instead_of_crashing(monkeypatch):
    """按旧契约只实现 build_tools 的端口：声明面为空并告警，不能让装配抛错。

    ``project_tool_specs`` 在装配期被逐个工具调用，一旦抛 AttributeError 整个
    会话都会失败；元数据缺口应当只表现为「项目工具不挂载」。
    """
    import importlib

    contract_module = importlib.import_module("apps.agent_app.agent_core.contracts.project_capability")
    registry = importlib.import_module("apps.agent_app.agent_core.tools.registry")

    class _LegacyProvider:
        def build_tools(self, _context):
            return []

    warnings: list[str] = []

    class _Recorder:
        def warning(self, message, *args):
            warnings.append(message % args if args else message)

    monkeypatch.setattr(contract_module, "_tool_provider", _LegacyProvider())
    monkeypatch.setattr(contract_module, "logger", _Recorder())

    assert contract_module.project_tool_specs() == ()
    assert registry.tool_declaration("semantic_query_tool") is None
    assert any("未实现 tool_specs" in message for message in warnings)


def test_built_tool_without_declaration_is_skipped(tmp_path, monkeypatch):
    """端口构建了未声明的工具：不挂到模型工具面，但必须留警告，不能静默消失。"""
    import importlib

    contract_module = importlib.import_module("apps.agent_app.agent_core.contracts.project_capability")
    data_agent_module = importlib.import_module("apps.agent_app.agent_core.data_agent")

    class _UndeclaredTool:
        name = "undeclared_project_tool"

    class _Provider:
        def tool_specs(self):
            return []

        def build_tools(self, _context):
            return [_UndeclaredTool()]

    warnings: list[str] = []

    class _Recorder:
        def warning(self, message, *args):
            warnings.append(message % args if args else message)

    monkeypatch.setattr(contract_module, "_tool_provider", _Provider())
    # 本仓 logger 走自带队列 handler（不向 root 传播），caplog 抓不到，改用替身。
    monkeypatch.setattr(data_agent_module, "logger", _Recorder())

    assert "undeclared_project_tool" not in _tool_names(tmp_path)
    assert any("未在注册表声明" in message for message in warnings)


def test_disabled_definition_only_filters_that_tool(tmp_path, monkeypatch):
    """单工具禁用不能把整个构建组一起跳过（文件工具组是 1:N 的关系）。"""
    from dataclasses import replace

    from apps.agent_app.agent_core.tools.registry import TOOL_DEFINITIONS

    monkeypatch.setitem(
        TOOL_DEFINITIONS,
        "file_read",
        replace(TOOL_DEFINITIONS["file_read"], enabled=False),
    )
    names = _tool_names(tmp_path)
    assert "file_read" not in names
    assert "file_write" in names
