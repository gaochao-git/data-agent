"""项目业务能力装配：绑定数据源组才出现工具与技能。"""

from __future__ import annotations

import asyncio
import importlib
import json
from typing import Any

import pytest

from apps.agent_app.agent_core.contracts import project_capability
from apps.agent_app.agent_core.contracts.business_context import BusinessContext
from apps.agent_app.agent_core.contracts.project_capability import build_project_tools, project_skill_sources_async
from apps.agent_app.agent_core.contracts.project_context import ProjectRuntimeContext
from apps.agent_app.agent_core.data_agent import IdentityContext, ModelInvocationConfig
from apps.agent_app.agent_core.runtime_options import AgentRuntimeOptions
from apps.agent_app.agent_core.tools.registry import ToolBuildContext
from apps.agent_app.agent_core.workspace.runtime import ConversationWorkspaceRuntime
from apps.chat_data_app.services.project_capabilities import SEMANTIC_QUERY_SKILL
from apps.chat_data_app.services.project_capabilities import capabilities as capabilities_module
from apps.chat_data_app.services.project_capabilities import semantic_query_tool as tool_module
from apps.chat_data_app.services.project_capabilities.semantic_query_tool import SEMANTIC_QUERY_TOOL_NAME
from apps.chat_data_app.services.query.actions import QueryActionContext, QueryActionResult


def test_project_skill_names_reserve_semantic_query_regardless_of_binding() -> None:
    """项目技能名必须独立于绑定暴露，供用户/插件侧做全局唯一校验。"""
    assert capabilities_module.ChatDataProjectSkills().project_skill_names() == (SEMANTIC_QUERY_SKILL,)


def test_project_skill_names_contract_exposes_registered_catalog(monkeypatch) -> None:
    monkeypatch.setattr(project_capability, "_skill_provider", capabilities_module.ChatDataProjectSkills())

    assert project_capability.project_skill_names() == (SEMANTIC_QUERY_SKILL,)


def _tool_context(tmp_path: Any, *, datasource_group_id: str) -> ToolBuildContext:
    workspace_root = tmp_path / "threads" / "u1" / "2026-01-01" / "c1" / "user-data"
    workspace_root.mkdir(parents=True, exist_ok=True)
    project = ProjectRuntimeContext(
        project_id="p1",
        project_name="销售分析",
        owner_user_id="u1",
        bindings={"datasource_group_id": datasource_group_id} if datasource_group_id else {},
    )
    return ToolBuildContext(
        runtime_options=AgentRuntimeOptions(workspace_backend="local"),
        workspace_runtime=ConversationWorkspaceRuntime(
            workspace_root=str(workspace_root),
            user_id="u1",
            backend="local",
        ),
        identity=IdentityContext(user_id="u1", operator_name="测试用户"),
        business=BusinessContext(values={"project": project, "query_text": "上月销售额"}),
        model_invocation=ModelInvocationConfig(),
    )


def test_tools_only_appear_for_bound_project(tmp_path):
    provider = capabilities_module.ChatDataProjectTools()

    assert provider.build_tools(_tool_context(tmp_path, datasource_group_id="")) == []
    tools = provider.build_tools(_tool_context(tmp_path, datasource_group_id='["ds_1"]'))
    assert [tool.name for tool in tools] == [SEMANTIC_QUERY_TOOL_NAME]


def test_tool_dispatches_with_bound_datasource_and_identity(tmp_path, monkeypatch):
    captured: dict[str, Any] = {}

    async def _fake_context(**kwargs: Any) -> QueryActionContext:
        captured["context_kwargs"] = kwargs
        return QueryActionContext(datasource_id=kwargs["datasource_id"], user_id=kwargs["user_id"])

    async def _fake_scope(_context: QueryActionContext, _payload: dict[str, Any]) -> None:
        return None

    async def _fake_dispatch(*, action: str, action_payload: dict[str, Any], context: QueryActionContext):
        captured["dispatch"] = (action, action_payload, context.datasource_id)
        return QueryActionResult(action=action, payload={"status": "succeeded", "results": []}, query_mode="dsl")

    monkeypatch.setattr(tool_module, "build_query_action_context", _fake_context)
    monkeypatch.setattr(tool_module, "apply_member_scope", _fake_scope)
    monkeypatch.setattr(tool_module, "dispatch_query_action", _fake_dispatch)

    tool = capabilities_module.ChatDataProjectTools().build_tools(
        _tool_context(tmp_path, datasource_group_id='["ds_1"]')
    )[0]
    result = asyncio.run(
        tool.ainvoke(
            {
                "action": "execute_query",
                "action_payload": {"dsl": {"metrics": [], "dimensions": []}, "semantic_config_id": "sc_1"},
            }
        )
    )

    assert '"kind": "query_result"' in result
    assert captured["context_kwargs"]["datasource_id"] == "ds_1"
    assert captured["context_kwargs"]["query_text"] == "上月销售额"
    assert captured["context_kwargs"]["conversation_id"] == "c1"
    assert captured["dispatch"][0] == "execute_query"
    assert captured["dispatch"][2] == "ds_1"


def test_dashboard_action_requires_spec(tmp_path, monkeypatch):
    async def _fake_context(**kwargs: Any) -> QueryActionContext:
        return QueryActionContext(datasource_id=kwargs["datasource_id"], user_id=kwargs["user_id"])

    monkeypatch.setattr(tool_module, "build_query_action_context", _fake_context)
    tool = capabilities_module.ChatDataProjectTools().build_tools(
        _tool_context(tmp_path, datasource_group_id='["ds_1"]')
    )[0]
    try:
        asyncio.run(tool.ainvoke({"action": "validate_dashboard", "action_payload": {}}))
    except ValueError as err:
        assert "dashboard_spec" in str(err)
    else:  # pragma: no cover - 缺 spec 必须报错
        raise AssertionError("缺少 dashboard_spec 时应当报错")


def test_project_skill_sources_follow_binding():
    provider = capabilities_module.ChatDataProjectSkills()

    assert asyncio.run(provider.project_skill_sources_async(project_id="p1", bindings={})) == []
    assert asyncio.run(provider.project_skill_sources_async(project_id="")) == []

    sources = asyncio.run(
        provider.project_skill_sources_async(project_id="p1", bindings={"datasource_group_id": '["ds_1"]'})
    )
    assert [name for name, _path in sources] == [SEMANTIC_QUERY_SKILL]
    assert (sources[0][1] / "SKILL.md").is_file()


def test_port_returns_empty_without_registered_provider(tmp_path, monkeypatch):
    contract_module = importlib.import_module("apps.agent_app.agent_core.contracts.project_capability")
    monkeypatch.setattr(contract_module, "_tool_provider", None)
    monkeypatch.setattr(contract_module, "_skill_provider", None)
    context = _tool_context(tmp_path, datasource_group_id='["ds_1"]')
    # 未注册实现时内核保持通用智能体形态，不装配任何项目工具。
    assert build_project_tools(context) == []
    assert asyncio.run(project_skill_sources_async(project_id="p1")) == []


def test_tool_declares_skill_prerequisite(tmp_path):
    """工具必须声明 ``required_skills``：未先 load_skill 的调用由前置门禁拒绝。

    技能前置只能靠工具 metadata 传达（内核 ``merged_tool_required_skills`` 按工具对象
    读取），这里走真实解析入口，证明格式被门禁接受，而不只是写了一个没人读的字段。
    """
    from apps.agent_app.agent_core.middleware.skill_prerequisite import merged_tool_required_skills

    tools = capabilities_module.ChatDataProjectTools().build_tools(
        _tool_context(tmp_path, datasource_group_id='["ds_1"]')
    )

    assert tools[0].metadata["required_skills"] == (SEMANTIC_QUERY_SKILL,)
    assert merged_tool_required_skills(tools) == {SEMANTIC_QUERY_TOOL_NAME: (SEMANTIC_QUERY_SKILL,)}


def test_registry_declares_project_tool_slot(monkeypatch):
    """工具名由业务端口声明，内核注册表合并后即可解析到它。"""
    provider = capabilities_module.ChatDataProjectTools()
    specs = {spec["name"]: spec for spec in provider.tool_specs()}
    assert specs[SEMANTIC_QUERY_TOOL_NAME]["display_name"] == "语义查询"

    contract_module = importlib.import_module("apps.agent_app.agent_core.contracts.project_capability")
    monkeypatch.setattr(contract_module, "_tool_provider", provider)
    registry = importlib.import_module("apps.agent_app.agent_core.tools.registry")
    assert SEMANTIC_QUERY_TOOL_NAME in registry.provided_tool_names()
    assert registry.tool_display_names()[SEMANTIC_QUERY_TOOL_NAME] == "语义查询"
    assert registry.tool_enabled(SEMANTIC_QUERY_TOOL_NAME) is True


MULTI_GROUP_BINDING = '["ds_1", "ds_2"]'


def _patch_tool_dispatch(monkeypatch) -> dict[str, Any]:
    """打桩查询链路，记录工具实际落到的数据源组。"""
    captured: dict[str, Any] = {}

    async def _fake_context(**kwargs: Any) -> QueryActionContext:
        captured["datasource_id"] = kwargs["datasource_id"]
        return QueryActionContext(datasource_id=kwargs["datasource_id"], user_id=kwargs["user_id"])

    async def _fake_scope(_context: QueryActionContext, _payload: dict[str, Any]) -> None:
        return None

    async def _fake_dispatch(*, action: str, action_payload: dict[str, Any], context: QueryActionContext):
        return QueryActionResult(action=action, payload={"success": True}, query_mode="dsl")

    monkeypatch.setattr(tool_module, "build_query_action_context", _fake_context)
    monkeypatch.setattr(tool_module, "apply_member_scope", _fake_scope)
    monkeypatch.setattr(tool_module, "dispatch_query_action", _fake_dispatch)
    return captured


def test_tool_requires_explicit_group_for_multi_group_project(tmp_path, monkeypatch):
    """绑多个组时不能猜：不传 datasource_group_id 直接拒绝并给出可选值。"""
    captured = _patch_tool_dispatch(monkeypatch)
    tool = capabilities_module.ChatDataProjectTools().build_tools(
        _tool_context(tmp_path, datasource_group_id=MULTI_GROUP_BINDING)
    )[0]

    with pytest.raises(ValueError, match="请显式传 datasource_group_id"):
        asyncio.run(
            tool.ainvoke(
                {
                    "action": "execute_query",
                    "action_payload": {"sql": "select 1", "member_datasource_ids": ["m1"]},
                }
            )
        )
    assert captured == {}


def test_tool_routes_query_to_requested_group(tmp_path, monkeypatch):
    """模型只能在项目绑定范围内选组，一条查询只落一个组。"""
    captured = _patch_tool_dispatch(monkeypatch)
    tool = capabilities_module.ChatDataProjectTools().build_tools(
        _tool_context(tmp_path, datasource_group_id=MULTI_GROUP_BINDING)
    )[0]

    asyncio.run(
        tool.ainvoke(
            {
                "action": "execute_query",
                "action_payload": {"sql": "select 1", "member_datasource_ids": ["m1"]},
                "datasource_group_id": "ds_2",
            }
        )
    )

    assert captured["datasource_id"] == "ds_2"


def test_tool_rejects_group_outside_binding(tmp_path, monkeypatch):
    """越界组（模型自由发挥）必须拒绝，否则等于放开任意数据源访问。"""
    captured = _patch_tool_dispatch(monkeypatch)
    tool = capabilities_module.ChatDataProjectTools().build_tools(
        _tool_context(tmp_path, datasource_group_id=MULTI_GROUP_BINDING)
    )[0]

    with pytest.raises(ValueError, match="不在项目绑定范围内"):
        asyncio.run(
            tool.ainvoke(
                {
                    "action": "execute_query",
                    "action_payload": {"sql": "select 1", "member_datasource_ids": ["m1"]},
                    "datasource_group_id": "ds_9",
                }
            )
        )
    assert captured == {}


def test_tool_rejects_unknown_group_for_single_group_project(tmp_path, monkeypatch):
    """单组项目反例：显式传了绑定外的组也必须拒绝，不能因为只有一个组就放行。"""
    captured = _patch_tool_dispatch(monkeypatch)
    tool = capabilities_module.ChatDataProjectTools().build_tools(
        _tool_context(tmp_path, datasource_group_id='["ds_1"]')
    )[0]

    with pytest.raises(ValueError, match="不在项目绑定范围内"):
        asyncio.run(
            tool.ainvoke(
                {
                    "action": "execute_query",
                    "action_payload": {"sql": "select 1", "member_datasource_ids": ["m1"]},
                    "datasource_group_id": "ds_2",
                }
            )
        )
    assert captured == {}


def test_tool_reports_bound_groups_with_execution_targets(tmp_path, monkeypatch):
    """执行对象清单带回当前组与全部绑定组，模型据此决定是否需要切换组。"""

    async def _fake_context(**kwargs: Any) -> QueryActionContext:
        return QueryActionContext(datasource_id=kwargs["datasource_id"], user_id=kwargs["user_id"])

    async def _fake_scope(_context: QueryActionContext, _payload: dict[str, Any]) -> None:
        return None

    async def _fake_dispatch(*, action: str, action_payload: dict[str, Any], context: QueryActionContext):
        return QueryActionResult(action=action, payload={"success": True, "execution_targets": []})

    monkeypatch.setattr(tool_module, "build_query_action_context", _fake_context)
    monkeypatch.setattr(tool_module, "apply_member_scope", _fake_scope)
    monkeypatch.setattr(tool_module, "dispatch_query_action", _fake_dispatch)

    tool = capabilities_module.ChatDataProjectTools().build_tools(
        _tool_context(tmp_path, datasource_group_id=MULTI_GROUP_BINDING)
    )[0]
    result = asyncio.run(tool.ainvoke({"action": "list_execution_targets", "datasource_group_id": "ds_2"}))

    payload = json.loads(result)
    assert payload["datasource_group_id"] == "ds_2"
    assert payload["datasource_groups"] == ["ds_1", "ds_2"]
