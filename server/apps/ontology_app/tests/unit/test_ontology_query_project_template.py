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


def test_skill_prioritizes_backing_object_relation_paths():
    skill = SKILL_PATH.read_text(encoding="utf-8")
    relations = SKILL_PATH.parent / "references" / "relations.md"
    query = SKILL_PATH.parent / "references" / "query.md"
    combined = "\n".join([skill, relations.read_text(encoding="utf-8"), query.read_text(encoding="utf-8")])

    assert "relation_kind: backing_object" in combined
    assert "many_to_many" in combined
    assert "physical_join.from_columns" in combined
    assert "mcp_ontology_object_detail" in combined
    assert "mcp_ontology_query_dsl" in combined
    assert "aggregate.metrics[].relation_type_name" in combined
    assert "不得默认" in combined
    assert "mcp_ontology_query_sql" in combined
