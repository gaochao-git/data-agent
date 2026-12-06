"""chat_data 系统提示词数据上下文区的固化测试。

2026-09-24 起静态注入链路下线（执行对象清单/方言改为 ``list_execution_targets``
按需实时获取，语义模型选中信息并入当轮 Human 消息）；2026-11-10 恢复数据源组
智能问数说明（``query_context``）静态注入——用户按数据源组维护的业务上下文，
规则性内容每轮需遵守。本文件固化当前口径：数据上下文区 = 问数说明（可选） +
项目上下文与问数说明（可选），其余历史注入字段（方言块/选中模型/旧 key）一律不出现。
"""

from __future__ import annotations

from apps.agent_app.prompts import agent_prompt
from apps.agent_app.runtime_options import AgentRuntimeOptions

# ---------------------------------------------------------------------------
# _format_conversation_context
# ---------------------------------------------------------------------------


def test_format_conversation_context_rejects_non_dict():
    assert agent_prompt._format_conversation_context(None) == "{}"
    assert agent_prompt._format_conversation_context("not a dict") == "{}"
    assert agent_prompt._format_conversation_context([]) == "{}"


def test_format_conversation_context_ignores_retired_context_keys():
    """旧上下文键都不再渲染。

    执行对象清单/方言走 list_execution_targets，语义模型指定由输入框 @ 引用挂在
    当轮 Human 消息；问数说明走新 key query_context（见带说明用例）。
    """
    data_context = {
        "datasource_group_context": "数据源组说明",
        "legacy_context_note": "旧上下文说明",
        "semantic_configs": [{"id": "cfg_1", "name": "交易域", "selected": True}],
    }

    text = agent_prompt._format_conversation_context(data_context)

    assert text == ""


def test_format_conversation_context_includes_query_context():
    """数据源组智能问数说明（2026-11-10 恢复静态注入）：带旧口径标题。"""
    text = agent_prompt._format_conversation_context(
        {
            "query_context": "本数据源组按机构分库，机构范围用 member_datasource_ids 控制",
        }
    )

    assert "### 数据源组智能问数说明" in text
    assert "本数据源组按机构分库" in text
    assert text == "### 数据源组智能问数说明\n本数据源组按机构分库，机构范围用 member_datasource_ids 控制"


def test_format_conversation_context_query_context_only():
    """只有问数说明时单独成段、不产生多余空行。"""
    text = agent_prompt._format_conversation_context({"query_context": "只有一段约束"})

    assert text == "### 数据源组智能问数说明\n只有一段约束"


def test_format_conversation_context_empty_without_note():
    """没有当前上下文时返回空串，不产生空标题或历史注入内容。"""
    data_context = {
        "datasource_group_context": "数据源组说明",
        "semantic_configs": [{"id": "cfg_1", "name": "交易域", "selected": True}],
    }

    text = agent_prompt._format_conversation_context(data_context)

    assert text == ""
    assert "数据源组说明" not in text
    assert "### 数据源组智能问数说明" not in text
    assert "## 当前语义模型" not in text


def test_format_conversation_context_clarifies_project_mount_path():
    text = agent_prompt._format_conversation_context(
        {
            "project": {
                "project_id": "p1",
                "project_name": "非现场管理项目",
                "project_root": "/mnt/user-data/workspace/.system/非现场管理项目",
            }
        }
    )

    assert text == (
        "### 当前项目\n"
        "- 名称：非现场管理项目\n"
        "- 根目录：/mnt/user-data/workspace/.system/非现场管理项目\n"
        "- 项目规则：/mnt/user-data/workspace/.system/非现场管理项目/AGENTS.md（存在时先读取）"
    )


def test_build_data_context_text_returns_empty_without_data_context():
    assert agent_prompt.build_data_context_text() == ""
    assert agent_prompt.build_data_context_text(data_context=None) == ""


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

    assert custom_xml in agent_prompt.build_unified_system_prompt(AgentRuntimeOptions(), available_skills_xml=custom_xml)
    assert agent_prompt.EMPTY_AVAILABLE_SKILLS_XML in agent_prompt.build_unified_system_prompt(AgentRuntimeOptions())


def test_system_prompt_environment_block_ignores_workspace_root():
    """环境块是纯静态目录树（含项目映射与 /mnt/skills），workspace_root 入参不参与拼装。"""
    with_root = agent_prompt.build_unified_system_prompt(AgentRuntimeOptions(), workspace_root="/mnt/user-data/workspace")

    assert "## 环境" in with_root
    assert "├── workspace/   中间文件写入该工作区" in with_root
    # 项目映射与 /mnt/skills 在环境块集中声明一次（只写目录属性，检索流程在技能文档）
    assert "└── .system/ 系统数据区（只读，不可写、不可删）" in with_root
    assert "├── <项目目录>/    当前项目文件只读映射" in with_root
    assert "└── tool-result/   查询结果与工具大结果" in with_root
    assert "└── skills/" in with_root
    assert "工作目录：\n/mnt/user-data/workspace" not in with_root
    assert "未初始化" not in with_root
    # workspace_root 不参与拼装，两个入参产出完全相同
    assert agent_prompt.build_unified_system_prompt(AgentRuntimeOptions()) == with_root


def test_system_prompt_omits_static_injection_content():
    """历史静态注入字段仍不进系统提示词：方言块、语义模型选中段、旧 key 数据源组段。"""
    prompt = agent_prompt.build_unified_system_prompt(
        AgentRuntimeOptions(),
        data_context={
            "datasource_group_context": "数据源组说明",
            "semantic_configs": [{"id": "cfg_1", "name": "交易域", "selected": True}],
        },
    )

    assert "### 数据源组智能问数说明" not in prompt
    assert "数据源组说明" not in prompt
    assert "## 方言上下文" not in prompt
    assert "当前数据库方言" not in prompt
    assert "## 当前语义模型" not in prompt
    assert "cfg_1" not in prompt


def test_system_prompt_inlines_query_context():
    """新 key query_context 渲染进数据上下文区（恢复注入的端到端形态）。"""
    prompt = agent_prompt.build_unified_system_prompt(
        AgentRuntimeOptions(),
        data_context={
            "query_context": "机构范围通过 member_datasource_ids 控制",
        },
    )

    assert "# 数据上下文" in prompt
    assert "### 数据源组智能问数说明" in prompt
    assert "机构范围通过 member_datasource_ids 控制" in prompt


def test_system_prompt_is_stable():
    assert agent_prompt.build_unified_system_prompt(AgentRuntimeOptions()) == agent_prompt.build_unified_system_prompt(
        AgentRuntimeOptions()
    )
