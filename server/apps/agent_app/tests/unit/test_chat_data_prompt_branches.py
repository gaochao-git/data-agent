"""chat_data 系统提示词的补充上下文区固化测试。

内核只接收业务侧预格式化的 ``context_extra`` 文本并原样嵌入，不解析任何
业务上下文结构。
"""

from __future__ import annotations

from apps.agent_app.agent_core.prompts import agent_prompt
from apps.agent_app.agent_core.runtime_options import AgentRuntimeOptions

# ---------------------------------------------------------------------------
# build_unified_system_prompt
# ---------------------------------------------------------------------------


def test_memory_block_only_in_main_agent_prompt():
    """会话记忆约定仅主智能体可见：子智能体是一次性执行者，不维护会话记忆。"""
    prompt = agent_prompt.build_unified_system_prompt(AgentRuntimeOptions())

    assert agent_prompt.MEMORY_BLOCK in prompt
    # 记忆文件路径必须是路径策略接受的绝对形式：相对形式(workspace/...)会被
    # WorkspacePathPolicy 拒绝，模型首次读写必失败
    assert "/mnt/user-data/memory/memory.md" in agent_prompt.MEMORY_BLOCK
    assert agent_prompt.MEMORY_BLOCK not in agent_prompt.EXPLORE_SUBAGENT_PROMPT
    assert agent_prompt.MEMORY_BLOCK not in agent_prompt.GENERAL_SUBAGENT_PROMPT
    # 防回归：MEMORY_BLOCK 独立成块，若并入 ENVIRONMENT_BLOCK 会被子智能体 prompt 连带引用
    assert agent_prompt.MEMORY_BLOCK not in agent_prompt.ENVIRONMENT_BLOCK


def test_system_prompt_uses_provided_skills_xml_or_empty_fallback():
    custom_xml = '<available_skills>\n  <skill name="demo" />\n</available_skills>'

    assert custom_xml in agent_prompt.build_unified_system_prompt(
        AgentRuntimeOptions(), available_skills_xml=custom_xml
    )
    assert agent_prompt.EMPTY_AVAILABLE_SKILLS_XML in agent_prompt.build_unified_system_prompt(AgentRuntimeOptions())


def test_system_prompt_environment_block_ignores_workspace_root():
    """环境块是纯静态目录树（含项目映射与 /mnt/skills），workspace_root 入参不参与拼装。"""
    with_root = agent_prompt.build_unified_system_prompt(
        AgentRuntimeOptions(), workspace_root="/mnt/user-data/workspace"
    )

    assert "## 环境" in with_root
    assert "├── workspace/   中间文件写入该工作区" in with_root
    # 项目映射与 /mnt/skills 在环境块集中声明一次（只写目录属性，检索流程在技能文档）
    assert "└── .system/ 系统数据区（只读，不可写、不可删）" in with_root
    assert "├── <项目目录>/    当前项目文件只读映射" in with_root
    assert "└── tool-result/   工具大结果" in with_root
    assert "└── skills/" in with_root
    assert "工作目录：\n/mnt/user-data/workspace" not in with_root
    assert "未初始化" not in with_root
    # workspace_root 不参与拼装，两个入参产出完全相同
    assert agent_prompt.build_unified_system_prompt(AgentRuntimeOptions()) == with_root


def test_system_prompt_embeds_context_extra_verbatim():
    """业务侧预格式化的补充上下文原样进入系统提示词。"""
    prompt = agent_prompt.build_unified_system_prompt(
        AgentRuntimeOptions(),
        context_extra="### 当前项目\n- 名称：电商项目",
    )

    assert "### 当前项目" in prompt
    assert "- 名称：电商项目" in prompt


def test_system_prompt_is_stable():
    assert agent_prompt.build_unified_system_prompt(AgentRuntimeOptions()) == agent_prompt.build_unified_system_prompt(
        AgentRuntimeOptions()
    )
