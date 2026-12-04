"""内置技能名的单一事实源（Single Source of Truth）。

内置技能名此前散落在系统提示词、工具描述、错误提示文案与技能别名表中各自
硬编码：改名或合并技能时漏改一处，模型就会被指向一个不存在的技能——
``<available_skills>`` 里查不到也不会报错，属于静默降级。现集中至此模块，
引用方一律用常量拼接，不要再写字面量。插件技能由 plugin manifest 动态提供，
不在此登记。

路径规则仍由 ``utils/skill_paths.py`` 负责：会话运行域统一为
``/mnt/skills/<name>/...``，本模块只登记「有哪些内置技能、叫什么」。
"""

from __future__ import annotations

# 技能创建：按自然语言生成符合平台规范的技能目录。
SKILL_CREATOR_SKILL = "skill-creator"
# Office 文档处理。
OFFICE_SKILL = "officecli"


def builtin_skill_root(name: str) -> str:
    """内置技能在会话运行域的可见根，如 ``/mnt/skills/officecli``。"""
    # 局部导入：utils.skill_paths 会在导入期求值 CHAT_DATA_HOME（未指定时直接抛错），
    # 而技能名常量必须是无副作用、可任意导入的叶子数据，不能把该前置条件扩散出去。
    from utils.skill_paths import runtime_skill_visible_root

    return runtime_skill_visible_root(name)


def builtin_skill_file(name: str) -> str:
    """内置技能 ``SKILL.md`` 的会话运行域可见路径。"""
    return f"{builtin_skill_root(name)}/SKILL.md"


__all__ = [
    "SKILL_CREATOR_SKILL",
    "OFFICE_SKILL",
    "builtin_skill_root",
    "builtin_skill_file",
]
