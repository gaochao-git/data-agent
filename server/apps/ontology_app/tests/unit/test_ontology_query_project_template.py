"""本体查询技能按目录导航读取对象文件。

项目模板目录（``docs/ontology-query-project-template``）已随本体按域隔离下线，
这里只保留技能文档的导航约束。
"""

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[5]
SKILL_PATH = REPO_ROOT / "plugins" / "ontology-query" / "skills" / "ontology-query" / "SKILL.md"

pytestmark = pytest.mark.skipif(
    not SKILL_PATH.is_file(),
    reason="当前 checkout 不含仓库顶层 plugins/ontology-query",
)


def test_skill_navigates_catalog_before_reading_object_files():
    skill = SKILL_PATH.read_text(encoding="utf-8")

    assert "_catalog.yaml" in skill
    assert "object_types/<object_type>.yaml" in skill
    assert "relation_types.yaml" in skill
    assert "tables/<physical_table>.yaml" in skill
    assert "object-types.yaml" in skill
    assert "不得创建或读取聚合的 `object-types.yaml`" in skill
