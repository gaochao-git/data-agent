"""chat_data 系统提示词数据上下文区的固化测试。

2026-09-24 起静态注入链路下线（执行对象清单/方言改为 ``list_execution_targets``
按需实时获取，语义模型选中信息并入当轮 Human 消息）；2026-11-10 恢复数据源组
智能问数说明（``query_context``）静态注入——用户按数据源组维护的业务上下文，
规则性内容每轮需遵守。本文件固化当前口径：数据上下文区 = 问数说明（可选） +
物化说明（可选），其余历史注入字段（方言块/选中模型/旧 key）一律不出现。
"""

from __future__ import annotations

from apps.agent_app.prompts import chat_data
from apps.agent_app.runtime_options import AgentRuntimeOptions

# ---------------------------------------------------------------------------
# _format_conversation_context
# ---------------------------------------------------------------------------


def test_format_conversation_context_rejects_non_dict():
    assert chat_data._format_conversation_context(None) == "{}"
    assert chat_data._format_conversation_context("not a dict") == "{}"
    assert chat_data._format_conversation_context([]) == "{}"


def test_format_conversation_context_keeps_semantic_note_only():
    """未提供 query_context 时只渲染物化说明；历史注入 key（datasource_group_context/选中模型）被忽略。

    执行对象清单/方言走 list_execution_targets，语义模型指定由输入框 @ 引用挂在
    当轮 Human 消息；问数说明走新 key query_context（见带说明用例）。
    """
    data_context = {
        "datasource_group_context": "数据源组说明",
        "semantic_materialize_note": "已预物化 3 个语义模型",
        "semantic_configs": [{"id": "cfg_1", "name": "交易域", "selected": True}],
    }

    text = chat_data._format_conversation_context(data_context)

    assert text == "已预物化 3 个语义模型"


def test_format_conversation_context_includes_query_context():
    """数据源组智能问数说明（2026-11-10 恢复静态注入）：带旧口径标题，规则在前、物化说明在后。"""
    text = chat_data._format_conversation_context(
        {
            "query_context": "本数据源组按机构分库，机构范围用 member_datasource_ids 控制",
            "semantic_materialize_note": "已预物化 3 个语义模型",
        }
    )

    assert "## 数据源组智能问数说明" in text
    assert "本数据源组按机构分库" in text
    # 问数说明（用户规则）在前，物化说明（环境事实）在后，两段间空行分隔
    assert text.index("## 数据源组智能问数说明") < text.index("已预物化 3 个语义模型")
    assert "\n\n" in text


def test_format_conversation_context_query_context_only():
    """只有问数说明没有物化说明时，单独成段、不产生多余空行。"""
    text = chat_data._format_conversation_context({"query_context": "只有一段约束"})

    assert text == "## 数据源组智能问数说明\n只有一段约束"


def test_format_conversation_context_empty_without_note():
    """没有物化说明时返回空串，不产生空标题或历史注入内容。"""
    data_context = {
        "datasource_group_context": "数据源组说明",
        "semantic_configs": [{"id": "cfg_1", "name": "交易域", "selected": True}],
    }

    text = chat_data._format_conversation_context(data_context)

    assert text == ""
    assert "数据源组说明" not in text
    assert "## 数据源组智能问数说明" not in text
    assert "## 当前语义模型" not in text


def test_format_conversation_context_clarifies_project_mount_path():
    text = chat_data._format_conversation_context(
        {
            "project": {
                "project_id": "p1",
                "project_name": "非现场管理项目",
                "files_root": "/mnt/user-data/workspace/.system/project",
            }
        }
    )

    assert text == "## 当前项目\n- /mnt/user-data/workspace/.system/project/非现场管理项目"


def test_build_data_context_text_returns_empty_without_data_context():
    assert chat_data.build_data_context_text() == ""
    assert chat_data.build_data_context_text(data_context=None) == ""


# ---------------------------------------------------------------------------
# build_unified_system_prompt
# ---------------------------------------------------------------------------


def test_memory_block_only_in_main_agent_prompt():
    """会话记忆约定仅主智能体可见：子智能体是一次性执行者，不维护会话记忆。"""
    prompt = chat_data.build_unified_system_prompt(AgentRuntimeOptions())

    assert chat_data.MEMORY_BLOCK in prompt
    # 记忆文件路径必须是路径策略接受的绝对形式：相对形式(workspace/...)会被
    # WorkspacePathPolicy 拒绝，模型首次读写必失败
    assert "/mnt/user-data/memory/memory.md" in chat_data.MEMORY_BLOCK
    assert chat_data.MEMORY_BLOCK not in chat_data.EXPLORE_SUBAGENT_PROMPT
    assert chat_data.MEMORY_BLOCK not in chat_data.GENERAL_SUBAGENT_PROMPT
    # 防回归：MEMORY_BLOCK 独立成块，若并入 ENVIRONMENT_BLOCK 会被子智能体 prompt 连带引用
    assert chat_data.MEMORY_BLOCK not in chat_data.ENVIRONMENT_BLOCK


def test_system_prompt_uses_provided_skills_xml_or_empty_fallback():
    custom_xml = '<available_skills>\n  <skill name="demo" />\n</available_skills>'

    assert custom_xml in chat_data.build_unified_system_prompt(AgentRuntimeOptions(), available_skills_xml=custom_xml)
    assert chat_data.EMPTY_AVAILABLE_SKILLS_XML in chat_data.build_unified_system_prompt(AgentRuntimeOptions())


def test_system_prompt_environment_block_ignores_workspace_root():
    """环境块是纯静态目录树（含项目映射与 /mnt/skills），workspace_root 入参不参与拼装。"""
    with_root = chat_data.build_unified_system_prompt(AgentRuntimeOptions(), workspace_root="/mnt/user-data/workspace")

    assert "## 环境" in with_root
    assert "├── workspace/   中间文件写入该工作区" in with_root
    # 项目映射与 /mnt/skills 在环境块集中声明一次（只写目录属性，检索流程在技能文档）
    assert "└── .system/ 系统数据区（只读，不可写、不可删）" in with_root
    assert "├── project/       当前项目文件只读映射" in with_root
    assert "semantic/      语义模型目录" not in with_root
    assert "_semantic_catalog.yaml" not in with_root
    assert "├── query_result/  查询结果卸载文件" in with_root
    assert "└── tool-offload/  其它工具大结果卸载文件" in with_root
    assert "└── skills/" in with_root
    assert "工作目录：\n/mnt/user-data/workspace" not in with_root
    assert "未初始化" not in with_root
    # workspace_root 不参与拼装，两个入参产出完全相同
    assert chat_data.build_unified_system_prompt(AgentRuntimeOptions()) == with_root


def test_system_prompt_omits_static_injection_content():
    """历史静态注入字段仍不进系统提示词：方言块、语义模型选中段、旧 key 数据源组段。"""
    prompt = chat_data.build_unified_system_prompt(
        AgentRuntimeOptions(),
        data_context={
            "datasource_group_context": "数据源组说明",
            "semantic_configs": [{"id": "cfg_1", "name": "交易域", "selected": True}],
        },
    )

    assert "## 数据源组智能问数说明" not in prompt
    assert "数据源组说明" not in prompt
    assert "## 方言上下文" not in prompt
    assert "当前数据库方言" not in prompt
    assert "## 当前语义模型" not in prompt
    assert "cfg_1" not in prompt


def test_system_prompt_inlines_query_context():
    """新 key query_context 渲染进数据上下文区（恢复注入的端到端形态）。"""
    prompt = chat_data.build_unified_system_prompt(
        AgentRuntimeOptions(),
        data_context={
            "query_context": "机构范围通过 member_datasource_ids 控制",
            "semantic_materialize_note": "已预物化 3 个语义模型",
        },
    )

    assert "# 数据上下文" in prompt
    assert "## 数据源组智能问数说明" in prompt
    assert "机构范围通过 member_datasource_ids 控制" in prompt
    assert "已预物化 3 个语义模型" in prompt


def test_system_prompt_inlines_semantic_materialize_note():
    prompt = chat_data.build_unified_system_prompt(
        AgentRuntimeOptions(),
        data_context={"semantic_materialize_note": "已预物化 3 个语义模型"},
    )

    assert "# 数据上下文" in prompt
    assert "已预物化 3 个语义模型" in prompt


def test_system_prompt_is_stable():
    assert chat_data.build_unified_system_prompt(AgentRuntimeOptions()) == chat_data.build_unified_system_prompt(
        AgentRuntimeOptions()
    )
