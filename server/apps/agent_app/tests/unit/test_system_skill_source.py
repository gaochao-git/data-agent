"""系统技能来源回归：代码包即唯一真值，公共层不再持有 Agent 包路径。"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.agent_app.agent_core.skills import loader
from utils.skill_paths import USER_SKILL_CATEGORY, physical_skill_category_root, physical_skill_root


def test_system_skill_root_points_to_code_package():
    """系统技能根由 Agent 层自持，且能扫出内置技能。"""
    root = loader.system_skills_root()
    assert root.is_dir()
    assert root.name == "skills"
    assert (root / "loader.py").is_file()
    assert (root / "officecli" / "SKILL.md").is_file()
    assert not (root / "data-analyzing").exists()


def test_load_metadata_reads_code_package_without_data_home_copy():
    """不建 CHAT_DATA_HOME/skills/system 也能加载系统技能元数据。"""
    loader.clear_metadata_cache()
    try:
        metadata = loader.load_metadata()
    finally:
        loader.clear_metadata_cache()
    assert "officecli" in metadata
    assert "skill-creator" in metadata
    assert "data-analyzing" not in metadata
    assert Path(metadata["officecli"]["path"]).is_relative_to(loader.system_skills_root())


def test_public_layer_no_longer_owns_system_skill_path(tmp_path: Path):
    """公共层传入 system 类别必须报错：系统技能路径只能由 Agent 层提供。

    这条护栏防止 ``utils/skill_paths.py`` 再次硬编码 ``apps/agent_app/agent_core/skills``，
    让公共底座反向依赖 Agent 包结构（import 级边界测试查不到路径依赖）。
    """
    with pytest.raises(ValueError):
        physical_skill_category_root("system", chat_data_home=str(tmp_path))
    with pytest.raises(ValueError):
        physical_skill_root("system", "officecli", chat_data_home=str(tmp_path))


def test_user_category_root_follows_chat_data_home(tmp_path: Path):
    assert physical_skill_category_root(USER_SKILL_CATEGORY, chat_data_home=str(tmp_path)) == (
        tmp_path / "skills" / "user"
    )
