"""项目绑定型内置技能与独立插件的能力边界。"""

from pathlib import Path

import pytest

from apps.agent_app.agent_core.plugins.manifest import load_plugin_manifest
from apps.agent_app.agent_core.skills import system_skills_root

REPO_ROOT = Path(__file__).resolve().parents[5]
BUILTIN_SEMANTIC_SKILL_DIR = REPO_ROOT / "server" / "apps" / "chat_data_app" / "skills" / "semantic-query"
FAULT_ANALYSIS_PLUGIN_DIR = REPO_ROOT / "plugins" / "fault-analysis"
ONTOLOGY_PLUGIN_DIR = REPO_ROOT / "plugins" / "ontology-query"
# 内网单测只 checkout server/；仓库顶层 plugins/ 是本地单仓资源。不要因为缺目录误报。
requires_ontology_plugin = pytest.mark.skipif(
    not ONTOLOGY_PLUGIN_DIR.is_dir(),
    reason="当前 checkout 不含仓库顶层 plugins/ontology-query",
)
requires_fault_analysis_plugin = pytest.mark.skipif(
    not FAULT_ANALYSIS_PLUGIN_DIR.is_dir(),
    reason="当前 checkout 不含仓库顶层 plugins/fault-analysis",
)


def _read_skill_docs(skill_dir: Path) -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in skill_dir.rglob("*.md"))


def test_semantic_query_is_project_bound_builtin_skill():
    system_skills = system_skills_root()
    assert not (system_skills / "semantic-query").exists()
    assert (BUILTIN_SEMANTIC_SKILL_DIR / "SKILL.md").is_file()
    # 查数与看板两条路径都内置在同一技能里，不再拆成两个插件。
    assert (BUILTIN_SEMANTIC_SKILL_DIR / "references" / "analysis" / "query.md").is_file()
    assert (BUILTIN_SEMANTIC_SKILL_DIR / "references" / "dashboard" / "workflow.md").is_file()
    assert (BUILTIN_SEMANTIC_SKILL_DIR / "references" / "dashboard" / "guide.md").is_file()
    assert list((BUILTIN_SEMANTIC_SKILL_DIR / "assets" / "dashboard" / "examples").glob("*.json"))


def test_builtin_skill_uses_builtin_tool_names_only():
    combined = _read_skill_docs(BUILTIN_SEMANTIC_SKILL_DIR)

    assert "semantic_query_tool" in combined
    assert 'action="validate_dashboard"' in combined
    assert "mcp_semantic_" not in combined
    assert "mcp_dashboard_" not in combined
    # 卡片 SQL 由 DSL 编译得到，不能在文档里退回 MCP 工具。
    assert "mcp_dashboard_validate" not in combined
    for example_path in (BUILTIN_SEMANTIC_SKILL_DIR / "assets" / "dashboard" / "examples").glob("*.json"):
        example = example_path.read_text(encoding="utf-8")
        assert '"semantic_config_id"' not in example
        assert '"dsl"' not in example
        assert '"sql"' in example


@requires_ontology_plugin
def test_ontology_plugin_manifest_declares_required_mcp_and_catalog_tools():
    manifest = load_plugin_manifest(ONTOLOGY_PLUGIN_DIR)

    assert manifest.name == "ontology-query"
    assert manifest.skills == ("ontology-query",)
    assert len(manifest.mcp_servers) == 1
    server = manifest.mcp_servers[0]
    assert server["url"] == "http://127.0.0.1:5001/mcp/ontology"
    assert server["required"] is True
    assert server["id"] == "ontology"
    assert set(server["tools"]) == {
        "mcp_ontology_list_datasources",
        "mcp_ontology_list_object_types",
        "mcp_ontology_describe_object_type",
        "mcp_ontology_list_targets",
        "mcp_ontology_query_dsl",
        "mcp_ontology_query_sql",
        "mcp_ontology_object_detail",
        "mcp_ontology_help",
    }
    assert all(tool["required_skills"] == ["ontology-query"] for tool in server["tools"].values())


@requires_ontology_plugin
def test_ontology_skill_reads_project_ontology_files():
    skill_dir = ONTOLOGY_PLUGIN_DIR / "skills" / "ontology-query"
    docs = [skill_dir / "SKILL.md", *(skill_dir / "references").glob("*.md")]
    combined = "\n".join(path.read_text(encoding="utf-8") for path in docs)

    assert "_catalog.yaml" in combined
    assert "object_types/<object_type>.yaml" in combined
    assert "tables/<physical_table>.yaml" in combined
    assert "relation_types.yaml" in combined
    assert "mcp_ontology_query_dsl" in combined
    assert "mcp_ontology_query_sql" in combined
    assert "mcp_ontology_object_detail" in combined
    assert "mcp_ontology_list_object_types" in combined
    assert "mcp_ontology_describe_object_type" in combined
    assert "mcp_chatdata_ontology" not in combined


@requires_fault_analysis_plugin
def test_fault_analysis_plugin_declares_authenticated_servers():
    manifest = load_plugin_manifest(FAULT_ANALYSIS_PLUGIN_DIR)

    assert [server["id"] for server in manifest.mcp_servers] == ["fault-db", "fault-ssh"]
