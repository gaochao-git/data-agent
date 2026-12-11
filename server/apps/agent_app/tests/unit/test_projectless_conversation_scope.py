"""普通对话运行时只开放系统技能和用户技能，不加载项目插件技能。"""

import pytest

from apps.agent_app.agent_core.runtime_options import AgentRuntimeOptions
from apps.agent_app.agent_service.conversation import agent_run_support
from apps.agent_app.routers.runtime import conversations as conversation_router


@pytest.mark.asyncio
async def test_projectless_conversation_snapshot_disables_plugin_skills(monkeypatch):
    captured = {}

    async def fake_snapshot(user_id, conversation_id, **kwargs):
        captured.update(
            {
                "user_id": user_id,
                "conversation_id": conversation_id,
                **kwargs,
            }
        )

    monkeypatch.setattr(conversation_router, "build_runtime_skill_snapshot_async", fake_snapshot)

    await conversation_router._initialize_chat_data_conversation(
        conversation_id="conv-ordinary",
        user_id="user-1",
        user_name="用户一",
        project_id="",
    )

    assert captured == {
        "user_id": "user-1",
        "conversation_id": "conv-ordinary",
        "project_id": "",
        "project_bindings": {},
        "plugin_names": (),
    }


@pytest.mark.asyncio
async def test_projectless_workspace_runtime_disables_plugin_skills(monkeypatch, tmp_path):
    captured = {}

    async def fake_prepare_conversation_workspace(*_args, **_kwargs):
        return {"root": str(tmp_path)}

    class FakeWorkspaceRuntime:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(agent_run_support, "prepare_conversation_workspace", fake_prepare_conversation_workspace)
    monkeypatch.setattr(agent_run_support, "ConversationWorkspaceRuntime", FakeWorkspaceRuntime)

    await agent_run_support._prepare_agent_workspace_runtime(
        thread_id="conv-ordinary",
        user_id="user-1",
        username="用户一",
        runtime_options=AgentRuntimeOptions(),
        created_date="2026-12-04",
        project_context=None,
    )

    assert captured["project_plugin_names"] == ()
