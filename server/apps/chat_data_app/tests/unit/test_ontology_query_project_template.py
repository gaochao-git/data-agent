"""Ontology query projects keep one object definition per YAML file."""

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[5]
TEMPLATE_DIR = REPO_ROOT / "docs" / "ontology-query-project-template"
ONTOLOGY_DIR = TEMPLATE_DIR / "ontology"
SKILL_PATH = REPO_ROOT / "plugins" / "ontology-query" / "skills" / "ontology-query" / "SKILL.md"


def test_template_uses_catalog_and_per_object_files():
    catalog = yaml.safe_load((ONTOLOGY_DIR / "_catalog.yaml").read_text(encoding="utf-8"))

    assert catalog["format"] == "chatdata.ontology-query-catalog"
    assert catalog["object_types"] == []
    assert catalog["tables"] == []
    assert catalog["objects_directory"] == "object_types"
    assert catalog["tables_directory"] == "tables"
    assert catalog["relation_types_file"] == "relation_types.yaml"
    assert catalog["query_guide_file"] == "query-guide.md"
    assert (ONTOLOGY_DIR / "object_types").is_dir()
    assert (ONTOLOGY_DIR / "tables").is_dir()
    assert not (ONTOLOGY_DIR / "object-types.yaml").exists()


def test_skill_navigates_catalog_before_reading_object_files():
    skill = SKILL_PATH.read_text(encoding="utf-8")

    assert "ontology/_catalog.yaml" in skill
    assert "ontology/object_types/<object_type>.yaml" in skill
    assert "ontology/relation_types.yaml" in skill
    assert "ontology/tables/<physical_table>.yaml" in skill
    assert "object-types.yaml" in skill
    assert "不得创建或读取聚合的 `object-types.yaml`" in skill
