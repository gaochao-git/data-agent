"""子智能体提示词与默认参数契约测试。"""

from apps.agent_app.agent_core.middleware.subagents import (
    _SUBAGENT_TOOL_DESCRIPTION_TEMPLATE,
    DispatchArgs,
    _default_system_prompt,
)


def _rendered_tool_description() -> str:
    """按生产装配的真实类型描述渲染，门禁对齐实际注入体积。"""
    from apps.agent_app.agent_core.data_agent import (
        EXPLORE_SUBAGENT_DESCRIPTION,
        GENERAL_SUBAGENT_DESCRIPTION,
    )

    agents = f"- explore: {EXPLORE_SUBAGENT_DESCRIPTION}\n- general: {GENERAL_SUBAGENT_DESCRIPTION}"
    return _SUBAGENT_TOOL_DESCRIPTION_TEMPLATE.replace("{available_agents}", agents)


def test_subagent_description_is_compact_chinese():
    """subagent 是常驻注入工具：按真实类型渲染后也必须收敛，避免挤占上下文。"""
    rendered = _rendered_tool_description()
    assert len(rendered) <= 800
    for keyword in ("explore", "general", "dispatch", "send", "list", "check", "wait", "cancel"):
        assert keyword in rendered


def test_subagent_tool_defaults_to_background_execution():
    """默认异步：模型不显式传 background 时走后台任务，同步需显式关闭。"""
    args = DispatchArgs(description="盘点全部模型", subagent_type="explore")
    assert args.background is True
    assert "同步等待" in DispatchArgs.model_fields["background"].description


def test_subagent_reuse_guidance_prefers_follow_up_over_new_session():
    """复用策略写在系统提示，工具描述只留参数语法，两处不重复。"""
    prompt = _default_system_prompt()
    assert "{available_agents}" not in prompt
    assert 'subagent({"action":"send"' in prompt
    assert 'subagent({"action":"list"})' in prompt
    assert "decide" not in prompt
    assert "达到上限后 dispatch 会被拒绝" in prompt
    assert "已关闭的子智能体不能再 send" in prompt


def test_subagent_tool_description_does_not_repeat_system_prompt_policy():
    """工具描述只讲参数机制；任务书、复用与额度策略只写在系统提示里。"""
    prompt = _default_system_prompt()
    for phrase in ("达到上限后 dispatch 会被拒绝", "present_artifacts", "file_write"):
        assert phrase not in _SUBAGENT_TOOL_DESCRIPTION_TEMPLATE
        assert phrase in prompt
    assert "仅异步任务运行中可插话" in _SUBAGENT_TOOL_DESCRIPTION_TEMPLATE
    assert "并发规则见系统提示" not in _SUBAGENT_TOOL_DESCRIPTION_TEMPLATE
