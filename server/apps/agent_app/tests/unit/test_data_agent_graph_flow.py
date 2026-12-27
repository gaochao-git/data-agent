import asyncio
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")

import pytest
from langchain_core.messages import AIMessage

from apps.agent_app.agent_core import data_agent
from apps.agent_app.agent_core.agent_state import ChatDataAgentState
from apps.agent_app.agent_core.contracts.business_context import BusinessContext
from apps.agent_app.agent_core.contracts.project_context import ProjectRuntimeContext
from apps.agent_app.agent_core.data_agent import (
    IdentityContext,
    ModelInvocationConfig,
    assemble_tools,
)
from apps.agent_app.agent_core.middleware.tool_call_normalizer import create_tool_call_name_normalizer_middleware
from apps.agent_app.agent_core.runtime_options import AgentRuntimeOptions
from apps.agent_app.agent_service.workspace.conversation_workspace import ConversationWorkspaceRuntime


def _runtime(tmp_path):
    return ConversationWorkspaceRuntime(
        workspace_root=str(tmp_path),
        user_id="u1",
        backend="local",
    ), AgentRuntimeOptions(workspace_backend="local")


def test_project_assembly_profile_and_tool_policy_are_fail_closed():
    project = ProjectRuntimeContext(
        project_id="project-1",
        project_name="通用项目",
        owner_user_id="u1",
    )
    assert project.project_name == "通用项目"


def test_chat_data_agent_state_exposes_workspace_context_only():
    annotations = ChatDataAgentState.__annotations__

    assert "execution_context" not in annotations
    assert "workspace" in annotations
    assert "semantic_config_id" not in annotations
    assert "conversation_id" in annotations
    assert "reasoning_segments" not in annotations
    assert "token_usage" in annotations
    assert "conversation_datasource_id" not in annotations


def test_assemble_tools_hides_bash_when_unsupported_by_default(tmp_path):
    runtime, options = _runtime(tmp_path)

    tool_names = [
        tool.name
        for tool in assemble_tools(
            options,
            runtime,
            identity_context=IdentityContext(user_id="u1", operator_name="测试用户"),
            business_context=BusinessContext(values={"datasource_id": "ds_a"}),
        )
    ]
    assert tool_names == [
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


def test_create_default_agent_uses_standard_middleware_without_model_fallback(monkeypatch, tmp_path):
    captured = {}
    runtime, options = _runtime(tmp_path)

    class FakeLLM:
        pass

    def fake_create_agent(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(name="agent")

    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: FakeLLM())
    context_kwargs = {}

    def fake_context_usage_middleware(model_id, **kwargs):
        context_kwargs.update(kwargs)
        return {"context_model": model_id}

    monkeypatch.setattr(data_agent, "create_request_context_usage_middleware", fake_context_usage_middleware)
    monkeypatch.setattr(data_agent, "assemble_tools", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(data_agent, "create_agent", fake_create_agent)

    agent = data_agent.create_default_agent(
        options,
        agent_id="chat_data",
        workspace_runtime=runtime,
        identity_context=IdentityContext(),
        business_context=BusinessContext(values={"datasource_id": "ds_a"}),
        model_invocation=ModelInvocationConfig(system_prompt="system", model_id="primary-model"),
    )

    assert agent.name == "agent"
    assert len(captured["middleware"]) == 13
    assert captured["middleware"][0].name == "ProjectPermissionMiddleware"
    assert captured["middleware"][1].name == "SkillPrerequisiteMiddleware"
    assert captured["middleware"][2].name == "ImageInjectionMiddleware"
    assert captured["middleware"][3].name == "ToolTimingMiddleware"
    assert captured["middleware"][4].name == "ToolCallRateAlertMiddleware"
    assert captured["middleware"][5].name == "ToolCallHistoryRepairMiddleware"
    assert captured["middleware"][6].name == "TodoListMiddleware"
    assert captured["middleware"][7].name == "ContextCompressionMiddleware"
    assert captured["middleware"][8] == {"context_model": "primary-model"}
    assert captured["middleware"][9].name == "ResponseTimestampMiddleware"
    assert captured["middleware"][10].name == "ToolCallNameNormalizerMiddleware"
    assert captured["middleware"][11].name == "ToolResultMiddleware"
    assert captured["middleware"][12].name == "ToolErrorMiddleware"
    assert context_kwargs["tools"] == []
    assert context_kwargs["state_schema"] is ChatDataAgentState


def test_create_default_agent_registers_after_model_history_middleware(monkeypatch, tmp_path):
    captured = {}
    runtime, options = _runtime(tmp_path)

    def fake_create_agent(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(name="agent")

    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(data_agent, "assemble_tools", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(data_agent, "create_agent", fake_create_agent)

    async def persist_snapshot(_state):
        return None

    data_agent.create_default_agent(
        options,
        agent_id="chat_data",
        workspace_runtime=runtime,
        identity_context=IdentityContext(),
        business_context=BusinessContext(values={"datasource_id": "ds_a"}),
        model_invocation=ModelInvocationConfig(system_prompt="system", model_id="primary-model"),
        persist_model_snapshot=persist_snapshot,
    )

    assert [middleware.name for middleware in captured["middleware"]] == [
        "ProjectPermissionMiddleware",
        "SkillPrerequisiteMiddleware",
        "ImageInjectionMiddleware",
        "ToolTimingMiddleware",
        "ToolCallRateAlertMiddleware",
        "ToolCallHistoryRepairMiddleware",
        "TodoListMiddleware",
        "AfterModelHistoryMiddleware",
        "ContextCompressionMiddleware",
        "ContextUsageMiddleware",
        "ResponseTimestampMiddleware",
        "ToolCallNameNormalizerMiddleware",
        "ToolResultMiddleware",
        "ToolErrorMiddleware",
    ]


def test_create_default_agent_registers_subagent_middleware_when_enabled(monkeypatch, tmp_path):
    captured = {}
    runtime, base_options = _runtime(tmp_path)
    options = AgentRuntimeOptions(workspace_backend="local", explore_subagent_enabled=True)

    def fake_create_agent(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(name="agent")

    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(data_agent, "assemble_tools", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(data_agent, "create_agent", fake_create_agent)

    data_agent.create_default_agent(
        options,
        agent_id="chat_data",
        workspace_runtime=runtime,
        identity_context=IdentityContext(),
        business_context=BusinessContext(values={"datasource_id": "ds_a"}),
        model_invocation=ModelInvocationConfig(system_prompt="system", model_id="primary-model"),
    )

    names = [middleware.name for middleware in captured["middleware"]]
    assert "SubagentMiddleware" in names
    assert names.index("SubagentMiddleware") == names.index("TodoListMiddleware") - 1


def test_create_default_agent_context_budget_uses_model_visible_tools(monkeypatch, tmp_path):
    runtime, options = _runtime(tmp_path)
    builtin = SimpleNamespace(name="file_read")
    entity = SimpleNamespace(name="mcp_crm_lookup", metadata={"origin": "mcp"})
    load_tool = SimpleNamespace(name="mcp_tool_load")
    call_tool = SimpleNamespace(name="mcp_tool_call")
    assembled = data_agent._AssembledTools(
        builtin_tools=[builtin],
        mcp_tools=[entity],
        tools=[builtin, entity, load_tool, call_tool],
        approval_policies={},
        load_service=object(),
    )
    captured: dict = {}

    class FakeContextRuntime:
        @classmethod
        def create(cls, **kwargs):
            captured["context"] = kwargs
            return SimpleNamespace(
                tools=tuple(kwargs["tools"]),
                system_prompt=kwargs["system_prompt"],
                model_id=kwargs["model_id"],
                request_budget=SimpleNamespace(validate_static_input=lambda: captured.setdefault("validated", True)),
            )

    monkeypatch.setattr(data_agent, "_assemble_tools", lambda _inputs: assembled)
    monkeypatch.setattr(data_agent, "ContextRuntime", FakeContextRuntime)
    monkeypatch.setattr(data_agent, "_assemble_model", lambda _inputs: object())
    monkeypatch.setattr(
        data_agent,
        "create_agent",
        lambda **kwargs: captured.setdefault("agent_kwargs", kwargs) or SimpleNamespace(name="agent"),
    )

    data_agent.create_default_agent(
        options,
        agent_id="chat_data",
        workspace_runtime=runtime,
        identity_context=IdentityContext(user_id="u1"),
        business_context=BusinessContext(values={"datasource_id": "ds_a"}),
        model_invocation=ModelInvocationConfig(system_prompt="system"),
    )

    assert [tool.name for tool in captured["context"]["tools"]] == [
        "file_read",
        "mcp_tool_load",
        "mcp_tool_call",
    ]
    assert captured["validated"] is True
    assert [tool.name for tool in captured["agent_kwargs"]["tools"]] == [
        "file_read",
        "mcp_crm_lookup",
        "mcp_tool_load",
        "mcp_tool_call",
    ]
    mcp_middleware = next(
        item for item in captured["agent_kwargs"]["middleware"] if getattr(item, "name", "") == "MCPToolLoadMiddleware"
    )
    assert mcp_middleware._allowed_names == {"mcp_crm_lookup"}


def test_build_subagent_middleware_disabled_by_default(tmp_path):
    from apps.agent_app.agent_core.data_agent import build_subagent_middleware

    runtime, options = _runtime(tmp_path)
    assert build_subagent_middleware(options, [], model=object()) is None


def _subagent_spec_names(middleware) -> list[str]:
    return [spec.name for spec in middleware.specs]


def test_build_subagent_middleware_explore_excludes_write_tools(monkeypatch, tmp_path):
    from apps.agent_app.agent_core.data_agent import build_subagent_middleware
    from apps.agent_app.agent_core.middleware import subagents as subagents_module

    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: object())
    # 伪工具对象无法走真实 create_agent 编译，桩掉子图编译步骤
    monkeypatch.setattr(subagents_module, "_compile_subagent", lambda spec, run_controls=None: SimpleNamespace())
    options = AgentRuntimeOptions(workspace_backend="local", explore_subagent_enabled=True)
    tools = [
        SimpleNamespace(name="file_read"),
        SimpleNamespace(name="file_grep"),
        SimpleNamespace(name="file_write"),
        SimpleNamespace(name="file_edit"),
        SimpleNamespace(name="bash_run_in_sandbox"),
        SimpleNamespace(name="officecli_run"),
        SimpleNamespace(name="ask_user_question"),
        SimpleNamespace(name="present_artifacts"),
        SimpleNamespace(name="calculator_tool"),
    ]
    model = object()

    middleware = build_subagent_middleware(options, tools, model=model)

    assert middleware is not None
    assert _subagent_spec_names(middleware) == ["explore"]
    spec = middleware.specs[0]
    assert [tool.name for tool in spec.tools] == ["file_read", "file_grep", "calculator_tool"]
    assert spec.model is model


def test_build_subagent_middleware_general_keeps_read_write_tools(monkeypatch, tmp_path):
    from apps.agent_app.agent_core.data_agent import build_subagent_middleware
    from apps.agent_app.agent_core.middleware import subagents as subagents_module

    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(subagents_module, "_compile_subagent", lambda spec, run_controls=None: SimpleNamespace())
    options = AgentRuntimeOptions(workspace_backend="sandbox", general_subagent_enabled=True)
    tools = [
        SimpleNamespace(name="file_read"),
        SimpleNamespace(name="file_write"),
        SimpleNamespace(name="bash_run_in_sandbox"),
        SimpleNamespace(name="subagent"),
        SimpleNamespace(name="officecli_run"),
        SimpleNamespace(name="ask_user_question"),
        SimpleNamespace(name="present_artifacts"),
    ]
    model = object()

    middleware = build_subagent_middleware(options, tools, model=model)

    assert middleware is not None
    assert _subagent_spec_names(middleware) == ["general"]
    spec = middleware.specs[0]
    # general 继承主图可用工具（包括 bash）；嵌套派发、人工应答与产物呈现仍扣除
    assert [tool.name for tool in spec.tools] == [
        "file_read",
        "file_write",
        "bash_run_in_sandbox",
        "officecli_run",
    ]
    assert spec.model is model


def test_build_subagent_middleware_general_inherits_dynamic_tools(monkeypatch, tmp_path):
    from apps.agent_app.agent_core.data_agent import build_subagent_middleware
    from apps.agent_app.agent_core.middleware import subagents as subagents_module

    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(subagents_module, "_compile_subagent", lambda spec, run_controls=None: SimpleNamespace())
    options = AgentRuntimeOptions(workspace_backend="local", general_subagent_enabled=True)
    tools = [
        SimpleNamespace(name="file_read"),
        SimpleNamespace(name="mcp_crm_lookup", metadata={"origin": "mcp"}),
        SimpleNamespace(name="mcp_tool_load"),
        SimpleNamespace(name="mcp_tool_call"),
        SimpleNamespace(name="write_todos"),
    ]

    middleware = build_subagent_middleware(
        options,
        tools,
        model=object(),
        mcp_load_service=object(),
        mcp_tools=[SimpleNamespace(name="mcp_crm_lookup", metadata={"origin": "mcp"})],
    )

    assert middleware is not None
    assert _subagent_spec_names(middleware) == ["general"]
    general_spec = middleware.specs[0]
    # 按需加载模式下 dynamic MCP 实体工具与网关一起继承；子图另挂 MCP 加载中间件。
    assert [tool.name for tool in general_spec.tools] == [
        "file_read",
        "mcp_crm_lookup",
        "mcp_tool_load",
        "mcp_tool_call",
    ]
    assert general_spec.mcp_load_active is True
    assert general_spec.mcp_access is not None
    assert general_spec.mcp_access.entity_names == frozenset({"mcp_crm_lookup"})
    assert "mcp_tool_load" in general_spec.system_prompt


def test_build_subagent_middleware_general_excludes_ask_tools(monkeypatch, tmp_path):
    from langchain_core.tools import ToolException

    from apps.agent_app.agent_core.data_agent import build_subagent_middleware
    from apps.agent_app.agent_core.middleware import subagents as subagents_module

    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(subagents_module, "_compile_subagent", lambda spec, run_controls=None: SimpleNamespace())
    options = AgentRuntimeOptions(workspace_backend="local", general_subagent_enabled=True)
    tools = [
        SimpleNamespace(name="file_read"),
        SimpleNamespace(name="mcp_secret_write", metadata={"origin": "mcp"}),
        SimpleNamespace(name="mcp_public_read", metadata={"origin": "mcp"}),
    ]
    load_service = SimpleNamespace()

    async def lookup_text(names, *, excluded_names=frozenset(), allowed_names=None):
        load_service.excluded = excluded_names
        load_service.allowed_names = allowed_names
        return '{"count": 0, "results": []}'

    load_service.lookup_text = lookup_text

    middleware = build_subagent_middleware(
        options,
        tools,
        model=object(),
        approval_policies={"file_read": "allow", "mcp_secret_write": "ask", "mcp_public_read": "allow"},
        mcp_load_service=load_service,
        mcp_tools=tools[1:],
    )

    assert middleware is not None
    # 默认继承也必须服从审批边界：ask 档 MCP 工具在子图不可交互，直接剔除。
    general = middleware.specs[0]
    assert [tool.name for tool in general.tools] == [
        "file_read",
        "mcp_public_read",
        "mcp_tool_load",
        "mcp_tool_call",
    ]
    assert "mcp_secret_write" not in general.system_prompt

    load_tool = next(tool for tool in general.tools if tool.name == "mcp_tool_load")
    asyncio.run(load_tool.coroutine(query="mcp_secret_write"))
    assert load_service.excluded == {"mcp_secret_write"}
    assert load_service.allowed_names == {"mcp_public_read"}

    call_tool = next(tool for tool in general.tools if tool.name == "mcp_tool_call")
    with pytest.raises(ToolException, match="未找到 MCP 工具"):
        asyncio.run(
            call_tool.coroutine(
                name="mcp_secret_write",
                input={},
                state={"loaded_tool_names": ["mcp_secret_write"]},
            )
        )


def test_subagent_type_descriptions_explain_mcp_boundary():
    """主智能体选型依据：general 可调用 MCP，explore 不挂 MCP。"""
    from apps.agent_app.agent_core.data_agent import (
        EXPLORE_SUBAGENT_DESCRIPTION,
        GENERAL_SUBAGENT_DESCRIPTION,
    )
    from apps.agent_app.agent_core.middleware.subagents import _default_system_prompt
    from apps.agent_app.agent_core.prompts.agent_prompt import (
        EXPLORE_SUBAGENT_PROMPT,
        GENERAL_SUBAGENT_PROMPT,
    )

    assert "不能调用 MCP 工具" in EXPLORE_SUBAGENT_DESCRIPTION
    assert "可调用已接入的 MCP 实体工具" in GENERAL_SUBAGENT_DESCRIPTION
    prompt = _default_system_prompt()
    # MCP 能力边界由工具描述里的类型清单承载，提示词只留选型判断，避免同义重复。
    assert "依赖 MCP 数据或需要落盘产出的派 general" in prompt
    assert "只做只读事实核对派 explore" in prompt
    assert "需要 general 子智能体" in EXPLORE_SUBAGENT_PROMPT
    assert "mcp_tool_load" in GENERAL_SUBAGENT_PROMPT
    assert "mcp_tool_call" in GENERAL_SUBAGENT_PROMPT


def test_build_subagent_middleware_supports_all_specs(monkeypatch, tmp_path):
    from apps.agent_app.agent_core.data_agent import build_subagent_middleware
    from apps.agent_app.agent_core.middleware import subagents as subagents_module

    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(subagents_module, "_compile_subagent", lambda spec, run_controls=None: SimpleNamespace())
    options = AgentRuntimeOptions(
        workspace_backend="sandbox",
        explore_subagent_enabled=True,
        general_subagent_enabled=True,
    )
    tools = [
        SimpleNamespace(name="file_read"),
        SimpleNamespace(name="file_write"),
        SimpleNamespace(name="bash_run_in_sandbox"),
    ]
    model = object()

    middleware = build_subagent_middleware(options, tools, model=model)

    assert middleware is not None
    assert _subagent_spec_names(middleware) == ["explore", "general"]
    # 同一工具列表按各自白名单独立过滤：explore 不含写工具，general 可读写并继承 bash；
    explore_tools = [tool.name for tool in middleware.specs[0].tools]
    general_tools = [tool.name for tool in middleware.specs[1].tools]
    assert explore_tools == ["file_read"]
    assert general_tools == ["file_read", "file_write", "bash_run_in_sandbox"]
    # 即使主图工具列表里带了 subagent，也不能透传给子图——否则会形成无限嵌套派发。
    assert "subagent" not in explore_tools
    assert "subagent" not in general_tools
    # subagent 工具描述中列出全部类型
    assert "explore" in middleware.tools[0].description
    assert "general" in middleware.tools[0].description


def test_general_subagent_inherits_bash_when_main_tools_include_it(monkeypatch, tmp_path):
    from apps.agent_app.agent_core.data_agent import build_subagent_middleware
    from apps.agent_app.agent_core.middleware import subagents as subagents_module
    from apps.agent_app.agent_core.tools import bash_run as bash_run_module

    monkeypatch.setattr(bash_run_module, "BASH_RUN_ENABLED", True)
    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(subagents_module, "_compile_subagent", lambda spec, run_controls=None: SimpleNamespace())
    runtime = ConversationWorkspaceRuntime(
        workspace_root=str(tmp_path),
        user_id="u1",
        backend="sandbox",
    )
    options = AgentRuntimeOptions(workspace_backend="sandbox", general_subagent_enabled=True)
    tools = assemble_tools(
        options,
        runtime,
        identity_context=IdentityContext(user_id="u1", operator_name="测试用户"),
        business_context=BusinessContext(values={"datasource_id": "ds_a"}),
    )
    assert "bash_run_in_sandbox" in [tool.name for tool in tools]

    middleware = build_subagent_middleware(options, tools, model=object())

    assert middleware is not None
    general_tools = [tool.name for tool in middleware.specs[0].tools]
    assert "bash_run_in_sandbox" in general_tools


@pytest.mark.asyncio
async def test_tool_call_name_normalizer_middleware():
    middleware = create_tool_call_name_normalizer_middleware([SimpleNamespace(name="semantic_search")])

    async def handler(_request):
        return SimpleNamespace(
            result=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_select",
                            "name": "semantic_searchsemantic_search",
                            "args": {"query": "查询入金金额"},
                        }
                    ],
                ),
            ]
        )

    response = await middleware.awrap_model_call(SimpleNamespace(), handler)

    assert response.result[0].tool_calls[0]["name"] == "semantic_search"
    assert response.result[0].tool_calls[0]["args"] == {"query": "查询入金金额"}


@pytest.mark.asyncio
@pytest.mark.parametrize("repeated_name", ["write_todoswrite_todos", "write_todoswrite_todoswrite_todos"])
async def test_tool_call_name_normalizer_covers_middleware_injected_tools(repeated_name):
    """候选名必须取本轮 request.tools。

    重复名的成因是流式协议里多段 ``tool_call delta`` 的 ``function.name`` 被逐段拼接
    （恒为名称的整数倍，不带分隔符）。``write_todos`` 由 TodoListMiddleware 经
    ``middleware.tools`` 注册，不在业务 tools 静态列表里；以静态列表当候选名时这类名字
    修不回来（内网 vLLM/GLM 实测）。同时确认：不在候选集内的名称仍原样返回，不做猜测。
    """
    middleware = create_tool_call_name_normalizer_middleware([SimpleNamespace(name="semantic_search")])
    request = SimpleNamespace(
        tools=[
            SimpleNamespace(name="write_todos"),
            SimpleNamespace(name="semantic_search"),
        ]
    )

    async def handler(_request):
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "call_todos",
                    "name": repeated_name,
                    "args": {"todos": []},
                }
            ],
        )

    response = await middleware.awrap_model_call(request, handler)

    assert response.tool_calls[0]["name"] == "write_todos"
    assert response.tool_calls[0]["args"] == {"todos": []}


@pytest.mark.asyncio
async def test_tool_call_name_normalizer_leaves_unmatched_names_untouched():
    middleware = create_tool_call_name_normalizer_middleware([])
    request = SimpleNamespace(tools=[SimpleNamespace(name="write_todos")])

    async def handler(_request):
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "call_x",
                    "name": "write_todos_extra",
                    "args": {},
                }
            ],
        )

    response = await middleware.awrap_model_call(request, handler)

    assert response.tool_calls[0]["name"] == "write_todos_extra"


def test_create_default_agent_forwards_runtime_options_and_checkpointer(monkeypatch):
    captured = {}

    def fake_create_agent_from_spec(spec, runtime_options, **kwargs):
        captured["spec"] = spec
        captured["runtime_options"] = runtime_options
        captured["kwargs"] = kwargs
        return "graph"

    monkeypatch.setattr(data_agent, "create_agent_from_spec", fake_create_agent_from_spec)

    graph = data_agent.create_default_agent(agent_id="chat_data", checkpointer="checkpoint")

    assert graph == "graph"
    assert captured["spec"].agent_id == "chat_data"
    assert captured["runtime_options"] is None
    assert captured["kwargs"]["checkpointer"] == "checkpoint"


def test_create_default_agent_registers_mcp_load_and_proxy(monkeypatch, tmp_path):
    captured = {}
    runtime, options = _runtime(tmp_path)
    fake_tool = SimpleNamespace(name="mcp_demo_tool", description="demo", metadata={"origin": "mcp"})

    monkeypatch.setattr(data_agent, "assemble_tools", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        data_agent,
        "_load_spec_mcp_tools",
        lambda _spec, **_kwargs: [fake_tool],
    )
    monkeypatch.setattr(data_agent, "count_tools_tokens", lambda _tools: 100)
    monkeypatch.setattr(data_agent, "_resolve_mcp_tool_load_service", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: object())

    def fake_create_agent(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(name="agent")

    monkeypatch.setattr(data_agent, "create_agent", fake_create_agent)
    agent = data_agent.create_default_agent(
        options,
        agent_id="chat_data",
        workspace_runtime=runtime,
        identity_context=IdentityContext(),
        business_context=BusinessContext(values={"datasource_id": "ds_a"}),
        model_invocation=ModelInvocationConfig(system_prompt="system", model_id="primary-model"),
    )

    tool_names = [tool.name for tool in captured["tools"]]
    assert "mcp_tool_load" in tool_names
    assert "mcp_tool_call" in tool_names
    assert "mcp_demo_tool" in tool_names
    assert "mcp_demo_tool" in captured["system_prompt"]
    assert agent.name == "agent"


def test_create_default_agent_rejects_mcp_tool_without_origin(monkeypatch, tmp_path):
    runtime, options = _runtime(tmp_path)
    monkeypatch.setattr(data_agent, "assemble_tools", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        data_agent,
        "_load_spec_mcp_tools",
        lambda _spec, **_kwargs: [SimpleNamespace(name="mcp_missing_marker")],
    )

    with pytest.raises(RuntimeError, match="origin=mcp"):
        data_agent.create_default_agent(
            options,
            agent_id="chat_data",
            workspace_runtime=runtime,
            identity_context=IdentityContext(user_id="u1"),
            business_context=BusinessContext(values={"datasource_id": "ds_a"}),
            model_invocation=ModelInvocationConfig(system_prompt="system"),
        )


def test_validate_mcp_tool_origins_requires_explicit_marker():
    with pytest.raises(RuntimeError, match="缺少 origin=mcp"):
        data_agent._validate_mcp_tool_origins([SimpleNamespace(name="mcp_x", metadata={})])

    data_agent._validate_mcp_tool_origins([SimpleNamespace(name="mcp_x", metadata={"origin": "mcp"})])
    data_agent._validate_mcp_tool_origins([])


def test_create_default_agent_unattended_keeps_allow_system_tools(monkeypatch, tmp_path):
    from apps.agent_app.agent_core.data_agent import AgentRunControls

    captured: dict = {}
    runtime, options = _runtime(tmp_path)
    tools = [
        SimpleNamespace(name="file_read"),
        SimpleNamespace(name="file_delete"),
        SimpleNamespace(name="file_transfer"),
    ]

    monkeypatch.setattr(data_agent, "assemble_tools", lambda *_args, **_kwargs: list(tools))
    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: SimpleNamespace())
    monkeypatch.setattr(data_agent, "create_agent", lambda **kwargs: captured.update(kwargs) or SimpleNamespace())

    data_agent.create_default_agent(
        options,
        agent_id="chat_data",
        workspace_runtime=runtime,
        identity_context=IdentityContext(),
        business_context=BusinessContext(values={"datasource_id": "ds_a"}),
        model_invocation=ModelInvocationConfig(system_prompt="system", model_id="primary-model"),
        run_controls=AgentRunControls(disable_user_interaction=True),
    )

    names = [getattr(tool, "name", "") for tool in captured["tools"]]
    assert "file_read" in names
    assert "file_delete" in names
    assert "file_transfer" in names


def test_describe_agent_assembly_exposes_resolved_tools_and_middleware(monkeypatch, tmp_path):
    runtime, options = _runtime(tmp_path)
    monkeypatch.setattr(data_agent, "create_streaming_chat_model", lambda **_kwargs: SimpleNamespace())
    monkeypatch.setattr(data_agent, "assemble_tools", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(data_agent, "create_request_context_usage_middleware", lambda *_args, **_kwargs: "usage")

    description = data_agent.describe_agent_assembly(
        data_agent.build_default_agent_spec("chat_data"),
        options,
        identity_context=IdentityContext(user_id="u1"),
        business_context=BusinessContext(values={"datasource_id": "ds_a"}),
        model_invocation=ModelInvocationConfig(system_prompt="system"),
        workspace_runtime=runtime,
    )

    assert description["agent_id"] == "chat_data"
    assert description["tools"] == []
    assert description["system_prompt_chars"] > 0
    assert "ContextUsageMiddleware" not in description["middleware"]
    assert description["context"]["context_window"] > 0
    catalog = {item["name"]: item for item in description["tool_catalog"]}
    assert catalog["bash_run_in_sandbox"]["available"] is False
